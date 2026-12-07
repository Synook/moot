"""Command offering and Tab-completion payload builders for ``GET /api/commands``."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from moot.core.sets import RESTRICTED
from moot.gateway import reference
from moot.runtime import is_objref
from moot.world import commands, editing, permissions

MAX_OFFERED = 500
MAX_THINGS = 200
MAX_ALIASES = 20
MAX_PLAYERS = 200
MAX_DESCRIPTION = 200
SYS = 0
EXPLAIN = (f"{commands.EXPLAIN} <line>", "Show what a line would run, and why.")


def builtins() -> list[dict[str, str]]:
    """Return builtin functions and exceptions from ``BUILTIN_STUBS`` for ``GET /api/commands``."""
    return [
        {"name": b.name, "signature": b.signature, "doc": b.summary}
        for b in reference.builtins()
        if b.kind in ("function", "exception")
    ]


def restricted(db: Any) -> dict[tuple[int, str], Any]:
    """Resolve ``moot.core.sets.RESTRICTED`` keys from ``sys`` attributes to ``(object_id, verb)`` pairs."""
    out = {}
    for key, need in RESTRICTED.items():
        where, verb = key.split(":")
        ref = db.get_value(SYS, where)
        if is_objref(ref) and db.valid(ref["__obj__"]):
            out[(ref["__obj__"], verb)] = need
    return out


def may_use(db: Any, actor: int, held: list[str], need: Any, oid: int, text: str) -> bool:
    """Return whether ``actor`` (with grants ``held``) meets restriction ``need`` for ``text`` on ``oid``."""
    need = need.get(text, "") if isinstance(need, dict) else need
    if need == "nobody":  # Refusal-only command stub; never offered in completion or help.
        return False
    if not need or permissions.WIZARD_GRANT in held:
        return True
    return db.owner(oid) == actor if need == "owner" else need in held


def offered_commands(db: Any, actor: int) -> list[dict]:
    """List commands available to ``actor`` in their current context for ``GET /api/commands``."""
    room = commands.location(db, actor)
    featured = set(commands.features(db, actor))
    rules, held = restricted(db), permissions.grants(db, actor)
    out: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for oid, where in commands.searched(db, actor):
        for definer, verb, record, patterns in commands.offered(db, oid):
            readable = permissions.can_read_verb(db, actor, record)
            doc = commands.docstring(record["code"], verb) if readable else ""
            description = doc.strip().split("\n", 1)[0].strip()[:MAX_DESCRIPTION]
            need = rules.get((definer, verb), "")
            for text in patterns:
                if not isinstance(text, str) or (text, oid) in seen:
                    continue
                if not may_use(db, actor, held, need, oid, text):
                    continue
                try:
                    pattern = commands.parse_pattern(text)
                except commands.PatternError:
                    continue
                if pattern.has_this:  # Command sets and out-of-reach features cannot be targeted as <this>.
                    scope = where if where not in ("set", "feature") else None
                elif oid == actor or (room is not None and oid == room) or where == "set":
                    scope = where
                else:
                    scope = "feature" if oid in featured else None
                if scope is None:
                    continue
                seen.add((text, oid))
                entry = {"pattern": text, "object": editing.ref(db, oid), "scope": scope}
                slots = commands.slot_kinds(record["code"], verb, text)
                out.append({**entry, "description": description, "slots": slots})
                if len(out) >= MAX_OFFERED:
                    return out
    pattern, description = EXPLAIN
    sys_entry = {"pattern": pattern, "object": editing.ref(db, SYS), "scope": "sys"}
    out.append({**sys_entry, "description": description, "slots": {"line": commands.KINDS["str"]}})
    return out


def things_in_reach(db: Any, actor: int, shown: Mapping[int, str] | None = None) -> list[dict]:
    """List objects in reach that ``actor`` can reference in commands for ``GET /api/commands``.

    Uses each object's last displayed name from ``shown`` (if different from ``db.name``) and
    prepends the stored name to ``aliases`` so either form completes.
    """
    out = []
    listed = commands.nameable(db, actor)[:MAX_THINGS]
    near = [oid for oid, where, _holder in listed if where not in ("inside", "carried")]
    orders = commands.takes_orders(db, actor, near)
    for oid, where, holder in listed:
        name, aliases = db.name(oid), commands.aliases(db, oid)
        seen = (shown or {}).get(oid)
        if seen is not None and seen != name:
            name, aliases = seen, [name, *aliases]
        entry = {"id": oid, "name": name, "aliases": aliases[:MAX_ALIASES], "where": where}
        if oid in orders:
            entry["orders"] = True
        out.append(entry if holder is None else {**entry, "in": holder})
    return out


def players_online(db: Any, online: Iterable[int]) -> list[dict]:
    """List currently connected valid players for ``GET /api/commands``."""
    found = sorted({oid for oid in online if db.valid(oid)})[:MAX_PLAYERS]
    return [{"id": oid, "name": db.name(oid)} for oid in found]
