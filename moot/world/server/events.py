"""Event emission, subscription indexing, delivery, and handler vetoes."""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    FAILURE,
    Frame,
    HostError,
    is_text,
    objref,
)
from moot.runtime.engine import trace_report
from moot.runtime.host import VerbError
from moot.world import editing, events, permissions
from moot.world.errors import (
    InvalidArgument,
    InvalidValue,
    PermissionDenied,
)
from moot.world.server.text import (
    _then,
)
from moot.world.server.types import (
    EVAL_META,
    REQUEST_PERMS,
    ROOT_BEFORE_MOVE,
    _author,
    _Handling,
    _origin,
    _ref_id,
    _repr,
    _str,
)

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class EventsMixin(_Base):
    def _fail(self, frame: Frame, message: Any) -> None | Generator:
        """Raise ``Failure`` in the calling verb.

        If ``message`` is a ``Text``, render it for the task's player so the resulting error event
        preserves object links (capped at ``Sizes.max_notify`` characters).
        """
        if is_text(message):
            parts = self._text_in(message, "fail()'s message")
            player = frame.player if self._task is None else self._task.player
            return _then(self._told_text(player, parts), lambda told: self._refuse_text(*told))
        if isinstance(message, dict):
            message = _repr(message)  # Match the prelude's str() formatting for dicts.
        self._refuse(_str(message, "fail()'s message", self.sizes.max_notify))
        return None

    def _refuse_text(self, parts: list, words: str) -> None:
        """Raise ``Failure`` for a rendered ``Text``, caching its parts for the task's error event."""
        if len(words) > self.sizes.max_notify:
            limit = self.sizes.max_notify
            raise InvalidValue(
                f"fail()'s message is {len(words)} characters long, and may be {limit} at most"
            )
        self._failed[words] = parts
        self._refuse(words)

    def _refuse(self, message: str) -> None:
        """Raise ``message`` as a ``Failure`` and record a veto if running inside an event handler."""
        # A handler's fail() vetoes the event even if the Failure is caught later.
        if self._handling:
            innermost = self._handling[-1]
            if not innermost.in_scope:
                raise PermissionDenied(f"fail() cannot veto an event heard by subscription: {message}")
            innermost.vetoed = message
            if any(not h.in_scope for h in self._handling):  # Inside a subscriber's handler (see _deliver).
                raise PermissionDenied(message)
        raise HostError(FAILURE, message)

    # -- events --------------------------------------------------------------

    def _emit(self, frame: Frame, name: Any, data: Any) -> Iterator:
        db, perms = self.db, frame.meta["perms"]
        name = events.check_name(self._name(name, "an event name"))
        if name in events.SERVER_EVENTS and not db.is_wizard(perms):
            raise PermissionDenied(f"only the server emits {name!r} events")
        if not isinstance(data, dict):
            raise InvalidArgument(f"event data must be a dict, not {type(data).__name__}")
        editing.check_value(data, self.sizes.max_event, "an event's data")
        data = dict(data)
        subject = _ref_id(data.pop("subject", objref(frame.this)))
        if subject is None:
            raise InvalidArgument("an event's subject must be an object")
        db.obj(subject)
        if subject != frame.this and not permissions.allowed(db, perms, db.owner(subject)):
            raise PermissionDenied(f"#{perms} may not emit an event about #{subject}, which is not theirs")
        event = events.Event(name, frame.this, subject, events.check_data(data))
        with self._emitting(frame):
            yield from self._deliver(frame, event, "before")
            yield from self._deliver(frame, event, "on")

    def _subscribe(self, frame: Frame, name: Any) -> None:
        name, limit = events.check_name(self._name(name, "an event name")), self.sizes.max_subscriptions
        current = events.subscriptions(self.db, frame.this)
        if name not in current and len(current) >= limit:
            raise InvalidValue(f"#{frame.this} subscribes to {len(current)} events already, the most allowed")
        if events.set_subscription(self.db, frame.meta["perms"], frame.this, name, True):
            self._subscription_index().changed()

    def _unsubscribe(self, frame: Frame, name: Any) -> None:
        name = events.check_name(self._name(name, "an event name"))
        if events.set_subscription(self.db, frame.meta["perms"], frame.this, name, False):
            self._subscription_index().changed()

    @contextmanager
    def _emitting(self, frame: Frame) -> Iterator[None]:
        """Track nested event emission depth for ``frame`` and reject nesting past ``MAX_DEPTH``."""
        outer = frame.meta.get(events.DEPTH, 0)
        if outer >= events.MAX_DEPTH:
            raise events.EventsTooDeep(f"events nested more than {events.MAX_DEPTH} deep")
        frame.meta[events.DEPTH] = outer + 1  # Frame is paused during its host call; only callees read this.
        try:
            yield
        finally:
            if outer:
                frame.meta[events.DEPTH] = outer
            else:
                del frame.meta[events.DEPTH]

    def _deliver(
        self,
        frame: Frame,
        event: events.Event,
        phase: str,
        only: list[int] | None = None,
        leaving: tuple[set[int], int | None] | None = None,
    ) -> Iterator:
        """Invoke ``phase`` handlers on recipients of ``event`` as verb calls from ``frame``.

        When ``only`` is given, deliver solely to those in-scope objects (no subscribers), as used by
        ``create()`` placement checks. When ``leaving`` is given for a player's own move, exclude the
        origin room and its contents and instead include the exit in scope right after the subject.

        Only in-scope recipients (subject, rooms, and their contents) may veto via ``fail()``. The
        veto is recorded in ``_refuse`` when ``fail()`` runs, so it takes effect even if caught by
        the handler or caller; an uncaught ``Failure`` raised by an in-scope handler also vetoes.
        Inside a subscriber's handler, ``fail()`` raises ``PermissionError`` instead (reported to the
        handler's owner if uncaught), and any veto on a nested change aborts only that change with
        ``PermissionError``.
        """
        wire = event.wire()
        if only is None:
            in_scope = len(events.recipients(self.db, event))  # In-scope objects precede subscribers.
            hearers = events.recipients(self.db, event, self._subscribers(event))
            if leaving is not None:
                spared, way = leaving
                in_scope = sum(1 for oid in hearers[:in_scope] if oid not in spared)
                hearers = [oid for oid in hearers if oid not in spared]
                if way is not None and way not in hearers:
                    hearers.insert(1 if hearers[:1] == [event.subject] else 0, way)
                    in_scope += 1
        else:
            in_scope, hearers = len(only), [oid for oid in only if self.db.valid(oid)]
        arriving = _ref_id(event.data.get("destination")) if event.name == "move" else None
        for i, oid in enumerate(hearers):
            found = events.handler(self.db, oid, phase, event.name)
            if found is None:
                continue
            verb, definer, record = found
            # The root's before_move only guards incoming moves, so skip it for non-destination
            # objects to avoid redundant calls on every plain object in both rooms.
            if verb == ROOT_BEFORE_MOVE and oid != arriving and self.db.obj(definer)["parent"] is None:
                continue
            handling = _Handling(i < in_scope, wire)
            self._handling.append(handling)
            try:
                yield ("call", oid, verb, [wire], {})
            except HostError as e:
                if e.exc_type == FAILURE and handling.in_scope and handling.vetoed is None:
                    handling.vetoed = e.message  # Uncaught Failure from an in-scope handler counts as a veto.
                if handling.vetoed is None:
                    if isinstance(e, VerbError) and e.frame is not None:
                        author, origin = self._answerable(e.frame, e.trace), _origin(e.frame, e.line)
                    else:  # Handler could not be invoked.
                        author, origin = record["owner"], {"object": definer, "verb": verb, "line": None}
                    self._report(author, f"#{definer}.{verb}", event, e, origin)
            finally:
                self._handling.pop()
            if handling.vetoed is not None:
                if any(not h.in_scope for h in self._handling):  # Nested inside a subscriber's handler.
                    raise PermissionDenied(handling.vetoed)
                raise HostError(FAILURE, handling.vetoed)

    def _report(
        self, owner: int, label: str, event: events.Event, error: HostError, origin: dict | None
    ) -> None:
        """Notify ``owner`` why a handler failed, with a filtered traceback or call error.

        ``owner`` is the responsible author chosen by ``_answerable`` (usually the failing verb's
        owner, or the nearest non-wizard caller when a wizard verb fails).
        """
        if isinstance(error, VerbError):
            text = self._traceback(owner, error.traceback, error.trace)
        else:
            text = f"{error.exc_type}: {error.message}"
        heading = f"{label} failed handling a {event.name!r} event from #{event.actor}:"
        self.notify_raw(owner, f"{heading}\n{text}", "error", origin)

    def _answerable(self, died: Frame, trace: list[tuple[Frame, str]] | None) -> int:
        """Choose who should receive the error report for an exception raised in ``died``.

        Defaults to the owner of ``died``'s verb. If that owner is a wizard and a ``trace`` is
        available, walk outward to the first non-wizard caller that did not merely forward the call
        via ``inherited()`` (falling back to the first non-wizard forwarding override if only wizards
        or the server sit above it). Report to that caller only if they have read permission on
        ``died``'s verb; otherwise report to the verb's own author.
        """
        author = _author(died)
        if trace is None or not self.db.is_wizard(author):
            return author
        caller = None
        passed_on = None  # First non-wizard override that forwarded via inherited().
        inherited = REQUEST_PERMS in died.meta  # True if the inner frame was invoked via inherited().
        for frame, _text in trace[1:]:
            owner = _author(frame)
            if not self.db.is_wizard(owner):
                if not inherited:
                    caller = owner
                    break
                passed_on = owner if passed_on is None else passed_on
            inherited = REQUEST_PERMS in frame.meta
        caller = caller if caller is not None else passed_on
        return caller if caller is not None and self._may_read(caller, died) else author

    def _traceback(self, reader: int, text: str, trace: list[tuple[Frame, str]] | None) -> str:
        """Filter ``text`` so ``reader`` only sees stack frames for verbs they may read."""
        return text if trace is None else trace_report(trace, lambda frame: self._may_read(reader, frame))

    def _may_read(self, reader: int, frame: Frame) -> bool:
        """Return whether ``reader`` may view the source of ``frame``'s verb.

        Deleted verbs are unreadable. Console-evaluated code is readable only by its author and
        wizards.
        """
        if EVAL_META in frame.meta:
            return permissions.allowed(self.db, reader, _author(frame))
        definer = frame.meta.get("definer")
        record = self.db.objects[definer]["verbs"].get(frame.verb) if definer in self.db.objects else None
        return record is not None and permissions.can_read_verb(self.db, reader, record)

    def _subscribers(self, event: events.Event) -> list[int]:
        """Return subscribers allowed to hear ``event``.

        Restricts delivery to subscribers whose owner controls the event's subject or actor,
        preventing arbitrary objects from eavesdropping on events in other rooms.
        """
        db = self.db
        about = [db.objects[o]["owner"] for o in (event.subject, event.actor) if o in db.objects]
        return [
            oid
            for oid in self._subscription_index()(event.name)
            if any(permissions.allowed(db, db.owner(oid), owner) for owner in about)
        ]

    def _subscription_index(self) -> events.Subscriptions:
        if self._subscriptions is None or self._subscriptions.db is not self.db:
            self._subscriptions = events.Subscriptions(self.db)
        return self._subscriptions
