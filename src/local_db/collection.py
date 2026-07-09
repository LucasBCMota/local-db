"""Typed collection: CRUD over a raw dict store, with in-memory equality indexes.

Every mutation follows the same ordering: serialize -> validate key -> WAL append ->
apply to memory. The first three steps can fail with zero state change; the apply
step is pure dict operations on already-validated data and cannot fail.
"""

from collections.abc import Callable, Iterator, KeysView
from dataclasses import fields
from datetime import date, datetime
from enum import Enum
from typing import get_type_hints

from local_db.errors import DuplicateKeyError, NotFoundError
from local_db.serialization import (
    _encode,
    _optional_inner,
    from_jsonable,
    to_jsonable,
    validate_model,
)

_INDEXABLE_SCALARS = (str, int, float, bool, datetime, date)


def _is_indexable(tp: object) -> bool:
    inner = _optional_inner(tp)
    if inner is not None:
        tp = inner
    return tp in _INDEXABLE_SCALARS or (isinstance(tp, type) and issubclass(tp, Enum))


class Collection[T]:
    def __init__(
        self,
        name: str,
        model: type[T],
        key: str,
        indexes: tuple[str, ...],
        store: dict,
        wal_append: Callable[[dict], None],
        after_apply: Callable[[], None],
    ) -> None:
        validate_model(model)
        hints = get_type_hints(model)
        field_names = {f.name for f in fields(model)}
        if key not in field_names:
            raise ValueError(f"{model.__name__} has no field {key!r} to use as key")
        if hints[key] not in (str, int):
            raise ValueError(f"key field {model.__name__}.{key} must be str or int")
        for fname in indexes:
            if fname not in field_names:
                raise ValueError(f"{model.__name__} has no field {fname!r} to index")
            if not _is_indexable(hints[fname]):
                raise ValueError(f"cannot index {model.__name__}.{fname}: non-scalar type")

        self.name = name
        self.model = model
        self.key = key
        self.index_fields = indexes
        self._hints = hints
        self._store = store  # shared with Database: {pk: serialized record}
        self._wal_append = wal_append
        self._after_apply = after_apply
        self._indexes: dict[str, dict[object, set]] = {f: {} for f in indexes if f != key}
        for pk, record in store.items():
            self._index_add(pk, record)

    # -- reads ---------------------------------------------------------------

    def get(self, key: str | int) -> T | None:
        record = self._store.get(key)
        return None if record is None else from_jsonable(self.model, record)

    def all(self) -> list[T]:
        return [from_jsonable(self.model, record) for record in self._store.values()]

    def find(self, **query: object) -> list[T]:
        """Equality match on fields; result order is unspecified."""
        if not query:
            raise ValueError("find() requires at least one field=value argument")
        encoded = {}
        for fname, value in query.items():
            if fname not in self._hints:
                raise ValueError(f"{self.model.__name__} has no field {fname!r}")
            encoded[fname] = _encode(value, self._hints[fname], f"{self.model.__name__}.{fname}")

        indexed = next((f for f in encoded if f in self._indexes), None)
        if indexed is not None:
            pks = self._indexes[indexed].get(encoded[indexed], set())
            candidates = [(pk, self._store[pk]) for pk in pks]
        elif self.key in encoded:
            pk = encoded[self.key]
            candidates = [(pk, self._store[pk])] if pk in self._store else []
        else:
            candidates = list(self._store.items())
        return [
            from_jsonable(self.model, record)
            for _, record in candidates
            if all(record[f] == v for f, v in encoded.items())
        ]

    def __len__(self) -> int:
        return len(self._store)

    def __contains__(self, key: str | int) -> bool:
        return key in self._store

    def __getitem__(self, key: str | int) -> T:
        record = self._store.get(key)
        if record is None:
            raise NotFoundError(f"{self.name}: key {key!r} not found")
        return from_jsonable(self.model, record)

    def __iter__(self) -> Iterator[str | int]:
        return iter(self._store)

    def keys(self) -> KeysView[str | int]:
        return self._store.keys()

    def values(self) -> Iterator[T]:
        for record in self._store.values():
            yield from_jsonable(self.model, record)

    def items(self) -> Iterator[tuple[str | int, T]]:
        for pk, record in self._store.items():
            yield pk, from_jsonable(self.model, record)

    # -- mutations -----------------------------------------------------------

    def insert(self, obj: T) -> None:
        record = to_jsonable(obj)
        pk = record[self.key]
        if pk in self._store:
            raise DuplicateKeyError(f"{self.name}: key {pk!r} already exists")
        self._wal_append({"op": "insert", "c": self.name, "k": pk, "d": record})
        self._store[pk] = record
        self._index_add(pk, record)
        self._after_apply()

    def update(self, obj: T) -> None:
        record = to_jsonable(obj)
        pk = record[self.key]
        old = self._store.get(pk)
        if old is None:
            raise NotFoundError(f"{self.name}: key {pk!r} not found")
        self._wal_append({"op": "update", "c": self.name, "k": pk, "d": record})
        self._store[pk] = record
        for fname, buckets in self._indexes.items():
            if old[fname] != record[fname]:
                self._bucket_discard(buckets, old[fname], pk)
                buckets.setdefault(record[fname], set()).add(pk)
        self._after_apply()

    def upsert(self, obj: T) -> None:
        """Insert or full-replace by primary key."""
        record = to_jsonable(obj)
        pk = record[self.key]
        old = self._store.get(pk)
        # "update" replays as an absolute-state upsert, so one op covers both cases.
        self._wal_append({"op": "update", "c": self.name, "k": pk, "d": record})
        self._store[pk] = record
        if old is None:
            self._index_add(pk, record)
        else:
            for fname, buckets in self._indexes.items():
                if old[fname] != record[fname]:
                    self._bucket_discard(buckets, old[fname], pk)
                    buckets.setdefault(record[fname], set()).add(pk)
        self._after_apply()

    def __setitem__(self, key: str | int, obj: T) -> None:
        record = to_jsonable(obj)
        if record[self.key] != key:
            raise ValueError(
                f"{self.name}: assignment key {key!r} does not match "
                f"{self.model.__name__}.{self.key}={record[self.key]!r}"
            )
        self.upsert(obj)

    def __delitem__(self, key: str | int) -> None:
        self.delete(key)

    def delete(self, key: str | int) -> None:
        record = self._store.get(key)
        if record is None:
            raise NotFoundError(f"{self.name}: key {key!r} not found")
        self._wal_append({"op": "delete", "c": self.name, "k": key})
        del self._store[key]
        self._index_remove(key, record)
        self._after_apply()

    # -- index maintenance ---------------------------------------------------

    def _index_add(self, pk: str | int, record: dict) -> None:
        for fname, buckets in self._indexes.items():
            buckets.setdefault(record[fname], set()).add(pk)

    def _index_remove(self, pk: str | int, record: dict) -> None:
        for fname, buckets in self._indexes.items():
            self._bucket_discard(buckets, record[fname], pk)

    @staticmethod
    def _bucket_discard(buckets: dict[object, set], value: object, pk: str | int) -> None:
        bucket = buckets.get(value)
        if bucket is not None:
            bucket.discard(pk)
            if not bucket:
                del buckets[value]
