"""Two-phase world event bus (`before_*` vetoable handlers and `on_*` notifications).

Resolves in-scope listeners (subject, origin/destination rooms and contents) and
explicit object subscribers, enforces `MAX_DEPTH` recursion limits, and maintains
the subscription index. See `docs/architecture/world-model.md`.
"""

from __future__ import annotations

import keyword
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from moot.runtime import is_objref, objref
from moot.world import editing, permissions
from moot.world.db import DB
from moot.world.errors import InvalidArgument, PermissionDenied, VerbNotFound, WorldError

MAX_DEPTH = 8  # max nested event emissions in a single task
DEPTH = "event_depth"  # frame metadata key tracking current event nesting depth
SUBSCRIPTIONS = "subscriptions"
SERVER_EVENTS = frozenset({"move", "create", "recycle"})
FIELDS = frozenset({"name", "actor", "subject", "data"})  # reserved event attribute names
CATCH_ALL = "on_event"
HANDLER_PREFIXES = ("before_", "on_")
WIRE_KEY = "__event__"


class InvalidEvent(WorldError):
    exc_type = "ValueError"


class EventsTooDeep(WorldError):
    exc_type = "RecursionError"


@dataclass
class Event:
    name: str
    actor: int
    subject: int
    data: dict = field(default_factory=dict)
    places: tuple[int | None, ...] = ()  # additional rooms to notify after the subject's location

    def wire(self) -> dict:
        """Serialize the event into the wire dict that the runtime prelude wraps as ``Event``."""
        return {
            WIRE_KEY: {
                "name": self.name,
                "actor": objref(self.actor),
                "subject": objref(self.subject),
                "data": self.data,
            }
        }


def wire_name(value: Any) -> str | None:
    """Extract the event name from a wire-encoded event dict, or return ``None``."""
    if isinstance(value, dict) and len(value) == 1 and isinstance(value.get(WIRE_KEY), dict):
        name = value[WIRE_KEY].get("name")
        return name if isinstance(name, str) else None
    return None


def check_name(name: Any) -> str:
    if not isinstance(name, str):
        raise InvalidArgument(f"an event name must be a str, not {type(name).__name__}")
    if not name.isidentifier() or keyword.iskeyword(name):
        raise InvalidEvent(f"{name!r} cannot name an event: it must be a Python identifier")
    return name


def check_data(data: dict) -> dict:
    """Validate that ``data`` contains MOO values keyed by valid non-reserved identifiers."""
    for key, value in data.items():
        if not _is_data_key(key):
            raise InvalidEvent(
                f"{key!r} cannot name event data: it must be an identifier not starting with '_'"
            )
        if key in FIELDS:
            raise InvalidEvent(f"{key!r} cannot name event data: every event has an attribute {key!r}")
        _check_value(value)
    return data


def _is_data_key(key: Any) -> bool:
    return (
        isinstance(key, str) and key.isidentifier() and not keyword.iskeyword(key) and not key.startswith("_")
    )


def _check_value(v: Any) -> None:
    if v is None or isinstance(v, (bool, int, float, str)):
        return
    if isinstance(v, list):
        for x in v:
            _check_value(x)
        return
    if isinstance(v, dict):
        for k, x in v.items():
            if not isinstance(k, str):
                raise InvalidArgument(f"event data dict keys must be str, not {type(k).__name__}")
            _check_value(x)
        if is_objref(v) and (isinstance(v["__obj__"], bool) or not isinstance(v["__obj__"], int)):
            raise InvalidArgument("an object reference in event data must hold an int")
        return
    raise InvalidArgument(f"a {type(v).__name__} cannot be event data")


# -- recipient resolution -------------------------------------------------------


def location(db: DB, oid: int) -> int | None:
    """Return ``oid``'s valid location ID, or ``None`` if unplaced or invalid."""
    if not db.valid(oid):
        return None
    ref = db.get_value(oid, "location")
    return ref["__obj__"] if is_objref(ref) and db.valid(ref["__obj__"]) else None


