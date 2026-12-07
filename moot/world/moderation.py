"""Moderation authority rules, player deletion/toading, account export, and reports.

Defines who may boot, disable, delete, or cancel tasks for whom (`oversees`,
`check_may`), handles keeping vs. recycling owned objects on deletion, and
validates moderation reports.
"""

from __future__ import annotations

import math
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

from moot.runtime import is_objref
from moot.runtime.prelude import one_line
from moot.world import editing, permissions
from moot.world.db import DB
from moot.world.errors import InUse, InvalidObject, InvalidValue, PermissionDenied, QuotaExceeded
from moot.world.permissions import ADMIN, WIZARD_GRANT
from moot.world.store import Store

SYS = 0
NAME = "name"
DELETE, KEEP = "delete", "keep"  # disposal modes for a deleted player's objects
OBJECTS = (DELETE, KEEP)
ACTIONS = ("disable", "enable", "boot", "delete")
MAX_REPORT = 2000  # max characters in a moderation report
MAX_REASON = 200  # max characters in an account-disable reason
MAX_NOTE = 500  # max characters in an admin resolution note
CORE_RECORD = "core_changes"  # world meta key recording core lock/unlock audit entries
CORE_CHANGES = 20  # max audit entries kept in core_changes
REPORT_EVERY = 60.0  # minimum seconds between reports from the same account


def account_for(store: Store | None, db: DB, oid: int) -> dict:
    """Return the account bound to player ``oid``, or raise ``InvalidObject``."""
    account = None if store is None or not db.valid(oid) else store.account_for(oid)
    if account is None:
        raise InvalidObject(f"#{oid} is not a player with an account")
    return account


def ranked(db: DB, oid: int) -> bool:
    """Return whether ``oid`` holds the ``wizard`` or ``admin`` grant."""
    held = permissions.grants(db, oid)
    return WIZARD_GRANT in held or ADMIN in held


def check_may(db: DB, actor: int, oid: int, action: str) -> None:
    """Raise if ``actor`` lacks authority to perform ``action`` (in ``ACTIONS``) on player ``oid``."""
    if action not in ACTIONS:
        raise InvalidValue(f"there is no action {action!r} on a player")
    if not permissions.has_grant(db, actor, ADMIN):
        raise PermissionDenied(f"Only a wizard or an admin can {action} a player.")
    if not db.is_wizard(actor):
        if ranked(db, oid):
            what = "a wizard" if db.is_wizard(oid) else "an admin"
            raise PermissionDenied(f"{db.name(oid)} is {what}. Only a wizard can {action} them.")
    elif oid == actor:
        raise InUse(f"You can't {action} yourself.")
    if action == "delete":
        check_deletable(db, oid)


def oversees(db: DB, actor: int) -> Callable[[int], bool]:
    """Return a predicate testing whether ``actor`` may view and cancel tasks owned by a given object."""
    if db.is_wizard(actor):
        return lambda owner: True
    if permissions.has_grant(db, actor, ADMIN):
        return lambda owner: owner == actor or not db.valid(owner) or not ranked(db, owner)
    return lambda owner: owner == actor


def check_deletable(db: DB, oid: int) -> None:
    """Raise ``InUse`` if ``oid`` owns ``sys`` or is the last wizard."""
    name = db.name(oid)
    if db.valid(SYS) and db.owner(SYS) == oid:
        raise InUse(f"{name} owns the core and can't be deleted.")
    if db.is_wizard(oid) and not any(db.is_wizard(other) for other in db.objects if other != oid):
        raise InUse(f"{name} is the last wizard and can't be deleted. Make another wizard first.")


def check_reason(value: Any) -> str:
    """Normalize whitespace and validate an account-disable reason (up to ``MAX_REASON`` chars)."""
    if not isinstance(value, str):
        raise InvalidValue("why an account is disabled is text")
    reason = " ".join(value.split())
    if len(reason) > MAX_REASON:
        raise InvalidValue(f"why an account is disabled is {MAX_REASON} characters at most")
    return reason


def set_disabled(store: Store | None, db: DB, oid: int, reason: str | None) -> dict:
    """Disable player ``oid``'s account with ``reason`` (or re-enable if ``None``), returning the account."""
    if store is None:
        raise InvalidObject(f"#{oid} is not a player with an account")
    account = account_for(store, db, oid)
    store.set_disabled(account["id"], reason)
    return account


