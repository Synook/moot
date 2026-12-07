"""Presence, permissions, quotas, invites, moderation, and help command listing."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    FAILURE,
    Frame,
    HostError,
    objref,
)
from moot.runtime.host import SuspendTask
from moot.runtime.prelude import (
    one_line,
)
from moot.world import editing, invites, messages, moderation, permissions
from moot.world.commands import (
    docstring,
    offered,
)
from moot.world.errors import (
    InUse,
    InvalidArgument,
    InvalidValue,
    PermissionDenied,
    QuotaExceeded,
    counted,
)
from moot.world.server.types import (
    ASK_TIMEOUT,
    AWAY,
    AWAY_MSG,
    CHANGED_EVENT,
    CHANGED_KINDS,
    DEFAULT_QUOTA,
    DEFAULT_SCHEDULES,
    DELETED,
    DISABLED,
    EVAL_META,
    IDLE,
    IDLE_AFTER,
    INBOX_REFUSED,
    LINE_META,
    MAX_QUOTA,
    OFFLINE,
    ONLINE,
    QUIT,
    QUOTA_EVENT,
    QUOTA_OBJECTS,
    QUOTA_SCHEDULES,
    REPORT_REFUSED,
    REPORTS_EVENT,
    REQUEST_PERMS,
    SET_PLAYER,
    SLOTS_META,
    SYS,
    _oid,
    _seconds,
    _str,
    objects_owned,
    quota_number,
    task_owner,
)

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class AdminOpsMixin(_Base):
    # -- presence and permissions --------------------------------------------------

    def _connected_players(self, frame: Frame) -> list[dict]:
        """Return object references for all currently connected players, sorted by ID."""
        return [objref(oid) for oid in sorted(set(self.online())) if self.db.valid(oid)]

    def _players(self, frame: Frame) -> list[dict]:
        """Return object references for all player objects, sorted by ID.

        Public to any verb because the same set is discoverable via ``children()`` and ``owner()``.
        """
        return [objref(oid) for oid in editing.players(self.db)]

    def _idle_seconds(self, frame: Frame, oid: Any) -> float | None:
        """Return seconds since ``oid`` last sent a command or connected, or ``None`` if offline.

        Continues counting across disconnect grace periods and session reconnections.
        """
        return self._since(oid, 1)

    def _connected_seconds(self, frame: Frame, oid: Any) -> float | None:
        """Return seconds since ``oid`` connected, or ``None`` if offline.

        Continues unbroken across disconnect grace periods and replacing connections.
        """
        return self._since(oid, 0)

    def _since(self, oid: Any, which: int) -> float | None:
        oid = _oid(oid)
        self.db.obj(oid)
        presence = self.presence(oid)
        return None if presence is None else max(0.0, self.clock() - presence[which])

    def _status(self, frame: Frame, oid: Any) -> str:
        """Return ``oid``'s presence status: ``'online'``, ``'idle'``, ``'away'``, or ``'offline'``."""
        oid = _oid(oid)
        self.db.obj(oid)
        return self.status(oid)

    def status(self, oid: int) -> str:
        """Compute ``oid``'s presence status from service presence state and the clock.

        Returns ``OFFLINE`` if disconnected, ``AWAY`` during a disconnect grace period or when an
        away message is set, ``IDLE`` if inactive for at least ``IDLE_AFTER`` seconds, and
        ``ONLINE`` otherwise.
        """
        presence = self.presence(oid)
        if presence is None:
            return OFFLINE
        if self.graced(oid) or self.away_message(oid):
            return AWAY
        return IDLE if self.clock() - presence[1] >= IDLE_AFTER else ONLINE

    def away_message(self, oid: int) -> str:
        """Return ``oid``'s away message (set by ``@away``), or ``""`` if none is set."""
        value = self.db.get_value(oid, AWAY_MSG, "") if self.db.valid(oid) else ""
        return value if isinstance(value, str) else ""

    def _owner(self, frame: Frame, oid: Any) -> dict:
        return objref(self.db.owner(_oid(oid)))

    def _is_wizard(self, frame: Frame, oid: Any) -> bool:
        oid = _oid(oid)
        self.db.obj(oid)
        return self.db.is_wizard(oid)

    def _set_wizard(self, frame: Frame, oid: Any, flag: Any) -> None:
        oid = _oid(oid)
        self.db.obj(oid)
        if not isinstance(flag, bool):
            raise InvalidArgument(f"set_wizard() takes True or False, not {type(flag).__name__}")
        self.set_wizard(frame.meta["perms"], oid, flag)

    def set_wizard(self, perms: int, oid: int, flag: bool) -> None:
        """Grant or revoke wizard status on ``oid`` as ``perms`` (must be a wizard).

        Raises ``InUse`` if revoking would strip the owner of ``sys`` or remove the last wizard.
        """
        db = self.db
        if not db.is_wizard(perms):
            raise PermissionDenied(f"#{perms} may not make or unmake a wizard: only a wizard's verb may")
        if flag == db.is_wizard(oid):
            return
        if not flag:
            if db.valid(SYS) and oid == db.owner(SYS):
                raise InUse(f"#{oid} owns sys, so it stays a wizard")
            if not any(db.is_wizard(other) for other in db.objects if other != oid):
                raise InUse(f"#{oid} is the last wizard, and the world needs one")
        db.set_wizard(oid, flag)

    def _grants(self, frame: Frame, oid: Any) -> list[str]:
        oid = _oid(oid)
        self.db.obj(oid)
        return permissions.grants(self.db, oid)

    def _set_task_perms(self, frame: Frame, oid: Any) -> None:
        oid, perms = _oid(oid), frame.meta["perms"]
        self.db.obj(oid)
        if not permissions.allowed(self.db, perms, oid):
            raise PermissionDenied(f"#{perms} may not take the permissions of #{oid}")
        frame.meta.setdefault("owner", perms)  # Preserve the verb's original owner for error reporting.
        frame.meta["perms"] = oid

    def _set_player(self, frame: Frame, oid: Any) -> None:
        """Override the effective player for subsequent calls and moves made by ``frame``.

        Requires wizard permissions and a valid player object ``oid``. Leaves ``frame.player``
        unchanged.
        """
        oid, perms, db = _oid(oid), frame.meta["perms"], self.db
        db.obj(oid)
        if not db.is_wizard(perms):
            raise PermissionDenied(f"#{perms} may not set the player: only a wizard's verb may")
        if not self.is_player(oid):
            raise InvalidValue(f"#{oid} is not a player, so it can't be the player")
        if oid == frame.player:
            frame.meta.pop(SET_PLAYER, None)
        else:
            frame.meta[SET_PLAYER] = oid

    def _fertile(self, frame: Frame, oid: Any) -> bool:
        return self.db.is_fertile(_oid(oid))

    def _set_fertile(self, frame: Frame, oid: Any, flag: Any) -> None:
        oid, perms = _oid(oid), frame.meta["perms"]
        if not isinstance(flag, bool):
            raise InvalidArgument(f"set_fertile() takes True or False, not {type(flag).__name__}")
        if not permissions.allowed(self.db, perms, self.db.owner(oid)):
            raise PermissionDenied(f"#{perms} may not change whether #{oid} is fertile")
        self.db.set_fertile(oid, flag)

    def _valid(self, frame: Frame, oid: Any) -> bool:
        return self.db.valid(_oid(oid))

    def _caller_perms(self, frame: Frame) -> dict:
        return objref(frame.meta["caller_perms"])

    def _request_perms(self, frame: Frame) -> dict:
        """Return the caller permissions that initiated the current request.

        Follows ``REQUEST_PERMS`` up through ``inherited()`` override chains rather than returning
        the immediate override's permissions.
        """
        return objref(frame.meta.get(REQUEST_PERMS, frame.meta["caller_perms"]))

    def _suspend(self, frame: Frame, seconds: Any) -> None:
        seconds = _seconds(seconds, "suspend()'s time")
        self._check_quota(frame.meta["perms"])  # Suspended tasks count against the caller's quota.
        self._asking = None  # Clear any pending prompt; this suspension waits on a timer only.
        raise SuspendTask(seconds)

    def _ask(self, frame: Frame, oid: Any, prompt: Any) -> None:
        """Prompt ``oid`` with ``prompt`` and suspend the task until they reply or ``ASK_TIMEOUT``.

        Pass ``oid=None`` to prompt the task's own player. ``_finish`` persists the prompt metadata
        and delivers it once suspension completes.

        Non-wizard verbs may only prompt the task's player from a frame running for that player
        (not after a wizard's ``set_player()``). Prompts are disallowed inside event handlers or
        when the target already has an open prompt (raises ``Failure``). Suspended prompt tasks
        count toward the caller's task quota.
        """
        task = self._task
        perms = frame.meta["perms"]
        named = oid is not None
        if oid is None:
            if task is None:
                raise HostError("RuntimeError", "ask() has no player to ask outside a task")
            oid = frame.player
        oid = _oid(oid)
        self.db.obj(oid)
        prompt = _str(prompt, "ask()'s prompt", self.sizes.max_notify)
        wizard = self.db.is_wizard(perms)
        if task is not None and frame.player != task.player and not (named and wizard):
            raise PermissionDenied(
                f"#{perms} may not ask #{oid} anything: it runs for #{frame.player}, "
                f"and only #{task.player} typed the line"
            )
        if (task is None or oid != task.player) and not wizard:
            raise PermissionDenied(
                f"#{perms} may not ask #{oid} anything: a verb asks only the player it runs for, "
                "unless it is a wizard's"
            )
        if self._handling:
            raise HostError("RuntimeError", "ask() cannot wait for an answer while an event is handled")
        if self.prompt_for(oid) is not None:  # Reject concurrent prompts on the same player with Failure.
            raise HostError(FAILURE, f"{self.db.name(oid)} is being asked something already.")
        self._check_quota(perms)  # Suspended tasks count against the caller's quota.
        asker = frame.this
        owner = self.db.owner(asker) if self.db.valid(asker) else None
        self._asking = {"player": oid, "text": prompt, "from": asker, "owner": owner}
        raise SuspendTask(ASK_TIMEOUT)

    # -- quotas ----------------------------------------------------------------

    @property
    def default_quota(self) -> int:
        """Return the world's default object quota, falling back to ``Quotas.max_objects``."""
        stored = quota_number(self.db.meta.get(DEFAULT_QUOTA))
        return self.quotas.max_objects if stored is None else stored

    def set_default_quota(self, objects: Any) -> None:
        """Persist ``objects`` as the world's default object quota in DB metadata."""
        if quota_number(objects) is None:
            raise InvalidValue(f"a quota is a whole number of objects, from 0 to {MAX_QUOTA}")
        self.db.set_meta(DEFAULT_QUOTA, objects)

    def object_limit(self, owner: int) -> int | None:
        """Return how many objects ``owner`` may own (excluding itself), or ``None`` for wizards."""
        if self.db.is_wizard(owner):
            return None
        own = quota_number(self.db.get_value(owner, QUOTA_OBJECTS))
        return self.default_quota if own is None else own

    def check_object_quota(self, owner: int, count: int = 1) -> None:
        """Raise ``QuotaExceeded`` if ``owner`` cannot own ``count`` additional objects."""
        limit = self.object_limit(owner)
        if limit is None:
            return
        if limit == 0:
            raise QuotaExceeded(f"#{owner} may own no objects until a wizard grants them a quota")
        used = objects_owned(self.db, owner)
        if used + count > limit:
            raise QuotaExceeded(
                f"#{owner} already owns {counted(used, 'object')}, and may own at most {limit}"
            )

    @property
    def default_schedules(self) -> int:
        """Return the world's default schedule quota, falling back to ``Quotas.max_schedules``."""
        stored = quota_number(self.db.meta.get(DEFAULT_SCHEDULES))
        return self.quotas.max_schedules if stored is None else stored

    def set_default_schedules(self, schedules: Any) -> None:
        """Persist ``schedules`` as the world's default schedule quota in DB metadata."""
        if quota_number(schedules) is None:
            raise InvalidValue(f"a quota is a whole number of schedules, from 0 to {MAX_QUOTA}")
        self.db.set_meta(DEFAULT_SCHEDULES, schedules)

    def schedule_limit(self, owner: int) -> int | None:
        """Return how many schedules ``owner`` may own, or ``None`` for wizards."""
        if self.db.is_wizard(owner):
            return None
        own = quota_number(self.db.get_value(owner, QUOTA_SCHEDULES)) if self.db.valid(owner) else None
        return self.default_schedules if own is None else own

    def quota_changed(self, *oids: int) -> None:
        """Mark ``oids`` as having updated quota usage so online players are notified on commit."""
        self._quotas_changed.update(oids)

    def _tell_quotas(self) -> None:
        """Push updated ``quota`` events to online players marked by ``quota_changed``.

        Queued directly past ``Sizes.max_output`` as a server control event.
        """
        changed, self._quotas_changed = self._quotas_changed, set()
        if not changed:
            return
        online = set(self.online())
        for oid in sorted(changed):
            if oid in online and self.db.valid(oid):
                self._queue_event(oid, {"type": QUOTA_EVENT, "quota": self.quota(oid)})

    def _tell_changed(self, player: int, changes: list) -> None:
        """Notify ``player`` once per modified object in ``changes`` so their inspector refreshes.

        Emits ``changed`` control events (bypassing ``Sizes.max_output``) only to the task's
        player for mutations matching ``CHANGED_KINDS``.
        """
        if player not in set(self.online()):
            return
        seen: list[int] = []
        for change in changes:
            if change.kind in CHANGED_KINDS and change.obj is not None and change.obj not in seen:
                seen.append(change.obj)
                if self.db.valid(change.obj):
                    self._queue_event(player, {"type": CHANGED_EVENT, "id": change.obj})

    def quota(self, oid: int) -> dict:
        """Return ``oid``'s current quota usage and limits for objects, tasks, and schedules.

        Each entry is ``{'used': int, 'limit': int | None}``, where ``None`` means unlimited.
        """
        self.db.obj(oid)
        return self.quotas_of([oid])[oid]

    def quotas_of(self, oids: Collection[int]) -> dict[int, dict]:
        """Compute quota usage and limits for all ``oids`` in a single pass over the database."""
        db, quotas, wanted = self.db, self.quotas, set(oids)
        owned = Counter(
            o["owner"] for oid, o in db.objects.items() if o["owner"] in wanted and o["owner"] != oid
        )
        waiting = Counter(task_owner(r) for r in db.tasks)
        scheduled = Counter(s["owner"] for s in self.schedules.values())
        return {
            oid: {
                "objects": {"used": owned[oid], "limit": self.object_limit(oid)},
                "tasks": {"used": waiting[oid], "limit": quotas.max_tasks},
                "schedules": {"used": scheduled[oid], "limit": self.schedule_limit(oid)},
            }
            for oid in wanted
        }

    def _quota(self, frame: Frame, oid: Any) -> dict:
        return self.quota(_oid(oid))

    # -- invites -----------------------------------------------------------------

    def _invite(self, frame: Frame, uses: Any, days: Any, note: Any) -> dict:
        """Create a signup invite code as an admin or wizard.

        ``uses`` and ``days`` may be ``None`` for unlimited uses or no expiration.
        """
        perms = frame.meta["perms"]
        if not permissions.has_grant(self.db, perms, permissions.ADMIN):
            raise PermissionDenied(f"#{perms} may not make invites: only a wizard or an admin may")
        uses, days, note = invites.check_uses(uses), invites.check_days(days), invites.check_note(note)
        if self.store is None:
            raise InvalidValue("this world keeps no accounts, so it has no invites to make")
        return invites.brief(self.db, invites.make(self.store, perms, uses=uses, days=days, note=note))

    # -- moderation --------------------------------------------------------------

    def _boot_player(self, frame: Frame, oid: Any) -> bool:
        """Disconnect player ``oid`` and return whether they had an active connection."""
        perms, oid = frame.meta["perms"], _oid(oid)
        self.db.obj(oid)
        if oid == perms:  # Allow self-disconnect (e.g. @quit or LambdaMOO's boot_player(player)).
            online = oid in self.online()
            self.disconnect(oid, QUIT, quit=True)
            return online
        moderation.check_may(self.db, perms, oid, "boot")
        moderation.account_for(self.store, self.db, oid)
        online = oid in self.online()
        self.disconnect(oid, f"{self.db.name(perms)} disconnected you.")
        return online

    def _set_disabled(self, frame: Frame, oid: Any, flag: Any, reason: Any) -> None:
        """Disable ``oid``'s account with ``reason`` (disconnecting them), or re-enable when false."""
        perms, oid = frame.meta["perms"], _oid(oid)
        self.db.obj(oid)
        if not isinstance(flag, bool):
            raise InvalidArgument(f"set_disabled() takes True or False, not {type(flag).__name__}")
        reason = moderation.check_reason(reason)
        moderation.check_may(self.db, perms, oid, "disable" if flag else "enable")
        moderation.set_disabled(self.store, self.db, oid, reason if flag else None)
        if flag:
            self.disconnect(oid, DISABLED, ended=True)

    def _delete_player(self, frame: Frame, oid: Any, objects: Any) -> dict:
        """Delete ``oid``'s account and either recycle their objects or convert them into a toad.

        Returns ``{'recycled', 'kept', 'returned', 'toad'}`` with ``toad`` as an objref or ``None``.
        """
        perms, oid = frame.meta["perms"], _oid(oid)
        self.db.obj(oid)
        if objects not in moderation.OBJECTS:
            raise InvalidValue(f"delete_player() takes objects='keep' or 'delete', not {objects!r}")
        moderation.check_may(self.db, perms, oid, "delete")
        done = moderation.delete_player(self, oid, objects)
        self.disconnect(oid, DELETED, ended=True)
        toad = None if done["toad"] is None else objref(done["toad"])
        return {**{key: done[key] for key in ("recycled", "kept", "returned")}, "toad": toad}

    def _send_report(self, frame: Frame, text: Any) -> int:
        """File an abuse report with ``text`` and notify online admins, returning the report ID.

        Restricted to top-level core commands invoked directly by the reporting player using text
        bound from their command line. Rate-limited by ``moderation.REPORT_EVERY``.
        """
        task, meta = self._task, frame.meta
        first = task.frames[0] if task is not None and task.frames else None
        definer = meta.get("definer")
        if (
            task is None
            or first is not frame
            or LINE_META not in meta
            or EVAL_META in meta
            or frame.this != task.player
            or frame.player != task.player
            or not (meta["perms"] == task.player or self.db.is_wizard(meta["perms"]))
            or not self.db.is_wizard(meta.get("owner", meta["perms"]))
            or not (isinstance(definer, int) and self.db.is_core(definer))
        ):
            raise PermissionDenied(REPORT_REFUSED)
        typed = list((meta.get(SLOTS_META) or {}).values())
        if not isinstance(text, str) or text not in typed:
            raise PermissionDenied(f"{REPORT_REFUSED}, with what they typed")
        record = moderation.report(self, task.player, text)
        self.reported(task.player, record)
        return record["id"]

    def reported(self, reporter: int, record: dict) -> None:
        """Notify online admins of a new report and broadcast the updated open-report count.

        For reported messages, only the sender's name is announced inline; the message body stays
        in the Admin pane.
        """
        db, copy, text = self.db, record.get("message"), one_line(record["text"])
        line = f"New report from {db.name(reporter)}"
        if copy is not None:
            line += f", of a message from {copy['name']}"
        line += f": {text}" if text else "."
        for oid in self.admins_online():
            self.notify_raw(oid, line)
        self.tell_reports()

    def _manage_inbox(self, frame: Frame, action: Any, who: Any, words: Any, number: Any) -> int | None:
        """Execute inbox ``action`` for the commanding player and return a report ID if created.

        Restricted to top-level wizard-permission core commands running on the player, using only
        arguments bound directly from the command line.
        """
        task = self._task
        first = task.frames[0] if task is not None and task.frames else None
        meta = frame.meta
        definer = meta.get("definer")
        if (
            task is None
            or first is not frame
            or LINE_META not in meta
            or EVAL_META in meta
            or frame.this != task.player
            or frame.player != task.player
            or not self.db.is_wizard(meta["perms"])
            or not (isinstance(definer, int) and self.db.is_core(definer))
        ):
            raise PermissionDenied(INBOX_REFUSED)
        if who is not None:
            who = _oid(who)
        typed = list((meta.get(SLOTS_META) or {}).values())
        asked = (None if who is None else objref(who), words, number)
        given = [value for value in asked if value is not None]
        if any(value not in typed or isinstance(value, bool) for value in given):
            raise PermissionDenied(f"{INBOX_REFUSED}, with what they typed")
        return messages.command(self, task.player, action, who, words, number)  # type: ignore[arg-type]

    def admins_online(self) -> list[int]:
        """Return object IDs of connected players holding the ``admin`` grant, sorted by ID."""
        db = self.db
        return [
            o
            for o in sorted(set(self.online()))
            if db.valid(o) and permissions.has_grant(db, o, permissions.ADMIN)
        ]

    def tell_reports(self) -> None:
        """Push the current open-report count to all online admins as a ``reports`` control event.

        Bypasses ``Sizes.max_output`` so admin clients stay synchronized without reconnecting.
        """
        if self.store is None:
            return
        waiting = self.store.open_reports()
        for oid in self.admins_online():
            self._queue_event(oid, {"type": REPORTS_EVENT, "open": waiting})

    # -- commands, for help ------------------------------------------------------

    def _commands(self, frame: Frame, oid: Any) -> list[dict]:
        """Return all verbs with command patterns reachable on ``oid``, nearest definer first.

        Each entry is ``{'verb', 'definer', 'patterns', 'doc'}``. Patterns are public and flattened
        to one line; ``doc`` is included (truncated to ``Sizes.max_notify``) only if the caller has
        read permission on the verb.
        """
        db, perms, limit = self.db, frame.meta["perms"], self.sizes.max_notify
        oid = _oid(oid)
        db.obj(oid)
        out = []
        for definer, name, record, commands in offered(db, oid):
            readable = permissions.can_read_verb(db, perms, record)
            doc = docstring(record["code"], name)[:limit] if readable else ""
            patterns = [one_line(p) for p in commands if isinstance(p, str)]
            out.append({"verb": name, "definer": objref(definer), "patterns": patterns, "doc": doc})
        return out
