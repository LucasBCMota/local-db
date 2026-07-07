from dataclasses import dataclass

import pytest

from local_db import CorruptWALError, Database


@dataclass
class User:
    id: int
    name: str


def wal_path(tmp_path):
    return tmp_path / "app.db.wal"


def seed_two_users(tmp_path):
    db = Database.open(tmp_path / "app.db")
    users = db.collection("users", model=User)
    users.insert(User(1, "ana"))
    users.insert(User(2, "bob"))
    db.close()


def test_torn_final_line_is_ignored(tmp_path):
    seed_two_users(tmp_path)
    data = wal_path(tmp_path).read_bytes()
    wal_path(tmp_path).write_bytes(data[:-5])  # kill mid-write of the second insert
    users = Database.open(tmp_path / "app.db").collection("users", model=User)
    assert users.get(1) == User(1, "ana")
    assert users.get(2) is None


def test_mutation_after_torn_line_truncates_and_recovers(tmp_path):
    seed_two_users(tmp_path)
    data = wal_path(tmp_path).read_bytes()
    wal_path(tmp_path).write_bytes(data[:-5])
    db = Database.open(tmp_path / "app.db")
    db.collection("users", model=User).insert(User(3, "cat"))
    db.close()
    users = Database.open(tmp_path / "app.db").collection("users", model=User)
    assert sorted(u.id for u in users.all()) == [1, 3]


def test_garbage_tail_is_ignored(tmp_path):
    seed_two_users(tmp_path)
    with open(wal_path(tmp_path), "ab") as f:
        f.write(b'{"op": "ins')
    users = Database.open(tmp_path / "app.db").collection("users", model=User)
    assert sorted(u.id for u in users.all()) == [1, 2]


def test_corrupt_middle_line_raises(tmp_path):
    seed_two_users(tmp_path)
    lines = wal_path(tmp_path).read_bytes().splitlines(keepends=True)
    lines[0] = b"XXXX garbage XXXX\n"
    wal_path(tmp_path).write_bytes(b"".join(lines))
    with pytest.raises(CorruptWALError):
        Database.open(tmp_path / "app.db")


def test_stale_wal_after_compact_crash_replays_idempotently(tmp_path):
    path = tmp_path / "app.db"
    db = Database.open(path)
    users = db.collection("users", model=User)
    users.insert(User(1, "ana"))
    users.insert(User(2, "bob"))
    users.update(User(1, "renamed"))
    users.delete(2)
    stale_wal = wal_path(tmp_path).read_bytes()
    db.compact()
    db.close()
    # simulate a crash between snapshot replace and WAL truncate
    wal_path(tmp_path).write_bytes(stale_wal)
    users = Database.open(path).collection("users", model=User)
    assert users.all() == [User(1, "renamed")]


def test_missing_wal_file_is_fine(tmp_path):
    path = tmp_path / "app.db"
    db = Database.open(path)
    db.collection("users", model=User).insert(User(1, "ana"))
    db.compact()
    db.close()
    wal_path(tmp_path).unlink()
    users = Database.open(path).collection("users", model=User)
    assert users.get(1) == User(1, "ana")
