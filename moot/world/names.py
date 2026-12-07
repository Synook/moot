"""Player identity check (`is_player`) and player-name uniqueness/look-alike rules.

A player is any object descending from `sys.player` that owns itself. Enforces
case-insensitive uniqueness and confusable/look-alike collision checks on new
player creation and renames.
"""

from __future__ import annotations

from typing import Any

from moot.runtime import is_objref
from moot.world.db import DB
from moot.world.errors import InUse

SYS = 0
NAME = "name"
LEFT_OUT = " -'._"  # punctuation and spaces ignored when comparing player names
# Confusable character mappings applied when computing a name's visual shape.
LOOK_ALIKE = {"I": "l", "1": "l", "O": "o", "0": "o"}
PAIRS = (("rn", "m"), ("vv", "w"))  # multi-character confusables mapped to single letters


def generic_player(db: DB) -> int | None:
    """Return the generic player prototype (``sys.player``), or ``None`` if absent."""
    # -- core hook: player prototype defined in moot.core.player
    record = db.objects[SYS]["props"].get("player") if SYS in db.objects else None
    value = record["value"] if record is not None else None
    return value["__obj__"] if is_objref(value) and db.valid(value["__obj__"]) else None


def is_player(db: DB, oid: Any) -> bool:
    """Return whether ``oid`` is a valid self-owned descendant of ``sys.player``."""
    if not isinstance(oid, int) or isinstance(oid, bool) or not db.valid(oid) or db.owner(oid) != oid:
        return False
    proto = generic_player(db)
    return proto is not None and proto in db.ancestors(oid)


def players(db: DB) -> list[int]:
    """Return sorted object IDs of all players (see ``is_player``)."""
    proto = generic_player(db)
    if proto is None:
        return []
    return sorted(oid for oid, o in db.objects.items() if o["owner"] == oid and proto in db.ancestors(oid))


def folded(name: str) -> str:
    """Strip spaces and punctuation (``LEFT_OUT``) from ``name`` for comparison."""
    return "".join(c for c in name if c not in LEFT_OUT)


def shape(name: str) -> str:
    """Compute the visual-confusable canonical form of ``name``.

    Strips punctuation, maps confusable characters and pairs (``LOOK_ALIKE``, ``PAIRS``),
    and lowercases all letters except uppercase ``L``.
    """
    out = "".join(LOOK_ALIKE.get(c, c if c == "L" else c.lower()) for c in folded(name))
    for pair, one in PAIRS:
        out = out.replace(pair, one)
    return out


def alike(a: str, b: str) -> bool:
    """Return whether player names ``a`` and ``b`` collide case-insensitively or visually."""
    return folded(a).lower() == folded(b).lower() or shape(a) == shape(b)


def like(db: DB, name: str, but: int | None = None) -> int | None:
    """Find a player other than ``but`` whose name collides with ``name``, or return ``None``.

    Prefers an exact case-insensitive match before falling back to the lowest-ID
    look-alike match.
    """
    key, found = name.strip().lower(), None
    for oid in players(db):
        if oid == but:
            continue
        theirs = db.name(oid)
        if theirs.lower() == key:
            return oid
        if found is None and alike(name, theirs):
            found = oid
    return found


class NameClash(InUse):
    """Raised when a player name collides with an existing player's name.

    Stores the conflicting player ID in ``other`` and rich-text message parts in ``parts``.
    """

    def __init__(self, db: DB, parts: list):
        self.parts = parts
        self.other = next(part for part in parts if isinstance(part, int))
        super().__init__("".join(part if isinstance(part, str) else db.name(part) for part in parts))


def clash(db: DB, oid: int | None, value: Any) -> NameClash | None:
    """Return a ``NameClash`` if ``value`` collides with another player's name, else ``None``.

    Pass ``oid=None`` when validating a new player's name. Non-string values are ignored.
    """
    if not isinstance(value, str):
        return None
    name = value.strip()
    other = like(db, name, but=oid)
    if other is None:
        return None
    if db.name(other).lower() == name.lower():
        return NameClash(db, ["Another player is already called ", other, "."])
    return NameClash(db, [f"{name} looks like ", other, ", another player. Choose another name."])


def check_free(db: DB, oid: int, name: str, value: Any) -> None:
    """Raise ``NameClash`` if setting ``oid.name`` on a player collides with another player's name."""
    if name == NAME and is_player(db, oid):
        refused = clash(db, oid, value)
        if refused is not None:
            raise refused
