"""World DB persistence, suspended tasks, and cron schedule storage."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING

from moot.world.db import DB, Change
from moot.world.store.schema import (
    _ADD_HISTORY,
    _DB_META,
    _HISTORY,
    _LATEST_CODE,
    _OBJECT_COLUMNS,
    _PUT_META,
    _PUT_OBJECT,
    _PUT_PROP,
    _PUT_SCHEDULE,
    _PUT_TASK,
    _PUT_VERB,
    _SCHEDULE_COLUMNS,
    _VERSION,
    STORE_META,
    TASK_KINDS,
    StoreError,
    _json,
    _lastrowid,
)

if TYPE_CHECKING:
    from moot.world.store.schema import _StoreBase as _Base
else:
    _Base = object


def _change_obj(c: Change) -> int:
    if c.obj is None:
        raise StoreError(f"{c.kind!r} change is missing an object id")
    return c.obj


def _change_name(c: Change) -> str:
    if c.name is None:
        raise StoreError(f"{c.kind!r} change is missing a name")
    return c.name


class WorldStoreMixin(_Base):
    # -- world state -------------------------------------------------------

    def save_db(self, db: DB) -> None:
        """Replace the stored world state and suspended tasks with a full snapshot of ``db``.

        Drains ``db``'s change log on success. Appends a verb history row only when a verb's
        source differs from its latest stored version.
        """
        with self.transaction():
            for table in ("properties", "verbs", "objects"):
                self._db.execute(f"DELETE FROM {table}")
            self._db.execute("DELETE FROM tasks WHERE kind = 'suspended'")
            self._db.execute("UPDATE meta SET value = ? WHERE key = 'next_id'", (db.next_id,))
            self._db.execute(f"DELETE FROM meta WHERE key NOT IN {STORE_META}")
            for key, value in db.meta.items():
                self._put_meta(key, value)
            self._db.executemany(
                _PUT_OBJECT,
                [
                    (oid, o["parent"], o["owner"], o["wizard"], o.get("fertile", False))
                    for oid, o in db.objects.items()
                ],
            )
            for oid, o in db.objects.items():
                for name, prop in o["props"].items():
                    self._put_prop(oid, name, prop)
                for name, verb in o["verbs"].items():
                    self._put_verb(oid, name, verb)
                    self._add_history_if_changed(oid, name, verb["code"], None)
            for record in db.tasks:
                self.save_task(record)
        db.drain_changes()

    def apply(self, changes: Iterable[Change]) -> None:
        """Atomically persist a batch of ``Change`` records from ``DB.drain_changes()``."""
        with self.transaction():
            for change in changes:
                self._write(change)

    def _write(self, c: Change) -> None:
        sql = self._db.execute
        match c.kind:
            case "create":
                obj = _change_obj(c)
                v = c.value
                sql(_PUT_OBJECT, (obj, v["parent"], v["owner"], v["wizard"], v.get("fertile", False)))
                sql("UPDATE meta SET value = MAX(value, ?) WHERE key = 'next_id'", (obj + 1,))
            case "set_parent" | "set_owner" | "set_wizard" | "set_fertile":
                column = c.kind.removeprefix("set_")
                if sql(f"UPDATE objects SET {column} = ? WHERE id = ?", (c.value, c.obj)).rowcount != 1:
                    raise StoreError(f"#{c.obj} is not in the store")
            case "add_prop" | "set_value":
                self._put_prop(_change_obj(c), _change_name(c), c.value)
            case "remove_prop":
                sql("DELETE FROM properties WHERE obj = ? AND name = ?", (c.obj, c.name))
            case "add_verb" | "set_verb_code":
                obj, name = _change_obj(c), _change_name(c)
                self._put_verb(obj, name, c.value)
                self._add_history(obj, name, c.value["code"], c.author)
            case "set_verb":
                obj, name = _change_obj(c), _change_name(c)
                self._put_verb(obj, name, c.value)
                self._add_history_if_changed(obj, name, c.value["code"], c.author)
            case "remove_verb":
                sql("DELETE FROM verbs WHERE obj = ? AND name = ?", (c.obj, c.name))
            case "recycle":  # cascades properties/verbs; clears inbox and former names; keeps verb history
                obj = _change_obj(c)
                sql("DELETE FROM objects WHERE id = ?", (obj,))
                self.drop_inbox(obj)
                self.drop_former_names(obj)
            case "set_meta":
                self._put_meta(_change_name(c), c.value)
            case _:
                raise StoreError(f"no such change as {c.kind!r}")

    def _put_meta(self, key: str, value) -> None:
        if key in STORE_META:
            raise StoreError(f"{key!r} is the store's own, and cannot be a key of the DB's meta")
        self._db.execute(_PUT_META, (key, _json(value)))

    def _put_prop(self, oid: int, name: str, prop: dict) -> None:
        self._db.execute(_PUT_PROP, (oid, name, _json(prop["value"]), prop["owner"], prop["perms"]))

    def _put_verb(self, oid: int, name: str, verb: dict) -> None:
        commands = _json(verb.get("commands", []))
        self._db.execute(_PUT_VERB, (oid, name, verb["code"], verb["owner"], verb["perms"], commands))

    def _add_history(self, oid: int, name: str, code: str, author: int | None) -> None:
        row = {"obj": oid, "name": name, "code": code, "author": author, "saved_at": self.clock()}
        self._db.execute(_ADD_HISTORY, row)

    def _add_history_if_changed(self, oid: int, name: str, code: str, author: int | None) -> None:
        latest = self._db.execute(_LATEST_CODE, (oid, name)).fetchone()
        if latest is None or latest[0] != code:
            self._add_history(oid, name, code, author)

    def load(self) -> DB:
        """Load the stored world, ``next_id``, metadata, and suspended tasks into a fresh ``DB``."""
        sql = self._db.execute
        rows = sql(f"SELECT {', '.join(_OBJECT_COLUMNS)} FROM objects ORDER BY id")
        objects = {
            oid: {
                "parent": parent,
                "owner": owner,
                "wizard": bool(wizard),
                "fertile": bool(fertile),
                "props": {},
                "verbs": {},
            }
            for oid, parent, owner, wizard, fertile in rows
        }
        for oid, name, value, owner, perms in sql(
            "SELECT obj, name, value, owner, perms FROM properties ORDER BY rowid"
        ):
            objects[oid]["props"][name] = {"value": json.loads(value), "owner": owner, "perms": perms}
        for oid, name, code, owner, perms, commands in sql(
            "SELECT obj, name, code, owner, perms, commands FROM verbs ORDER BY rowid"
        ):
            objects[oid]["verbs"][name] = {
                "code": code,
                "owner": owner,
                "perms": perms,
                "commands": json.loads(commands),
            }
        tasks = self.all_tasks(kind="suspended")
        meta = {key: json.loads(value) for key, value in sql(_DB_META)}
        return DB.from_json(
            {"next_id": self._meta("next_id"), "objects": objects, "tasks": tasks, "meta": meta}
        )

    def verb_history(self, oid: int, name: str) -> list[dict]:
        """Return all saved versions of ``oid.name`` ordered oldest-first."""
        rows = self._db.execute(_HISTORY, (oid, name))
        return [{"version": v, "code": code, "author": a, "saved_at": at} for v, code, a, at in rows]

    def verb_version(self, oid: int, name: str, version: int) -> dict | None:
        """Return version ``version`` of ``oid.name``, or ``None`` if not found."""
        row = self._db.execute(_VERSION, (oid, name, version)).fetchone()
        if row is None:
            return None
        return dict(zip(("version", "code", "author", "saved_at"), row, strict=True))

    # -- tasks -------------------------------------------------------------

    def save_task(self, record: dict, kind: str = "suspended") -> str:
        """Insert or update a task record of ``kind`` (``'suspended'`` or ``'scheduled'``).

        Assigns a UUID ``id`` in place if absent and returns the task ID.
        """
        if kind not in TASK_KINDS:
            raise ValueError(f"a task is {' or '.join(TASK_KINDS)}, not {kind!r}")
        task_id = record.setdefault("id", str(uuid.uuid4()))
        data = _json({k: v for k, v in record.items() if k != "id"})
        with self.transaction():
            self._db.execute(_PUT_TASK, (task_id, record["player"], record["resume_at"], kind, data))
        return task_id

    def delete_task(self, task_id: str) -> None:
        with self.transaction():
            self._db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

    def due_tasks(self, now: float, kind: str | None = None) -> list[dict]:
        """Return tasks with ``resume_at <= now`` (optionally filtered by ``kind``), soonest-first."""
        return self._tasks("resume_at <= ?", (now,), kind)

    def all_tasks(self, kind: str | None = None) -> list[dict]:
        """Return all stored tasks (optionally filtered by ``kind``), soonest-first."""
        return self._tasks("1", (), kind)

    def _tasks(self, where: str, params: tuple, kind: str | None) -> list[dict]:
        if kind is not None:
            where, params = f"{where} AND kind = ?", (*params, kind)
        rows = self._db.execute(f"SELECT id, data FROM tasks WHERE {where} ORDER BY resume_at, rowid", params)
        return [{"id": task_id, **json.loads(data)} for task_id, data in rows]

    # -- schedules ---------------------------------------------------------

    def save_schedule(self, record: dict) -> int:
        """Insert or update a recurring schedule record and return its integer ID.

        Expects ``{'obj', 'verb', 'owner', 'interval_secs', 'cron', 'next_run', 'enabled', 'failures'}``.
        Assigns ``id`` in place if absent.
        """
        row = {c: record.get(c) for c in _SCHEDULE_COLUMNS}
        row["enabled"] = int(bool(row["enabled"]))
        with self.transaction():
            cursor = self._db.execute(_PUT_SCHEDULE, row)
        if record.get("id") is None:
            record["id"] = _lastrowid(cursor)
        return int(record["id"])

    def delete_schedule(self, schedule_id: int) -> None:
        with self.transaction():
            self._db.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))

    def due_schedules(self, now: float) -> list[dict]:
        """Return enabled schedules with ``next_run <= now``, soonest-first."""
        return self._schedules("enabled AND next_run <= ? ORDER BY next_run, id", (now,))

    def schedules_for(self, owner: int) -> list[dict]:
        """Return all schedules owned by ``owner`` (enabled or disabled), oldest-first."""
        return self._schedules("owner = ? ORDER BY id", (owner,))

    def all_schedules(self) -> list[dict]:
        """Return all schedules (enabled or disabled), oldest-first."""
        return self._schedules("1 ORDER BY id", ())

    def _schedules(self, where: str, params: tuple) -> list[dict]:
        rows = self._db.execute(f"SELECT {', '.join(_SCHEDULE_COLUMNS)} FROM schedules WHERE {where}", params)
        records = [dict(zip(_SCHEDULE_COLUMNS, row, strict=True)) for row in rows]
        for record in records:
            record["enabled"] = bool(record["enabled"])
        return records
