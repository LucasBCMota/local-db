"""Persistent Python collection primitives over the shared WAL/store machinery.

Keyed primitives (PersistentDict, PersistentSet, PersistentCounter) reuse the
raw {key: record} stores and the insert/update/delete WAL ops. Ordered
primitives (PersistentList, PersistentDeque) live in per-name JSON arrays and
log each mutation as one absolute-state "list" op carrying the whole array.
Writing the full array per mutation keeps replay idempotent (matching the keyed
ops, whose "update" also carries the full record) at O(n) log cost per write —
fine at this scale, and the price of a crash-safe compaction invariant.

Values are plain JSON data, validated and deep-copied at write time via a
json.dumps/loads round-trip; reads return copies so mutating a returned value
never diverges from disk.
"""

import copy
import json
from collections import Counter
from collections.abc import (
    Callable,
    Iterator,
    Mapping,
    MutableMapping,
    MutableSequence,
    MutableSet,
)

from local_db.errors import SerializationError


def _encode_value(value: object, where: str) -> object:
    """Validate + deep-copy a plain JSON value via a dumps/loads round-trip."""
    try:
        return json.loads(json.dumps(value))
    except (TypeError, ValueError) as exc:
        raise SerializationError(f"{where}: value is not JSON-serializable: {exc}") from None


def _check_key(key: object, where: str) -> None:
    if not isinstance(key, str | int) or isinstance(key, bool):
        raise TypeError(f"{where}: keys must be str or int, got {type(key).__name__}")


class _KeyedPrimitive:
    """Shared machinery for primitives backed by a raw {key: record} store."""

    def __init__(
        self,
        name: str,
        store: dict,
        wal_append: Callable[[dict], None],
        after_apply: Callable[[], None],
    ) -> None:
        self.name = name
        self._store = store
        self._wal_append = wal_append
        self._after_apply = after_apply

    def __len__(self) -> int:
        return len(self._store)

    def __iter__(self) -> Iterator[str | int]:
        return iter(self._store)

    def __contains__(self, key: object) -> bool:
        return key in self._store

    def _put(self, key: str | int, record: dict) -> None:
        # "update" replays as an absolute-state upsert: one op for set-new and overwrite.
        self._wal_append({"op": "update", "c": self.name, "k": key, "d": record})
        self._store[key] = record
        self._after_apply()

    def _remove(self, key: str | int) -> None:
        self._wal_append({"op": "delete", "c": self.name, "k": key})
        del self._store[key]
        self._after_apply()


class PersistentDict(_KeyedPrimitive, MutableMapping):
    """MutableMapping of str|int keys to plain JSON values."""

    def __getitem__(self, key: str | int) -> object:
        if key not in self._store:
            raise KeyError(key)
        return copy.deepcopy(self._store[key]["v"])

    def __setitem__(self, key: str | int, value: object) -> None:
        _check_key(key, self.name)
        self._put(key, {"v": _encode_value(value, self.name)})

    def __delitem__(self, key: str | int) -> None:
        if key not in self._store:
            raise KeyError(key)
        self._remove(key)


class PersistentSet(_KeyedPrimitive, MutableSet):
    """MutableSet of str|int members. Set operators (|, &, -) return plain sets."""

    def add(self, member: str | int) -> None:
        _check_key(member, self.name)
        if member not in self._store:
            self._put(member, {})

    def discard(self, member: str | int) -> None:
        if member in self._store:
            self._remove(member)

    @classmethod
    def _from_iterable(cls, it) -> set:
        return set(it)


class PersistentCounter(_KeyedPrimitive, MutableMapping):
    """Counter-style mapping of str|int keys to ints; missing keys read as 0."""

    def __getitem__(self, key: str | int) -> int:
        record = self._store.get(key)
        return 0 if record is None else record["v"]

    def __setitem__(self, key: str | int, value: int) -> None:
        _check_key(key, self.name)
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError(f"{self.name}: counter values must be int, got {type(value).__name__}")
        self._put(key, {"v": value})

    def __delitem__(self, key: str | int) -> None:
        if key not in self._store:
            raise KeyError(key)
        self._remove(key)

    def get(self, key: str | int, default: object = None) -> object:
        record = self._store.get(key)  # dict.get semantics: default, not 0, for missing
        return default if record is None else record["v"]

    def pop(self, key: str | int, *default: object) -> object:
        record = self._store.get(key)
        if record is None:
            if default:
                return default[0]
            raise KeyError(key)
        self._remove(key)
        return record["v"]

    def setdefault(self, key: str | int, default: int = 0) -> int:
        record = self._store.get(key)
        if record is not None:
            return record["v"]
        self[key] = default  # validates default is int
        return default

    def update(self, source: Mapping | None = None, /, **kwds: int) -> None:  # type: ignore[override]
        """Add counts from a mapping, an iterable of keys, and/or keyword counts."""
        self._merge(source, kwds, sign=1)

    def subtract(self, source: Mapping | None = None, /, **kwds: int) -> None:
        """Subtract counts from a mapping, an iterable of keys, and/or keyword counts."""
        self._merge(source, kwds, sign=-1)

    def _merge(self, source: Mapping | None, kwds: Mapping, sign: int) -> None:
        counts: Counter = Counter()
        if source is not None:
            counts.update(source if isinstance(source, Mapping) else Counter(source))
        counts.update(kwds)
        # Validate everything before applying so a bad entry can't leave a partial write.
        for key, count in counts.items():
            _check_key(key, self.name)
            if not isinstance(count, int) or isinstance(count, bool):
                raise TypeError(f"{self.name}: counts must be int, got {type(count).__name__}")
        for key, count in counts.items():
            self[key] = self[key] + sign * count

    def most_common(self, n: int | None = None) -> list[tuple[str | int, int]]:
        ranked = sorted(self.items(), key=lambda kv: kv[1], reverse=True)
        return ranked if n is None else ranked[:n]

    def total(self) -> int:
        return sum(record["v"] for record in self._store.values())

    def elements(self) -> Iterator[str | int]:
        for key, record in self._store.items():
            yield from [key] * record["v"]


