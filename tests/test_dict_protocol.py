from dataclasses import dataclass

import pytest

from local_db import Database, NotFoundError


@dataclass
class Item:
    id: str
    qty: int


def open_items(path):
    return Database.open(path).collection("items", model=Item)


def test_getitem_returns_instance(tmp_path):
    items = open_items(tmp_path / "app.db")
    items.insert(Item("a", 1))
    assert items["a"] == Item("a", 1)


def test_getitem_missing_raises_notfound_and_keyerror(tmp_path):
    items = open_items(tmp_path / "app.db")
    with pytest.raises(NotFoundError):
        items["nope"]
    with pytest.raises(KeyError):
        items["nope"]


def test_setitem_inserts_and_overwrites(tmp_path):
    items = open_items(tmp_path / "app.db")
    items["a"] = Item("a", 1)
    items["a"] = Item("a", 2)
    assert items["a"].qty == 2
    assert len(items) == 1


def test_setitem_key_mismatch_raises(tmp_path):
    items = open_items(tmp_path / "app.db")
    with pytest.raises(ValueError):
        items["a"] = Item("b", 1)


def test_delitem_removes_and_missing_raises(tmp_path):
    items = open_items(tmp_path / "app.db")
    items.insert(Item("a", 1))
    del items["a"]
    assert "a" not in items
    with pytest.raises(KeyError):
        del items["a"]


def test_iter_keys_values_items(tmp_path):
    items = open_items(tmp_path / "app.db")
    items.insert(Item("a", 1))
    items.insert(Item("b", 2))
    assert set(items) == {"a", "b"}
    assert set(items.keys()) == {"a", "b"}
    assert sorted(v.qty for v in items.values()) == [1, 2]
    assert dict(items.items()) == {"a": Item("a", 1), "b": Item("b", 2)}


def test_upsert_persists_across_reopen(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        items = db.collection("items", model=Item)
        items.upsert(Item("a", 1))
        items.upsert(Item("a", 5))
        items.upsert(Item("b", 2))
    items = open_items(path)
    assert items["a"].qty == 5
    assert len(items) == 2


def test_upsert_maintains_indexes(tmp_path):
    items = Database.open(tmp_path / "app.db").collection(
        "items", model=Item, key="id", indexes=("qty",)
    )
    items.upsert(Item("a", 1))
    items.upsert(Item("a", 2))
    assert items.find(qty=1) == []
    assert items.find(qty=2) == [Item("a", 2)]
