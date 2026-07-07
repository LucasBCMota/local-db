from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any

import pytest

from local_db.errors import SerializationError
from local_db.serialization import from_jsonable, to_jsonable, validate_model


class Color(Enum):
    RED = "red"
    BLUE = "blue"


@dataclass
class Address:
    city: str
    zip_code: str


@dataclass
class Node:
    value: int
    child: "Node | None" = None


@dataclass
class Person:
    id: int
    name: str
    score: float
    active: bool
    nickname: str | None
    tags: list[str]
    attrs: dict[str, int]
    address: Address
    color: Color
    created: datetime
    birthday: date


def make_person() -> Person:
    return Person(
        id=1,
        name="ana",
        score=9.5,
        active=True,
        nickname=None,
        tags=["a", "b"],
        attrs={"x": 1},
        address=Address(city="lisbon", zip_code="1000"),
        color=Color.RED,
        created=datetime(2026, 7, 7, 12, 30),
        birthday=date(1990, 1, 2),
    )


def test_validate_model_accepts_supported_types():
    validate_model(Person)


def test_roundtrip_all_supported_types():
    person = make_person()
    assert from_jsonable(Person, to_jsonable(person)) == person


def test_encode_produces_jsonable_values():
    import json

    json.dumps(to_jsonable(make_person()))


def test_validate_model_rejects_non_dataclass():
    with pytest.raises(SerializationError):
        validate_model(dict)


def test_validate_model_rejects_tuple_field():
    @dataclass
    class Bad:
        pair: tuple[int, int]

    with pytest.raises(SerializationError, match="pair"):
        validate_model(Bad)


def test_validate_model_rejects_set_field():
    @dataclass
    class Bad:
        items: set[str]

    with pytest.raises(SerializationError, match="items"):
        validate_model(Bad)


def test_validate_model_rejects_any_field():
    @dataclass
    class Bad:
        blob: Any

    with pytest.raises(SerializationError, match="blob"):
        validate_model(Bad)


def test_validate_model_rejects_arbitrary_union():
    @dataclass
    class Bad:
        value: int | str

    with pytest.raises(SerializationError, match="value"):
        validate_model(Bad)


def test_validate_model_rejects_non_str_dict_keys():
    @dataclass
    class Bad:
        mapping: dict[int, str]

    with pytest.raises(SerializationError, match="keys must be str"):
        validate_model(Bad)


def test_decode_wrong_type_raises_with_field_path():
    data = to_jsonable(make_person())
    data["address"]["city"] = 42
    with pytest.raises(SerializationError, match="city"):
        from_jsonable(Person, data)


def test_decode_int_widens_to_float():
    data = to_jsonable(make_person())
    data["score"] = 9
    assert from_jsonable(Person, data).score == 9.0


def test_decode_rejects_bool_for_int_field():
    data = to_jsonable(make_person())
    data["id"] = True
    with pytest.raises(SerializationError, match="id"):
        from_jsonable(Person, data)


def test_decode_bad_iso_string_raises():
    data = to_jsonable(make_person())
    data["created"] = "not-a-date"
    with pytest.raises(SerializationError, match="created"):
        from_jsonable(Person, data)


def test_decode_unknown_enum_value_raises():
    data = to_jsonable(make_person())
    data["color"] = "green"
    with pytest.raises(SerializationError, match="color"):
        from_jsonable(Person, data)


def test_decode_missing_field_without_default_raises():
    data = to_jsonable(make_person())
    del data["name"]
    with pytest.raises(SerializationError, match="name"):
        from_jsonable(Person, data)


def test_decode_missing_field_uses_default():
    @dataclass
    class WithDefault:
        id: int
        note: str = "n/a"
        tags: list[str] = field(default_factory=list)

    obj = from_jsonable(WithDefault, {"id": 1})
    assert obj == WithDefault(id=1, note="n/a", tags=[])


def test_optional_roundtrips_both_states():
    person = make_person()
    person.nickname = "annie"
    assert from_jsonable(Person, to_jsonable(person)).nickname == "annie"
    person.nickname = None
    assert from_jsonable(Person, to_jsonable(person)).nickname is None


def test_encode_wrong_value_type_raises():
    person = make_person()
    person.tags = "not-a-list"  # type: ignore[assignment]
    with pytest.raises(SerializationError, match="tags"):
        to_jsonable(person)


def test_recursive_dataclass_supported():
    validate_model(Node)
    tree = Node(1, Node(2, Node(3)))
    assert from_jsonable(Node, to_jsonable(tree)) == tree