class PersistentList(MutableSequence):
    """MutableSequence of plain JSON values, persisted in insertion order.

    Slices are read-only; slice assignment/deletion is not supported.
    """

    def __init__(
        self,
        name: str,
        data: list,
        wal_append: Callable[[dict], None],
        after_apply: Callable[[], None],
    ) -> None:
        self.name = name
        self._data = data  # shared with Database: the raw persisted list
        self._wal_append = wal_append
        self._after_apply = after_apply

    def __len__(self) -> int:
        return len(self._data)

    def __getitem__(self, index: int | slice) -> object:
        if isinstance(index, slice):
            return [copy.deepcopy(v) for v in self._data[index]]
        return copy.deepcopy(self._data[index])

    def __setitem__(self, index: int, value: object) -> None:
        if isinstance(index, slice):
            raise TypeError(f"{self.name}: slice assignment is not supported")
        i = self._normalize(index)
        new = list(self._data)
        new[i] = _encode_value(value, self.name)
        self._commit(new)

    def __delitem__(self, index: int) -> None:
        if isinstance(index, slice):
            raise TypeError(f"{self.name}: slice deletion is not supported")
        i = self._normalize(index)
        new = list(self._data)
        del new[i]
        self._commit(new)

    def insert(self, index: int, value: object) -> None:
        # Clamp like list.insert: out-of-range indexes snap to the ends.
        n = len(self._data)
        i = index if index >= 0 else n + index
        i = max(0, min(i, n))
        new = list(self._data)
        new.insert(i, _encode_value(value, self.name))
        self._commit(new)

    def _commit(self, new: list) -> None:
        """Log the whole array as absolute state, then adopt it in place.

        WAL append precedes the in-place swap, so a failed append leaves the shared
        list untouched. `self._data[:] = new` keeps the object identity that Database
        aliases in its `_lists`, so compaction sees the update.
        """
        self._wal_append({"op": "list", "c": self.name, "d": new})
        self._data[:] = new
        self._after_apply()

    def _normalize(self, index: int) -> int:
        n = len(self._data)
        i = index + n if index < 0 else index
        if not 0 <= i < n:
            raise IndexError(f"{self.name}: index {index} out of range")
        return i


class PersistentDeque:
    """Deque-style view over a persisted list with optional bounded length.

    maxlen is a runtime parameter, not persisted; append/appendleft add-and-evict
    in a single absolute-state op, so a crash can never lose the just-added element.
    Note: constructing a bounded deque over existing longer data trims it on the
    spot (a write), and reopening the same name with a smaller maxlen drops data.
    """

    def __init__(self, backing: PersistentList, maxlen: int | None) -> None:
        if maxlen is not None and maxlen < 0:
            raise ValueError("maxlen must be non-negative")
        self._backing = backing
        self.maxlen = maxlen
        # Like deque(existing, maxlen): keep the rightmost elements, in one op.
        if maxlen is not None and len(backing) > maxlen:
            backing._commit(list(backing._data)[len(backing._data) - maxlen :])

    @property
    def name(self) -> str:
        return self._backing.name

    def append(self, value: object) -> None:
        if self.maxlen == 0:
            return
        new = list(self._backing._data)
        new.append(_encode_value(value, self.name))
        if self.maxlen is not None and len(new) > self.maxlen:
            new = new[len(new) - self.maxlen :]
        self._backing._commit(new)

    def appendleft(self, value: object) -> None:
        if self.maxlen == 0:
            return
        new = list(self._backing._data)
        new.insert(0, _encode_value(value, self.name))
        if self.maxlen is not None and len(new) > self.maxlen:
            new = new[: self.maxlen]
        self._backing._commit(new)

    def pop(self) -> object:
        if not self._backing:
            raise IndexError(f"{self.name}: pop from an empty deque")
        return self._backing.pop()

    def popleft(self) -> object:
        if not self._backing:
            raise IndexError(f"{self.name}: pop from an empty deque")
        return self._backing.pop(0)

    def __len__(self) -> int:
        return len(self._backing)

    def __iter__(self) -> Iterator[object]:
        return iter(self._backing)

    def __getitem__(self, index: int) -> object:
        if isinstance(index, slice):
            raise TypeError(f"{self.name}: deque indexing does not support slices")
        return self._backing[index]

    def __contains__(self, value: object) -> bool:
        return value in self._backing
