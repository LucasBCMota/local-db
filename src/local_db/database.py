"""Database: owns the snapshot/WAL pair and the collection registry."""

from pathlib import Path
from typing import Self

from local_db.collection import Collection
from local_db.primitives import (
    PersistentCounter,
    PersistentDeque,
    PersistentDict,
    PersistentList,
    PersistentSet,
)
from local_db.storage import (
    WAL,
    RawKinds,
    RawLists,
    RawStores,
    read_snapshot,
    write_snapshot,
)

# Kind tags distinguish registrants that share raw storage. The four keyed kinds have
# incompatible record schemas; "list" covers both PersistentList and PersistentDeque,
# which share a plain JSON array and are interchangeable views of it.


class Database:
    """Open with Database.open(path); usable as a context manager (closes on exit)."""

    def __init__(
        self,
        path: Path,
        wal: WAL,
        stores: RawStores,
        lists: RawLists,
        kinds: RawKinds,
        auto_compact: int | None,
    ) -> None:
        self._path = path
        self._wal = wal
        self._stores = stores
        self._lists = lists
        self._kinds = kinds
        self._auto_compact = auto_compact
        self._collections: dict[str, object] = {}

    @classmethod
    def open(
        cls,
        path: str | Path,
        *,
        fsync: bool = False,
        auto_compact: int | None = None,
    ) -> "Database":
        """Load the snapshot, replay the WAL, and return a ready Database."""
        path = Path(path)
        stores, lists, kinds = read_snapshot(path)
        wal = WAL(path.with_name(path.name + ".wal"), fsync=fsync)
        for op in wal.replay():
            knd = op.get("knd")
            if knd is not None:
                kinds[op["c"]] = knd
            code = op["op"]
            if code == "list":
                lists[op["c"]] = op["d"]  # absolute state: idempotent on stale-WAL replay
            elif code == "delete":
                stores.setdefault(op["c"], {}).pop(op["k"], None)
            else:  # insert / update
                stores.setdefault(op["c"], {})[op["k"]] = op["d"]
        return cls(path, wal, stores, lists, kinds, auto_compact)

    def collection[T](
        self,
        name: str,
        *,
        model: type[T],
        key: str = "id",
        indexes: tuple[str, ...] = (),
    ) -> Collection[T]:
        """Register (first call) or retrieve a typed collection."""
        indexes = tuple(indexes)
        existing = self._collections.get(name)
        if existing is not None:
            if not isinstance(existing, Collection) or (
                existing.model,
                existing.key,
                existing.index_fields,
            ) != (model, key, indexes):
                raise ValueError(f"collection {name!r} already registered with different config")
            return existing
        self._claim_kind(name, "collection")
        store = self._stores.setdefault(name, {})
        col = Collection(
            name, model, key, indexes, store, self._make_append("collection"), self._after_mutation
        )
        self._collections[name] = col
        return col

    # -- persistent primitives -------------------------------------------------

    def dict(self, name: str) -> PersistentDict:
        return self._keyed_primitive(name, PersistentDict, "dict")

    def set(self, name: str) -> PersistentSet:
        return self._keyed_primitive(name, PersistentSet, "set")

    def counter(self, name: str) -> PersistentCounter:
        return self._keyed_primitive(name, PersistentCounter, "counter")

    def list(self, name: str) -> PersistentList:
        existing = self._checked_existing(name, PersistentList)
        if existing is not None:
            return existing
        self._claim_kind(name, "list")
        data = self._lists.setdefault(name, [])
        obj = PersistentList(name, data, self._make_append("list"), self._after_mutation)
        self._collections[name] = obj
        return obj

    def deque(self, name: str, *, maxlen: int | None = None) -> PersistentDeque:
        existing = self._checked_existing(name, PersistentDeque)
        if existing is not None:
            if existing.maxlen != maxlen:
                raise ValueError(f"deque {name!r} already registered with maxlen={existing.maxlen}")
            return existing
        self._claim_kind(name, "list")  # deque shares the "list" array kind
        data = self._lists.setdefault(name, [])
        backing = PersistentList(name, data, self._make_append("list"), self._after_mutation)
        obj = PersistentDeque(backing, maxlen)
        self._collections[name] = obj
        return obj

    def _keyed_primitive[P: (PersistentDict, PersistentSet, PersistentCounter)](
        self, name: str, cls: type[P], kind: str
    ) -> P:
        existing = self._checked_existing(name, cls)
        if existing is not None:
            return existing
        self._claim_kind(name, kind)
        store = self._stores.setdefault(name, {})
        obj = cls(name, store, self._make_append(kind), self._after_mutation)
        self._collections[name] = obj
        return obj

    def _checked_existing[P](self, name: str, cls: type[P]) -> P | None:
        existing = self._collections.get(name)
        if existing is None:
            return None
        if type(existing) is not cls:
            raise ValueError(f"collection {name!r} already registered as a different kind")
        return existing

    def _claim_kind(self, name: str, kind: str) -> None:
        """Bind name to a kind, rejecting a clash with a kind seen on disk or this session."""
        current = self._kinds.get(name)
        if current is None:
            self._kinds[name] = kind
        elif current != kind:
            raise ValueError(
                f"{name!r} already exists as kind {current!r}; cannot register as {kind!r}"
            )

    def _make_append(self, kind: str):
        """Wrap wal.append so every op records its registrant kind for the guard."""

        def append(op: dict) -> None:
            op["knd"] = kind
            self._wal.append(op)

        return append

    # -- lifecycle ---------------------------------------------------------------

    def compact(self) -> None:
        """Atomically rewrite the snapshot from memory, then empty the WAL."""
        write_snapshot(self._path, self._stores, self._lists, self._kinds)
        self._wal.truncate()

    def close(self) -> None:
        self._wal.close()

    def _after_mutation(self) -> None:
        if self._auto_compact is not None and self._wal.op_count >= self._auto_compact:
            self.compact()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