def contents(db: DB, oid: int) -> list[int]:
    value = db.get_value(oid, "contents")
    return [ref["__obj__"] for ref in value if is_objref(ref)] if isinstance(value, list) else []


def recipients(db: DB, event: Event, subscribers: Iterable[int] = ()) -> list[int]:
    """Return deduplicated recipient object IDs for ``event`` in notification order."""
    out: list[int] = []
    heard: set[int] = set()

    def hear(oid: int | None) -> None:
        if oid is not None and oid not in heard and db.valid(oid):
            heard.add(oid)
            out.append(oid)

    hear(event.subject)
    places: list[int] = []
    for place in (location(db, event.subject), *event.places):
        if place is None or place in places or not db.valid(place):
            continue
        places.append(place)
        hear(place)
        for thing in contents(db, place):
            hear(thing)
    for oid in subscribers:
        hear(oid)
    return out


def handler(db: DB, oid: int, phase: str, name: str) -> tuple[str, int, dict] | None:
    """Find the verb handling event ``name`` for ``oid`` in ``phase`` (``'before'`` or ``'on'``).

    Returns ``(verb, definer, record)``, or ``None`` if unhandled. An exact handler
    anywhere in the inheritance chain takes precedence over the ``on_event`` catch-all.
    """
    verbs = [f"{phase}_{name}"]
    if phase == "on" and CATCH_ALL not in verbs:
        verbs.append(CATCH_ALL)
    for verb in verbs:
        try:
            definer, record = db.find_verb(oid, verb)
        except VerbNotFound:
            continue
        return verb, definer, record
    return None


# -- subscriptions --------------------------------------------------------------


def subscriptions(db: DB, oid: int) -> list[str]:
    """Return the list of event names that ``oid`` subscribes to (own or inherited)."""
    value = db.get_value(oid, SUBSCRIPTIONS)
    return [name for name in value if isinstance(name, str)] if isinstance(value, list) else []


def set_subscription(db: DB, perms: int, oid: int, name: str, on: bool) -> bool:
    """Add or remove ``name`` from ``oid``'s subscriptions under ``perms``.

    Requires ``perms`` to control ``oid``. Returns ``True`` if subscriptions changed.
    """
    if not permissions.allowed(db, perms, db.owner(oid)):
        raise PermissionDenied(f"#{perms} may not change the subscriptions of #{oid}")
    value = db.get_value(oid, SUBSCRIPTIONS)
    current = list(value) if isinstance(value, list) else []
    if (name in current) == on:
        return False
    new = [*current, name] if on else [n for n in current if n != name]
    if not editing.has_prop(db, oid, SUBSCRIPTIONS):  # ensure new property does not shadow a verb
        editing.check_apart(db, oid, SUBSCRIPTIONS, "property")
    db.set_value(oid, SUBSCRIPTIONS, new, default_owner=db.owner(oid))
    return True


class Subscriptions:
    """Lazily built index mapping event names to subscribing object IDs.

    Call ``changed()`` to invalidate after modifying any object's ``subscriptions``
    property (descendants may inherit it), or ``created(oid)`` to index a new object.
    """

    def __init__(self, db: DB):
        self.db = db
        self._by_name: dict[str, set[int]] | None = None

    def __call__(self, name: str) -> list[int]:
        """Return sorted object IDs subscribed to event ``name``."""
        by_name = self._by_name
        if by_name is None:
            by_name = {}
            for oid in self.db.objects:
                self._add(by_name, oid)
            self._by_name = by_name
        return sorted(by_name.get(name, ()))

    def changed(self) -> None:
        self._by_name = None

    def created(self, oid: int) -> None:
        if self._by_name is not None:
            self._add(self._by_name, oid)

    def _add(self, by_name: dict[str, set[int]], oid: int) -> None:
        for name in subscriptions(self.db, oid):
            by_name.setdefault(name, set()).add(oid)
