"""World editor operations: verb checking/saving, object creation, exits, and setters."""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from moot.runtime import (
    HostError,
    Outcome,
    Task,
    objref,
)
from moot.world import editing, permissions, typecheck
from moot.world.commands import (
    commands_of,
    inherited_commands,
    shadowed,
    slotted,
)
from moot.world.db import check_verb_name
from moot.world.errors import (
    InvalidValue,
    VerbNotFound,
    Vetoed,
)
from moot.world.server.types import (
    CONNECT,
    CONNECT_EXIT,
    MAKE_OBJECT,
    MOVE_OBJECT,
    STUB_CACHE_SIZE,
    WRITE_THROUGH_SETTER,
    WRITE_THROUGH_SETTER_VERB,
    _refusal,
    setter_of,
)

if TYPE_CHECKING:
    from moot.world.server.base import _ServerBase as _Base
else:
    _Base = object


class EditingMixin(_Base):
    # -- editing -------------------------------------------------------------

    def stub(self, oid: int) -> typecheck.Stub:
        """Return the cached type-checking stub for ``oid``, invalidated when ``DB.version`` changes."""
        db = self.db
        found = self._stubs.get(oid)
        if found is not None and found[0] is db and found[1] == db.version:
            self._stubs.move_to_end(oid)
            return found[2]
        stub = typecheck.make_stub(db, oid)
        self._stubs[oid] = (db, db.version, stub)
        self._stubs.move_to_end(oid)
        while len(self._stubs) > STUB_CACHE_SIZE:
            self._stubs.popitem(last=False)
        return stub

    def check_verb(
        self,
        oid: int,
        name: str,
        source: str,
        commands: list[str] | None = None,
        *,
        inherits: bool = False,
    ) -> list[dict]:
        """Type-check ``source`` as verb ``name`` on ``oid`` without saving or executing it.

        Returns diagnostic dicts including slot-signature errors, shadowed ``<this>`` pattern
        warnings, and ``SLOTTED`` override warnings. Defaults to the verb's current effective
        patterns (or inherited patterns when ``inherits=True``). Runs on ``runtime.check_pool`` so
        it does not disturb execution workers; raises ``RuntimeError`` if no ``check_pool`` exists.
        """
        try:
            check_verb_name(name)
        except ValueError as e:
            raise InvalidValue(str(e)) from None
        if not isinstance(source, str):
            raise InvalidValue(f"a verb's source is a str, not {type(source).__name__}")
        runtime = self.runtime
        if runtime.check_pool is None:
            raise RuntimeError("the runtime has no check_pool to type-check verbs on (moot.runtime.pool)")
        stub = self.stub(oid)
        db, source_of = self.db, None
        patterns: Sequence[str]
        if inherits:
            patterns, source_of = inherited_commands(db, oid, name)
        elif commands is None:
            try:
                definer = db.find_verb(oid, name)[0]
            except VerbNotFound:
                patterns = []
            else:
                patterns, source_of = commands_of(db, definer, name)
                source_of = None if source_of == definer else source_of
        else:
            patterns = commands
        command_list = list(patterns)
        return typecheck.check(
            runtime.check_pool,
            stub,
            source,
            name,
            command_list,
            limits=runtime.limits,
            rewrite=runtime.rewritten,
            inherited=None if source_of is None else f"#{source_of}.{name}",
            shadowed=shadowed(db, oid, name, source, command_list),
            slotted=slotted(db, oid, name),
        )

    def save_verb(
        self,
        player: int,
        oid: int,
        name: str,
        source: str,
        commands: list[str] | editing.Inherit | None = None,
        perms: str | None = None,
    ) -> list[dict]:
        """Save verb ``name`` on ``oid`` as ``player`` and return its type-check diagnostics.

        Source with diagnostics is still saved so the caller can inspect and fix errors.
        """
        editing.save_verb(self.db, player, oid, name, source, commands, perms)
        return self.check_verb(oid, name, source)

    def override_verb(
        self, player: int, oid: int, name: str, commands: list[str] | None = None
    ) -> list[dict]:
        """Create a pass-through override of inherited verb ``name`` on ``oid`` and return diagnostics."""
        source = editing.override_verb(self.db, player, oid, name, commands)
        return self.check_verb(oid, name, source)

    def make_object(self, player: int, parent: int, name: Any, props: Any, where: Any) -> int:
        """Create a child of ``parent`` for ``player`` via ``MAKE_OBJECT`` (backs ``POST /api/objects``).

        Validates arguments and object quota, then runs ``create(parent, location=where)``, writes
        initial properties (using setters where defined), and invokes ``set_up()`` inside a task
        running with ``player``'s permissions. Cleans up the new object if the task fails or vetoes.
        """
        name, props, destination = editing.new_object(
            self.db, player, parent, name, props, where, max_size=self.sizes.max_value
        )
        self.check_object_quota(player)
        made = self.db.next_id  # create() allocates this ID first in MAKE_OBJECT.
        args = [objref(parent), name, props, None if destination is None else objref(destination)]
        kind, detail = self._run_as(player, "make", MAKE_OBJECT, args, "POST /api/objects")
        if kind == "done":
            return detail["__obj__"]
        if self.db.valid(made) and self.db.obj(made)["parent"] == parent and self.db.owner(made) == player:
            with contextlib.suppress(HostError):  # Keep if a handler already created children from it.
                editing.recycle(self.db, player, made)
        if kind == "failed":
            raise Vetoed(detail)
        why = str(detail).split("\n")[-1]
        raise InvalidValue(f"nothing could be made from #{parent}: {why}")

    def move_object(self, player: int, oid: int, where: int | None) -> None:
        """Move ``oid`` to ``where`` (or nowhere) via ``MOVE_OBJECT`` for ``POST /api/objects/{id}/move``.

        Runs with ``player``'s permissions so normal move permissions and events apply. Refuses to
        move ``player`` themselves, since players move via in-world commands.
        """
        db = self.db
        db.obj(oid)
        if where is not None:
            db.obj(where)
        if oid == player:
            raise InvalidValue(f"#{player} cannot move themself: a player walks, or goes home")
        args = [objref(oid), None if where is None else objref(where)]
        outcome = self._run_as(player, "move_object", MOVE_OBJECT, args, f"POST /api/objects/{oid}/move")
        if outcome.kind != "done":
            raise _refusal(outcome)

    def connect_exit(
        self, player: int, oid: int, source: int | None, destination: int | None, *, leave: bool = False
    ) -> None:
        """Link or unlink exit ``oid`` via ``CONNECT_EXIT`` for ``POST /api/objects/{id}/connect``.

        Runs as ``player`` so the core exit/room verbs enforce permissions and keep ``room.exits``
        and ``exit.source`` consistent:
        - With ``destination``: calls ``way.connect(source, destination)`` and optional ``way.set_up()``.
        - With ``source`` only: registers the exit on ``source`` via ``source.add_exit(way)``.
        - With ``leave=True``: detaches the exit from its current room via ``room.remove_exit(way)``.
        """
        db = self.db
        db.obj(oid)
        for room in (source, destination):
            if room is not None:
                db.obj(room)
        if leave and (source is not None or destination is not None):
            raise InvalidValue("an exit that leads from no room takes no source or destination")
        if not leave and source is None and destination is None:
            raise InvalidValue("connect an exit from a room, to a room, or both")
        try:
            db.find_verb(oid, CONNECT)
        except VerbNotFound:
            raise InvalidValue(f"#{oid} is not an exit: it has no verb {CONNECT}") from None
        rooms = [None if room is None else objref(room) for room in (source, destination)]
        args = [objref(oid), *rooms, leave]
        outcome = self._run_as(player, "connect_exit", CONNECT_EXIT, args, f"POST /api/objects/{oid}/connect")
        if outcome.kind != "done":
            raise _refusal(outcome)

    def answers_setter(self, player: int, oid: int, name: str) -> bool:
        """Return True if ``oid`` has a setter verb for ``name`` visible/callable by ``player``."""
        db, verb = self.db, setter_of(name)
        if verb is None:
            return False
        try:
            _definer, record = db.find_verb(oid, verb)
        except VerbNotFound:
            return False
        return permissions.can_read_verb(db, player, record) or permissions.can_execute(db, player, record)

    def write_through_setter(self, player: int, oid: int, name: str, value: Any) -> None:
        """Write ``name``, ``description``, or ``*_msg`` on ``oid`` via its setter verb for the editor API.

        Validates value types, write permissions, and core locks first via ``editing.check_write``
        before running ``WRITE_THROUGH_SETTER`` in a task as ``player``.
        """
        value = editing.check_write(self.db, player, oid, name, value, max_size=self.sizes.max_value)
        label = f"PUT /api/objects/{oid}/props/{name}"
        outcome = self._run_as(
            player, WRITE_THROUGH_SETTER_VERB, WRITE_THROUGH_SETTER, [objref(oid), name, value], label
        )
        if outcome.kind != "done":
            raise _refusal(outcome)

    def _run_as(self, player: int, verb: str, source: str, args: list, label: str) -> Outcome:
        """Execute synthetic wrapper ``verb`` from ``source`` as ``player`` and return its ``Outcome``."""
        task = Task(player=player)
        frame = self.runtime.start_frame(
            task,
            self,
            this=player,
            verb=verb,
            source=source,
            caller=player,
            args=args,
            meta={"perms": player, "caller_perms": player, "definer": player},
            label=label,
        )
        task.frames.append(frame)
        return self._run(task)

    def recycle(self, player: int, oid: int) -> None:
        """Recycle ``oid`` as ``player``, update quota tracking, and clear cached server state."""
        owner = self.db.owner(oid)
        editing.recycle(self.db, player, oid)
        self.quota_changed(owner)
        self.forget(oid)
