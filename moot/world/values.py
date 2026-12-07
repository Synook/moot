"""MOO property value validation and declared-property schemas."""

from __future__ import annotations

import keyword
import math
import re
from typing import TYPE_CHECKING, Any

from moot.runtime import UnsupportedValue, is_objref, is_text, objref, text_parts
from moot.world.errors import InvalidValue

if TYPE_CHECKING:
    from moot.world.db import DB

MAX_INT = 2**63 - 1  # signed 64-bit integer limit ([-MAX_INT - 1, MAX_INT])
MAX_NESTING = 100  # max container nesting depth for MOO values (matches moot.runtime.values)
OBJREF_SIZE = 2 + len("__obj__") + 4 + 20  # estimated JSON byte cost of {"__obj__": id}

DECLARATIONS = "declarations"  # property storing declared-property schemas for builders
DECLARED_TYPES = ("str", "text", "int", "float", "bool", "list", "dict", "obj")
_DECLARATION_KEYS = frozenset({"type", "description", "default"})
_OBJECT_NUMBER = re.compile(r"\s*#(\d{1,18})\s*")  # parses "#N" object references

# Human-readable type descriptions used in validation error messages.
_TAKES = {
    "str": "a str",
    "text": "text, a str",
    "int": "a whole number",
    "float": "a number",
    "bool": "true or false",
    "list": "a list",
    "dict": "a dict",
    "obj": 'an object, as {"__obj__": N} or "#N", or null for none',
}


def check_value(value: Any, max_size: int | None = None, what: str = "a property") -> Any:
    """Validate that ``value`` is a legal MOO value, raising ``InvalidValue`` if not.

    Allows JSON primitives, lists, string-keyed dicts, object refs (``{"__obj__": id}``),
    and ``Text`` dicts (``{"__text__": [parts]}``). Enforces finite floats, signed 64-bit
    integers, max nesting ``MAX_NESTING``, and an optional approximate JSON size limit
    ``max_size`` (labeling errors with ``what``). Fails fast before traversing oversized
    structures completely.
    """
    size = 0
    todo: list[tuple[Any, int]] = [(value, 0)]
    while todo:
        item, depth = todo.pop()
        size += _check_one(item)
        if isinstance(item, (list, dict)):
            if depth >= MAX_NESTING:
                raise InvalidValue(f"that value is nested more than {MAX_NESTING} deep")
            # Children are at depth + 1; objref dicts are rejected if they reach MAX_NESTING.
            refs = depth + 1 < MAX_NESTING
            for x in item if isinstance(item, list) else item.values():
                # Fast-path strings and valid objrefs (common in Text values) without pushing to the stack.
                if type(x) is str:
                    size += len(x) + 3
                elif (
                    refs
                    and type(x) is dict
                    and len(x) == 1
                    and type(x.get("__obj__")) is int
                    and _fits(x["__obj__"])
                ):
                    size += OBJREF_SIZE
                else:
                    todo.append((x, depth + 1))
        if max_size is not None and size > max_size:
            raise InvalidValue(
                f"that value is too large for {what}, which holds {max_size} characters at most"
            )
    return value


def _fits(n: int) -> bool:
    """Return whether ``n`` fits in a signed 64-bit integer."""
    return -MAX_INT - 1 <= n <= MAX_INT


def _check_one(value: Any) -> int:
    """Validate a single non-recursive node and return its approximate JSON size contribution."""
    if value is None or isinstance(value, bool):
        return 5
    if isinstance(value, int):
        if not -MAX_INT - 1 <= value <= MAX_INT:
            raise InvalidValue("an int a property can hold fits in 64 bits")
        return 20
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidValue(f"{value} is not a value a property can hold")
        return 24
    if isinstance(value, str):
        return len(value) + 3
    if isinstance(value, list):
        return 2 + len(value)
    if isinstance(value, dict):
        if is_objref(value):
            oid = value["__obj__"]
            if isinstance(oid, bool) or not isinstance(oid, int):
                raise InvalidValue("an object is {'__obj__': its number}")
            if not -MAX_INT - 1 <= oid <= MAX_INT:
                raise InvalidValue("an object's number fits in 64 bits")
        elif is_text(value):  # validate Text parts per moot.runtime.values.text_parts
            try:
                text_parts(value["__text__"])
            except UnsupportedValue as e:
                raise InvalidValue(str(e)) from None
        size = 2
        for key in value:
            if not isinstance(key, str):
                raise InvalidValue("a dict's keys are str")
            size += len(key) + 4
        return size
    raise InvalidValue(f"a {type(value).__name__} is not a value a property can hold")


