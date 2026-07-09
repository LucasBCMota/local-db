import json
from dataclasses import dataclass

import pytest

from local_db import Database, SerializationError

# -- PersistentList ------------------------------------------------------------


def test_list_append_insert_get(tmp_path):
    lst = Database.open(tmp_path / "app.db").list("events")
    lst.append("b")
    lst.insert(0, "a")
    lst.insert(100, "z")  # clamps like list.insert
    lst.insert(-1, "y")
    assert list(lst) == ["a", "b", "y", "z"]
    assert lst[0] == "a"
    assert lst[-1] == "z"
    assert lst[1:3] == ["b", "y"]


def test_list_setitem_delitem_pop(tmp_path):
    lst = Database.open(tmp_path / "app.db").list("events")
    lst.extend([1, 2, 3, 4])
    lst[1] = 20
    lst[-1] = 40
    del lst[0]
    assert lst.pop() == 40
    assert list(lst) == [20, 3]
    assert len(lst) == 2
    assert 20 in lst


def test_list_index_errors_and_slice_writes(tmp_path):
    lst = Database.open(tmp_path / "app.db").list("events")
    lst.append(1)
    with pytest.raises(IndexError):
        lst[5]
    with pytest.raises(IndexError):
        lst[5] = 0
    with pytest.raises(IndexError):
        del lst[-2]
    with pytest.raises(TypeError):
        lst[0:1] = [9]
    with pytest.raises(TypeError):
        del lst[0:1]


def test_list_rejects_non_json_values(tmp_path):
    lst = Database.open(tmp_path / "app.db").list("events")
    with pytest.raises(SerializationError):
        lst.append(object())
    assert len(lst) == 0


def test_list_copy_semantics(tmp_path):
    lst = Database.open(tmp_path / "app.db").list("events")
    value = {"n": [1]}
    lst.append(value)
    value["n"].append(2)
    assert lst[0] == {"n": [1]}
    lst[0]["n"].append(3)
    assert lst[0] == {"n": [1]}


def test_list_survives_reopen_without_close(tmp_path):
    path = tmp_path / "app.db"
    db1 = Database.open(path)
    lst = db1.list("events")
    lst.append("a")
    lst.append("b")
    lst[0] = "A"
    del lst[1]
    # simulated kill: db1 is never closed; state comes purely from WAL replay
    assert list(Database.open(path).list("events")) == ["A"]


def test_list_survives_compaction(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.list("events").extend([1, 2, 3])
        db.compact()
        db.list("events").append(4)
    assert list(Database.open(path).list("events")) == [1, 2, 3, 4]


def test_v1_snapshot_still_readable(tmp_path):
    @dataclass
    class Thing:
        id: str

    path = tmp_path / "app.db"
    doc = {"version": 1, "collections": {"things": [["k1", {"id": "k1"}]]}}
    path.write_text(json.dumps(doc), encoding="utf-8")
    db = Database.open(path)
    assert list(db.list("events")) == []  # a name with no data reads as empty
    things = db.collection("things", model=Thing)
    assert things["k1"] == Thing("k1")


def test_list_stale_wal_after_compact_is_idempotent(tmp_path):
    path = tmp_path / "app.db"
    wal = tmp_path / "app.db.wal"
    db = Database.open(path)
    lst = db.list("events")
    lst.extend(["a", "b"])
    del lst[0]
    stale = wal.read_bytes()
    db.compact()
    db.close()
    # simulate a crash between snapshot replace and WAL truncate
    wal.write_bytes(stale)
    assert list(Database.open(path).list("events")) == ["b"]


# -- PersistentDeque -----------------------------------------------------------


def test_deque_append_pop_both_ends(tmp_path):
    q = Database.open(tmp_path / "app.db").deque("recent")
    q.append(2)
    q.appendleft(1)
    q.append(3)
    assert list(q) == [1, 2, 3]
    assert q.popleft() == 1
    assert q.pop() == 3
    assert len(q) == 1
    assert q[0] == 2


def test_deque_pop_empty_raises(tmp_path):
    q = Database.open(tmp_path / "app.db").deque("recent")
    with pytest.raises(IndexError):
        q.pop()
    with pytest.raises(IndexError):
        q.popleft()


def test_deque_maxlen_evicts_oldest(tmp_path):
    q = Database.open(tmp_path / "app.db").deque("recent", maxlen=2)
    q.append(1)
    q.append(2)
    q.append(3)
    assert list(q) == [2, 3]
    q.appendleft(0)
    assert list(q) == [0, 2]


def test_deque_eviction_persists_across_reopen(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        q = db.deque("recent", maxlen=2)
        for i in range(5):
            q.append(i)
    assert list(Database.open(path).deque("recent", maxlen=2)) == [3, 4]


def test_deque_trims_existing_data_on_open(tmp_path):
    path = tmp_path / "app.db"
    with Database.open(path) as db:
        db.list("recent").extend([1, 2, 3, 4])
    # reopened with a bound: keeps the rightmost elements, like deque(iterable, maxlen)
    q = Database.open(path).deque("recent", maxlen=2)
    assert list(q) == [3, 4]


def test_deque_appendleft_eviction_is_atomic_on_reopen(tmp_path):
    # append+evict is a single WAL op, so a killed process never loses the new element.
    path = tmp_path / "app.db"
    db = Database.open(path)
    q = db.deque("recent", maxlen=2)
    q.append("a")
    q.append("b")
    q.appendleft("c")  # evicts "b" from the right -> ["c", "a"]
    # no close(): state comes purely from replayed WAL
    assert list(Database.open(path).deque("recent", maxlen=2)) == ["c", "a"]


def test_deque_maxlen_zero_is_noop(tmp_path):
    path = tmp_path / "app.db"
    q = Database.open(path).deque("recent", maxlen=0)
    q.append("a")
    q.appendleft("b")
    assert list(q) == []
    assert not (tmp_path / "app.db.wal").exists()  # no ops logged


def test_deque_registry_checks(tmp_path):
    db = Database.open(tmp_path / "app.db")
    db.deque("recent", maxlen=2)
    with pytest.raises(ValueError):
        db.deque("recent", maxlen=3)
    with pytest.raises(ValueError):
        db.list("recent")
    assert db.deque("recent", maxlen=2) is db.deque("recent", maxlen=2)
