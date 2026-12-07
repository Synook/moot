"""LambdaMOO-style ambient permission checks (`allowed`, `can_read`, `can_write`, `can_execute`).

Evaluates effective ownership (including `c` child-owned properties), verb `r`/`x`
bits (`can_execute`, `find_executable`), wizard flags, and wizard-owned non-writable `grants`.
"""

from __future__ import annotations

from typing import Any

from moot.world import names
from moot.world.commands import EXITS
from moot.world.db import DB, ID_PROP
from moot.world.errors import PermissionDenied, PropertyNotFound, ReadOnlyProperty, VerbNotFound

GRANTS = "grants"  # property storing a player's list of grant names
WIZARD_GRANT, ADMIN, PROGRAMMER = "wizard", "admin", "programmer"
GRANT_NAMES = (WIZARD_GRANT, ADMIN, PROGRAMMER)  # all grants, highest privilege first
DEFAULT_GRANTS_KEY = "default_grants"  # world meta key for grants assigned to new players
DEFAULT_GRANTS = (PROGRAMMER,)  # fallback grants when default_grants is unset
ADD_EXIT = "add_exit"  # room verb managing exits (with remove_exit in moot.core.places)
# Error message shown when writing a room's exits property directly.
EXITS_WRITTEN = (
    "You can't write the exits of {room}. Use its add_exit and remove_exit, or an exit's From in the client."
)


def allowed(db: DB, perms: int, owner: int) -> bool:
    """Return whether a frame with ``perms`` can act as ``owner`` (same object or wizard)."""
    return perms == owner or db.is_wizard(perms)


def can_read(db: DB, perms: int, prop: dict, owner: int | None = None) -> bool:
    """Return whether ``perms`` can read ``prop`` (using ``owner`` if supplied, else ``prop['owner']``)."""
    return "r" in prop["perms"] or allowed(db, perms, prop["owner"] if owner is None else owner)


def can_write(db: DB, perms: int, prop: dict, owner: int | None = None) -> bool:
    """Return whether ``perms`` can write ``prop`` (using ``owner`` if supplied, else ``prop['owner']``)."""
    return "w" in prop["perms"] or allowed(db, perms, prop["owner"] if owner is None else owner)


def can_create_child(db: DB, perms: int, parent: int) -> bool:
    """Return whether ``perms`` can create children of ``parent`` (fertile, owned, or wizard)."""
    return db.is_fertile(parent) or allowed(db, perms, db.owner(parent))


def can_execute(db: DB, perms: int, verb: dict) -> bool:
    return "x" in verb["perms"] or allowed(db, perms, verb["owner"])


def can_read_verb(db: DB, perms: int, verb: dict) -> bool:
    """Return whether ``perms`` can read the source code of ``verb``."""
    return "r" in verb["perms"] or allowed(db, perms, verb["owner"])


def read_property(db: DB, perms: int, oid: int, name: str) -> Any:
    if name == ID_PROP:
        db.obj(oid)
        return oid
    definer, prop = db.find_prop(oid, name)
    if not can_read(db, perms, prop, db.effective_owner(oid, name, definer, prop)):
        raise PermissionDenied(f"#{oid}.{name} is not readable by #{perms}")
    return prop["value"]


def write_property(db: DB, perms: int, oid: int, name: str, value: Any) -> None:
    """Write ``oid.name`` under ``perms``, creating a local override when inherited.

    The local record inherits the property's perms and effective owner. Player renames
    are also validated for uniqueness via ``names.check_free``.
    """
    if name == ID_PROP:
        db.obj(oid)
        raise ReadOnlyProperty(f"#{oid}.id is the object's number and cannot be set")
    definer, prop = db.find_prop(oid, name)
    if not can_write(db, perms, prop, db.effective_owner(oid, name, definer, prop)):
        raise PermissionDenied(unwritable(db, perms, oid, name))
    names.check_free(db, oid, name, value)
    db.set_value(oid, name, value)


def unwritable(db: DB, perms: int, oid: int, name: str) -> str:
    """Format a permission-denied message for writing ``oid.name``, with an exits hint for rooms."""
    if name == EXITS:
        try:
            db.find_verb(oid, ADD_EXIT)
        except VerbNotFound:
            pass
        else:
            return EXITS_WRITTEN.format(room=f"{db.name(oid)} (#{oid})")
    return f"#{oid}.{name} is not writable by #{perms}"


def find_executable(db: DB, perms: int, oid: int, name: str, start: int | None = None) -> tuple[int, dict]:
    """Look up verb ``name`` on ``oid`` (starting at ``start``) and verify ``perms`` may execute it."""
    definer, verb = db.find_verb(oid, name, start=start)
    if not can_execute(db, perms, verb):
        raise PermissionDenied(f"#{definer}.{name} is not executable by #{perms}")
    return definer, verb


def grants(db: DB, oid: int) -> list[str]:
    """Return the grants held by ``oid`` in ``GRANT_NAMES`` order.

    Includes ``wizard`` when the wizard flag is set, plus entries from ``oid.grants``
    only if that property is wizard-owned and not world-writable.
    """
    held = [WIZARD_GRANT] if db.is_wizard(oid) else []
    try:
        definer, record = db.find_prop(oid, GRANTS)
    except PropertyNotFound:
        return held
    owner = db.effective_owner(oid, GRANTS, definer, record)
    value = record["value"]
    if not db.is_wizard(owner) or "w" in record["perms"] or not isinstance(value, list):
        return held
    return held + [name for name in GRANT_NAMES[1:] if name in value]


def has_grant(db: DB, oid: int, name: str) -> bool:
    """Return whether ``oid`` holds grant ``name`` (wizards implicitly hold all grants)."""
    held = grants(db, oid)
    return WIZARD_GRANT in held or name in held


def check_grants(names: object) -> list[str]:
    """Validate and deduplicate a list of grant names in ``GRANT_NAMES`` order."""
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError("grants are a list of names")
    unknown = [n for n in names if n not in GRANT_NAMES]
    if unknown:
        raise ValueError(f"there is no grant {unknown[0]!r}: the grants are {', '.join(GRANT_NAMES)}")
    return [n for n in GRANT_NAMES if n in names]


def default_grants(db: DB) -> list[str]:
    """Return the non-wizard grants assigned to newly created players."""
    stored = db.meta.get(DEFAULT_GRANTS_KEY)
    try:
        return [n for n in check_grants(stored) if n != WIZARD_GRANT]
    except ValueError:
        return list(DEFAULT_GRANTS)


def may_program(db: DB, perms: int) -> bool:
    """Return whether ``perms`` holds the ``programmer`` grant (or is a wizard)."""
    return has_grant(db, perms, PROGRAMMER)


def check_programmer(db: DB, perms: int) -> None:
    """Raise ``PermissionDenied`` unless ``perms`` can program (programmer or wizard)."""
    if not may_program(db, perms):
        raise PermissionDenied(
            f"#{perms} needs the programmer grant to add or change verbs. A wizard or an admin can give it."
        )
