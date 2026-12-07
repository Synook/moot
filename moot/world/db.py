"""In-memory prototype-based object database (`DB`).

Stores objects, single-parent inheritance chains, property/verb definitions,
pending tasks, and change logs for transactional persistence to `Store`.
Tracks a monotonic `version` counter used by server-side caches.
"""

from __future__ import annotations

import enum
import json
import keyword
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any, NamedTuple

from moot.runtime.prelude import one_line
from moot.world.commands import parse_pattern
from moot.world.errors import (
    CoreLocked,
    InUse,
    InvalidObject,
    PropertyNotFound,
    RecursiveMove,
    VerbNotFound,
    counted,
)

ID_PROP = "id"  # reserved pseudo-property returning the object's ID
PROP_PERMS = "rwc"  # valid property permission flags
VERB_PERMS = "rx"  # valid verb permission flags
CORE = "core"  # meta key storing core object IDs and lock state
# Suffix used in CoreLocked messages (e.g. "#4 is part of the locked core. ...").
# Core verbs that override write refusals pass this through so wizards see why.
LOCKED = "is part of the locked core. A wizard can unlock the core in the Admin pane."
NAME = "name"  # property storing an object's display name (tracked for rename history)


def _check_prop_name(name: str) -> None:
    if name == ID_PROP:
        raise ValueError(f"{name!r} cannot name a property: obj.id is the object's number")


def _check_perms(perms: str, letters: str, what: str) -> None:
    if not isinstance(perms, str) or not set(perms) <= set(letters) or len(set(perms)) < len(perms):
        raise ValueError(f"a {what}'s perms are letters of {letters!r}, each once at most: {perms!r}")


def _check_prop_perms(perms: str) -> None:
    _check_perms(perms, PROP_PERMS, "property")


def _check_verb_perms(perms: str) -> None:
    _check_perms(perms, VERB_PERMS, "verb")


def check_verb_name(name: Any) -> None:
    """Validate ``name`` as a verb identifier, raising ``ValueError`` if invalid.

    Rejects Python hard keywords (e.g. ``break``) with a suggestion to append ``_it``,
    and rejects non-identifiers. Soft keywords (e.g. ``match``, ``type``) are allowed.
    """
    if isinstance(name, str) and keyword.iskeyword(name):
        raise ValueError(
            f"Python keeps {name} for itself, so a verb can't be named {name}. "
            f"Name it {name}_it, and give it the command {name} <this>."
        )
    if not isinstance(name, str) or not name.isidentifier():
        raise ValueError(
            f"A verb's name is one word of letters, digits and _, such as rub_it. {name!r} is not one."
        )


def _check_code(code: str) -> None:
    if not isinstance(code, str):
        raise ValueError(f"a verb's source is a str, not {type(code).__name__}")


def _check_core(value: Any) -> None:
    """Validate that ``meta["core"]`` has shape ``{"objects": [int, ...], "locked": bool}``."""
    objects = value.get("objects") if isinstance(value, dict) else None
    if (
        not isinstance(value, dict)
        or set(value) != {"objects", "locked"}
        or not isinstance(value["locked"], bool)
        or not isinstance(objects, list)
        or not all(isinstance(o, int) and not isinstance(o, bool) for o in objects)
    ):
        raise ValueError(f"the core's record holds its objects and whether they are locked, not {value!r}")


class Inherit(enum.Enum):
    """Sentinel enum indicating a verb inherits its command patterns (see ``INHERIT``)."""

    INHERIT = "inherit"


# Pass to add_verb or set_verb so the verb stores commands=None and inherits
# patterns from the nearest ancestor defining the same verb (see moot.world.commands).
INHERIT = Inherit.INHERIT


def _commands(commands: list[str] | Inherit | None) -> list[str] | None:
    """Parse and normalize ``commands`` patterns, or return ``None`` for ``INHERIT``."""
    if commands is INHERIT:
        return None
    if isinstance(commands, str):
        raise ValueError("commands must be a list of patterns, not one str")
    if commands is not None and not isinstance(commands, (list, tuple)):
        raise ValueError(f"commands must be a list of patterns, not {type(commands).__name__}")
    return [parse_pattern(p).text for p in commands or ()]


