"""Host-function dispatch, frame startup, properties, notifications, and movement."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Generator, Iterator
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    FAILURE,
    Frame,
    HostError,
    Task,
    is_objref,
    is_text,
    objref,
)
from moot.runtime.prelude import (
    builtin_hint,
    one_line,
    with_hint,
)
from moot.runtime.values import TEXT_KEY, WORDS
from moot.world import editing, events, names, permissions
from moot.world.errors import (
    InvalidArgument,
    InvalidObject,
    InvalidValue,
    PermissionDenied,
    PropertyNotFound,
    RecursiveMove,
    VerbNotFound,
)
from moot.world.server.text import (
    _cut_told,
    _gen,
    _plain,
    _texts_in,
    _then,
)
from moot.world.server.types import (
    CARD,
    CARD_KEY,
    CARD_KINDS,
    CUT,
    DESCRIPTION_MOST,
    ENTRIES_MOST,
    ENTRY_MOST,
    EVAL_META,
    EXITS_HOOK,
    KIND,
    LINE_MOST,
    LOCATION_EVENT,
    NAME_HOOK,
    OWNER,
    PARTS,
    PLACE_NAME_MOST,
    PLAYER_KIND,
    REQUEST_PERMS,
    ROOM_TEXT,
    SET_PLAYER,
    STATUS,
    SYS,
    THING_KIND,
    WORLD_EVENTS,
    _carry_depth,
    _contents,
    _oid,
    _passes,
    _ref,
    _ref_id,
    _repr,
    _short,
    _str,
)

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class HostOpsMixin(_Base):
    # -- Host: starting frames ---------------------------------------------

    def _start(
        self,
        task: Task,
        this: int,
        verb: str,
        args: list,
        kwargs: dict,
        *,
        caller: int,
        caller_perms: int,
        argstr: str = "",
        start: int | None = None,
        meta: dict | None = None,
        player: int | None = None,
    ) -> Frame:
        definer, vdef = permissions.find_executable(self.db, caller_perms, this, verb, start=start)
        return self.runtime.start_frame(
            task,
            self,
            this=this,
            verb=verb,
            source=vdef["code"],
            caller=caller,
            args=args,
            kwargs=kwargs,
            argstr=argstr,
            meta={**(meta or {}), "perms": vdef["owner"], "caller_perms": caller_perms, "definer": definer},
            label=f"#{definer}.{verb}",
            player=player,
        )

    def start_verb(self, task: Task, frame: Frame, oid: Any, verb: Any, args: list, kwargs: dict) -> Frame:
        # Honor `_calling_as` when a host call invokes `get_display_name` on behalf of a specific player.
        named_to, self._calling_as = self._calling_as, None
        verb = _str(verb, "verb name", self.sizes.max_name)
        if frame.host_call is None:  # Verb-initiated call (not a server-dispatched event handler).
            self._check_handler_args(frame.meta["perms"], verb, args, kwargs)
        callee = self._start(
            task,
            _oid(oid),
            verb,
            args,
            kwargs,
            caller=frame.this,
            caller_perms=frame.meta["perms"],
            player=_passes(frame) if named_to is None or frame.host_call is None else named_to,
        )
        return _carry_depth(frame, callee)

    def start_inherited(self, task: Task, frame: Frame, args: list, kwargs: dict) -> Frame:
        if EVAL_META in frame.meta:
            raise VerbNotFound("code evaluated at the console overrides nothing: it has nothing to inherit")
        definer = frame.meta["definer"]
        parent = self.db.obj(definer)["parent"]
        if parent is None:
            raise VerbNotFound(f"#{definer}.{frame.verb} overrides nothing")
        self._check_handler_args(frame.meta["perms"], frame.verb, args, kwargs)
        # Preserve `caller` across inherited() so `caller == player` command guards hold through overrides,
        # while `caller_perms` reflects the overriding frame.
        callee = self._start(
            task,
            frame.this,
            frame.verb,
            args,
            kwargs,
            caller=frame.caller,
            caller_perms=frame.meta["perms"],
            start=parent,
            player=_passes(frame),
        )
        # Preserve the original requester's perms across chained overrides for setter permission checks.
        callee.meta[REQUEST_PERMS] = frame.meta.get(REQUEST_PERMS, frame.meta["caller_perms"])
        return _carry_depth(frame, callee)

    def _check_handler_args(self, perms: int, verb: str, args: list, kwargs: dict) -> None:
        """Block non-wizard verbs from forging server-only events (``move``, ``create``) to handlers.

        Forwarding an event dict currently being delivered in ``self._handling`` is still permitted.
        """
        if not verb.startswith(events.HANDLER_PREFIXES) or self.db.is_wizard(perms):
            return
        for value in [*args, *kwargs.values()]:
            name = events.wire_name(value)
            if name in events.SERVER_EVENTS and not any(h.wire == value for h in self._handling):
                raise PermissionDenied(
                    f"only the server delivers {name!r} events to a handler such as {verb}"
                )

    def output(self, task: Task, frame: Frame, text: str) -> None:
        # Route print() to the player only if perms allow notifying them; otherwise send to the verb owner.
        # Truncate lines exceeding max_notify because print() cannot raise a size error.
        perms, limit = frame.meta["perms"], self.sizes.max_notify
        to = frame.player if permissions.allowed(self.db, perms, frame.player) else perms
        for line in text.removesuffix("\n").split("\n"):
            self.notify_raw(to, line if len(line) <= limit else line[:limit] + CUT)

    # -- Host: host functions ----------------------------------------------

    def call(self, fn: str, frame: Frame, args: list) -> Any:
        """Dispatch sandbox host call ``fn`` and charge its wall-clock time to the active task."""
        handler = self._calls.get(fn)
        if handler is None:  # Unknown identifier invoked as a builtin in Monty.
            raise HostError("NameError", f"name {fn!r} is not defined")
        takes = self._arity[fn]
        if len(args) != takes:
            raise InvalidArgument(f"{fn}() takes {takes} arguments ({len(args)} given)")
        start = time.perf_counter()
        try:
            result = handler(frame, *args)
        finally:
            self._charge(start)
        return self._timed(result) if isinstance(result, Generator) else result

    def _charge(self, start: float) -> None:
        """Add elapsed wall time since ``start`` to the current task's execution budget."""
        if self._task is not None:
            self._task.spent += time.perf_counter() - start

    def _timed(self, gen: Generator[Any, Any, Any]) -> Generator[Any, Any, Any]:
        """Wrap generator ``gen`` so host time spent between yielded sub-verb calls charges the task."""
        step: Callable[[Any], Any] = gen.send
        value: Any = None
        while True:
            start = time.perf_counter()
            try:
                request = step(value)
            except StopIteration as stop:
                return stop.value
            finally:
                self._charge(start)
            try:
                step, value = gen.send, (yield request)
            except GeneratorExit:
                gen.close()
                raise
            except BaseException as e:  # Forward exceptions raised by yielded verb calls into `gen`.
                step, value = gen.throw, e

    def _name(self, v: Any, what: str = "name") -> str:
        return _str(v, what, self.sizes.max_name)

    def _getprop(self, frame: Frame, oid: Any, name: Any) -> Any:
        oid, name = _oid(oid), self._name(name)
        try:
            return permissions.read_property(self.db, frame.meta["perms"], oid, name)
        except PropertyNotFound as e:
            hint = builtin_hint(name, oid)  # e.g. hint `owner(t)` when accessing missing `t.owner`.
            if hint is None:
                raise
            raise PropertyNotFound(with_hint(e.message, hint)) from None

    def _setprop(self, frame: Frame, oid: Any, name: Any, value: Any) -> None:
        oid, name = _oid(oid), self._name(name)
        value = editing.check_value(value, self.sizes.max_value, f"#{oid}.{name}")
        try:
            permissions.write_property(self.db, frame.meta["perms"], oid, name, value)
        except PropertyNotFound as e:
            # Properties must be declared before assignment; hint @property and the Objects pane.
            where = f"#{oid}.{name}"
            raise PropertyNotFound(
                f"{e.message}. Add it with @property {where}, or with Add property in the objects pane."
            ) from None
        except names.NameClash as e:
            # Convert player name clashes into a rich Text Failure so `@name` displays the clashing player.
            self._refuse_text(*self._told_parts(e.parts))
        if name == events.SUBSCRIPTIONS:
            self._subscription_index().changed()

    def _notify(self, frame: Frame, oid: Any, text: Any) -> None | Generator[Any, Any, Any]:
        """Deliver ``text`` (a ``str`` or ``Text``) to ``oid``, enforcing permissions and ``max_notify``."""
        oid, perms = _oid(oid), frame.meta["perms"]
        parts: list | None = None
        plain_text = ""
        if is_text(text):
            parts = self._text_in(text, "notify()'s text")
        else:
            plain_text = _repr(text) if isinstance(text, dict) else _str(text, "text")
        self.db.obj(oid)
        if not permissions.allowed(self.db, perms, oid):
            raise PermissionDenied(f"#{perms} may not notify #{oid}")
        if parts is not None:
            return _then(self._told_text(oid, parts), lambda told: self._notified(oid, *told))
        self._notified(oid, None, plain_text)
        return None

    def _notified(self, oid: int, parts: list | None, text: str) -> None:
        """Enforce ``Sizes.max_notify`` on resolved ``text`` and queue it for ``oid``."""
        if len(text) > self.sizes.max_notify:
            limit = self.sizes.max_notify
            raise InvalidValue(f"notify() sends at most {limit} characters at once, not {len(text)}")
        self.notify_raw(oid, text, origin=None if parts is None else {PARTS: parts})

    def _checked_event(self, perms: int, event: Any, to: str) -> dict:
        """Validate a wizard-emitted client/room event dict, blocking server-reserved types and kinds.

        Events containing a ``Text`` value allow ``Sizes.max_value`` because the server truncates
        resolved text before delivery; plain events are capped at ``Sizes.max_event``.
        """
        if not self.db.is_wizard(perms):
            raise PermissionDenied(f"#{perms} may not send events to {to}: only a wizard's verb may")
        if not isinstance(event, dict):
            raise InvalidArgument(f"an event is a dict, not {type(event).__name__}")
        kind = _str(event.get("type"), "an event's type", self.sizes.max_name)
        if not kind or kind in WORLD_EVENTS:
            raise InvalidValue(f"an event's type cannot be {kind!r}, which the world uses")
        if kind == "text" and event.get(KIND) in CARD_KINDS:  # Inbox cards are server-only.
            raise InvalidValue(f"a text event's kind cannot be {event[KIND]!r}, which the world uses")
        if kind == "text" and CARD_KEY in event:
            raise InvalidValue(f"a text event cannot have a {CARD_KEY!r}, which the world alone sends")
        most = self.sizes.max_value if _texts_in(event) else self.sizes.max_event
        editing.check_value(event, most, "an event")
        return event

    def _notify_event(self, frame: Frame, oid: Any, event: Any) -> None | Generator:
        """Send structured ``event`` to ``oid``'s client (wizard-only), resolving any embedded ``Text``."""
        oid = _oid(oid)
        self.db.obj(oid)
        return self._event_for(oid, self._checked_event(frame.meta["perms"], event, "a client"))

    def _notify_room_event(self, frame: Frame, room: Any, event: Any) -> None | Generator:
        """Send structured ``event`` to online players in ``room`` (wizard-only), resolving ``Text``."""
        room = _oid(room)
        self.db.obj(room)
        event = self._checked_event(frame.meta["perms"], event, "a room")
        here = [
            p for p in sorted(set(self.online())) if self.db.valid(p) and events.location(self.db, p) == room
        ]
        if not _texts_in(event):
            for player in here:
                self.notify_event(player, event)
            return None
        return self._events_for(here, event)

    def _events_for(self, players: list[int], event: dict) -> Generator:
        """Deliver ``event`` to each player in ``players``, resolving embedded ``Text`` for each recipient."""
        for player in players:
            yield from _gen(self._event_for(player, event))

    def _event_for(self, player: int, event: dict) -> None | Generator:
        """Deliver validated ``event`` to ``player``, rendering any embedded ``Text`` fields first."""
        # Embedded Text parts were already validated by `_checked_event` via `editing.check_value`.
        kind = event.get("type")
        if kind == "text" and is_text(event.get("text")):
            parts = event["text"][TEXT_KEY]
            return _then(self._told_text(player, parts), lambda told: self._text_event(player, event, *told))
        if kind == CARD and is_text(event.get("description")):
            parts = event["description"][TEXT_KEY]
            return _then(
                self._told_text(player, parts), lambda told: self._card_event(player, event, told[1])
            )
        self.notify_event(player, event)
        return None

    def _text_event(self, player: int, event: dict, parts: list, words: str) -> None:
        """Finalize and send a ``Text`` ``text`` event to ``player``, truncating and tagging room cards."""
        if len(words) > LINE_MOST:
            parts = _cut_told(parts)
            words = _plain(parts)
        if event.get(KIND) == ROOM_TEXT:
            parts = self._with_status(parts, owners=True)
        self.notify_event(player, {**event, "text": words}, parts=parts)

    def _with_status(self, parts: list, *, owners: bool = False) -> list:
        """Annotate non-link player parts with ``status`` and (if ``owners``) things with ``owner``."""
        db, out = self.db, []
        for part in parts:
            if isinstance(part, dict) and WORDS not in part:
                kind = part.get("kind")
                if kind == PLAYER_KIND:
                    part = {**part, STATUS: self.status(part["id"])}
                elif owners and kind == THING_KIND and db.valid(part["id"]):
                    owner = db.owner(part["id"])
                    part = {**part, OWNER: {"id": owner, "name": self._name_written(owner)}}
            out.append(part)
        return out

    def _card_event(self, player: int, event: dict, words: str) -> None:
        """Send a legacy ``room`` event with ``words`` truncated to ``DESCRIPTION_MOST``."""
        self.notify_event(player, {**event, "description": _short(words, DESCRIPTION_MOST)})

    # -- location events and exit discovery ----------------------------------

    def _notify_location(self, frame: Frame, oid: Any) -> Generator:
        """Send updated ``location`` events to ``oid`` (if present) and all present players inside ``oid``.

        Callable by wizard verbs (e.g. when room exits change) or by a player's own verb targeting
        themselves (used by ``LOCATE``).
        """
        oid, perms = _oid(oid), frame.meta["perms"]
        self.db.obj(oid)
        if not (self.db.is_wizard(perms) or perms == oid):
            raise PermissionDenied(f"#{perms} may not tell #{oid} where anyone is: only a wizard's verb may")
        here = [p for p in events.contents(self.db, oid) if events.location(self.db, p) == oid]
        yield from self._located([p for p in dict.fromkeys([oid, *here]) if self._present(p)])

    def _present(self, oid: int) -> bool:
        """Return True if ``oid`` is valid and currently connected or within disconnect grace."""
        return self.db.valid(oid) and self.presence(oid) is not None

    def _located(self, players: list[int], hooks: bool = True) -> Generator:
        """Build and send deduplicated ``location`` events to each player in ``players``.

        Each event carries ``id``, ``name``, ``exits``, and other ``players`` in the room, truncated
        to ``PLACE_NAME_MOST``, ``ENTRY_MOST``, and ``ENTRIES_MOST``. When ``hooks=False``, skips
        display hooks and uses stored names and obvious exits. Skips sending if identical to the
        player's cached ``_where`` event.
        """
        db = self.db
        places: dict[int | None, list[int]] = {}
        for player in players:
            places.setdefault(events.location(db, player), []).append(player)
        for place, here in places.items():
            if place is None:
                shown, ways, people = "", [], []
            else:
                shown = (yield from self._shown_as(place)) if hooks else db.name(place)
                found = (yield from self._ways_out(place)) if hooks else self._obvious_exits(place)
                ways = [
                    {"direction": _short(w["direction"], ENTRY_MOST), "id": _ref_id(w["exit"])} for w in found
                ]
                people = []
                for other in events.contents(db, place):
                    if db.valid(other) and events.location(db, other) == place and self.is_player(other):
                        called = (yield from self._shown_as(other)) if hooks else db.name(other)
                        people.append(
                            {"id": other, "name": _short(called, ENTRY_MOST), "status": self.status(other)}
                        )
            for player in here:
                event = {
                    "type": LOCATION_EVENT,
                    "id": place,
                    "name": _short(shown, PLACE_NAME_MOST),
                    "exits": ways[:ENTRIES_MOST],
                    "players": [p for p in people if p["id"] != player][:ENTRIES_MOST],
                }
                if self._where.get(player) != event:
                    self._where[player] = event
                    self.notify_event(player, event)

    def _shown_as(self, oid: int) -> Generator[Any, Any, str]:
        """Resolve ``oid``'s display name for location events without updating ``_shown`` caches."""
        if not self._names_itself(oid):
            return self.db.name(oid)
        try:
            shown = yield ("call", oid, NAME_HOOK, [], {})
        except HostError as e:
            if e.exc_type == FAILURE:  # Propagate fail() vetoes to the caller.
                raise
            return self.db.name(oid)
        return one_line(shown) if isinstance(shown, str) else self.db.name(oid)

    def _exits_of(self, frame: Frame, oid: Any) -> list[dict] | Generator[Any, Any, list[dict]]:
        """Return displayed exits of ``oid`` as ``[{"direction", "exit"}]`` (backs ``exits_of()``)."""
        oid = _oid(oid)
        self.db.obj(oid)
        return self._listed_exits(oid) if self._lists_exits(oid) else self._obvious_exits(oid)

    def _ways_out(self, oid: int) -> Generator[Any, Any, list[dict]]:
        """Generator wrapper around ``_listed_exits`` / ``_obvious_exits`` for ``yield from``."""
        if self._lists_exits(oid):
            return (yield from self._listed_exits(oid))
        return self._obvious_exits(oid)

    def _lists_exits(self, oid: int) -> bool:
        """Return True if ``oid`` defines a custom ``get_display_exits`` hook below ``sys.room``."""
        db = self.db
        try:
            definer, _record = db.find_verb(oid, EXITS_HOOK)
        except (VerbNotFound, InvalidObject):
            return False
        generic = _ref_id(db.get_value(SYS, "room")) if db.valid(SYS) else None
        return definer != generic

    def _listed_exits(self, oid: int) -> Generator[Any, Any, list[dict]]:
        """Invoke ``oid.get_display_exits()`` and validate its result, falling back to obvious exits."""
        try:
            given = yield ("call", oid, EXITS_HOOK, [], {})
        except HostError as e:
            if e.exc_type == FAILURE:
                raise
            return self._obvious_exits(oid)
        ways = self._checked_exits(given)
        return self._obvious_exits(oid) if ways is None else ways

    def _checked_exits(self, given: Any) -> list[dict] | None:
        """Normalize a ``get_display_exits()`` return value into ``[{"direction", "exit"}]``, else ``None``.

        Accepts exit object refs (with a ``direction`` property; recycled exits are skipped) or
        dicts with a non-blank ``direction`` string.
        """
        db = self.db
        if not isinstance(given, list):
            return None
        out = []
        for entry in given:
            if is_objref(entry):
                way = entry["__obj__"]
                if not db.valid(way):
                    continue
                if not editing.has_prop(db, way, "direction"):
                    return None
                out.append(self._way(way))
            elif (
                isinstance(entry, dict)
                and isinstance(entry.get("direction"), str)
                and entry["direction"].strip()
            ):
                out.append({"direction": one_line(entry["direction"]), "exit": None})
            else:
                return None
        return out

    def _obvious_exits(self, oid: int) -> list[dict]:
        """Return valid exits from ``oid.exits`` whose ``obvious`` property is not ``False``."""
        db = self.db
        listed = db.get_value(oid, "exits")
        out = []
        for ref in listed if isinstance(listed, list) else []:
            way = _ref_id(ref)
            if way is not None and db.valid(way) and db.get_value(way, "obvious", True) is not False:
                out.append(self._way(way))
        return out

    def _way(self, way: int) -> dict:
        """Format exit object ``way`` as ``{"direction": str, "exit": objref}``."""
        direction = self.db.get_value(way, "direction")
        return {"direction": one_line(direction) if isinstance(direction, str) else "", "exit": objref(way)}

    def _create(self, frame: Frame, parent: Any, owner: Any, location: Any) -> Iterator:
        """Create a child of ``parent`` owned by ``owner`` (default: frame perms), optionally at ``location``.

        Checks parent fertility, owner permissions, placement rules, core locks, and object quota.
        If placing into an unowned location, queries its ``before_move`` handlers first via
        ``_ask_place`` and unmakes the object on veto. Then emits ``on_create`` and places the
        object directly (without a move event) unless ``on_create`` already set its location.
        """
        db, perms = self.db, frame.meta["perms"]
        if parent is None:
            if not db.is_wizard(perms):  # Only wizards may create parentless root objects.
                raise PermissionDenied(f"#{perms} may not create an object with no parent: only a wizard may")
        else:
            parent = _oid(parent)
            db.obj(parent)
            if not permissions.can_create_child(db, perms, parent):
                raise PermissionDenied(f"#{perms} may not create children of #{parent}, which is not fertile")
        if owner is None:
            owner = perms
        else:
            owner = _oid(owner)
            db.obj(owner)
            if not permissions.allowed(db, perms, owner):
                raise PermissionDenied(f"#{perms} may not create an object for #{owner}")
        if location is not None:
            location = _oid(location)
            db.obj(location)
            if parent is None or not editing.has_prop(db, parent, "location"):
                made = "an object with no parent" if parent is None else f"what is made from #{parent}"
                raise InvalidValue(f"{made} has no location: make it with none")
            if not editing.has_prop(db, location, "contents"):
                raise InvalidValue(f"#{location} has no contents, so nothing can be made in it")
            if not self._may_place(perms, location):
                raise PermissionDenied(f"#{perms} may not make an object in #{location}")
            db.check_unlocked([location])  # Verify target container is unlocked before allocating.
        self.check_object_quota(owner)
        # Ask an unowned destination's `before_move` handlers so locked rooms can reject new creations.
        ask = location is not None and not permissions.allowed(db, perms, db.owner(location))
        with self._emitting(frame):
            new = db.create(parent, owner=owner)
            if ask and location is not None:
                yield from self._ask_place(frame, new, location)
            self.quota_changed(owner)
            self._subscription_index().created(new)
            event = events.Event("create", frame.this, new, {"parent": _ref(parent)})
            yield from self._deliver(frame, event, "on")
        # Skip initial placement if `on_create` already moved or recycled `new`.
        born = location is not None and db.valid(new) and "location" not in db.objects[new]["props"]
        if (
            born
            and location is not None
            and db.valid(location)
            and editing.has_prop(db, location, "contents")
        ):
            self._check_move(new, location)  # Guard against `on_create` creating a containment cycle.
            self._relocate(perms, new, location)
        return objref(new)

    def _ask_place(self, frame: Frame, new: int, place: int) -> Iterator:
        """Run ``before_move`` on ``place`` and its contents before ``new`` finishes creation.

        Unmakes ``new`` via ``_unmake`` if any handler vetoes or the task aborts before completing.
        """
        db = self.db
        data = {"source": None, "destination": objref(place)}
        event = events.Event("move", frame.this, new, data, (place,))
        made = False
        try:
            yield from self._deliver(frame, event, "before", only=[place, *events.contents(db, place)])
            made = True
        finally:
            if not made:
                self._unmake(new)

    def _unmake(self, new: int) -> None:
        """Silently recycle a rejected newborn object unless a handler already created children from it."""
        db = self.db
        if db.valid(new) and not db.children(new):
            with contextlib.suppress(HostError):
                editing.recycle(db, db.owner(new), new)

    def _may_place(self, perms: int, location: int) -> bool:
        """Return True if ``perms`` may create objects directly inside ``location``."""
        db = self.db
        return (
            permissions.allowed(db, perms, db.owner(location))
            or location == perms
            or location == events.location(db, perms)
        )

    def _move(self, frame: Frame, what: Any, where: Any) -> Iterator:
        db, perms = self.db, frame.meta["perms"]
        what = _oid(what)
        db.obj(what)
        if where is not None:
            where = _oid(where)
            db.obj(where)
        if not permissions.allowed(db, perms, db.owner(what)):
            raise PermissionDenied(f"#{perms} may not move #{what}")
        if not editing.has_prop(db, what, "location"):
            raise InvalidValue(f"#{what} has no location, so it cannot be moved")
        if where is not None and not editing.has_prop(db, where, "contents"):
            raise InvalidValue(f"#{where} has no contents, so nothing can be moved into it")
        self._check_move(what, where)
        with self._emitting(frame):
            # Before relocating, `what` is at `source`, so pass `where` as the extra place;
            # afterwards, pass `source`.
            source = _ref_id(db.get_value(what, "location"))
            data = {"source": _ref(source), "destination": _ref(where)}
            event = events.Event("move", frame.this, what, data, (where,))
            yield from self._deliver(
                frame, event, "before", leaving=self._leaving(frame, what, source, where)
            )
            self._check_move(what, where)  # Re-check containment/locks in case before_move mutated state.
            source = self._relocate(perms, what, where)
            if self._present(what):  # Push fresh location event before on_move handlers run.
                yield from self._located([what])
            data = {"source": _ref(source), "destination": _ref(where)}
            yield from self._deliver(frame, events.Event("move", frame.this, what, data, (source,)), "on")

    def _leaving(
        self, frame: Frame, what: int, source: int | None, where: int | None
    ) -> tuple[set[int], int | None] | None:
        """Compute ``(skipped_recipients, exit_oid)`` for ``before_move`` veto exemptions.

        Prevents rooms or dropped objects from trapping departing players or blocking ``@eject``:
        - When an item is sent back to its owner/nowhere (``_sent_back``), only ``where`` may veto.
        - When a player moves themselves (or is ejected via ``set_player``), skips ``source`` and
          its contents (and ``what`` if moved by another's task) and consults the traversed exit
          (``frame.this``) instead.
        Returns ``None`` for normal moves, which consult all in-scope recipients.
        """
        task, db = self._task, self.db
        if task is None:
            return None
        if self._sent_back(frame, what, source, where):
            spared = {what, *(events.contents(db, where) if where is not None else ())}
            if source is not None and db.valid(source):
                spared |= {source, *events.contents(db, source)}
            return spared - {where}, None
        if what != _passes(frame) or source is None or not db.valid(source):
            return None
        spared = {source, *events.contents(db, source)} - {what, where}
        if what != task.player:  # Ejected in someone else's task; prevent target from vetoing removal.
            spared.add(what)
        way = frame.this
        return spared, way if way != what and way != source and self._made_from(way, "exit") else None

    def _sent_back(self, frame: Frame, what: int, source: int | None, where: int | None) -> bool:
        """Return True if ``frame`` is returning an unwanted object (e.g. ``@eject``) to its owner or nowhere.

        True either when a wizard frame used ``set_player(owner)`` in another player's task to move
        ``owner``'s item into ``owner`` or ``None``, or when a wizard-privileged room verb moves a
        non-player-owned item from itself to ``None``.
        """
        db = self.db
        named = frame.meta.get(SET_PLAYER)
        if named is not None:  # Moving `named` itself is handled as a player move in `_leaving`.
            task = self._task
            return (
                where in (named, None)
                and what != named
                and task is not None
                and named != task.player
                and db.owner(what) == named
            )
        if where is not None or source is None or frame.this != source:
            return False
        # Players own themselves, so checking `not is_player(owner)` also guarantees `what` is not a player.
        return (
            db.is_wizard(frame.meta["perms"])
            and self._made_from(source, "room")
            and not self.is_player(db.owner(what))
        )

    def _check_move(self, what: int, where: int | None) -> None:
        """Reject containment cycles and core-locked objects involved in moving ``what`` to ``where``."""
        db = self.db
        loc, seen = where, set()
        while loc is not None and loc not in seen and db.valid(loc):
            if loc == what:
                raise RecursiveMove(f"#{what} cannot be moved into #{where}, which is inside it")
            seen.add(loc)
            loc = _ref_id(db.get_value(loc, "location"))
        db.check_unlocked([what, editing.holder(db, what), where])

    def _relocate(self, perms: int, what: int, where: int | None) -> int | None:
        """Update ``contents`` and ``location`` to move ``what`` into ``where``; return the old location."""
        db = self.db
        ref = objref(what)
        old = _ref_id(db.get_value(what, "location"))
        if old is not None and db.valid(old) and editing.has_prop(db, old, "contents"):
            contents = [c for c in _contents(db.get_value(old, "contents")) if c != ref]
            db.set_value(old, "contents", contents)
        if where is not None:
            contents = [c for c in _contents(db.get_value(where, "contents")) if c != ref]
            db.set_value(where, "contents", [*contents, ref])
        db.set_value(what, "location", None if where is None else objref(where))
        return old

    def _parent(self, frame: Frame, oid: Any) -> dict | None:
        parent = self.db.obj(_oid(oid))["parent"]
        return None if parent is None else objref(parent)

    def _isa(self, frame: Frame, oid: Any, ancestor: Any) -> bool:
        """Return True if both objects are valid and ``oid`` equals or descends from ``ancestor``."""
        oid, ancestor = _oid(oid), _oid(ancestor)
        db = self.db
        return db.valid(oid) and db.valid(ancestor) and ancestor in db.ancestors(oid)
