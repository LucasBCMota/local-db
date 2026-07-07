"""Schema-driven dataclass <-> JSON-able dict conversion.

All encoding/decoding is driven by declared field types, never by value tags.
Supported field types: str, int, float, bool, X | None, list[X], dict[str, X],
nested dataclasses, datetime, date, Enum (str/int values).
"""

import dataclasses
import types
from datetime import date, datetime
from enum import Enum
from typing import Union, get_args, get_origin, get_type_hints

from local_db.errors import SerializationError

_SCALARS = (str, int, float, bool)


def _optional_inner(tp: object) -> object | None:
    """Return X for a type of exactly X | None, else None."""
    if get_origin(tp) in (Union, types.UnionType):
        args = [a for a in get_args(tp) if a is not type(None)]
        if len(args) == 1 and len(get_args(tp)) == 2:
            return args[0]
    return None


def _fields_with_types(cls: type) -> list[tuple[dataclasses.Field, object]]:
    hints = get_type_hints(cls)
    return [(f, hints[f.name]) for f in dataclasses.fields(cls)]


def validate_model(cls: type, *, _seen: set[type] | None = None) -> None:
    """Raise SerializationError if cls is not a dataclass of supported field types."""
    if not (isinstance(cls, type) and dataclasses.is_dataclass(cls)):
        raise SerializationError(f"{cls!r} is not a dataclass")
    seen = _seen if _seen is not None else set()
    if cls in seen:
        return
    seen.add(cls)
    for field, tp in _fields_with_types(cls):
        _validate_type(tp, f"{cls.__name__}.{field.name}", seen)


def _validate_type(tp: object, path: str, seen: set[type]) -> None:
    if tp in _SCALARS or tp in (datetime, date):
        return
    if isinstance(tp, type) and issubclass(tp, Enum):
        for member in tp:
            if not isinstance(member.value, str | int) or isinstance(member.value, bool):
                raise SerializationError(
                    f"{path}: enum {tp.__name__}.{member.name} value must be str or int"
                )
        return
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        validate_model(tp, _seen=seen)
        return
    inner = _optional_inner(tp)
    if inner is not None:
        _validate_type(inner, path, seen)
        return
    origin = get_origin(tp)
    if origin is list:
        _validate_type(get_args(tp)[0], f"{path}[]", seen)
        return
    if origin is dict:
        key_tp, val_tp = get_args(tp)
        if key_tp is not str:
            raise SerializationError(f"{path}: dict keys must be str, got {key_tp!r}")
        _validate_type(val_tp, f"{path}[value]", seen)
        return
    raise SerializationError(f"{path}: unsupported type {tp!r}")


def to_jsonable(obj: object) -> dict:
    """Encode a dataclass instance to a JSON-able dict, driven by its field types."""
    cls = type(obj)
    return _encode_dataclass(obj, cls, cls.__name__)


def _encode_dataclass(obj: object, cls: type, path: str) -> dict:
    if not isinstance(obj, cls):
        raise SerializationError(f"{path}: expected {cls.__name__}, got {type(obj).__name__}")
    return {
        f.name: _encode(getattr(obj, f.name), tp, f"{path}.{f.name}")
        for f, tp in _fields_with_types(cls)
    }