def declarations(db: DB, oid: int) -> dict[str, dict]:
    """Return merged property declarations for ``oid`` as ``{name: {"type", "description", "default"?}}``.

    Walks ancestors from farthest to nearest so closer declarations override inherited ones
    in place. Malformed entries are ignored.
    """
    merged: dict[str, dict] = {}
    for a in reversed(list(db.ancestors(oid))):
        record = db.objects[a]["props"].get(DECLARATIONS)
        if record is None or not isinstance(record["value"], dict):
            continue
        for name, declaration in record["value"].items():
            try:
                merged[name] = _declaration(name, declaration)
            except InvalidValue:
                continue
    return merged


def check_declarations(value: Any) -> dict:
    """Validate a ``declarations`` property dict, raising ``InvalidValue`` if malformed."""
    if not isinstance(value, dict) or is_objref(value):
        raise InvalidValue("declarations are a dict of property names to declarations")
    for name, declaration in value.items():
        _declaration(name, declaration)
    return value


def _declaration(name: Any, declaration: Any) -> dict:
    """Validate and normalize a single property declaration entry."""
    if not isinstance(name, str) or not name.isidentifier() or keyword.iskeyword(name) or name == "id":
        raise InvalidValue(f"a declared property's name is a Python identifier, not {name!r}")
    if not isinstance(declaration, dict) or not set(declaration) <= _DECLARATION_KEYS:
        raise InvalidValue(f"{name!r} is declared as a dict of 'type', 'description' and 'default'")
    kind, description = declaration.get("type"), declaration.get("description", "")
    if kind not in DECLARED_TYPES:
        raise InvalidValue(f"{name!r} is declared with a type, one of {', '.join(DECLARED_TYPES)}")
    if not isinstance(description, str):
        raise InvalidValue(f"{name!r} is declared with a description that is a str")
    out = {"type": kind, "description": description}
    if "default" in declaration:
        out["default"] = _of_type(name, kind, declaration["default"])
    return out


def coerce(db: DB, name: str, kind: str, value: Any) -> Any:
    """Validate and coerce ``value`` for declared property ``name`` of type ``kind``.

    Converts ints to floats for ``"float"`` and ``"#N"`` strings to valid objrefs for
    ``"obj"``. Raises ``InvalidValue`` on type mismatch or invalid object IDs.
    """
    if kind == "obj" and isinstance(value, str):
        number = _OBJECT_NUMBER.fullmatch(value)
        if number is None:
            raise InvalidValue(f"{name!r} takes {_TAKES[kind]}, not {value!r}")
        value = objref(int(number[1]))
    value = _of_type(name, kind, value)
    if kind == "obj" and value is not None and not db.valid(value["__obj__"]):
        raise InvalidValue(f"{name!r} takes an object, and #{value['__obj__']} is not one")
    return value


def _of_type(name: str, kind: str, value: Any) -> Any:
    """Validate ``value`` against declared type ``kind``, promoting ints to floats when needed."""
    integer = isinstance(value, int) and not isinstance(value, bool)
    if kind == "float" and integer:
        try:
            value = float(value)
        except OverflowError:
            pass
    fits = {
        "str": isinstance(value, str),
        "text": isinstance(value, str),
        "int": integer,
        "float": isinstance(value, float) and math.isfinite(value),
        "bool": isinstance(value, bool),
        "list": isinstance(value, list),
        "dict": isinstance(value, dict) and not is_objref(value),
        "obj": value is None or (is_objref(value) and type(value["__obj__"]) is int),
    }[kind]
    if not fits:
        raise InvalidValue(f"{name!r} takes {_TAKES[kind]}, not {_kind_of(value)}")
    return value


def _kind_of(value: Any) -> str:
    if value is None:
        return "null"
    if is_objref(value):
        return "an object"
    article = {bool: "a bool", int: "an int", float: "a float", str: "a str", list: "a list", dict: "a dict"}
    return article.get(type(value), f"a {type(value).__name__}")


def declared_list(db: DB, oid: int) -> list[dict]:
    """Return declared properties that exist on ``oid`` (own or inherited) as a list of dicts."""
    return [
        {"name": name, **d}
        for name, d in declarations(db, oid).items()
        if any(name in db.objects[a]["props"] for a in db.ancestors(oid))
    ]