# -- player deletion -------------------------------------------------------------


def delete_player(server: Any, oid: int, objects: str) -> dict:
    """Delete player ``oid``'s account and either recycle or keep their objects.

    With ``objects == "delete"``, recycles the player and everything they own (reassigning
    objects with outside children to the owner of ``sys``). With ``objects == "keep"``,
    converts the player into a toad that retains ownership. Callers must check authority
    first (``check_may``, ``check_deletable``).

    Returns ``{"account", "recycled", "kept", "returned", "toad"}``.
    """
    db = server.db
    if objects not in OBJECTS:
        raise InvalidValue(
            f"what a deleted player owns is {' or '.join(map(repr, OBJECTS))}, not {objects!r}"
        )
    account = account_for(server.store, db, oid)
    check_deletable(db, oid)
    db.check_unlocked(_changed(db, oid, objects))  # verify core lock before mutating anything
    done = _toad(server, oid) if objects == KEEP else _purge(server, oid)
    server.queue_write(lambda store: store.delete_account(account["id"]))
    server.queue_write(lambda store: store.drop_inbox(oid))  # clear inbox even when toaded
    server.queue_write(lambda store: store.drop_former_names(oid))  # clear former-name history
    return {"account": account, **done}


def _changed(db: DB, oid: int, objects: str) -> list[int]:
    """Return object IDs that deleting player ``oid`` under ``objects`` mode may modify.

    Used to check the core lock before mutation; fallback destinations are never core-locked.
    """
    changed = [oid, editing.holder(db, oid), *_held(db, oid)]
    if objects == DELETE:
        for thing in sorted(o for o, record in db.objects.items() if record["owner"] == oid and o != oid):
            changed += [thing, editing.holder(db, thing), *_held(db, thing)]
        changed += db.children(oid)
    return changed


def toad_name(name: str) -> str:
    """Format the display name for a toaded former player."""
    return f"{name} (former player)"


def _toad(server: Any, oid: int) -> dict:
    """Convert player ``oid`` into a non-player toad (reparented to ``sys.thing``) retaining owned objects."""
    db = server.db
    start = _sys_object(db, "start_room")
    stood = _place(db, oid)
    owned = [o for o, record in db.objects.items() if record["owner"] == oid and o != oid]
    returned = 0
    for thing in _held(db, oid):
        if db.owner(thing) == oid:  # player-owned item stays at their last location
            where = stood if stood is not None else _usable(db, start, {oid})
        else:
            where = _home(db, thing, start, {oid})
            returned += 1
        editing.relocate(db, thing, where)
    editing.relocate(db, oid, None)
    name = toad_name(_player_name(db, oid))
    things = _sys_object(db, "thing")
    parent = db.obj(oid)["parent"]
    if things is not None and parent != things:
        # Remove player-specific properties (e.g. grants, home) while keeping thing properties.
        theirs = _defined(db, parent) - _defined(db, things)
        for prop in [p for p in db.objects[oid]["props"] if p in theirs or p == NAME]:
            db.remove_prop(oid, prop)
        db.set_parent(oid, things)
    db.set_value(oid, NAME, name)  # set local name using thing's rc property
    if db.is_wizard(oid):
        db.set_wizard(oid, False)
    return {"recycled": 0, "kept": len(owned), "returned": returned, "toad": oid}


def _defined(db: DB, oid: int | None) -> set[str]:
    """Return all property names defined on ``oid`` or any of its ancestors."""
    names: set[str] = set()
    for ancestor in db.ancestors(oid):
        names.update(db.objects[ancestor]["props"])
    return names


def _player_name(db: DB, oid: int) -> str:
    value = db.objects[oid]["props"].get(NAME, {}).get("value")
    return value if isinstance(value, str) and value else db.name(oid)


