"""Player outbox buffering, event stamping, via-chains, and draining."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TYPE_CHECKING

from moot.runtime import (
    Frame,
    Task,
)
from moot.world import editing
from moot.world.server.types import (
    _EVENT,
    CARD,
    DISCONNECT,
    PARTS,
    PROMPT,
    RUN,
    VIA,
    _author,
    _cut,
    _told,
)

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class OutputMixin(_Base):
    # -- output ------------------------------------------------------------

    def notify_raw(self, player: int, text: str, kind: str = "text", origin: dict | None = None) -> None:
        """Queue output for ``player`` with ``kind`` in ``("text", "error", "system")``.

        Error reports exceeding ``Sizes.max_report`` have their middle truncated and carry source
        ``origin`` metadata when available (or ``{"via": ...}`` for third-party ``Failure`` messages).
        Text queued during an active run is stamped with ``run`` and third-party ``via`` attribution.
        Output beyond ``Sizes.max_output`` before the next drain is dropped with a single notice.
        """
        if kind == "error":
            text = _cut(text, self.sizes.max_report)
        if kind == "text" and self._run_id is not None:
            origin = {**(origin or {}), RUN: self._run_id}
            via = self._via(player, text)
            if via is not None:
                origin[VIA] = via
        self._enqueue(player, len(text), (kind, text, origin))

    def notify_event(self, player: int, event: dict, *, parts: list | None = None) -> None:
        """Queue structured ``event`` for ``player``, counting its serialized JSON against ``max_output``.

        Applies server-controlled ``run``, ``via``, and ``parts`` metadata to ``text`` and legacy
        ``room`` events via ``_stamped``.
        """
        event = self._stamped(event, player, parts)
        self._enqueue(player, len(json.dumps(event, ensure_ascii=False)), (_EVENT, None, event))

    def _stamped(self, event: dict, player: int, parts: list | None = None) -> dict:
        """Return ``event`` with server-controlled ``run``, ``via``, and ``parts`` fields stamped.

        Strips any caller-supplied ``run``, ``via``, or ``parts`` keys from ``text`` and legacy
        ``room`` events so verbs cannot spoof attribution or rich links. Other event types are
        returned unchanged.
        """
        kind = event.get("type")
        if kind != "text" and kind != CARD:
            return event
        event = {key: value for key, value in event.items() if key != RUN and key != VIA and key != PARTS}
        if parts is not None and kind == "text":
            event[PARTS] = parts
        if self._run_id is not None:
            if kind == "text":
                event[RUN] = self._run_id
            text = event.get("text") if kind == "text" else None
            via = self._via(player, text if isinstance(text, str) else None)
            if via is not None:
                event[VIA] = via
        return event

    def _via(self, player: int, text: str | None = None) -> list[dict] | None:
        """Return ``[{"id", "name"}]`` attribution for third-party code sending ``text`` to ``player``.

        Includes non-wizard, non-``player`` owners from both the current call stack and any earlier
        exception stacks in the task whose message appears in ``text``. Returns ``None`` if only
        wizard or ``player`` code is involved.
        """
        task = self._task
        if task is None or not task.frames:
            return None
        if not task.raised and not task.folded:
            return self._whose((task.frames,), player)
        return self._whose([*self._raisers(task, text), task.frames], player)

    def _raisers(self, task: Task, text: str | None) -> list[list[Frame]]:
        """Return recorded exception stacks from ``task`` whose message is echoed in ``text``."""
        stacks = [stack for message, stack in task.raised if text is not None and _told(text, message)]
        if task.folded:
            stacks.append(list(task.folded.values()))
        return stacks

    def _whose(self, stacks: Sequence[Sequence[Frame]], player: int) -> list[dict] | None:
        """Extract deduplicated third-party ``{"id", "name"}`` refs across raiser and sender stacks.

        Walks earlier raiser stacks first, then the sending stack (innermost frame first), naming
        each non-wizard, non-``player`` verb owner and target-object owner. Falls back to the task
        initiator if the sending stack itself contains only wizard or ``player`` verbs.
        """
        db = self.db
        *raisers, sender = stacks
        named: list[int] = []
        for frames in raisers:
            self._named_by(frames, player, named)
        sent: list[int] = []
        self._named_by(sender, player, sent)
        if not sent and sender:
            starter = sender[0].meta.get("caller_perms")
            if isinstance(starter, int) and starter != player and not db.is_wizard(starter):
                sent.append(starter)
        named += [who for who in sent if who not in named]
        refs = [r for who in named if (r := editing.ref(db, who)) is not None]
        return refs or None

    def _named_by(self, frames: Sequence[Frame], player: int, named: list[int]) -> None:
        """Append non-wizard, non-``player`` verb and ``this`` owners from ``frames`` (innermost first)."""
        db = self.db
        for frame in reversed(frames):
            author = _author(frame)
            if author == player or db.is_wizard(author):
                continue  # Ignore the player's own code and wizard/core code.
            this = frame.this
            for who in (author, db.owner(this) if db.valid(this) else author):
                if who != player and who not in named and not db.is_wizard(who):
                    named.append(who)

    def _raiser(self, task: Task, message: str) -> dict | None:
        """Return ``{"via": ...}`` origin metadata for a ``Failure`` that ended ``task``, or ``None``."""
        stacks = [
            stack
            for said, stack in task.raised
            if _told(message, said) or (said and message.startswith(said + " "))  # Allow appended hint.
        ]
        if task.folded:
            stacks.insert(len(stacks) - 1 if stacks else 0, list(task.folded.values()))
        if not stacks:
            return None
        via = self._whose(stacks, task.player)
        return None if via is None else {VIA: via}

    def disconnect(self, player: int, text: str, *, ended: bool = False, quit: bool = False) -> None:
        """Queue a ``disconnect`` control event for ``player`` bypassing ``Sizes.max_output``.

        The gateway closes the player's connections upon seeing this event. Set ``ended=True`` for
        disabled/deleted accounts or ``quit=True`` for voluntary ``@quit`` logouts.
        """
        event = {"type": DISCONNECT, "text": text, "ended": ended}
        if quit:
            event["quit"] = True
        self._queue_event(player, event)

    def _queue_event(self, player: int, event: dict) -> None:
        """Queue a server-generated control ``event`` for ``player``, bypassing ``Sizes.max_output``."""
        self.outbox.setdefault(player, []).append((_EVENT, None, event))

    def _enqueue(self, player: int, size: int, entry: tuple[str, str | None, dict | None]) -> None:
        """Append ``entry`` to ``player``'s outbox, or emit a single overflow notice past ``max_output``."""
        queued = self._queued.get(player, 0)
        if queued < 0:
            return  # Outbox already overflowed; overflow notice was sent.
        queued += size
        if queued > self.sizes.max_output:
            self._queued[player] = -1
            entry = (
                "system",
                f"[More output than the {self.sizes.max_output} characters a player is sent at once "
                "came, and the rest of it was dropped.]",
                None,
            )
        else:
            self._queued[player] = queued
        self.outbox.setdefault(player, []).append(entry)

    def drain(self) -> list[tuple[int, str]]:
        """Pop all queued output as ``(player, line)`` pairs.

        Splits multi-line messages (including ``text`` and ``prompt`` events) into individual lines
        and omits non-text control events.
        """
        out = []
        for p, kind, text, origin in self._take():
            if kind == _EVENT:
                text = (
                    origin.get("text")
                    if origin is not None and origin.get("type") in ("text", PROMPT)
                    else None
                )
            if not isinstance(text, str):
                continue
            out += [(p, line) for line in text.split("\n")]
        return out

    def drain_events(self) -> list[tuple[int, dict]]:
        """Pop all queued output as ``(player, event_dict)`` pairs."""
        return [
            (
                p,
                origin
                if kind == _EVENT and origin is not None
                else {"type": kind, "text": text, **(origin or {})},
            )
            for p, kind, text, origin in self._take()
        ]

    def _take(self) -> list[tuple[int, str, str | None, dict | None]]:
        out = [
            (p, kind, text, origin) for p, entries in self.outbox.items() for kind, text, origin in entries
        ]
        self.outbox.clear()
        self._queued.clear()
        return out
