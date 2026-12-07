"""Validation and decoding of values crossing the Monty sandbox boundary.

Allowed MOO values are JSON primitives (``None``, ``bool``, ``int``, ``float``, ``str``),
lists, string-keyed dicts, object references (``{"__obj__": id}``), and rich text values
(``{"__text__": [parts]}``).

Inside the sandbox, object references are ``Obj`` instances and rich text values are
``Text`` instances (or raw tagged dicts in frames that do not load ``Text``); both arrive
at the host as ``MontyClassProxy`` instances and are decoded into their tagged dict forms.
Each ``Text`` part is a ``str``, an object reference, ``{"obj": ref, "capital": True}``,
or ``{"obj": ref, "words": str}``.

Values nested deeper than ``MAX_NESTING`` containers or object IDs outside signed 64-bit
integers are rejected with ``UnsupportedValue`` to protect host recursion and formatting.
"""

from __future__ import annotations

from typing import Any, TypeGuard

from pydantic_monty import MontyClassProxy

OBJ_KEY = "__obj__"
TEXT_KEY = "__text__"
OBJ, CAPITAL, WORDS = "obj", "capital", "words"  # keys in Text part dicts (see text_parts)
MAX_NESTING = 100  # maximum container nesting depth allowed across the sandbox boundary
OBJ_ID_BITS = 64  # object IDs must fit in a signed 64-bit integer


class UnsupportedValue(TypeError):
    """Raised when a sandbox value cannot be represented as a MOO value (e.g. set or bytes)."""


def objref(oid: int) -> dict:
    return {OBJ_KEY: oid}


def is_objref(v: Any) -> TypeGuard[dict[str, Any]]:
    return isinstance(v, dict) and len(v) == 1 and OBJ_KEY in v


def is_text(v: Any) -> TypeGuard[dict[str, Any]]:
    """Return ``True`` if ``v`` has the tagged text shape ``{"__text__": ...}``."""
    return isinstance(v, dict) and len(v) == 1 and TEXT_KEY in v


def text_parts(parts: Any) -> list:
    """Validate and return a ``Text`` parts list, raising ``UnsupportedValue`` if invalid.

    Each part must be a ``str``, an object reference, ``{"obj": ref, "capital": True}``,
    or ``{"obj": ref, "words": str}``.
    """
    if not isinstance(parts, list):
        raise UnsupportedValue(f"a text's parts are a list, not {type(parts).__name__}")
    for part in parts:
        if isinstance(part, str) or is_objref(part):
            continue
        if isinstance(part, dict) and len(part) == 2 and is_objref(part.get(OBJ)):
            if part.get(CAPITAL) is True or isinstance(part.get(WORDS), str):
                continue
        raise UnsupportedValue(
            "a part of a text is a str, an object, or a dict of an object and its flag: "
            "{'obj': obj, 'capital': True} or {'obj': obj, 'words': str}"
        )
    return parts


def check_oid(oid: Any) -> int:
    """Validate that ``oid`` is a non-bool integer fitting in signed ``OBJ_ID_BITS`` bits."""
    if isinstance(oid, bool) or not isinstance(oid, int):
        raise UnsupportedValue(f"an object id must be an int, not {type(oid).__name__}")
    if oid.bit_length() >= OBJ_ID_BITS:
        raise UnsupportedValue(f"an object id must fit in {OBJ_ID_BITS} bits")
    return oid


def _ref_or_decode(v: Any, depth: int) -> Any:
    """Fast-path decode for plain ``{"__obj__": id}`` dicts, falling back to ``decode()``."""
    if depth > 0 and type(v) is dict and len(v) == 1:
        oid = v.get(OBJ_KEY)
        if type(oid) is int and oid.bit_length() < OBJ_ID_BITS:
            return {OBJ_KEY: oid}
    return decode(v, depth)


def decode(v: Any, depth: int = MAX_NESTING) -> Any:
    """Convert a sandbox value into its host MOO representation.

    Translates ``Obj`` and ``Text`` proxies into tagged dicts and tuples into lists.
    Raises ``UnsupportedValue`` for disallowed types, invalid ``Text`` parts, non-string
    dict keys, out-of-range object IDs, or nesting deeper than ``depth``.
    """
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, MontyClassProxy):
        if v.name == "Obj" and "id" in v.attributes:
            return objref(check_oid(v.attributes["id"]))
        if v.name == "Text" and "parts" in v.attributes:
            return {TEXT_KEY: text_parts(decode(v.attributes["parts"], depth - 1))}
        raise UnsupportedValue(f"a {v.name} instance cannot leave the sandbox")
    if isinstance(v, (list, tuple, dict)) and depth <= 0:
        raise UnsupportedValue(f"a value nested more than {MAX_NESTING} deep cannot leave the sandbox")
    if isinstance(v, (list, tuple)):
        # Fast-path strings and objrefs since Text part lists consist mostly of both.
        return [x if type(x) is str else _ref_or_decode(x, depth - 1) for x in v]
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if not isinstance(k, str):
                raise UnsupportedValue(f"dict keys must be str, not {type(k).__name__}")
            out[k] = decode(x, depth - 1)
        if is_objref(out):
            check_oid(out[OBJ_KEY])
        elif is_text(out):
            text_parts(out[TEXT_KEY])
        return out
    raise UnsupportedValue(f"a {type(v).__name__} cannot leave the sandbox")
