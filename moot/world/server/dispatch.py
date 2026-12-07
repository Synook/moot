"""Command dispatch, recall/oops, disambiguation, welcome, and location updates."""

from __future__ import annotations

import json
from collections import OrderedDict
from collections.abc import Generator, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    Outcome,
    Task,
    is_objref,
    objref,
)
from moot.world import editing, events, messages
from moot.world.commands import (
    AGAIN,
    EXPLAIN,
    NO_CHOICES,
    NO_MATCH,
    NO_NAMES,
    NO_PRONOUNS,
    OOPS,
    Candidate,
    Question,
    WayOut,
    explain,
    ordered,
    possessors,
    pronouns_after,
    read_answer,
    report,
    report_own,
    resolve,
    resolve_own,
    shown_name,
    split_line,
)
from moot.world.errors import (
    InvalidObject,
    VerbNotFound,
    WorldError,
    counted,
)
from moot.world.server.text import (
    _cut_told,
    _plain,
    _put,
)
from moot.world.server.types import (
    _EVENT,
    ABORT,
    AWAY_MSG,
    CARD_KEY,
    CHOICES,
    CHOSEN_META,
    EVAL,
    EXIT_NAMED,
    EXIT_NAMED_VERB,
    INBOX_EVENT,
    INBOX_VERB,
    KIND,
    LAST_CONNECT,
    LAST_DISCONNECT,
    LINE_META,
    LINE_MOST,
    LOCATE,
    LOCATE_VERB,
    LOOK,
    NOTHING_TO_REPEAT,
    PARTS,
    PLAYER_KIND,
    RUN,
    SHOWN_KEPT,
    SHOWN_NAME_MOST,
    SLOTS_META,
    STATUS,
    SYS,
    THING_KIND,
    UNGATED,
    VIA,
    WELCOME,
    WENT_OFFLINE,
    WHICH_NOT_A_CHOICE,
    Recall,
    _a_time,
    _choices,
    _fixed,
    _ref_id,
    _unfixed,
    write_time,
)

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class DispatchMixin(_Base):
    # -- entry points ------------------------------------------------------

    def run_command(self, player: int, line: str) -> Outcome:
        """Parse and execute a command ``line`` typed by ``player``.

        Enforces ``Sizes.max_line`` and ``Server.gate`` (except for ``UNGATED`` commands), clears
        any ``@away`` message, and handles server-owned commands (``@send``/``@reply``), pending
        ``ask()``/``which()`` prompts, ``again``/``g``, ``oops``, ``;`` eval, and ``@commands``
        before resolving world commands via ``resolve()``.

        Updates per-player recall state (pronouns, last repeatable line, pending disambiguation
        question, and ``oops`` span) and falls back to ``huh(line)`` if no regular command matches.
        """
        if not self.db.valid(player):  # Player may have been deleted concurrently.
            return Outcome("failed", f"#{player} is not a player")
        recall = self._recall.get(player)
        if recall is None:
            recall = self._recall[player] = Recall()
        question, recall.question = recall.question, None  # Prompts apply only to the very next line.
        if self.away_message(player):  # Any input clears @away before dispatch.
            self.db.set_value(player, AWAY_MSG, "")
        if len(line) > self.sizes.max_line:
            message = f"That line is too long. The most is {self.sizes.max_line} characters."
            self.notify_raw(player, message, "error")
            return Outcome("failed", message)
        refusal = self.gate(player)
        if refusal is not None and split_line(line)[0].lower() not in UNGATED:
            self._queue_event(player, refusal)
            return Outcome("failed", refusal.get("text"))
        own = self._own(player, line, recall)  # Handle @send/@reply before prompts or verbs can intercept.
        if own is not None:
            return own
        asked = self.prompt_for(player)
        if asked is not None and "which" not in asked["prompt"]:
            return self.answer(player, line, asked)
        if asked is not None:  # Either answers which() or cancels it and falls through as a new command.
            answered = self._answer_which(player, line, asked, recall)
            if answered is not None:
                return answered
        word, rest = split_line(line)
        if not word:
            return Outcome("done", None)
        chosen: Mapping[str, int] = NO_CHOICES
        if " ".join(line.lower().split()) in AGAIN:
            if recall.last is None:
                self.notify_raw(player, NOTHING_TO_REPEAT, "error")
                return Outcome("failed", NOTHING_TO_REPEAT)
            line, chosen = recall.last
            word, rest = split_line(line)
        elif word.lower() == OOPS:
            fixed = _fixed(recall, rest)
            if fixed is None:
                said = _unfixed(recall)
                self.notify_raw(player, said, "error")
                return Outcome("failed", said)
            line = fixed
            word, rest = split_line(line)
        elif question is not None and word != EVAL:
            shown = self.shown_names(player)
            picked = read_answer(self.db, player, line, question, shown, recall.pronouns)
            if isinstance(picked, str):  # Out-of-range choice; keep the original line as `recall.last`.
                self.notify_raw(player, picked, "error")
                return Outcome("failed", picked)
            if picked is not None:
                line, chosen = question.line, {**question.chosen, question.words: picked}
                word, rest = split_line(line)
        own = self._own(player, line, recall)  # Re-check @send/@reply after again/oops expansion.
        if own is not None:
            return own
        if word.lower() != EXPLAIN:  # Never overwrite `again` history with `@commands`.
            recall.last, recall.oops = (line, chosen), None
        if word == EVAL:  # Support both `;` and LambdaMOO-style `;;`.
            return self.evaluate(player, rest.removeprefix(EVAL).lstrip(), line=line)
        if word.lower() == EXPLAIN:
            lines = self._explain(player, rest, recall)
            for text in lines:
                self.notify_raw(player, text)
            return Outcome("done", lines)
        shown = self.shown_names(player)
        found = resolve(
            self.db, player, line, shown, pronouns=recall.pronouns, chosen=chosen, online=self.online
        )
        if found.winner is None:
            recall.question = found.question
            if found.fix is not None:
                recall.oops = (line, found.fix)
            said = found.message or NO_MATCH
            lines = said.split("\n")
            offered = found.question.things if found.question is not None else ()
            asked = _choices(offered, lambda t: shown_name(self.db, t, shown))
            for n, text in enumerate(lines, 1):  # Attach clickable choices to the final prompt line.
                self.notify_raw(
                    player, text, "error", {CHOICES: asked} if asked and n == len(lines) else None
                )
            return Outcome("failed", said)
        w = found.winner
        if w.named:  # Update pronouns before the verb runs, in case it moves or recycles targets.
            recall.pronouns = pronouns_after(self.db, player, recall.pronouns, w.named, w.listed)
        taker = ordered(self.db, w)
        if taker is not None:  # Inform the speaker which object accepted their comma-addressed order.
            self.notify_raw(player, self._order_taken(player, taker))
        # Preserve raw line, disambiguation choices, and bound slots for `which()` and `manage_inbox()`.
        meta = {LINE_META: line, CHOSEN_META: dict(chosen), SLOTS_META: dict(w.kwargs)}
        if w.this is None:
            raise RuntimeError(f"winning candidate {w.verb!r} has no target object")
        outcome = self.command(
            player, w.this, w.verb, kwargs=w.kwargs, argstr=found.argstr, hint=found.hint, meta=meta
        )
        # Allow `oops` to fix a line rejected by `huh` (near misses have `found.fix is None`).
        if w.scope == "huh" and outcome.kind == "failed":
            recall.oops = (line, found.fix)
        return outcome

    def _own(self, player: int, line: str, recall: Recall) -> Outcome | None:
        """Handle server-owned commands (``@send``, ``@reply``) directly without running any verb.

        Returns ``None`` if ``line`` does not invoke a server-owned command or the world's core does
        not serve inbox commands. Runs before prompts and verb resolution so no in-world code can
        intercept or read private messages. Updates ``recall`` for ``again`` and ``oops``.
        """
        word = split_line(line)[0].lower()
        patterns = messages.OWN.get(word)
        if patterns is None or not messages.served(self.db):
            return None
        recall.last, recall.oops = (line, NO_CHOICES), None
        found = resolve_own(self.db, player, line, patterns, messages.OWN_TYPES, online=self.online)
        w = found.winner
        if w is None:
            said = found.message or NO_MATCH
            if found.fix is not None:
                recall.oops = (line, found.fix)
            for text in said.split("\n"):
                self.notify_raw(player, text, "error")
            return Outcome("failed", said)
        if w.named:
            recall.pronouns = pronouns_after(self.db, player, recall.pronouns, w.named, w.listed)
        try:
            with self.own_run():
                messages.own(self, player, word, w.kwargs)  # type: ignore[arg-type]
        except WorldError as e:
            self.notify_raw(player, e.message, "error")
            return Outcome("failed", e.message)
        return Outcome("done", None)

    @contextmanager
    def own_run(self) -> Iterator[None]:
        """Assign a fresh ``_run_id`` for server-side output outside a task, or reuse the active one."""
        if self._run_id is not None:
            yield
            return
        self._run_id = next(self._runs)
        try:
            yield
        finally:
            self._run_id = None

    def _order_taken(self, player: int, thing: int) -> str:
        """Format the notice shown to ``player`` before an object's ``obey`` verb runs."""
        db = self.db
        name, owner = db.name(thing), db.owner(thing)
        whose = "yours" if owner == player else f"{db.name(owner)}'s"
        return f"{name[:1].upper()}{name[1:]} (#{thing}, {whose}) takes your order."

    def _answer_which(self, player: int, line: str, record: dict, recall: Recall) -> Outcome | None:
        """Process ``line`` as a reply to a suspended ``which()`` disambiguation task ``record``.

        Resumes the task with the chosen object on a valid answer, leaves it waiting on an
        out-of-range numeric/ordinal/``#id`` answer, aborts it on ``@abort``, or silently cancels it
        and returns ``None`` so ``line`` can execute as a fresh command.
        """
        asked = record["prompt"]["which"]
        if line.strip().lower() == ABORT:
            self._drop_which(record, "aborted")
            return Outcome("done", None)
        question = Question("", NO_CHOICES, asked["words"], tuple(asked["things"]))
        picked = None
        if split_line(line)[0] != EVAL:  # Console eval lines never answer a which() prompt.
            # Restrict display-name and pronoun matching to frames running as the player or a wizard.
            known = asked.get("known") is True
            shown = self.shown_names(player) if known else NO_NAMES
            pronouns = recall.pronouns if known else NO_PRONOUNS
            picked = read_answer(self.db, player, line, question, shown, pronouns, refusal=WHICH_NOT_A_CHOICE)
        if isinstance(picked, str):  # Invalid numeric/#id choice; keep prompt waiting.
            self.notify_raw(player, picked, "error")
            return Outcome("failed", picked)
        if picked is None:
            self._drop_which(record, "answered")
            return None
        self.db.tasks = [r for r in self.db.tasks if r is not record]
        self._end_prompt(record, "answered")
        frames = record["frames"]
        first = frames[0]["meta"]
        first[CHOSEN_META] = {**(first.get(CHOSEN_META) or {}), asked["words"]: picked}
        if recall.last is not None and recall.last[0] == first.get(LINE_META):  # Keep choice for `again`.
            recall.last = (recall.last[0], {**recall.last[1], asked["words"]: picked})
        frames[-1]["resume_with"] = {"return_value": objref(picked)}
        return self._resume(record)[1]

    def _drop_which(self, record: dict, reason: str) -> None:
        """Discard an unanswered ``which()`` task, emit ``prompt_end``, and delete it from storage."""
        self.db.tasks = [r for r in self.db.tasks if r is not record]
        self._end_prompt(record, reason)
        self._persist(None, record.get("id"))

    def _explain(self, player: int, line: str, recall: Recall) -> list[str]:
        """Format ``@commands <line>`` diagnostic lines without executing any command verb."""
        if not line:
            return [f"Usage: {EXPLAIN} <line>. It shows what the line would run, and why."]
        chosen: Mapping[str, int] = NO_CHOICES
        said = []
        if " ".join(line.lower().split()) in AGAIN:
            if recall.last is None:
                return [NOTHING_TO_REPEAT]
            line, chosen = recall.last
            said = [f"{AGAIN[0]!r} repeats your last line, {line.strip()!r}."]
        elif split_line(line)[0].lower() == OOPS:
            fixed = _fixed(recall, split_line(line)[1])
            if fixed is None or recall.oops is None:
                return [_unfixed(recall)]
            said = [f"{OOPS!r} fixes your last line, {recall.oops[0].strip()!r}, as {fixed.strip()!r}."]
            line = fixed
        if split_line(line)[0].lower() == EVAL:
            return [*said, "It is code to evaluate, which runs no command."]
        own = messages.OWN.get(split_line(line)[0].lower())
        if own is not None and messages.served(self.db):
            found = resolve_own(self.db, player, line, own, messages.OWN_TYPES, online=self.online)
            return [*said, *report_own(self.db, found)]
        found = resolve(
            self.db,
            player,
            line,
            self.shown_names(player),
            pronouns=recall.pronouns,
            chosen=chosen,
            online=self.online,
        )
        huh = found.winner is not None and found.winner.scope == "huh"
        return [*said, *report(self.db, found, self.exit_named(player, line) if huh else None)]

    def recalled(self, player: int) -> Recall:
        """Return a copy of ``player``'s current ``Recall`` state."""
        kept = self._recall.get(player) or Recall()
        return Recall(dict(kept.pronouns), kept.last, kept.question, kept.oops)

    def created(self, *oids: int) -> None:
        """Register objects created outside a task (e.g. ``make_player``) in the subscription index.

        Emits no ``create`` or ``move`` events.
        """
        index = self._subscription_index()
        for oid in oids:
            index.created(oid)

    def welcome(self, player: int) -> Outcome | None:
        """Send location info, run wizard-owned ``#0.welcome(player)``, and report paused schedules.

        Returns ``None`` if ``player`` is invalid or ``#0`` lacks a wizard-owned ``welcome`` verb.
        """
        db = self.db
        if not db.valid(player):
            return None
        self.locate(player)
        try:
            _definer, record = db.find_verb(SYS, WELCOME)
        except (VerbNotFound, InvalidObject):
            outcome = None
        else:
            outcome = (
                self.command(player, SYS, WELCOME, [objref(player)])
                if db.is_wizard(record["owner"])
                else None
            )
        self.tell_paused(player)
        return outcome

    def present(self, oid: int) -> bool:
        """Return True if ``oid`` is currently connected or in its disconnect grace period."""
        return self._present(oid)

    def tell_unread(self, player: int, *, connecting: bool = False) -> None:
        """Send an ``inbox`` unread-count event to ``player`` if present and supported by core.

        When ``connecting=True``, only sends if unread messages exist and precedes the event with a
        system notice telling the player how many new messages they have.
        """
        if self.store is None or not self._present(player) or not self.has_inbox(player):
            return
        unread = self.store.unread(player)
        if connecting:
            if not unread:
                return  # Newly connected clients default to 0 unread; avoid a redundant event.
            them = "it" if unread == 1 else "them"
            self.notify_raw(
                player, f"You have {counted(unread, 'new message')}. Type @read to read {them}.", "system"
            )
        self._queue_event(player, {"type": INBOX_EVENT, "unread": unread})

    def has_inbox(self, player: int) -> bool:
        """Return True if ``player`` inherits the core's ``show_inbox`` verb."""
        try:
            definer, _record = self.db.find_verb(player, INBOX_VERB)
        except (VerbNotFound, InvalidObject):
            return False
        return self.db.is_core(definer)

    def tell_parts(
        self,
        player: int,
        parts: Sequence[Any],
        *,
        via: int | None = None,
        kind: str | None = None,
        card: dict | None = None,
    ) -> None:
        """Send a server-generated rich ``text`` event composed of strings and object IDs to ``player``.

        Formats objects using stored names (running no verbs), truncates over ``LINE_MOST``, stamps
        ``run`` and optional ``via``/``kind``/``card`` fields, and annotates player parts with live
        status when ``card`` is provided.
        """
        told, words = self._told_parts(parts)
        if len(words) > LINE_MOST:
            told = _cut_told(told)
            words = _plain(told)
        event: dict[str, Any] = {"type": "text", "text": words}
        if kind is not None:
            event[KIND] = kind
        if any(isinstance(part, dict) for part in told):
            event[PARTS] = self._with_status(told) if card is not None else told
        if card is not None:
            event[CARD_KEY] = card
        if self._run_id is not None:
            event[RUN] = self._run_id
        if via is not None and via != player:
            event[VIA] = [editing.ref(self.db, via)]
        self._enqueue(player, len(json.dumps(event, ensure_ascii=False)), (_EVENT, None, event))

    def _told_parts(self, parts: Sequence[Any]) -> tuple[list, str]:
        """Convert string/OID ``parts`` into wire ``Text`` parts and plain text without running verbs."""
        db, told = self.db, []
        protos = self._kind_protos()
        for part in parts:
            if isinstance(part, str):
                _put(told, part)
            elif db.valid(part):
                told.append({"id": part, "name": db.name(part), "kind": self._kind(part, protos)})
            else:
                _put(told, f"#{part}")
        return told, _plain(told)

    def card_part(self, oid: int) -> dict:
        """Build an inbox-card object ref dict ``{"id", "name", "kind"}`` (with ``status`` for players)."""
        db = self.db
        if not db.valid(oid):
            return {"id": oid, "name": f"#{oid}", "kind": THING_KIND}
        kind = self._kind(oid, self._kind_protos())
        part = {"id": oid, "name": db.name(oid), "kind": kind}
        if kind == PLAYER_KIND:
            part[STATUS] = self.status(oid)
        return part

    def tell_paused(self, player: int) -> None:
        """Notify ``player`` on connect if any of their recurring schedules are auto-paused."""
        paused = sum(1 for s in self.schedules.values() if s["owner"] == player and not s["enabled"])
        if paused:
            are, them = ("is", "it") if paused == 1 else ("are", "them")
            self.notify_raw(
                player, f"{paused} of your schedules {are} paused. Resume {them} in the Tasks pane.", "system"
            )

    def locate(self, player: int) -> None:
        """Force-send a fresh ``location`` event to ``player`` (running room hooks if present)."""
        if not self.db.valid(player):
            return
        self._where.pop(player, None)
        self._tell_where([player])

    def _tell_where(self, players: list[int]) -> None:
        """Send deduplicated ``location`` events to present ``players`` outside an active task.

        Avoids spawning a sandbox task when the player's room has no custom display hooks; if a
        hooked ``LOCATE`` task fails, falls back to static stored names and obvious exits.
        """
        db = self.db
        for player in players:
            if not self._present(player):
                continue
            if not self._hooked(events.location(db, player)):
                self._drive(self._located([player]))
                continue
            outcome = self._run_as(player, LOCATE_VERB, LOCATE, [], "location")
            if outcome.kind != "done":
                self._drive(self._located([player], hooks=False))

    def _hooked(self, place: int | None) -> bool:
        """Return True if building a ``location`` event for ``place`` requires running display hooks."""
        if place is None:
            return False
        db = self.db
        return (
            self._lists_exits(place)
            or self._names_itself(place)
            or any(self.is_player(o) and self._names_itself(o) for o in events.contents(db, place))
        )

    @staticmethod
    def _drive(gen: Generator) -> Any:
        """Run a hook-free generator to completion outside a task and return its result."""
        try:
            request = next(gen)
        except StopIteration as stop:
            return stop.value
        gen.close()
        raise RuntimeError(f"a generator outside any task asked for {request!r}")

    def note_times(self, players: Iterable[int], name: str, when: float) -> None:
        """Record ``LAST_CONNECT`` or ``LAST_DISCONNECT`` and account ``last_seen`` in one transaction."""
        for player in players:
            write_time(self.db, player, name, when)
            self._writes.append(lambda store, player=player: store.seen(player, when))
        self.persist()

    def note_lost(self, when: float | None) -> list[int]:
        """Backfill ``last_disconnect_time`` on startup for players still marked connected after a crash.

        Uses ``when`` (typically ``Store.last_write``) clamped to at least each player's
        ``last_connect_time``. Returns the list of updated player IDs.
        """
        db, lost = self.db, []
        for player in editing.players(db):
            on, off = db.get_value(player, LAST_CONNECT), db.get_value(player, LAST_DISCONNECT)
            if not _a_time(on) or (_a_time(off) and off >= on):
                continue
            self.note_times([player], LAST_DISCONNECT, on if when is None else max(when, on))
            lost.append(player)
        return lost

    def disconnected(self, player: int) -> Outcome | None:
        """Clear per-session caches for ``player`` and run ``player.went_offline()`` if defined."""
        self._shown.pop(player, None)
        self._recall.pop(player, None)
        self._where.pop(player, None)
        db = self.db
        if not db.valid(player):
            return None
        try:
            db.find_verb(player, WENT_OFFLINE)
        except (VerbNotFound, InvalidObject):
            return None
        return self.command(player, player, WENT_OFFLINE)

    def look(self, player: int) -> Outcome | None:
        """Send location info and run the current room's ``look`` verb for ``player``, bypassing gates."""
        db = self.db
        if not db.valid(player):
            return None
        self.locate(player)
        here = _ref_id(db.get_value(player, "location"))
        if here is None or not db.valid(here):
            return None
        try:
            db.find_verb(here, LOOK)
        except VerbNotFound:
            return None
        return self.command(player, here, LOOK)

    def explain_command(self, player: int, line: str) -> list[Candidate]:
        """Return ranked command candidates for ``line`` as ``player`` would resolve it right now."""
        pronouns = self._recall[player].pronouns if player in self._recall else {}
        return explain(self.db, player, line, self.shown_names(player), pronouns=pronouns, online=self.online)

    def possessives(self, player: int) -> dict[str, int]:
        """Return ``his``/``her``/``their`` -> nearby player ID mappings for client autocomplete."""
        pronouns = self._recall[player].pronouns if player in self._recall else {}
        return possessors(self.db, player, pronouns)

    def shown_names(self, player: int) -> dict[int, str]:
        """Return a copy of the cached dynamic display names last shown to ``player``."""
        return dict(self._shown.get(player, ()))

    def _remember_shown(self, player: int, oid: int, name: Any) -> None:
        """Cache a dynamic display ``name`` for ``(player, oid)``, or evict it if invalid or unchanged.

        Only retains entries for currently present players, bounded by ``SHOWN_KEPT`` (LRU).
        """
        kept = self._shown.get(player)
        if not (
            isinstance(name, str)
            and name.strip()
            and len(name) <= SHOWN_NAME_MOST
            and name != self.db.name(oid)
        ):
            if kept:
                kept.pop(oid, None)
            return
        if self.presence(player) is None:  # Do not retain display names for offline players (e.g. schedules).
            self._shown.pop(player, None)
            return
        if kept is None:
            kept = self._shown[player] = OrderedDict()
        kept[oid] = name
        kept.move_to_end(oid)
        while len(kept) > SHOWN_KEPT:
            kept.popitem(last=False)

    def exit_named(self, player: int, line: str) -> WayOut | None:
        """Query the current room's ``find_exit`` hook via ``EXIT_NAMED`` for ``@commands`` diagnostics."""
        kind, found = self._run_as(player, EXIT_NAMED_VERB, EXIT_NAMED, [line], "@commands")
        if kind != "done" or not isinstance(found, list) or len(found) != 4:
            return None
        way, name, there, there_name = found
        if not is_objref(way) or not isinstance(name, str):
            return None
        there = _ref_id(there)
        return WayOut(way["__obj__"], name, there, there_name if isinstance(there_name, str) else "")

    def command(
        self,
        player: int,
        this: int,
        verb: str,
        args: list | tuple = (),
        *,
        kwargs: dict | None = None,
        argstr: str = "",
        hint: str | None = None,
        meta: dict | None = None,
    ) -> Outcome:
        """Execute ``this:verb`` as a new task for ``player``.

        Appends ``hint`` to the failure message if the task fails, and merges ``meta`` into the
        initial frame's metadata.
        """
        task = Task(player=player)
        return self._begin(
            task,
            this,
            verb,
            list(args),
            dict(kwargs or {}),
            caller=player,
            caller_perms=player,
            argstr=argstr,
            hint=hint,
            meta=meta,
        )
