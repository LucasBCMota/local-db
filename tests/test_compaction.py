from dataclasses import dataclass

from local_db import Database


@dataclass
class User:
    id: int
    name: str


def test_compact_empties_wal_and_preserves_state(tmp_path):
    path = tmp_path / "app.db"
    db = Database.open(path)
    users = db.collection("users", model=User)
    users.insert(User(1, "ana"))
    users.insert(User(2, "bob"))
    db.compact()
    db.close()
    assert (tmp_path / "app.db.wal").read_bytes() == b""
    reopened = Database.open(path).collection("users", model=User)
    assert sorted(u.id for u in reopened.all()) == [1, 2]


def test_compact_does_not_resurrect_deletes(tmp_path):
    path = tmp_path / "app.db"
    db = Database.open(path)
    users = db.collection("users", model=User)
    users.insert(User(1, "ana"))
    users.insert(User(2, "bob"))
    users.delete(1)
    db.compact()
    db.close()
    reopened = Database.open(path).collection("users", model=User)
    assert reopened.get(1) is None
    assert reopened.get(2) == User(2, "bob")


def test_writes_after_compact_persist(tmp_path):
    path = tmp_path / "app.db"
    db = Database.open(path)
    users = db.collection("users", model=User)
    users.insert(User(1, "ana"))
    db.compact()
    users.insert(User(2, "bob"))
    db.close()
    reopened = Database.open(path).collection("users", model=User)
    assert sorted(u.id for u in reopened.all()) == [1, 2]


def test_auto_compact_triggers_at_threshold(tmp_path):
    path = tmp_path / "app.db"
    db = Database.open(path, auto_compact=3)
    users = db.collection("users", model=User)
    users.insert(User(1, "ana"))
    users.insert(User(2, "bob"))
    assert (tmp_path / "app.db.wal").stat().st_size > 0
    users.insert(User(3, "cat"))  # third op hits the threshold
    assert (tmp_path / "app.db.wal").read_bytes() == b""
    assert path.exists()


def test_wal_op_count_carries_across_reopen(tmp_path):
    path = tmp_path / "app.db"
    db = Database.open(path)
    db.collection("users", model=User).insert(User(1, "ana"))
    db.collection("users", model=User).insert(User(2, "bob"))
    db.close()
    # 2 ops already in the WAL; one more reaches an auto_compact of 3
    db = Database.open(path, auto_compact=3)
    db.collection("users", model=User).insert(User(3, "cat"))
    assert (tmp_path / "app.db.wal").read_bytes() == b""


def test_compact_leaves_no_temp_files(tmp_path):
    path = tmp_path / "app.db"
    db = Database.open(path)
    db.collection("users", model=User).insert(User(1, "ana"))
    db.compact()
    db.close()
    leftovers = [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"]
    assert leftovers == []
