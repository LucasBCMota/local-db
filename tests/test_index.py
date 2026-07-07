from dataclasses import dataclass

import pytest

from local_db import Database


@dataclass
class User:
    id: int
    name: str
    email: str
    age: int


def open_users(tmp_path):
    db = Database.open(tmp_path / "app.db")
    return db, db.collection("users", model=User, indexes=("email",))


def seed(users):
    users.insert(User(1, "ana", "a@x", 30))
    users.insert(User(2, "bob", "b@x", 30))
    users.insert(User(3, "cat", "a@x", 40))


def by_id(results):
    return sorted(results, key=lambda u: u.id)


def test_find_indexed_and_unindexed_fields_agree(tmp_path):
    _, users = open_users(tmp_path)
    seed(users)
    indexed = by_id(users.find(email="a@x"))
    assert indexed == [User(1, "ana", "a@x", 30), User(3, "cat", "a@x", 40)]
    assert by_id(users.find(age=30)) == [User(1, "ana", "a@x", 30), User(2, "bob", "b@x", 30)]


def test_find_multiple_fields_narrows(tmp_path):
    _, users = open_users(tmp_path)
    seed(users)
    assert users.find(email="a@x", age=40) == [User(3, "cat", "a@x", 40)]


def test_find_no_match_returns_empty(tmp_path):
    _, users = open_users(tmp_path)
    seed(users)
    assert users.find(email="nobody@x") == []


def test_find_by_primary_key_field(tmp_path):
    _, users = open_users(tmp_path)
    seed(users)
    assert users.find(id=2) == [User(2, "bob", "b@x", 30)]


def test_index_follows_update_of_indexed_field(tmp_path):
    _, users = open_users(tmp_path)
    seed(users)
    users.update(User(1, "ana", "moved@x", 30))
    assert by_id(users.find(email="a@x")) == [User(3, "cat", "a@x", 40)]
    assert users.find(email="moved@x") == [User(1, "ana", "moved@x", 30)]


def test_index_follows_delete(tmp_path):
    _, users = open_users(tmp_path)
    seed(users)
    users.delete(1)
    assert users.find(email="a@x") == [User(3, "cat", "a@x", 40)]


def test_index_rebuilt_after_reopen(tmp_path):
    db, users = open_users(tmp_path)
    seed(users)
    db.close()
    _, reopened = open_users(tmp_path)
    assert by_id(reopened.find(email="a@x")) == [
        User(1, "ana", "a@x", 30),
        User(3, "cat", "a@x", 40),
    ]


def test_index_on_non_scalar_field_raises(tmp_path):
    @dataclass
    class Doc:
        id: int
        tags: list[str]

    db = Database.open(tmp_path / "app.db")
    with pytest.raises(ValueError):
        db.collection("docs", model=Doc, indexes=("tags",))


def test_index_on_missing_field_raises(tmp_path):
    db = Database.open(tmp_path / "app.db")
    with pytest.raises(ValueError):
        db.collection("users", model=User, indexes=("nope",))
