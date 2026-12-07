"""Object hierarchy mutations (recycle, chparent, chown) and verb/property CRUD."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    Frame,
    objref,
)
from moot.world import editing, events, names, permissions
from moot.world.commands import (
    commands_of,
)
from moot.world.errors import (
    AlreadyDefined,
    InUse,
    InvalidArgument,
    InvalidValue,
    PermissionDenied,
    RecursiveMove,
    counted,
)
from moot.world.server.types import (
    SYS,
    _contents,
    _oid,
    _ref,
    _ref_id,
    _str,
)

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class TreeOpsMixin(_Base):
    # -- hierarchy mutations: recycle, chparent, and chown ---------------------

    def is_player(self, oid: int) -> bool:
        """Return True if ``oid`` descends from ``sys.player`` and owns itself."""
        return names.is_player(self.db, oid)

    def _made_from_player(self, oid: int) -> bool:
        """Return True if ``oid`` is or descends from ``sys.player``."""
        return self._made_from(oid, "player")

    def _made_from(self, oid: int, key: str) -> bool:
        """Return True if ``oid`` is or descends from the prototype stored at ``sys.<key>``."""
        db = self.db
        proto = _ref_id(db.get_value(SYS, key)) if db.valid(SYS) else None
        return proto is not None and db.valid(proto) and db.valid(oid) and proto in db.ancestors(oid)

    def _check_recycle(self, perms: int, oid: int) -> None:
        """Validate that ``perms`` may recycle ``oid``.

        Rejects self-recycling, player/account objects (checked before ownership so the rule is
        consistent), objects owned by others (unless wizard), ``sys``, objects with children, and
        core-locked targets.
        """
        db = self.db
        if oid == perms:
            raise InUse(f"#{oid} may not recycle itself")
        rule = "a player can't be recycled: an admin deletes one with delete_player()"
        if self.is_player(oid):
            raise InUse(f"#{oid} is a player, and {rule}")
        if self.store is not None and self.store.account_for(oid) is not None:
            # Guard objects still bound to an account even if a wizard reparented them away from sys.player.
            raise InUse(f"#{oid} is the player of an account, and {rule}")
        owner = db.owner(oid)
        if not permissions.allowed(db, perms, owner):
            raise PermissionDenied(f"#{perms} may not recycle #{oid}, which is #{owner}'s")
        if oid == SYS:
            raise InUse(f"#{oid} is the system object, which the world needs")
        children = db.children(oid)
        if children:
            raise InUse(
                f"#{oid} is the parent of {counted(len(children), 'object')}, so it cannot be recycled"
            )
        db.check_unlocked(editing.recycling_writes(db, oid))

    def _recycle(self, frame: Frame, oid: Any) -> Iterator:
        """Recycle ``oid`` with ``before_recycle`` (vetoable) and ``on_recycle`` events.

        Contained items are relocated to ``oid``'s previous location without emitting move events.
        """
        db, perms = self.db, frame.meta["perms"]
        oid = _oid(oid)
        db.obj(oid)
        self._check_recycle(perms, oid)
        with self._emitting(frame):
            data = {"location": _ref(events.location(db, oid))}
            yield from self._deliver(frame, events.Event("recycle", frame.this, oid, data), "before")
            db.obj(oid)  # Re-validate after before_recycle handlers in case state changed.
            self._check_recycle(perms, oid)
            where = events.location(db, oid)
            self.recycle(perms, oid)
            data = {"location": _ref(where)}
            yield from self._deliver(frame, events.Event("recycle", frame.this, oid, data, (where,)), "on")

    def _chparent(self, frame: Frame, oid: Any, parent: Any) -> list[str]:
        oid = _oid(oid)
        return self.chparent(frame.meta["perms"], oid, None if parent is None else _oid(parent))

    def chparent(self, perms: int, oid: int, parent: int | None) -> list[str]:
        """Reparent ``oid`` to ``parent`` as ``perms``, returning names of properties preserved locally.

        Enforces ownership, fertility (only wizards may reparent to ``None``, reparent objects with
        children, or reparent a player away from ``sys.player``), cycle prevention, core locks, and
        property/verb name-clash checks across ``oid`` and its descendants. Properties inherited
        from the old parent chain that do not exist on the new chain are copied onto ``oid`` so no
        data is lost.
        """
        db = self.db
        db.obj(oid)
        if parent is not None:
            db.obj(parent)
        owner, wizard = db.owner(oid), db.is_wizard(perms)
        if not permissions.allowed(db, perms, owner):
            raise PermissionDenied(f"#{perms} may not change the parent of #{oid}, which is #{owner}'s")
        if oid == SYS:
            raise InUse(f"#{oid} is the system object, a registry with no parent")
        if parent is None:
            if not wizard:
                raise PermissionDenied(f"#{perms} may not give #{oid} no parent: only a wizard may")
        elif not permissions.can_create_child(db, perms, parent):
            raise PermissionDenied(f"#{perms} may not make #{oid} a child of #{parent}, which is not fertile")
        if parent is not None and oid in db.ancestors(parent):
            raise RecursiveMove(f"#{parent} is #{oid} or made from it, so it cannot be the parent of #{oid}")
        children = db.children(oid)
        if children and not wizard:
            made = counted(len(children), "object")
            raise InUse(f"#{oid} is the parent of {made}, so only a wizard may change its parent")
        if not wizard and self.is_player(oid) and not (parent is not None and self._made_from_player(parent)):
            raise PermissionDenied(f"#{oid} is a player, so only a wizard may make it from what is no player")
        db.check_unlocked([oid])  # Check before writing any preserved property records.
        old = db.obj(oid)["parent"]
        if parent == old:
            return []
        clash = self._clash(oid, old, parent)
        if clash is not None:
            name, prop, verb = clash[0], *(f"#{o} ({db.name(o)})" for o in clash[1:])
            raise AlreadyDefined(
                f"#{oid} cannot be made from #{parent}: {name} would be a property of {prop} and a verb of "
                f"{verb}, and {editing.NOT_BOTH}"
            )
        defined = {name for a in db.ancestors(parent) for name in db.objects[a]["props"]}
        kept: list[str] = []
        for a in db.ancestors(old):
            for name in db.objects[a]["props"]:
                if name in defined or name in kept:
                    continue
                kept.append(name)
                if name not in db.objects[oid]["props"]:  # Copy dropped inherited property onto `oid`.
                    definer, record = db.find_prop(oid, name)
                    holder = db.effective_owner(oid, name, definer, record)
                    value = copy.deepcopy(record["value"])
                    db.add_prop(oid, name, value, owner=holder, perms=record["perms"])
        db.set_parent(oid, parent)
        self._subscription_index().changed()
        return kept

    def _clash(self, oid: int, old: int | None, parent: int | None) -> tuple[str, int, int] | None:
        """Detect any new property/verb name collision on ``oid`` or its descendants after reparenting.

        Returns ``(name, prop_definer, verb_definer)`` for the first new collision, or ``None``.
        """
        db = self.db

        def nearest(chain: list[int], records: str) -> dict[str, int]:
            out: dict[str, int] = {}
            for a in chain:
                for name in db.objects[a][records]:
                    out.setdefault(name, a)
            return out

        was, now = list(db.ancestors(old)), list(db.ancestors(parent))
        old_props, old_verbs = nearest(was, "props"), nearest(was, "verbs")
        new_props, new_verbs = nearest(now, "props"), nearest(now, "verbs")
        kept = {name: oid for name in old_props if name not in new_props}  # Properties chparent will copy.
        for thing in [oid, *db.descendants(oid)]:
            path = []
            for a in db.ancestors(thing):
                path.append(a)
                if a == oid:
                    break
            own_props, own_verbs = nearest(path, "props"), nearest(path, "verbs")
            props, verbs = {**new_props, **kept, **own_props}, {**new_verbs, **own_verbs}
            had_props, had_verbs = old_props.keys() | own_props.keys(), old_verbs.keys() | own_verbs.keys()
            for name in sorted(props.keys() & verbs.keys()):
                if name not in had_props or name not in had_verbs:
                    return name, props[name], verbs[name]
        return None

    def _chown(self, frame: Frame, oid: Any, who: Any, contents: Any) -> list[dict]:
        oid, who = _oid(oid), _oid(who)
        if not isinstance(contents, bool):
            raise InvalidArgument(f"chown()'s contents is True or False, not {type(contents).__name__}")
        return [objref(o) for o in self.chown(frame.meta["perms"], oid, who, contents)]

    def chown(self, perms: int, oid: int, who: int, contents: bool = False) -> list[int]:
        """Transfer ownership of ``oid`` (and optionally owned ``contents``) to ``who`` (wizard-only).

        Also transfers local property records and verbs owned by ``oid``'s previous owner. When
        ``contents=True``, recurses into contained objects owned by the previous owner while
        skipping players and their inventories. Rejects ``sys``, players, core-locked objects, and
        transfers exceeding ``who``'s object quota. Returns the list of updated object IDs.
        """
        db = self.db
        db.obj(oid)
        db.obj(who)
        if not db.is_wizard(perms):
            raise PermissionDenied(f"#{perms} may not change who owns #{oid}: only a wizard's verb may")
        if oid == SYS:
            raise InUse(f"#{oid} is the system object, and the core's verbs run as its owner")
        if self.is_player(oid):
            raise InUse(f"#{oid} is a player, who owns themself")
        old = db.owner(oid)
        if old == who:
            return []
        things = [oid] + ([t for t in self._contained(oid) if db.owner(t) == old] if contents else [])
        db.check_unlocked(things)  # Verify all targets are unlocked before modifying any object.
        self.check_object_quota(who, sum(1 for t in things if t != who))
        self.quota_changed(old, who)
        for thing in things:
            db.set_owner(thing, who)
            for name, record in list(db.objects[thing]["props"].items()):
                if record["owner"] == old:
                    db.set_prop_owner(thing, name, who)
            for name, record in list(db.objects[thing]["verbs"].items()):
                if record["owner"] == old:
                    db.set_verb(thing, name, owner=who)
        return things

    def _contained(self, oid: int) -> list[int]:
        """Collect all objects recursively contained in ``oid`` (depth-first), skipping players."""
        db, out, seen = self.db, [], {oid}

        def held(holder: int) -> list[int]:
            refs = [_ref_id(ref) for ref in _contents(db.get_value(holder, "contents"))]
            return [t for t in refs if t is not None and db.valid(t) and events.location(db, t) == holder]

        stack = held(oid)[::-1]
        while stack:
            thing = stack.pop()
            if thing in seen or self.is_player(thing):
                continue
            seen.add(thing)
            out.append(thing)
            stack.extend(held(thing)[::-1])
        return out

    def _children(self, frame: Frame, oid: Any) -> list[dict]:
        return [objref(child) for child in self.db.children(_oid(oid))]

    def _verbs(self, frame: Frame, oid: Any) -> list[str]:
        """Return names of verbs on ``oid`` (nearest definition per name) readable/callable by ``frame``."""
        db, perms = self.db, frame.meta["perms"]
        oid = _oid(oid)
        db.obj(oid)
        out, seen = [], set()
        for a in db.ancestors(oid):
            for name, record in db.objects[a]["verbs"].items():
                if name in seen:
                    continue
                seen.add(name)  # Check only the nearest definition along the ancestry chain.
                if permissions.can_read_verb(db, perms, record) or permissions.can_execute(db, perms, record):
                    out.append(name)
        return out

    def _properties(self, frame: Frame, oid: Any) -> list[str]:
        """Return names of all properties on ``oid`` (including inherited) readable by ``frame``."""
        db, perms = self.db, frame.meta["perms"]
        oid = _oid(oid)
        db.obj(oid)
        out, seen = [], set()
        for a in db.ancestors(oid):
            for name in db.objects[a]["props"]:
                if name in seen:
                    continue
                seen.add(name)
                definer, record = db.find_prop(oid, name)
                if permissions.can_read(db, perms, record, db.effective_owner(oid, name, definer, record)):
                    out.append(name)
        return out

    def _property_info(self, frame: Frame, oid: Any, name: Any) -> dict:
        """Return ``{"owner", "perms", "definer"}`` for ``oid.name`` if readable by ``frame``."""
        db, perms = self.db, frame.meta["perms"]
        oid, name = _oid(oid), self._name(name, "property name")
        holder, record = db.find_prop(oid, name)
        owner = db.effective_owner(oid, name, holder, record)
        if not permissions.can_read(db, perms, record, owner):
            raise PermissionDenied(f"#{oid}.{name} is not readable by #{perms}")
        return {"owner": objref(owner), "perms": record["perms"], "definer": objref(db.definer(oid, name))}

    def _add_property(self, frame: Frame, oid: Any, name: Any, value: Any, perms: Any) -> None:
        """Declare a new property ``name`` on ``oid`` via ``editing.add_prop`` (owner or wizard)."""
        oid, name = _oid(oid), self._name(name, "property name")
        perms = _str(perms, "perms", self.sizes.max_name)
        size = self.sizes.max_value
        try:
            editing.add_prop(self.db, frame.meta["perms"], oid, name, value, perms, max_size=size)
        except ValueError as e:
            raise InvalidValue(str(e)) from None
        if name == events.SUBSCRIPTIONS:
            self._subscription_index().changed()

    def _add_verb(self, frame: Frame, oid: Any, name: Any, source: Any, commands: Any) -> None:
        """Add verb ``name`` on ``oid``, or create a pass-through override when ``source`` is ``None``."""
        oid, name = _oid(oid), self._name(name, "verb name")
        if source is not None:
            source = _str(source, "a verb's source", self.sizes.max_value)
        if not isinstance(commands, list) or not all(isinstance(c, str) for c in commands):
            raise InvalidArgument("a verb's commands are a list of patterns, each a str")
        editing.check_value(commands, self.sizes.max_value, "a verb's commands")
        try:
            if source is None:
                editing.override_verb(self.db, frame.meta["perms"], oid, name, commands)
            else:
                editing.add_verb(self.db, frame.meta["perms"], oid, name, source, commands)
        except ValueError as e:
            raise InvalidValue(str(e)) from None

    def _verb_info(self, frame: Frame, oid: Any, name: Any) -> dict:
        """Return ``{"owner", "perms", "definer", "inherits", "commands_from"}`` for ``oid:name``."""
        db, perms = self.db, frame.meta["perms"]
        oid, name = _oid(oid), self._name(name, "verb name")
        definer, record = db.find_verb(oid, name)
        if not (permissions.can_read_verb(db, perms, record) or permissions.can_execute(db, perms, record)):
            raise PermissionDenied(f"#{definer}.{name} is hidden from #{perms}")
        inherits = record.get("commands", ()) is None
        source = commands_of(db, definer, name)[1] if inherits else None
        return {
            "owner": objref(record["owner"]),
            "perms": record["perms"],
            "definer": objref(definer),
            "inherits": inherits,
            "commands_from": _ref(source),
        }

    def _delete_verb(self, frame: Frame, oid: Any, name: Any) -> None:
        """Delete verb ``name`` defined directly on ``oid`` via ``editing.delete_verb``."""
        oid, name = _oid(oid), self._name(name, "verb name")
        editing.delete_verb(self.db, frame.meta["perms"], oid, name)

    def _set_verb_perms(self, frame: Frame, oid: Any, name: Any, perms: Any) -> None:
        """Update the ``rx`` permission flags of verb ``name`` defined directly on ``oid``."""
        oid, name = _oid(oid), self._name(name, "verb name")
        perms = _str(perms, "perms", self.sizes.max_name)
        try:
            editing.set_verb_perms(self.db, frame.meta["perms"], oid, name, perms)
        except ValueError as e:
            raise InvalidValue(str(e)) from None