def _purge(server: Any, oid: int) -> dict:
    """Recycle all recyclable objects owned by player ``oid``, then recycle ``oid``."""
    db = server.db
    heir = db.owner(SYS)
    owned = sorted(o for o, record in db.objects.items() if record["owner"] == oid and o != oid)
    # Never recycle other player accounts even if owned by this player.
    players = {o for o in owned if server.store.account_for(o) is not None}
    doomed = {o for o in owned if o not in players}
    order = _recycling_order(db, doomed)
    kept = [o for o in owned if o not in order]
    gone = {*order, oid}
    start = _sys_object(db, "start_room")
    stood = _place(db, oid)
    returned = 0
    for holder in [*order, oid]:
        for thing in _held(db, holder):
            if thing in gone:
                continue
            if holder == oid and thing in kept:
                where = stood if stood is not None and stood not in gone else _usable(db, start, gone)
            else:
                where = _home(db, thing, start, gone)
                returned += db.owner(thing) != oid
            editing.relocate(db, thing, where)
    server.drop_waiting(oid)
    for thing in order:
        editing.relocate(db, thing, None)
        db.recycle(thing)
        server.forget(thing)
    for thing in kept:
        db.set_owner(thing, heir)
    if kept:
        server.quota_changed(heir)  # notify heir of updated quota when the task finishes
    parent = db.obj(oid)["parent"]
    for child in db.children(oid):  # reparent children created by other players to this player's parent
        db.set_parent(child, parent)
    editing.relocate(db, oid, None)
    db.recycle(oid)
    server.forget(oid)
    return {"recycled": len(order), "kept": len(kept), "returned": returned, "toad": None}


def _recycling_order(db: DB, doomed: set[int]) -> list[int]:
    """Return recyclable IDs in ``doomed`` ordered children-before-parents.

    Excludes any object that has non-doomed descendants (and its ancestors in ``doomed``).
    """
    children: dict[int, list[int]] = {}
    for oid, record in db.objects.items():
        children.setdefault(record["parent"], []).append(oid)
    waiting = Counter({oid: len(children.get(oid, ())) for oid in doomed})
    ready = sorted((oid for oid in doomed if waiting[oid] == 0), reverse=True)
    order = []
    while ready:
        oid = ready.pop()
        order.append(oid)
        parent = db.objects[oid]["parent"]
        if parent in doomed:
            waiting[parent] -= 1
            if waiting[parent] == 0:
                ready.append(parent)
    return order


def _object(db: DB, value: Any) -> int | None:
    return value["__obj__"] if is_objref(value) and db.valid(value["__obj__"]) else None


def _sys_object(db: DB, name: str) -> int | None:
    """Return the object referenced by ``sys.<name>``, or ``None`` (local copy to avoid circular imports)."""
    return _object(db, db.get_value(SYS, name)) if db.valid(SYS) else None


def _place(db: DB, oid: int) -> int | None:
    return _object(db, db.get_value(oid, "location"))


def _held(db: DB, oid: int) -> list[int]:
    """Return deduplicated objects in ``oid.contents`` whose ``location`` points back to ``oid``."""
    held = db.get_value(oid, "contents")
    out = []
    for thing in [_object(db, ref) for ref in held] if isinstance(held, list) else []:
        if thing is not None and _place(db, thing) == oid and thing not in out:
            out.append(thing)
    return out


def _usable(db: DB, room: int | None, gone: set[int]) -> int | None:
    usable = room is not None and db.valid(room) and room not in gone and not db.core_locked(room)
    return room if usable else None


def _home(db: DB, thing: int, start: int | None, gone: set[int]) -> int | None:
    """Choose a destination room for ``thing`` when its holder is removed.

    Prefers its owner's ``home`` if valid, a room, not being removed, and unlocked;
    otherwise falls back to ``start`` if usable.
    """
    rooms = _sys_object(db, "room")
    owner = db.owner(thing)
    home = _object(db, db.get_value(owner, "home")) if db.valid(owner) and owner not in gone else None
    if (
        home is not None
        and rooms is not None
        and rooms in db.ancestors(home)
        and home not in gone
        and not db.core_locked(home)
    ):
        return home
    return _usable(db, start, gone)


# -- player export ---------------------------------------------------------------


def export_player(db: DB, oid: int, clock: Callable[[], float] = time.time) -> dict:
    """Export all objects owned by player ``oid`` (excluding ``oid``) as a package readable by ``oid``."""
    from moot.world import packages  # local import avoids circular dependency with server

    db.obj(oid)
    owned = sorted(o for o, record in db.objects.items() if record["owner"] == oid and o != oid)
    name = db.name(oid)
    return packages.export_objects(
        db,
        owned,
        name=f"{name}'s objects",
        description=f"Everything {name} (#{oid}) owned, as they could see it.",
        actor=oid,
        clock=clock,
    )


