# local-db

Embedded, file-backed store for Python dataclasses — state persistence between runs.
Zero runtime dependencies. Durability via a write-ahead log with snapshot compaction;
optional equality indexes per collection.

## Usage

```python
from dataclasses import dataclass
from local_db import Database

@dataclass
class User:
    id: int
    name: str
    email: str

with Database.open("app.db") as db:
    users = db.collection("users", model=User, key="id", indexes=("email",))

    users.insert(User(1, "ana", "ana@example.com"))   # DuplicateKeyError if id exists
    users.get(1)                                      # -> User | None
    users.update(User(1, "ana", "new@example.com"))   # full replace; NotFoundError if absent
    users.find(email="new@example.com")               # indexed -> O(1) lookup, else scan
    users.all(); len(users); 1 in users
    users.delete(1)                                   # NotFoundError if absent

    db.compact()  # rewrite snapshot atomically, empty the WAL
```

- The key is a field of your dataclass (`str` or `int`), supplied by you; it acts as the
  unique primary index. `indexes=(...)` adds non-unique equality indexes on scalar fields.
- Supported field types: `str`, `int`, `float`, `bool`, `X | None`, `list[X]`,
  `dict[str, X]`, nested dataclasses, `datetime`/`date` (stored as ISO strings), `Enum`
  (str/int values). Unsupported types raise at registration.
- Every mutation is appended to `app.db.wal` and flushed immediately, so a killed process
  loses nothing that returned. `Database.open(..., fsync=True)` additionally fsyncs each
  write (power-loss safety). `auto_compact=N` compacts once the WAL holds N ops.
- Reads return fresh instances — mutating a returned object never touches the store until
  you call `update()`.

## On disk

`app.db` is a JSON snapshot, rewritten atomically only on `compact()`. `app.db.wal` is a
JSON-lines log replayed on open; a torn final line (crash mid-write) is discarded, and a
corrupt earlier line raises `CorruptWALError` rather than loading silently wrong state.

## Non-goals

Multi-process access or file locking, thread safety, transactions, range queries.

## Development

```
uv sync
uv run pytest
uv run ruff check --fix .
```
