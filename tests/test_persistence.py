from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum

import pytest

from local_db import Database


class Status(Enum):
    ACTIVE = "active"
    GONE = "gone"


@dataclass
class Address:
    city: str


@dataclass
class User:
    id: int
    name: str
    status: Status
    joined: datetime
    birthday: date
    address: Address
    tags: list[str] = field(default_factory=list)
    nickname: str | None = None


def sample_user() -> User:
    return User(
        id=1,
        name="ana",
        status=Status.ACTIVE,
        joined=datetime(2026, 7, 7, 9, 0),
        birthday=date(1990, 1, 2),
        address=Address(city="lisbon"),
        tags=["a"],
    )


def test_reopen_reconstructs_typed_instances(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.collection("users", model=User).insert(sample_user())
    loaded = Database.open(path).collection("users", model=User).get(1)
    assert loaded == sample_user()
    assert isinstance(loaded.status, Status)
    assert isinstance(loaded.joined, datetime)
    assert isinstance(loaded.address, Address)


def test_multiple_collections_share_one_file(tmp_path):
    @dataclass
    class Note:
        id: str
        text: str

    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.collection("users", model=User).insert(sample_user())
        db.collection("notes", model=Note).insert(Note("n1", "hello"))
    db = Database.open(path)
    assert db.collection("users", model=User).get(1) == sample_user()
    assert db.collection("notes", model=Note).get("n1") == Note("n1", "hello")


def test_reopen_without_close_sees_flushed_writes(tmp_path):
    path = tmp_path / "app.db"
    db1 = Database.open(path)
    db1.collection("users", model=User).insert(sample_user())
    # simulated kill: db1 is never closed
    db2 = Database.open(path)
    assert db2.collection("users", model=User).get(1) == sample_user()


def test_update_and_delete_survive_reopen(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        users = db.collection("users", model=User)
        user = sample_user()
        users.insert(user)
        other = sample_user()
        other.id = 2
        users.insert(other)
        user.name = "renamed"
        users.update(user)
        users.delete(2)
    users = Database.open(path).collection("users", model=User)
    assert users.get(1).name == "renamed"
    assert users.get(2) is None
    assert len(users) == 1


def test_fsync_mode_roundtrip(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path, fsync=True) as db:
        db.collection("users", model=User).insert(sample_user())
        db.compact()
    assert Database.open(path).collection("users", model=User).get(1) == sample_user()


def test_unsupported_snapshot_version_raises(tmp_path):
    import json

    from local_db import LocalDBError

    path = tmp_path / "app.db"
    path.write_text(json.dumps({"version": 99, "collections": {}}), encoding="utf-8")
    with pytest.raises(LocalDBError):
        Database.open(path)


def test_unregistered_collection_data_survives(tmp_path):
    @dataclass
    class Note:
        id: str
        text: str

    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.collection("users", model=User).insert(sample_user())
        db.collection("notes", model=Note).insert(Note("n1", "hello"))
    # second run only touches users, then compacts; notes must not be dropped
    with Database.open(path) as db:
        db.collection("users", model=User).delete(1)
        db.compact()
    db = Database.open(path)
    assert db.collection("notes", model=Note).get("n1") == Note("n1", "hello")