# -- reports ---------------------------------------------------------------------


def check_report(value: Any, empty: bool = False) -> str:
    """Strip and validate report text (1..``MAX_REPORT`` chars, or empty if ``empty=True``)."""
    if not isinstance(value, str):
        raise InvalidValue("a report is text")
    text = value.strip()
    if not text and not empty:
        raise InvalidValue("Describe what you are reporting.")
    if len(text) > MAX_REPORT:
        raise InvalidValue(f"A report is {MAX_REPORT} characters at most, not {len(text)}.")
    return text


def report(server: Any, player: int, text: Any, message: dict | None = None) -> dict:
    """Record a moderation report from ``player`` (optionally attaching a message snapshot).

    Enforces the ``REPORT_EVERY`` per-account cooldown with ``QuotaExceeded``.
    Callers must verify that ``player`` is authorized to file the report.
    """
    db, store = server.db, server.store
    text = check_report(text, empty=message is not None)
    if store is None or store.account_for(player) is None:
        raise PermissionDenied(f"#{player} is not a player with an account, so it can't report")
    account = store.account_for(player)
    now = store.clock()
    last = store.last_report_at(account["id"])
    if last is not None and now - last < REPORT_EVERY:
        wait = max(1, math.ceil(REPORT_EVERY - (now - last)))
        raise QuotaExceeded(f"You can report once a minute. Try again in {wait} seconds.")
    where = _place(db, player)
    return store.create_report(account["id"], text, "" if where is None else db.name(where), now, message)


def check_note(value: Any) -> str:
    """Normalize an admin resolution note to a single line (up to ``MAX_NOTE`` chars)."""
    if not isinstance(value, str):
        raise InvalidValue("A note is text.")
    note = " ".join(one_line(value).split())
    if len(note) > MAX_NOTE:
        raise InvalidValue(f"A note is {MAX_NOTE} characters at most, not {len(note)}.")
    return note


def report_view(db: DB, store: Store, record: dict) -> dict:
    """Format a stored report record for the admin API.

    Returns ``{"id", "reporter", "text", "where", "created_at", "resolved",
    "resolved_at", "message", "resolved_by", "note"}``, resolving current player
    names for ``reporter`` and ``resolved_by`` while preserving the snapshot sender
    name on ``message``.
    """
    account = store.account_by_id(record["reporter"])
    reporter = None
    if account is not None:
        reporter = {"id": account["obj"], "name": db.name(account["obj"]), "login": account["login"]}
    return {
        "id": record["id"],
        "reporter": reporter,
        "text": record["text"],
        "where": record["location"],
        "created_at": record["created_at"],
        "resolved": record["resolved_at"] is not None,
        "resolved_at": record["resolved_at"],
        "message": _copy_view(record.get("message")),
        "resolved_by": editing.ref(db, record.get("resolved_by")),
        "note": record.get("note") or "",
    }


def _copy_view(copy: dict | None) -> dict | None:
    """Format a report's attached message snapshot for the admin API, or return ``None``."""
    if copy is None:
        return None
    sender = {"id": copy["sender"], "name": copy["name"]}
    return {"sender": sender, "sent_at": copy["sent_at"], "text": copy["text"]}


# -- core lock audit log ---------------------------------------------------------


def core_changed(db: DB, by: int, locked: bool, at: float) -> None:
    """Prepend a core lock/unlock audit entry by ``by`` at ``at``, keeping at most ``CORE_CHANGES``."""
    kept = [c for c in db.meta.get(CORE_RECORD) or [] if isinstance(c, dict)]
    db.set_meta(CORE_RECORD, [{"locked": bool(locked), "by": by, "at": at}, *kept][:CORE_CHANGES])


def core_changes(db: DB) -> list[dict]:
    """Return the core lock/unlock audit log newest-first, with current display names."""
    return [
        {"locked": c["locked"], "by": editing.ref(db, c["by"]), "at": c["at"]}
        for c in db.meta.get(CORE_RECORD) or []
        if isinstance(c, dict) and isinstance(c.get("by"), int)
    ]