def _encode(value: object, tp: object, path: str) -> object:
    inner = _optional_inner(tp)
    if inner is not None:
        return None if value is None else _encode(value, inner, path)
    if tp is bool:
        if not isinstance(value, bool):
            raise SerializationError(f"{path}: expected bool, got {type(value).__name__}")
        return value
    if tp is int:
        if not isinstance(value, int) or isinstance(value, bool):
            raise SerializationError(f"{path}: expected int, got {type(value).__name__}")
        return value
    if tp is float:
        if not isinstance(value, int | float) or isinstance(value, bool):
            raise SerializationError(f"{path}: expected float, got {type(value).__name__}")
        return float(value)
    if tp is str:
        if not isinstance(value, str):
            raise SerializationError(f"{path}: expected str, got {type(value).__name__}")
        return value
    if tp is datetime:
        if not isinstance(value, datetime):
            raise SerializationError(f"{path}: expected datetime, got {type(value).__name__}")
        return value.isoformat()
    if tp is date:
        if not isinstance(value, date) or isinstance(value, datetime):
            raise SerializationError(f"{path}: expected date, got {type(value).__name__}")
        return value.isoformat()
    if isinstance(tp, type) and issubclass(tp, Enum):
        if not isinstance(value, tp):
            raise SerializationError(f"{path}: expected {tp.__name__}, got {type(value).__name__}")
        return value.value
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        return _encode_dataclass(value, tp, path)
    origin = get_origin(tp)
    if origin is list:
        if not isinstance(value, list):
            raise SerializationError(f"{path}: expected list, got {type(value).__name__}")
        (item_tp,) = get_args(tp)
        return [_encode(v, item_tp, f"{path}[{i}]") for i, v in enumerate(value)]
    if origin is dict:
        if not isinstance(value, dict):
            raise SerializationError(f"{path}: expected dict, got {type(value).__name__}")
        _, val_tp = get_args(tp)
        for k in value:
            if not isinstance(k, str):
                raise SerializationError(f"{path}: dict key {k!r} is not str")
        return {k: _encode(v, val_tp, f"{path}[{k!r}]") for k, v in value.items()}
    raise SerializationError(f"{path}: unsupported type {tp!r}")


def from_jsonable(cls: type, data: object) -> object:
    """Decode a JSON-able dict back into an instance of the dataclass cls."""
    return _decode_dataclass(cls, data, cls.__name__)


def _decode_dataclass(cls: type, data: object, path: str) -> object:
    if not isinstance(data, dict):
        raise SerializationError(f"{path}: expected dict, got {type(data).__name__}")
    kwargs = {}
    for field, tp in _fields_with_types(cls):
        if field.name in data:
            kwargs[field.name] = _decode(data[field.name], tp, f"{path}.{field.name}")
        elif field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
            raise SerializationError(f"{path}.{field.name}: missing and has no default")
    return cls(**kwargs)


def _decode(value: object, tp: object, path: str) -> object:
    inner = _optional_inner(tp)
    if inner is not None:
        return None if value is None else _decode(value, inner, path)
    if tp is bool:
        if not isinstance(value, bool):
            raise SerializationError(f"{path}: expected bool, got {type(value).__name__}")
        return value
    if tp is int:
        if not isinstance(value, int) or isinstance(value, bool):
            raise SerializationError(f"{path}: expected int, got {type(value).__name__}")
        return value
    if tp is float:
        if not isinstance(value, int | float) or isinstance(value, bool):
            raise SerializationError(f"{path}: expected float, got {type(value).__name__}")
        return float(value)
    if tp is str:
        if not isinstance(value, str):
            raise SerializationError(f"{path}: expected str, got {type(value).__name__}")
        return value
    if tp is datetime or tp is date:
        if not isinstance(value, str):
            raise SerializationError(f"{path}: expected ISO string, got {type(value).__name__}")
        try:
            return tp.fromisoformat(value)
        except ValueError as exc:
            raise SerializationError(f"{path}: invalid ISO date/datetime {value!r}") from exc
    if isinstance(tp, type) and issubclass(tp, Enum):
        try:
            return tp(value)
        except ValueError as exc:
            raise SerializationError(f"{path}: {value!r} is not a valid {tp.__name__}") from exc
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        return _decode_dataclass(tp, value, path)
    origin = get_origin(tp)
    if origin is list:
        if not isinstance(value, list):
            raise SerializationError(f"{path}: expected list, got {type(value).__name__}")
        (item_tp,) = get_args(tp)
        return [_decode(v, item_tp, f"{path}[{i}]") for i, v in enumerate(value)]
    if origin is dict:
        if not isinstance(value, dict):
            raise SerializationError(f"{path}: expected dict, got {type(value).__name__}")
        _, val_tp = get_args(tp)
        return {k: _decode(v, val_tp, f"{path}[{k!r}]") for k, v in value.items()}
    raise SerializationError(f"{path}: unsupported type {tp!r}")
