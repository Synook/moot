"""Background tasks, fork, cron schedules, and task inspector operations."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    Frame,
    HostError,
    objref,
)
from moot.world import cron, editing, events, moderation, permissions
from moot.world.errors import (
    InvalidArgument,
    InvalidValue,
    PermissionDenied,
    QuotaExceeded,
    TaskNotFound,
    counted,
)
from moot.world.server.types import (
    _oid,
    _passes,
    _seconds,
    parse_schedule_id,
    schedule_id,
    task_owner,
)
from moot.world.store import Store

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class SchedulingMixin(_Base):
    # -- tasks and schedules -------------------------------------------------

    def _check_quota(self, owner: int) -> None:
        limit = self.quotas.max_tasks
        if sum(1 for r in self.db.tasks if task_owner(r) == owner) >= limit:
            raise QuotaExceeded(f"#{owner} already has {counted(limit, 'task')} waiting, the most allowed")

    def _fork(self, frame: Frame, delay: Any, oid: Any, verb: Any, args: Any, kwargs: Any) -> str:
        perms = frame.meta["perms"]
        delay = _seconds(delay, "fork()'s delay")
        oid, verb = _oid(oid), self._name(verb, "verb name")
        if not isinstance(args, list) or not isinstance(kwargs, dict):
            raise InvalidArgument("verb arguments must be a list and a dict")
        editing.check_value([args, kwargs], self.sizes.max_value, "a fork()'s arguments")
        if verb.startswith(events.HANDLER_PREFIXES) and not self.db.is_wizard(perms):
            for value in [*args, *kwargs.values()]:
                if events.wire_name(value) in events.SERVER_EVENTS:
                    raise PermissionDenied(f"only the server delivers {events.wire_name(value)!r} events")
        permissions.find_executable(self.db, perms, oid, verb)  # Checked now and re-checked when run.
        self._check_quota(perms)
        record = {
            "id": str(uuid.uuid4()),
            "player": _passes(frame) if self._task is not None else perms,  # Inherit effective player.
            "resume_at": self.clock() + delay,
            "fork": {
                "this": oid,
                "verb": verb,
                "args": args,
                "kwargs": kwargs,
                "caller": frame.this,
                "perms": perms,
            },
        }
        self.db.tasks.append(record)
        self._writes.append(lambda store: store.save_task(record, kind="scheduled"))
        return record["id"]

    def _kill_task(self, frame: Frame, task_id: Any) -> None:
        self.kill_task(frame.meta["perms"], self._name(task_id, "task id"))

    def kill_task(self, perms: int, task_id: str) -> None:
        """Cancel waiting task ``task_id`` if ``perms`` oversees its owner."""
        record = next((r for r in self.db.tasks if r.get("id") == task_id), None)
        if record is None:
            raise TaskNotFound(f"no task {task_id!r} is waiting")
        if not moderation.oversees(self.db, perms)(task_owner(record)):
            raise PermissionDenied(f"#{perms} may not kill task {task_id}, which is #{task_owner(record)}'s")
        self.db.tasks = [r for r in self.db.tasks if r is not record]
        self._end_prompt(record, "killed")
        self._writes.append(lambda store: store.delete_task(task_id))

    def waiting(self, perms: int) -> Iterator[tuple[dict, str, int | None, str | None, int]]:
        """Yield waiting tasks overseen by ``perms``, ordered by ``resume_at`` ascending.

        Yields ``(record, kind, this, verb, owner)`` where ``kind`` is ``'suspended'`` or
        ``'forked'``. Assigns a UUID to any task record that does not yet have one.
        """
        oversees = moderation.oversees(self.db, perms)
        for record in sorted(self.db.tasks, key=lambda r: r["resume_at"]):
            owner = task_owner(record)
            if not oversees(owner):
                continue
            record.setdefault("id", str(uuid.uuid4()))
            if "fork" in record:
                yield record, "forked", record["fork"]["this"], record["fork"]["verb"], owner
            else:
                top = (record.get("frames") or [{}])[-1]
                yield record, "suspended", top.get("this"), top.get("verb"), owner

    def _tasks(self, frame: Frame) -> list[dict]:
        """Return waiting tasks overseen by the calling frame's permissions, soonest first."""
        out = []
        for record, kind, this, verb, owner in self.waiting(frame.meta["perms"]):
            out.append(
                {
                    "id": record["id"],
                    "kind": "scheduled" if kind == "forked" else kind,
                    "obj": None if this is None else objref(this),
                    "verb": verb,
                    "resume_at": record["resume_at"],
                    "owner": objref(owner),
                    "player": objref(record["player"]),
                }
            )
        return out

    def _schedule(self, frame: Frame, oid: Any, verb: Any, every: Any, cron_text: Any) -> float:
        oid, verb = _oid(oid), self._name(verb, "verb name")
        return self.schedule(frame.meta["perms"], oid, verb, every, cron_text)

    def may_schedule(self, perms: int, oid: int, verb: str, doing: str = "schedule it") -> tuple[int, dict]:
        """Verify ``perms`` may schedule ``oid.verb`` and return ``(definer, record)``.

        Allowed for the verb's owner, wizards, or anyone controlling ``oid`` when the verb is
        executable (``x``). Raises ``PermissionDenied`` (citing ``doing``) or ``VerbNotFound``.
        """
        db = self.db
        definer, vdef = db.find_verb(oid, verb)
        if permissions.allowed(db, perms, vdef["owner"]):
            return definer, vdef
        if not permissions.allowed(db, perms, db.owner(oid)):
            raise PermissionDenied(f"#{perms} owns neither #{definer}.{verb} nor #{oid}, so may not {doing}")
        if "x" not in vdef["perms"]:
            raise PermissionDenied(
                f"#{definer}.{verb} is not executable by #{perms}, so #{perms} may not {doing}"
            )
        return definer, vdef

    def schedule(self, perms: int, oid: int, verb: str, every: Any = None, cron_text: Any = None) -> float:
        """Create or replace a recurring schedule for ``oid.verb`` and return its next run time.

        Accepts either an interval in seconds (``every``) or a cron expression (``cron_text``).
        """
        db, quotas = self.db, self.quotas
        self.may_schedule(perms, oid, verb)
        if (every is None) == (cron_text is None):
            raise InvalidArgument("schedule() takes every= or cron=, and not both")
        now = self.clock()
        if every is not None:
            every = _seconds(every, "a schedule's interval")
            if every == 0:
                raise InvalidValue("a schedule's interval cannot be 0 seconds")
            gap, next_run = every, now + every
        else:
            try:
                spec = cron.parse(self._name(cron_text, "a cron expression"))
            except ValueError as e:  # CronError or an integer with too many digits to parse.
                raise InvalidValue(str(e)) from None
            gap, next_run = spec.min_gap_secs(), spec.next_after(now)
        wizard = db.is_wizard(perms)
        if not wizard and gap < quotas.min_interval_secs:
            raise InvalidValue(f"a schedule runs at least {quotas.min_interval_secs:g}s apart, not {gap:g}s")
        key = (oid, verb)
        record = self.schedules.get(key)
        limit = self.schedule_limit(perms)
        if limit is not None:
            mine = sum(1 for s in self.schedules.values() if s["owner"] == perms and s is not record)
            if limit == 0:
                raise QuotaExceeded(f"#{perms} may have no schedules until a wizard grants them a quota")
            if mine >= limit:
                most = "the most allowed" if mine == limit else f"and may have at most {limit}"
                raise QuotaExceeded(f"#{perms} already has {counted(mine, 'schedule')}, {most}")
        # Update in place so any previously queued store writes persist the latest record.
        record = self.schedules.setdefault(key, {"obj": oid, "verb": verb})
        self.quota_changed(perms, *([record["owner"]] if "owner" in record else []))
        record.update(
            owner=perms, interval_secs=every, cron=cron_text, next_run=next_run, enabled=True, failures=0
        )
        self._writes.append(lambda store: store.save_schedule(record))
        return next_run

    def _unschedule(self, frame: Frame, oid: Any, verb: Any) -> bool:
        oid, verb = _oid(oid), self._name(verb, "verb name")
        self.db.obj(oid)
        return self.unschedule(frame.meta["perms"], oid, verb)

    def unschedule(self, perms: int, oid: int, verb: str) -> bool:
        """Remove the schedule for ``oid.verb`` if ``perms`` is allowed, returning whether one existed.

        Allowed for the schedule's owner, the verb's owner, wizards, or an admin overseeing the
        schedule's owner.
        """
        record = self.schedules.get((oid, verb))
        if record is None:
            return False
        oversees = moderation.oversees(self.db, perms)
        if not (oversees(record["owner"]) or self._owns_verb(perms, oid, verb)):
            raise PermissionDenied(
                f"#{perms} may not unschedule #{oid}.{verb}, which #{record['owner']} scheduled"
            )
        del self.schedules[(oid, verb)]
        self._drop_schedule(record)
        return True

    def schedule_view(self, perms: int, oid: int, verb: str) -> dict:
        """Return editor metadata for ``oid.verb``'s schedule: ``{'every', 'cron', 'enabled', 'next_run'}``.

        ``next_run`` is ``None`` when paused or unscheduled. Readable by anyone who may schedule
        the verb or by the schedule's owner; raises ``PermissionDenied`` or ``VerbNotFound``.
        """
        db = self.db
        db.obj(oid)
        db.find_verb(oid, verb)
        record = self.schedules.get((oid, verb))
        if not (record is not None and permissions.allowed(db, perms, record["owner"])):
            try:
                self.may_schedule(perms, oid, verb)
            except PermissionDenied:
                raise PermissionDenied(
                    f"#{perms} may not see the schedule of #{oid}.{verb}, which is not theirs"
                ) from None
        if record is None:
            return {"every": None, "cron": None, "enabled": False, "next_run": None}
        return {
            "every": record["interval_secs"],
            "cron": record["cron"],
            "enabled": record["enabled"],
            "next_run": record["next_run"] if record["enabled"] else None,
        }

    def scheduled(self, perms: int) -> list[dict]:
        """Return schedules overseen by ``perms``, ordered by next run time."""
        oversees = moderation.oversees(self.db, perms)
        mine = [s for s in self.schedules.values() if oversees(s["owner"])]
        return sorted(mine, key=lambda s: (s["next_run"], s["obj"], s["verb"]))

    # -- the task inspector: GET and DELETE /api/tasks ------------------------

    def inspect_tasks(self, perms: int) -> list[dict]:
        """Return waiting tasks and schedules overseen by ``perms`` for the task inspector.

        Tasks appear first (soonest ``resume_at``), followed by schedules (soonest ``next_run``).
        Schedule entries use ``schedule_id`` for their ``id`` field.
        """
        out: list[dict] = []
        for record, kind, this, verb, owner in self.waiting(perms):
            out.append(
                {
                    "id": record["id"],
                    "kind": kind,
                    "object": this,
                    "verb": verb,
                    "owner": owner,
                    "resume_at": record["resume_at"],
                }
            )
        for s in self.scheduled(perms):
            out.append(
                {
                    "id": schedule_id(s),
                    "kind": "schedule",
                    "object": s["obj"],
                    "verb": s["verb"],
                    "owner": s["owner"],
                    "next_run": s["next_run"],
                    "enabled": s["enabled"],
                    "failures": s["failures"],
                    "every": s["interval_secs"],
                    "cron": s["cron"],
                }
            )
        return out

    def cancel(self, perms: int, task_id: str) -> None:
        """Cancel a waiting task or remove a schedule identified by ``task_id``."""
        key = parse_schedule_id(task_id)
        if key is None:
            self.kill_task(perms, task_id)
        elif not self.unschedule(perms, *key):
            raise TaskNotFound(f"#{key[0]}.{key[1]} has no schedule")

    def _drop_schedule(self, record: dict) -> None:
        """Queue deletion of a removed schedule record from the persistent store."""
        self.quota_changed(record["owner"])

        def delete(store: Store) -> None:
            if record.get("id") is not None:  # Only delete if an earlier queued write assigned a row ID.
                store.delete_schedule(record["id"])

        self._writes.append(delete)

    def _owns_verb(self, perms: int, oid: int, verb: str) -> bool:
        try:
            return permissions.allowed(self.db, perms, self.db.find_verb(oid, verb)[1]["owner"])
        except HostError:
            return False
