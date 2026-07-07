"""Database: owns the snapshot/WAL pair and the collection registry."""

from pathlib import Path
from typing import Self

from local_db.collection import Collection
from local_db.storage import WAL, RawStores, read_snapshot, write_snapshot


class Database:
    """Open with Database.open(path); usable as a context manager (closes on exit)."""

    def __init__(self, path: Path, wal: WAL, stores: RawStores, auto_compact: int | None) -> None:
        self._path = path
        self._wal = wal
        self._stores = stores
        self._auto_compact = auto_compact
        self._collections: dict[str, Collection] = {}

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
        stores = read_snapshot(path)
        wal = WAL(path.with_name(path.name + ".wal"), fsync=fsync)
        for op in wal.replay():
            store = stores.setdefault(op["c"], {})
            if op["op"] == "delete":
                store.pop(op["k"], None)  # replay is idempotent: absolute-state upserts
            else:
                store[op["k"]] = op["d"]
        return cls(path, wal, stores, auto_compact)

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
            if (existing.model, existing.key, existing.index_fields) != (model, key, indexes):
                raise ValueError(f"collection {name!r} already registered with different config")
            return existing
        store = self._stores.setdefault(name, {})
        col = Collection(name, model, key, indexes, store, self._wal.append, self._after_mutation)
        self._collections[name] = col
        return col

    def compact(self) -> None:
        """Atomically rewrite the snapshot from memory, then empty the WAL."""
        write_snapshot(self._path, self._stores)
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
