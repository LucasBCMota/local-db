from dataclasses import dataclass

import pytest

from local_db import Database, SerializationError

# -- PersistentDict ------------------------------------------------------------


def test_dict_set_get_delete(tmp_path):
    d = Database.open(tmp_path / "app.db").dict("settings")
    d["theme"] = "dark"
    d[1] = {"nested": [1, 2, None]}
    assert d["theme"] == "dark"
    assert d[1] == {"nested": [1, 2, None]}
    del d["theme"]
    assert "theme" not in d
    assert len(d) == 1


def test_dict_missing_key_raises(tmp_path):
    d = Database.open(tmp_path / "app.db").dict("settings")
    with pytest.raises(KeyError):
        d["nope"]
    with pytest.raises(KeyError):
        del d["nope"]


def test_dict_mapping_mixins(tmp_path):
    d = Database.open(tmp_path / "app.db").dict("settings")
    d.update({"a": 1, "b": 2})
    assert d.get("c") is None
    assert d.pop("a") == 1
    assert d.setdefault("b", 99) == 2
    assert dict(d.items()) == {"b": 2}


def test_dict_persists_across_reopen(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.dict("settings")["theme"] = "dark"
    assert Database.open(path).dict("settings")["theme"] == "dark"


def test_dict_survives_compaction(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.dict("settings")["theme"] = "dark"
        db.compact()
    assert Database.open(path).dict("settings")["theme"] == "dark"


def test_dict_rejects_bad_values_and_keys(tmp_path):
    d = Database.open(tmp_path / "app.db").dict("settings")
    with pytest.raises(SerializationError):
        d["k"] = object()
    with pytest.raises(TypeError):
        d[(1, 2)] = "x"
    with pytest.raises(TypeError):
        d[True] = "x"
    assert len(d) == 0


def test_dict_copy_semantics(tmp_path):
    d = Database.open(tmp_path / "app.db").dict("settings")
    value = {"items": [1]}
    d["k"] = value
    value["items"].append(2)  # mutating the original must not affect the store
    assert d["k"] == {"items": [1]}
    d["k"]["items"].append(3)  # mutating a read result must not either
    assert d["k"] == {"items": [1]}


def test_registry_rejects_kind_mismatch(tmp_path):
    @dataclass
    class Item:
        id: str

    db = Database.open(tmp_path / "app.db")
    db.dict("x")
    with pytest.raises(ValueError):
        db.set("x")
    with pytest.raises(ValueError):
        db.collection("x", model=Item)
    db.dict("x")  # same kind is fine


def test_registry_rejects_kind_mismatch_across_sessions(tmp_path):
    @dataclass
    class Item:
        id: str

    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.collection("users", model=Item).insert(Item("u1"))
        db.dict("cfg")["k"] = 1
    # a fresh process must not silently reinterpret persisted data as another kind
    db = Database.open(path)
    with pytest.raises(ValueError):
        db.set("users")  # would delete the user record via discard
    with pytest.raises(ValueError):
        db.counter("cfg")
    assert db.collection("users", model=Item)["u1"] == Item("u1")


# -- PersistentSet -------------------------------------------------------------


def test_set_add_discard_membership(tmp_path):
    s = Database.open(tmp_path / "app.db").set("tags")
    s.add("a")
    s.add("a")  # idempotent
    s.add(2)
    assert "a" in s
    assert len(s) == 2
    s.discard("a")
    s.discard("a")  # no-op on missing
    assert set(s) == {2}


def test_set_remove_missing_raises(tmp_path):
    s = Database.open(tmp_path / "app.db").set("tags")
    with pytest.raises(KeyError):
        s.remove("nope")


def test_set_operators_and_equality(tmp_path):
    s = Database.open(tmp_path / "app.db").set("tags")
    s |= {"a", "b"}
    assert s == {"a", "b"}
    assert s | {"c"} == {"a", "b", "c"}
    assert s & {"a"} == {"a"}
    assert s - {"a"} == {"b"}


def test_set_persists_across_reopen(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.set("tags").add("a")
    assert set(Database.open(path).set("tags")) == {"a"}


# -- PersistentCounter ---------------------------------------------------------


def test_counter_missing_reads_zero_and_increments(tmp_path):
    c = Database.open(tmp_path / "app.db").counter("hits")
    assert c["page"] == 0
    assert "page" not in c
    c["page"] += 1
    c["page"] += 1
    assert c["page"] == 2
    assert "page" in c


def test_counter_update_subtract_most_common_total(tmp_path):
    c = Database.open(tmp_path / "app.db").counter("hits")
    c.update(["a", "a", "b"])
    c.update({"b": 2})
    assert c.most_common() == [("b", 3), ("a", 2)]
    assert c.most_common(1) == [("b", 3)]
    assert c.total() == 5
    c.subtract({"a": 1})
    assert c["a"] == 1
    assert sorted(c.elements()) == ["a", "b", "b", "b"]


def test_counter_get_pop_setdefault_use_dict_defaults(tmp_path):
    c = Database.open(tmp_path / "app.db").counter("hits")
    c["a"] = 3
    assert c.get("missing") is None  # not 0
    assert c.get("missing", 42) == 42
    assert c.pop("missing", 42) == 42  # default, not KeyError
    assert c.pop("a") == 3
    assert "a" not in c
    assert c.setdefault("b", 5) == 5  # stores 5
    assert c["b"] == 5
    assert c.setdefault("b", 99) == 5  # already present


def test_counter_pop_missing_without_default_raises(tmp_path):
    c = Database.open(tmp_path / "app.db").counter("hits")
    with pytest.raises(KeyError):
        c.pop("missing")


def test_counter_update_accepts_kwargs(tmp_path):
    c = Database.open(tmp_path / "app.db").counter("hits")
    c.update(a=2, b=1)
    c.update({"a": 3}, b=1)
    assert c["a"] == 5
    assert c["b"] == 2


def test_counter_rejects_non_int_values(tmp_path):
    c = Database.open(tmp_path / "app.db").counter("hits")
    with pytest.raises(TypeError):
        c["k"] = "many"
    with pytest.raises(TypeError):
        c["k"] = True


def test_counter_delete_and_persistence(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        c = db.counter("hits")
        c["a"] = 3
        c["b"] = 1
        del c["b"]
        with pytest.raises(KeyError):
            del c["nope"]
    c = Database.open(path).counter("hits")
    assert c["a"] == 3
    assert "b" not in c