class Change(NamedTuple):
    """One recorded database mutation in the change log.

    ``value`` holds the new ``{'parent', 'owner', 'wizard', 'fertile'}`` dict for
    ``create``; the new attribute value for ``set_parent``, ``set_owner``,
    ``set_wizard``, and ``set_fertile``; the new record dict for ``add_prop``,
    ``set_value``, ``add_verb``, ``set_verb_code``, and ``set_verb``; and ``None``
    for ``remove_prop``, ``remove_verb``, and ``recycle``. For ``set_meta``,
    ``obj`` is ``None``, ``name`` is the metadata key, and ``value`` is the new value.
    ``author`` records the player ID that saved a verb, or ``None`` for system/file loads.
    """

    kind: str
    obj: int | None
    name: str | None = None
    value: Any = None
    author: int | None = None


class DB:
    def __init__(self):
        self.objects: dict[int, dict] = {}
        self.next_id = 0
        self.tasks: list[dict] = []
        self.meta: dict[str, Any] = {}  # world-level JSON metadata persisted with the DB
        self.version = 0  # monotonic count of all logged changes
        self._changes: list[Change] = []
        self._core: frozenset[int] = frozenset()  # core object IDs from meta["core"]["objects"]
        self._locked: frozenset[int] = frozenset()  # locked core object IDs (either _core or empty)
        self._writing_core = 0  # nesting depth of writing_core() lock bypasses
        self._renamed: dict[int, Any] = {}  # previous own name values before changes since last drain

    def _log(self, *change: Any) -> None:
        self._changes.append(Change(*change))
        self.version += 1

    def drain_changes(self) -> list[Change]:
        """Return and clear all logged changes since the last drain, resetting rename tracking."""
        changes, self._changes = self._changes, []
        self._renamed = {}
        return changes

    def renamed(self) -> dict[int, Any]:
        """Return objects whose own ``name`` property changed since the last drain, mapped to prior values."""
        return dict(self._renamed)

    def _renaming(self, oid: int, name: str) -> None:
        """Snapshot ``oid``'s current own ``name`` value before its first change since the last drain."""
        if name == NAME and oid not in self._renamed:
            record = self.objects[oid]["props"].get(NAME)
            if record is not None:
                self._renamed[oid] = record["value"]

    def changes_since(self, version: int) -> list[Change] | None:
        """Return changes since ``version`` without draining, or ``None`` if earlier ones were drained."""
        count = self.version - version
        if count < 0 or count > len(self._changes):
            return None
        return self._changes[len(self._changes) - count :] if count else []

    def set_meta(self, key: str, value: Any) -> None:
        """Store JSON-serializable ``value`` under world metadata key ``key``."""
        if not isinstance(key, str) or not key:
            raise ValueError(f"a meta key is a str, not {key!r}")
        if key == CORE:
            _check_core(value)
        json.dumps(value)  # validate JSON serializability before mutating state
        self.meta[key] = value
        self._log("set_meta", None, key, value)
        if key == CORE:
            self._read_core()

    # -- core lock -----------------------------------------------------------

    def _read_core(self) -> None:
        """Synchronize cached core and locked object-ID sets with ``meta["core"]``."""
        record = self.meta.get(CORE)
        if not isinstance(record, dict):
            self._core = self._locked = frozenset()
            return
        self._core = frozenset(record.get("objects") or ())
        self._locked = self._core if record.get("locked") else frozenset()

    def is_core(self, oid: int) -> bool:
        """Return whether ``oid`` is registered as a core object (locked or unlocked)."""
        return oid in self._core

    @property
    def core_is_locked(self) -> bool:
        """Return whether the world tracks core objects and the core lock is active."""
        record = self.meta.get(CORE)
        return isinstance(record, dict) and bool(record.get("locked")) and bool(self._core)

    def core_locked(self, oid: int) -> bool:
        """Return whether ``oid`` is currently protected by the core lock."""
        return oid in self._locked

    def set_core_locked(self, locked: bool) -> None:
        """Enable or disable the core lock.

        Raises ``ValueError`` if the world has no ``meta["core"]`` record yet.
        """
        record = self.meta.get(CORE)
        if not isinstance(record, dict):
            raise ValueError("this world has no record of its core. Upgrade it with python -m moot upgrade")
        if bool(record.get("locked")) != bool(locked):
            self.set_meta(CORE, {**record, "locked": bool(locked)})

    @contextmanager
    def writing_core(self) -> Iterator[None]:
        """Temporarily bypass the core lock for core installation and upgrades (reentrant)."""
        self._writing_core += 1
        try:
            yield
        finally:
            self._writing_core -= 1

    def check_unlocked(self, oids: Iterable[int | None]) -> None:
        """Raise ``CoreLocked`` if any ID in ``oids`` is locked and ``writing_core`` is inactive."""
        if self._writing_core or not self._locked:
            return
        for oid in oids:
            if oid in self._locked:
                raise CoreLocked(f"#{oid} {LOCKED}")

    def _unlocked(self, oid: int) -> None:
        if oid in self._locked and not self._writing_core:
            self.check_unlocked((oid,))

    # -- objects -------------------------------------------------------------

    def create(
        self, parent: int | None, owner: int | None, wizard: bool = False, fertile: bool = False
    ) -> int:
        """Create a new object; if ``owner`` is ``None``, the object owns itself."""
        oid = self.next_id
        self.next_id += 1
        self.objects[oid] = {
            "parent": parent,
            "owner": owner if owner is not None else oid,
            "wizard": bool(wizard),
            "fertile": bool(fertile),
            "props": {},
            "verbs": {},
        }
        o = self.objects[oid]
        flags = {key: o[key] for key in ("parent", "owner", "wizard", "fertile")}
        self._log("create", oid, None, flags)
        return oid

    def obj(self, oid: int) -> dict:
        try:
            return self.objects[oid]
        except (KeyError, TypeError):
            raise InvalidObject(f"#{oid} is not a valid object") from None

    def valid(self, oid: int) -> bool:
        return oid in self.objects

    def owner(self, oid: int) -> int:
        return self.obj(oid)["owner"]

    def set_parent(self, oid: int, parent: int | None) -> None:
        """Set ``oid``'s parent to ``parent``, rejecting inheritance cycles with ``RecursiveMove``."""
        o = self.obj(oid)
        self._unlocked(oid)
        if parent is not None and oid in self.ancestors(parent):
            raise RecursiveMove(f"making #{parent} the parent of #{oid} would make #{oid} its own ancestor")
        o["parent"] = parent
        self._log("set_parent", oid, None, parent)

    def recycle(self, oid: int) -> None:
        """Delete ``oid`` and its properties and verbs without reusing its ID.

        Raises ``InUse`` if ``oid`` has children. Callers must clear external references
        (such as location and contents) beforehand (see ``moot.world.editing.recycle``).
        """
        self.obj(oid)
        children = self.children(oid)
        if children:  # check children first: unlocking the core still won't allow recycling a parent
            raise InUse(
                f"#{oid} is the parent of {counted(len(children), 'object')}, so it cannot be recycled"
            )
        self._unlocked(oid)
        del self.objects[oid]
        self._log("recycle", oid)

    def set_owner(self, oid: int, owner: int) -> None:
        self.obj(oid)
        self._unlocked(oid)
        self.objects[oid]["owner"] = owner
        self._log("set_owner", oid, None, owner)

    def set_wizard(self, oid: int, wizard: bool) -> None:
        self.obj(oid)
        self._unlocked(oid)
        self.objects[oid]["wizard"] = bool(wizard)
        self._log("set_wizard", oid, None, bool(wizard))

    def set_fertile(self, oid: int, fertile: bool) -> None:
        """Set whether non-owners may create children of ``oid``."""
        self.obj(oid)
        self._unlocked(oid)
        self.objects[oid]["fertile"] = bool(fertile)
        self._log("set_fertile", oid, None, bool(fertile))

    def add_prop(self, oid: int, name: str, value: Any, owner: int, perms: str = "r") -> None:
        """Define property ``name`` on ``oid`` with ``owner`` and ``perms`` (subset of ``'rwc'``)."""
        self.obj(oid)
        self._unlocked(oid)
        _check_prop_name(name)
        _check_prop_perms(perms)
        self._renaming(oid, name)
        self.objects[oid]["props"][name] = {"value": value, "owner": owner, "perms": perms}
        self._log("add_prop", oid, name, self.objects[oid]["props"][name])

    def add_verb(
        self,
        oid: int,
        name: str,
        code: str,
        owner: int,
        perms: str = "x",
        commands: list[str] | Inherit | None = None,
        *,
        author: int | None = None,
    ) -> None:
        """Define verb ``name`` on ``oid`` with ``code``, ``owner``, and ``perms`` (subset of ``'rx'``).

        ``commands`` may be a list of command patterns (validated via ``parse_pattern``),
        ``None`` or empty for no commands, or ``INHERIT`` to inherit patterns from ancestors.
        ``author`` records the editor ID for verb history.
        """
        self.obj(oid)
        self._unlocked(oid)
        check_verb_name(name)
        _check_code(code)
        _check_verb_perms(perms)
        commands = _commands(commands)
        record = {"code": code, "owner": owner, "perms": perms, "commands": commands}
        self.objects[oid]["verbs"][name] = record
        self._log("add_verb", oid, name, self.objects[oid]["verbs"][name], author)

    def set_verb(
        self,
        oid: int,
        name: str,
        *,
        code: str | None = None,
        commands: list[str] | Inherit | None = None,
        perms: str | None = None,
        owner: int | None = None,
        author: int | None = None,
    ) -> None:
        """Update ``code``, ``commands``, ``perms``, or ``owner`` on ``oid``'s own verb ``name``.

        Validates all supplied fields before mutating. Passing ``INHERIT`` for ``commands``
        inherits patterns from ancestors. History records a new version only when ``code`` changes.
        """
        verbs = self.obj(oid)["verbs"]
        self._unlocked(oid)
        if name not in verbs:
            raise VerbNotFound(f"#{oid} has no verb {name!r} of its own")
        record = dict(verbs[name])
        if code is not None:
            _check_code(code)
            record["code"] = code
        if commands is not None:
            record["commands"] = _commands(commands)
        if perms is not None:
            _check_verb_perms(perms)
            record["perms"] = perms
        if owner is not None:
            self.obj(owner)
            record["owner"] = owner
        verbs[name] = record
        self._log("set_verb", oid, name, record, author)

    def ancestors(self, oid: int | None) -> Iterator[int]:
        """Yield ``oid`` and its ancestors from nearest to farthest."""
        while oid is not None:
            parent = self.obj(oid)["parent"]  # validate oid before yielding
            yield oid
            oid = parent

    def children(self, oid: int) -> list[int]:
        """Return direct child IDs of ``oid`` in ascending ID order."""
        self.obj(oid)
        return sorted(child for child, o in self.objects.items() if o["parent"] == oid)

    def descendants(self, oid: int) -> list[int]:
        """Return all descendant IDs of ``oid`` (excluding ``oid``) in ascending ID order."""
        self.obj(oid)
        return sorted(d for d in self.objects if d != oid and oid in self.ancestors(d))

    def find_prop(self, oid: int, name: str) -> tuple[int, dict]:
        """Return ``(definer_id, prop_record)`` for ``name`` on ``oid`` or its nearest ancestor."""
        for a in self.ancestors(oid):
            p = self.objects[a]["props"].get(name)
            if p is not None:
                return a, p
        raise PropertyNotFound(f"#{oid} has no property {name!r}")

    def effective_owner(self, oid: int, name: str, definer: int, prop: dict) -> int:
        """Return the effective owner of property ``name`` on ``oid`` (resolved from ``definer``).

        Returns ``prop['owner']`` unless the property has the ``c`` flag and is inherited
        by ``oid``, in which case ``oid``'s own owner owns its instance of the property.
        """
        if "c" in prop["perms"] and (definer != oid or self.inherits(oid, name)):
            return self.owner(oid)
        return prop["owner"]

    def definer(self, oid: int, name: str) -> int:
        """Return the farthest ancestor of ``oid`` (or ``oid`` itself) that defines property ``name``."""
        found = [a for a in self.ancestors(oid) if name in self.objects[a]["props"]]
        if not found:
            raise PropertyNotFound(f"#{oid} has no property {name!r}")
        return found[-1]

    def inherits(self, oid: int, name: str) -> bool:
        """Return whether any strict ancestor of ``oid`` has a record for property ``name``.

        When ``True``, any record on ``oid`` is a local value override rather than the definition.
        """
        return any(name in self.objects[a]["props"] for a in self.ancestors(self.obj(oid)["parent"]))

    def find_verb(self, oid: int, name: str, start: int | None = None) -> tuple[int, dict]:
        """Return ``(definer_id, verb_record)`` for verb ``name`` on ``oid``.

        Searches upward from ``start`` (defaulting to ``oid``).
        """
        for a in self.ancestors(oid if start is None else start):
            v = self.objects[a]["verbs"].get(name)
            if v is not None:
                return a, v
        raise VerbNotFound(f"#{oid} has no verb {name!r}")

    def set_verb_code(self, oid: int, name: str, code: str, *, author: int | None = None) -> None:
        """Replace the source code of ``oid``'s own verb ``name``, preserving other fields."""
        verbs = self.obj(oid)["verbs"]
        self._unlocked(oid)
        if name not in verbs:
            raise VerbNotFound(f"#{oid} has no verb {name!r} of its own")
        verbs[name] = {**verbs[name], "code": code}
        self._log("set_verb_code", oid, name, verbs[name], author)

    def remove_verb(self, oid: int, name: str) -> None:
        verbs = self.obj(oid)["verbs"]
        self._unlocked(oid)
        if name not in verbs:
            raise VerbNotFound(f"#{oid} has no verb {name!r} of its own")
        del verbs[name]
        self._log("remove_verb", oid, name)

    def set_value(self, oid: int, name: str, value: Any, default_owner: int | None = None) -> None:
        """Set a local value for property ``name`` on ``oid``, copying the definition's perms.

        Assigns ownership via ``effective_owner`` (using ``oid``'s owner for inherited ``c``
        properties). If ``name`` is undefined, creates a new ``'r'`` property owned by
        ``default_owner`` or raises ``PropertyNotFound`` when ``default_owner`` is ``None``.
        """
        self.obj(oid)
        self._unlocked(oid)
        _check_prop_name(name)
        try:
            definer, prop = self.find_prop(oid, name)
            owner = self.effective_owner(oid, name, definer, prop)
        except PropertyNotFound:
            if default_owner is None:
                raise
            prop, owner = {"perms": "r"}, default_owner
        self._renaming(oid, name)
        self.obj(oid)["props"][name] = {"value": value, "owner": owner, "perms": prop["perms"]}
        self._log("set_value", oid, name, self.objects[oid]["props"][name])

    def set_prop_perms(self, oid: int, name: str, perms: str) -> None:
        """Update ``perms`` (subset of ``'rwc'``) for property ``name`` defined on ``oid``.

        Propagates the new perms to all existing descendant overrides and logs each as ``set_value``.
        """
        self.obj(oid)
        self._unlocked(oid)
        _check_prop_perms(perms)
        if self.definer(oid, name) != oid:
            raise PropertyNotFound(f"#{oid} does not define {name!r}, but inherits it")
        records = [(a, self.objects[a]["props"].get(name)) for a in [oid, *self.descendants(oid)]]
        changed = [(a, record) for a, record in records if record is not None and record["perms"] != perms]
        self.check_unlocked(a for a, _record in changed)  # verify all affected objects before mutating
        for a, record in changed:
            self.objects[a]["props"][name] = {**record, "perms": perms}
            self._log("set_value", a, name, self.objects[a]["props"][name])

    def set_prop_owner(self, oid: int, name: str, owner: int) -> None:
        """Change the owner of ``oid``'s own record for property ``name``, logging ``set_value``."""
        props = self.obj(oid)["props"]
        self._unlocked(oid)
        if name not in props:
            raise PropertyNotFound(f"#{oid} has no property {name!r} of its own")
        self.obj(owner)
        props[name] = {**props[name], "owner": owner}
        self._log("set_value", oid, name, props[name])

    def remove_prop(self, oid: int, name: str) -> None:
        """Delete ``oid``'s own record for property ``name`` so inherited values show through."""
        props = self.obj(oid)["props"]
        self._unlocked(oid)
        if name not in props:
            raise PropertyNotFound(f"#{oid} has no property {name!r} of its own")
        self._renaming(oid, name)
        del props[name]
        self._log("remove_prop", oid, name)

    def get_value(self, oid: int, name: str, default: Any = None) -> Any:
        """Return the value of property ``name`` on ``oid`` (own or inherited), or ``default``."""
        try:
            return self.find_prop(oid, name)[1]["value"]
        except PropertyNotFound:
            return default

    def is_wizard(self, oid: int) -> bool:
        return bool(self.objects.get(oid, {}).get("wizard"))

    def is_fertile(self, oid: int) -> bool:
        return bool(self.obj(oid).get("fertile"))

    def name(self, oid: int) -> str:
        """Return ``oid``'s single-line display name, or ``'#<oid>'`` if invalid or non-string."""
        value = self.get_value(oid, "name") if self.valid(oid) else None
        return one_line(value) if isinstance(value, str) else f"#{oid}"

    # -- JSON serialization (primary persistence is moot.world.store) --------

    def to_json(self) -> dict:
        return {"next_id": self.next_id, "objects": self.objects, "tasks": self.tasks, "meta": self.meta}

    @classmethod
    def from_json(cls, data: dict) -> DB:
        db = cls()
        db.next_id = data["next_id"]
        db.objects = {int(k): v for k, v in data["objects"].items()}
        db.tasks = data["tasks"]
        db.meta = dict(data.get("meta", {}))
        db._read_core()
        return db

    def save(self, path) -> None:
        with open(path, "w") as f:
            json.dump(self.to_json(), f, indent=1)

    @classmethod
    def load(cls, path) -> DB:
        with open(path) as f:
            return cls.from_json(json.load(f))
