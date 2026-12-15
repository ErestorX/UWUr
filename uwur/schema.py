"""Generic JSON (de)serialisation for UWUr dataclasses.

Every serialisable class is registered under a `kind` tag; polymorphic values (abilities,
modifiers, conditions...) are stored as ``{"kind": "<Tag>", ...fields}``. Dice are stored as
their text form ("D6+2"). Fields equal to their default are omitted to keep files short.
"""
import dataclasses
import functools
import json
import types
import typing
from pathlib import Path

from .dice import Dice

REGISTRY: dict[str, type] = {}


def register(cls):
    """Class decorator: make a dataclass (de)serialisable under its class name."""
    REGISTRY[cls.__name__] = cls
    return cls


def to_data(obj):
    if isinstance(obj, Dice):
        return str(obj) if obj.is_random else obj.plus
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        out = {"kind": type(obj).__name__}
        for f in dataclasses.fields(obj):
            value = getattr(obj, f.name)
            if f.default is not dataclasses.MISSING and value == f.default:
                continue
            if f.default_factory is not dataclasses.MISSING and value == f.default_factory():
                continue
            out[f.name] = to_data(value)
        return out
    if isinstance(obj, (list, tuple)):
        return [to_data(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted(to_data(v) for v in obj)
    if isinstance(obj, dict):
        return {k: to_data(v) for k, v in obj.items()}
    return obj


@functools.cache
def _class_info(cls) -> tuple:
    """Fields and resolved type hints of a dataclass (resolving hints is slow: once per class)."""
    return dataclasses.fields(cls), typing.get_type_hints(cls)


def from_data(data, hint=None):
    if isinstance(data, dict) and "kind" in data:
        cls = REGISTRY[data["kind"]]
        fields, hints = _class_info(cls)
        kwargs = {}
        for f in fields:
            if f.name in data:
                kwargs[f.name] = from_data(data[f.name], hints.get(f.name))
        return cls(**kwargs)
    if _accepts(hint, Dice) and isinstance(data, (str, int)) and not isinstance(data, bool):
        if isinstance(data, int) and _accepts(hint, int):
            return data  # e.g. `int | Dice` fields keep plain integers
        return Dice.parse(data)
    if isinstance(data, list):
        inner = _inner(hint)
        values = [from_data(v, inner) for v in data]
        origin = typing.get_origin(_strip_optional(hint))
        if origin is frozenset:
            return frozenset(values)
        if origin is tuple:
            return tuple(values)
        return values
    if isinstance(data, dict):
        inner = _dict_value(hint)
        return {k: from_data(v, inner) for k, v in data.items()}
    return data


def dump(obj, path: str | Path) -> None:
    Path(path).write_text(json.dumps(to_data(obj), indent=2, ensure_ascii=False), encoding="utf-8")


def load(path: str | Path):
    return from_data(json.loads(Path(path).read_text(encoding="utf-8")))


def _strip_optional(hint):
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(hint) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return hint


def _accepts(hint, target) -> bool:
    if hint is target:
        return True
    return target in typing.get_args(hint)


def _inner(hint):
    args = typing.get_args(_strip_optional(hint))
    return args[0] if args else None


def _dict_value(hint):
    args = typing.get_args(_strip_optional(hint))
    return args[1] if len(args) == 2 else None
