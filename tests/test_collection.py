from dataclasses import dataclass

import pytest

from local_db import Database, DuplicateKeyError, NotFoundError


@dataclass
class User:
    id: int
    name: str
    email: str


def make_db(tmp_path, **kwargs):
    return Database.open(tmp_path / "app.db", **kwargs)


def users_in(db):
    return db.collection("users", model=User, indexes=("email",))


def test_insert_and_get_roundtrip(tmp_path):
    db = make_db(tmp_path)
    users = users_in(db)
    users.insert(User(1, "ana", "a@x"))
    assert users.get(1) == User(1, "ana", "a@x")


def test_get_missing_returns_none(tmp_path):
    users = users_in(make_db(tmp_path))
    assert users.get(99) is None


def test_insert_duplicate_key_raises(tmp_path):
    users = users_in(make_db(tmp_path))
    users.insert(User(1, "ana", "a@x"))
    with pytest.raises(DuplicateKeyError):
        users.insert(User(1, "bob", "b@x"))


def test_failed_duplicate_insert_never_reaches_wal(tmp_path):
    db = make_db(tmp_path)
    users = users_in(db)
    users.insert(User(1, "ana", "a@x"))
    with pytest.raises(DuplicateKeyError):
        users.insert(User(1, "bob", "b@x"))
    db.close()
    reopened = users_in(make_db(tmp_path))
    assert reopened.all() == [User(1, "ana", "a@x")]


def test_update_replaces_record(tmp_path):
    users = users_in(make_db(tmp_path))
    users.insert(User(1, "ana", "a@x"))
    users.update(User(1, "ana", "new@x"))
    assert users.get(1).email == "new@x"


def test_update_missing_raises(tmp_path):
    users = users_in(make_db(tmp_path))
    with pytest.raises(NotFoundError):
        users.update(User(1, "ana", "a@x"))


def test_delete_removes_record(tmp_path):
    users = users_in(make_db(tmp_path))
    users.insert(User(1, "ana", "a@x"))
    users.delete(1)
    assert users.get(1) is None


def test_delete_missing_raises(tmp_path):
    users = users_in(make_db(tmp_path))
    with pytest.raises(NotFoundError):
        users.delete(1)


def test_len_and_contains(tmp_path):
    users = users_in(make_db(tmp_path))
    users.insert(User(1, "ana", "a@x"))
    users.insert(User(2, "bob", "b@x"))
    assert len(users) == 2
    assert 1 in users
    assert 3 not in users


def test_all_returns_every_record(tmp_path):
    users = users_in(make_db(tmp_path))
    users.insert(User(1, "ana", "a@x"))
    users.insert(User(2, "bob", "b@x"))
    assert sorted(users.all(), key=lambda u: u.id) == [User(1, "ana", "a@x"), User(2, "bob", "b@x")]


def test_returned_instances_are_copies(tmp_path):
    users = users_in(make_db(tmp_path))
    users.insert(User(1, "ana", "a@x"))
    users.get(1).name = "mutated"
    assert users.get(1).name == "ana"


def test_find_empty_query_raises(tmp_path):
    users = users_in(make_db(tmp_path))
    with pytest.raises(ValueError):
        users.find()


def test_find_unknown_field_raises(tmp_path):
    users = users_in(make_db(tmp_path))
    with pytest.raises(ValueError):
        users.find(nope="x")


def test_collection_reregistration_returns_same_object(tmp_path):
    db = make_db(tmp_path)
    assert users_in(db) is users_in(db)


def test_collection_reregistration_with_different_model_raises(tmp_path):
    @dataclass
    class Other:
        id: int

    db = make_db(tmp_path)
    users_in(db)
    with pytest.raises(ValueError):
        db.collection("users", model=Other)


def test_key_field_must_exist(tmp_path):
    db = make_db(tmp_path)
    with pytest.raises(ValueError):
        db.collection("users", model=User, key="missing")


def test_key_field_must_be_str_or_int(tmp_path):
    @dataclass
    class FloatKey:
        id: float

    db = make_db(tmp_path)
    with pytest.raises(ValueError):
        db.collection("floats", model=FloatKey)
