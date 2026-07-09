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

Collections also speak the mapping protocol:

```python
users[1]                     # -> User; raises NotFoundError (a KeyError)
users[1] = User(1, "ana", "a@example.com")   # upsert; key must match User.id
del users[1]
for user_id in users: ...
users.keys(); users.values(); users.items()
users.upsert(User(1, "ana", "a@example.com"))
```

## Persistent collections

Plain-Python collections persisted in the same database file, sharing the WAL,
compaction, and crash recovery. Keys/members are `str | int`; values are any JSON
data (`str`, `int`, `float`, `bool`, `None`, nested `list`/`dict`).

```python
with Database.open("app.db") as db:
    settings = db.dict("settings")            # MutableMapping
    settings["theme"] = "dark"
    settings.get("missing", "default")

    tags = db.set("tags")                     # MutableSet
    tags.add("python")
    tags |= {"db", "wal"}

    hits = db.counter("hits")                 # Counter-style: missing keys read as 0
    hits["page"] += 1
    hits.most_common(3); hits.total()

    events = db.list("events")                # MutableSequence, insertion-ordered
    events.append({"type": "login"})
    events[0]; events[1:3]; events.pop()

    recent = db.deque("recent", maxlen=100)   # bounded; evictions are persisted
    recent.append("newest"); recent.popleft()
```

Reads return copies — mutating a returned value never changes the store. Writes are
validated (`SerializationError` for non-JSON values) before anything is logged.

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
