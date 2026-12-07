"""Console evaluation, interactive prompts, task resumption, and persistence."""

from __future__ import annotations

import functools
import traceback
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    HostError,
    Outcome,
    Task,
    objref,
)
from moot.runtime.prelude import (
    numbered_comments,
    one_line,
    syntax_hint,
    with_hint,
)
from moot.world import editing, events, names, permissions
from moot.world.server.text import (
    _joined,
)
from moot.world.server.types import (
    ABORT,
    CHOICES,
    CHOSEN_META,
    COMMENT_ONLY,
    CUT,
    EVAL_LABEL,
    EVAL_META,
    EVAL_VERB,
    EXITS_HOOK,
    LINE_META,
    NOT_PROGRAMMER,
    PARTS,
    PROMPT,
    PROMPT_END,
    VERB_WRITES,
    WAYS,
    WRITES,
    _asked,
    _next_run,
    _origin,
    _ref,
    _ref_id,
    _repr,
    eval_source,
    task_owner,
)
from moot.world.store import Store

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class ConsoleMixin(_Base):
    # -- console evaluation and interactive prompts ------------------------------

    def evaluate(self, player: int, code: str, *, line: str | None = None) -> Outcome:
        """Evaluate console ``code`` (after ``;``) as a task for programmer ``player``.

        Wraps ``code`` in ``eval(me, here)`` via ``eval_source()``. If ``code`` ends with an
        expression, prints ``=> <repr>`` on completion (including after suspending). Syntax errors
        and single-line ``#<id>`` comments (which are common typos for ``Obj(<id>)``) are reported
        before execution.
        """
        db = self.db
        if not permissions.may_program(db, player):
            self.notify_raw(player, NOT_PROGRAMMER, "error")
            return Outcome("failed", NOT_PROGRAMMER)
        alone = numbered_comments(code.strip()) if "\n" not in code.strip() else []
        if alone and alone[0][:2] == (1, 0):  # Catch single-line `;#123.foo()` treated as a Python comment.
            told = COMMENT_ONLY.format(number=int(alone[0][2][1:]))
            self.notify_raw(player, told, "error")
            return Outcome("failed", told)
        try:
            source, shown = eval_source(code)
        except SyntaxError as e:
            text = "".join(traceback.format_exception_only(e)).rstrip("\n")
            text = with_hint(text, syntax_hint(code))  # Hint `Obj(23)` if `#23` caused a SyntaxError.
            self.notify_raw(player, text, "error")
            return Outcome("error", text)
        here = _ref_id(db.get_value(player, "location"))
        task = Task(player=player)
        frame = self.runtime.start_frame(
            task,
            self,
            this=player,
            verb=EVAL_VERB,
            source=source,
            caller=player,
            args=[objref(player), _ref(here if here is not None and db.valid(here) else None)],
            argstr=code,
            meta={
                "perms": player,
                "caller_perms": player,
                "definer": player,
                EVAL_META: shown,
                **({} if line is None else {LINE_META: line, CHOSEN_META: {}}),
            },
            label=EVAL_LABEL,
            first_line=0,
            listing=code,  # Quote the user's raw input in tracebacks rather than the wrapped function.
        )
        task.frames.append(frame)
        outcome = self._run(task)
        return self._finish(task, outcome, player, then=functools.partial(self._evaluated, player, shown))

    def _evaluated(self, player: int, shown: bool, outcome: Outcome) -> None:
        """Send ``=> <repr>`` to ``player`` when an eval task finishes normally."""
        if outcome.kind != "done":
            return
        text = outcome.detail if shown and isinstance(outcome.detail, str) else _repr(outcome.detail)
        limit = self.sizes.max_notify
        self.notify_raw(player, "=> " + (text if len(text) <= limit else text[:limit] + CUT))

    def prompt_for(self, player: int) -> dict | None:
        """Return the earliest waiting task currently prompting ``player``, or ``None``."""
        asked = [r for r in self.db.tasks if _asked(r) == player]
        return min(asked, key=lambda r: r["resume_at"]) if asked else None

    def prompt_event(self, player: int) -> dict | None:
        """Build the ``prompt`` event for ``player``'s active prompt (re-sent on reconnect), or ``None``."""
        record = self.prompt_for(player)
        return None if record is None else self._prompt(record)

    def _prompt(self, record: dict) -> dict:
        """Build the wire ``prompt`` event for waiting task ``record``, including sender and owner refs."""
        asked = record["prompt"]
        event = {
            "type": PROMPT,
            "text": asked["text"],
            "task": record["id"],
            "from": editing.ref(self.db, asked.get("from")),
            "owner": editing.ref(self.db, asked.get("owner")),
        }
        if "which" in asked and isinstance(asked.get(CHOICES), list):
            event[CHOICES] = asked[CHOICES]
        return event

    def answer(self, player: int, line: str, record: dict) -> Outcome:
        """Resume ``record`` with ``line`` as the return value of ``ask()`` (or ``None`` on ``@abort``)."""
        self.db.tasks = [r for r in self.db.tasks if r is not record]
        aborted = line.strip().lower() == ABORT
        self._end_prompt(record, "aborted" if aborted else "answered")
        record["frames"][-1]["resume_with"] = {"return_value": None if aborted else line}
        return self._resume(record)[1]

    def _end_prompt(self, record: dict, reason: str) -> None:
        """Clear ``record['prompt']`` and emit a ``prompt_end`` event with ``reason``."""
        asked = record.pop("prompt", None)
        prompt_player = asked.get("player") if isinstance(asked, dict) else None
        if isinstance(prompt_player, int) and self.db.valid(prompt_player):
            event = {"type": PROMPT_END, "task": record.get("id"), "reason": reason}
            self._queue_event(prompt_player, event)

    def run_pending(self, now: float | None = None) -> list[tuple[Task, Outcome]]:
        """Resume or start all waiting tasks due at or before ``now``, soonest first.

        Tasks scheduled or re-suspended during this call wait for the next tick so a self-forking
        verb cannot starve the server loop.
        """
        now = self.clock() if now is None else now
        due = sorted((r for r in self.db.tasks if r["resume_at"] <= now), key=lambda r: r["resume_at"])
        results = []
        for record in due:
            waiting = [r for r in self.db.tasks if r is not record]
            if len(waiting) == len(self.db.tasks):
                continue  # Task was killed by an earlier task in this batch.
            self.db.tasks = waiting
            results.append(self._resume(record))
        return results

    def _resume(self, record: dict) -> tuple[Task, Outcome]:
        task_id = record.get("id")
        if "fork" in record:
            f = record["fork"]
            task = Task(player=record["player"])
            args, kwargs = list(f["args"]), dict(f["kwargs"])
            caller, perms = f["caller"], f["perms"]
            outcome = self._begin(
                task,
                f["this"],
                f["verb"],
                args,
                kwargs,
                caller=caller,
                caller_perms=perms,
                task_id=task_id,
                answerable=perms,  # Report startup errors to the owner who forked the task.
            )
            return task, outcome
        if "prompt" in record:  # Prompt timed out: ask() resumes with None, which() terminates silently.
            which = "which" in record["prompt"]
            self._end_prompt(record, "timeout")
            if which:
                task = Task(player=record["player"])
                return task, self._finish(task, Outcome("failed", ""), None, task_id=task_id)
        task = Task.from_json(record)
        owner = task.frames[0].meta.get("perms") if task.frames else None
        then = None
        if task.frames and EVAL_META in task.frames[0].meta:
            then = functools.partial(self._evaluated, task.player, task.frames[0].meta[EVAL_META])
        return task, self._finish(task, self._run(task), owner, task_id=task_id, then=then)

    def run_schedules(self, now: float | None = None) -> list[tuple[Task, Outcome]]:
        """Fire each enabled recurring schedule due at or before ``now``, soonest first.

        Advances ``next_run`` without catching up missed intervals.
        """
        now = self.clock() if now is None else now
        due = sorted(
            (s for s in self.schedules.values() if s["enabled"] and s["next_run"] <= now),
            key=lambda s: s["next_run"],
        )
        results = []
        for s in due:
            if self.schedules.get((s["obj"], s["verb"])) is not s or not s["enabled"] or s["next_run"] > now:
                continue  # Unscheduled, paused, or rescheduled by an earlier run in this batch.
            s["next_run"] = _next_run(s, now)
            results.append(self._fire(s))
        return results

    def _fire(self, s: dict) -> tuple[Task, Outcome]:
        """Run schedule ``s``'s verb as its owner and update its consecutive-failure counter."""
        owner, oid, verb = s["owner"], s["obj"], s["verb"]
        task = Task(player=owner)
        then = functools.partial(self._count_run, s)
        try:
            self.may_schedule(owner, oid, verb, "run it on a schedule")  # Re-verify permissions at run time.
        except HostError as e:
            return task, self._finish(task, Outcome("error", f"{e.exc_type}: {e.message}"), None, then=then)
        return task, self._begin(task, oid, verb, [], {}, caller=owner, caller_perms=owner, then=then)

    def _count_run(self, s: dict, outcome: Outcome) -> None:
        if outcome.kind != "error":
            s["failures"] = 0
        else:
            s["failures"] += 1
            if s["failures"] >= self.quotas.max_failures:
                s["enabled"] = False
                self.notify_raw(
                    s["owner"],
                    f"#{s['obj']}.{s['verb']} failed {s['failures']} times in a row, so its schedule is "
                    "paused. Schedule it again to resume it.",
                    "system",
                )
        if self.schedules.get((s["obj"], s["verb"])) is s:  # Skip saving if the run unscheduled itself.
            self._writes.append(lambda store: store.save_schedule(s))

    def persist(self) -> None:
        """Flush pending DB changes, queued store writes, tasks, and schedules to the store."""
        self._persist(None, None)

    def queue_write(self, write: Callable[[Store], None]) -> None:
        """Queue ``write(store)`` to execute in the same transaction as the current task's DB changes."""
        self._writes.append(write)

    def drop_waiting(self, owner: int) -> None:
        """Cancel all waiting tasks owned by or running for ``owner``, plus all of ``owner``'s schedules."""
        gone = [r for r in self.db.tasks if task_owner(r) == owner or r.get("player") == owner]
        self.db.tasks = [r for r in self.db.tasks if not any(r is g for g in gone)]
        for record in gone:
            self._end_prompt(record, "killed")
            if record.get("id") is not None:
                self._writes.append(lambda store, task_id=record["id"]: store.delete_task(task_id))
        for key in [key for key, s in self.schedules.items() if s["owner"] == owner]:
            self._drop_schedule(self.schedules.pop(key))

    def forget(self, oid: int) -> None:
        """Evict all cached state for recycled object ``oid`` (stubs, display names, recall, schedules)."""
        self._stubs.pop(oid, None)
        self._shown.pop(oid, None)
        self._where.pop(oid, None)
        for kept in self._shown.values():
            kept.pop(oid, None)
        self._recall.pop(oid, None)
        for recall in self._recall.values():
            recall.pronouns = {word: found for word, found in recall.pronouns.items() if oid not in found}
            if recall.question is not None and oid in recall.question.things:
                recall.question = None
        for key in [key for key in self.schedules if key[0] == oid]:
            self._drop_schedule(self.schedules.pop(key))

    def _begin(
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
        task_id: str | None = None,
        then: Callable[[Outcome], None] | None = None,
        answerable: int | None = None,
        hint: str | None = None,
        meta: dict | None = None,
    ) -> Outcome:
        """Start ``this:verb`` as ``task``'s initial frame and run it to completion or suspension.

        Reports startup errors to ``answerable`` (if given) as well as the player, appends ``hint``
        on failure, and merges ``meta`` into the initial frame.
        """
        try:
            frame = self._start(
                task,
                this,
                verb,
                args,
                kwargs,
                caller=caller,
                caller_perms=caller_perms,
                argstr=argstr,
                meta=meta,
            )
        except HostError as e:
            error = Outcome("error", f"{e.exc_type}: {e.message}")
            return self._finish(task, error, owner=answerable, task_id=task_id, then=then)
        task.frames.append(frame)
        outcome = self._run(task)
        if outcome.kind == "failed" and hint:
            outcome = Outcome("failed", f"{outcome.detail} {hint}")
        return self._finish(task, outcome, frame.meta["perms"], task_id=task_id, then=then)

    def _run(self, task: Task) -> Outcome:
        """Execute ``task`` under a fresh run ID until it finishes or suspends."""
        self._task = task
        self._run_id = next(self._runs)
        self._asking = None
        self._named, self._named_at, self._failed = {}, self.db.version, {}  # Reset per-run caches.
        try:
            return self.runtime.run(task, self)
        finally:
            self._task = None
            self._run_id = None
            self._named, self._calling_as = {}, None

    def _finish(
        self,
        task: Task,
        outcome: Outcome,
        owner: int | None,
        task_id: str | None = None,
        then: Callable[[Outcome], None] | None = None,
    ) -> Outcome:
        """Handle a task's completion or suspension, emit errors/prompts, run ``then``, and persist.

        ``owner`` receives startup errors that have no executing frame. ``task_id`` preserves the
        storage row ID when resuming an existing task.
        """
        kind, detail = outcome
        record = None
        asking, self._asking = self._asking, None
        if kind == "suspended":
            task.resume_at = self.clock() + detail
            record = task.to_json()
            if task_id is not None:
                record["id"] = task_id  # Preserve storage row ID across re-suspensions.
            if asking is not None:
                record.setdefault("id", str(uuid.uuid4()))
                record["prompt"] = asking
                self._queue_event(asking["player"], self._prompt(record))
            self.db.tasks.append(record)
        elif kind == "failed" and detail:  # Empty `fail("")` vetoes silently without notifying the player.
            origin = self._raiser(task, detail)
            parts = self._failure_parts(detail)
            if parts is not None:
                origin = {**(origin or {}), PARTS: parts}
            self.notify_raw(task.player, detail, "error", origin)
        elif kind == "error":
            # Send full tracebacks only to the responsible code owner; other callers see the final line.
            origin = None
            trace = task.error_trace
            if task.error_frame is not None:
                owner = self._answerable(task.error_frame, trace)
                origin = _origin(task.error_frame, task.error_line)
            if owner is not None and owner != task.player:
                self.notify_raw(owner, self._traceback(owner, detail, trace), "error", origin)
                self.notify_raw(task.player, detail.split("\n")[-1], "error", origin)
            else:
                self.notify_raw(task.player, self._traceback(task.player, detail, trace), "error", origin)
        self._failed = {}
        if then is not None:
            then(outcome)
        self._persist(record, task_id, player=task.player)
        if self.after_task is not None:
            self.after_task()
        return outcome

    def _failure_parts(self, message: str) -> list | None:
        """Return rich ``Text`` parts for a ``fail(Text(...))`` message (with optional appended hint)."""
        if message in self._failed:
            return self._failed[message]
        for words, parts in self._failed.items():
            if words and message.startswith(words + " "):
                return _joined([*parts, message[len(words) :]])
        return None

    def _persist(self, suspended: dict | None, task_id: str | None, player: int | None = None) -> None:
        """Emit post-task updates, commit DB changes and queued writes to ``store``, and refresh locations."""
        self._tell_quotas()
        self._said_renamed(self.db.renamed(), player)
        changes = self.db.drain_changes()
        if any(c.name == events.SUBSCRIPTIONS or c.kind in ("set_parent", "recycle") for c in changes):
            self._subscription_index().changed()  # Invalidate index after direct/API hierarchy edits.
        if player is not None:
            self._tell_changed(player, changes)
        writes, self._writes = self._writes, []
        told = self._ways_changed(changes)
        # Always drain the DB log to bound memory; skip acquiring the store write lock when idle.
        if self.store is not None and (changes or writes or suspended is not None or task_id is not None):
            with self.store.transaction():
                self.store.apply(changes)
                for write in writes:
                    write(self.store)
                self.store.wrote(self.clock())  # Record last-write timestamp for crash recovery.
                if suspended is not None:
                    self.store.save_task(suspended)
                elif task_id is not None:
                    self.store.delete_task(task_id)
        if told:
            self._tell_where(told)

    def _said_renamed(self, renamed: dict[int, Any], player: int | None) -> None:
        """Record former names for renamed players and announce renames to others in the same room."""
        db, now = self.db, None
        for oid, before in sorted(renamed.items()):
            if not names.is_player(db, oid):
                continue
            after = db.objects[oid]["props"].get(names.NAME)
            if after is not None and after["value"] == before:
                continue  # Renamed back to its original value within the same task.
            old = one_line(before) if isinstance(before, str) else f"#{oid}"
            if isinstance(before, str) and old.strip():
                now = self.clock() if now is None else now
                self.queue_write(lambda store, oid=oid, old=old, at=now: store.add_former_name(oid, old, at))
            room = events.location(db, oid)
            if room is None:
                continue
            for other in sorted(set(self.online())):
                told = other == oid == player  # Skip announcing a player's self-rename back to them.
                if not told and db.valid(other) and events.location(db, other) == room:
                    self.tell_parts(other, [old, " is now called ", oid, "."])

    def _ways_changed(self, changes: list) -> list[int]:
        """Return present player IDs whose cached ``location`` event may be stale after ``changes``.

        Covers players relocated outside ``move()`` (e.g. when their room was recycled) and players
        in rooms whose exits, exit properties, parent chain, or ``get_display_exits`` hook changed.
        """
        db = self.db
        places: set[int] = set()  # Rooms whose exits or exit properties may have changed.
        hooks: set[int] = set()  # Objects whose `get_display_exits` verb changed.
        moved: set[int] = set()  # Present players whose `location` property changed.
        gone: set[int] = set()  # Recycled objects.
        for c in changes:
            if (c.kind in WRITES and c.name in WAYS) or c.kind == "set_parent":
                places.add(c.obj)
                source = _ref_id(db.get_value(c.obj, "source")) if db.valid(c.obj) else None
                if source is not None:
                    places.add(source)
            elif c.kind in WRITES and c.name == "location":
                if self._present(c.obj):
                    moved.add(c.obj)
            elif c.kind in VERB_WRITES and c.name == EXITS_HOOK:
                hooks.add(c.obj)
            elif c.kind == "recycle":
                gone.add(c.obj)
        # Normal moves already sent a location event; notify only players relocated directly.
        out = [p for p in sorted(moved) if self._where.get(p, {}).get("id", -1) != events.location(db, p)]
        if not (places or hooks or gone):
            return out
        for p in sorted(set(self.online())):
            here = events.location(db, p)
            if p in out or here is None or not self._present(p):
                continue
            listed = db.get_value(here, "exits")
            if (
                here in places
                or (hooks and any(a in hooks for a in db.ancestors(here)))
                or (gone and isinstance(listed, list) and any(_ref_id(w) in gone for w in listed))
            ):
                out.append(p)
        return out
