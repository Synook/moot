"""Authenticated HTTP editing API for objects, verbs, properties, tasks, inbox, and packages.

Command and completion helpers live in ``moot.gateway.completion`` and are
re-exported here for callers.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from typing import Any, TypeVar

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from moot.bundled import PROVIDERS
from moot.gateway.app import Gateway, Refusal, _json
from moot.gateway.completion import (
    builtins,
    offered_commands,
    players_online,
    things_in_reach,
)
from moot.runtime import is_objref
from moot.world import editing, formatting, messages, packages, permissions
from moot.world.errors import (
    AlreadyDefined,
    InUse,
    InvalidObject,
    InvalidValue,
    PermissionDenied,
    PropertyNotFound,
    QuotaExceeded,
    TaskNotFound,
    VerbNotFound,
    Vetoed,
    WorldError,
)

T = TypeVar("T")
log = logging.getLogger(__name__)

# HTTP status codes for WorldError subclasses; unmapped WorldErrors default to 400.
_STATUS: tuple[tuple[type[Exception], int], ...] = (
    (PermissionDenied, 403),
    (InvalidObject, 404),
    (PropertyNotFound, 404),
    (VerbNotFound, 404),
    (TaskNotFound, 404),
    (AlreadyDefined, 409),
    (InUse, 409),
    (Vetoed, 409),
    (QuotaExceeded, 429),
)

_MISSING = object()
_NUMBER = re.compile(r"[0-9]{1,18}")  # Positive integer query parameter (e.g., from=12).


CONNECT_FORMS = (
    'Connect an exit with {"from": id, "to": id}, or either alone. '
    '{"from": null} alone makes it lead from no room.'
)
# Safe user-facing errors for POST /api/format; raw Ruff stderr is never exposed to clients.
FORMAT_FORM = 'Format code with {"source": text}.'
FORMAT_BUSY = "The formatter is busy. Try again in a moment."
FORMAT_TOO_SLOW = "The formatter took too long, so the server stopped it. Try again in a moment."
FORMAT_REFUSED = "This code can't be formatted. You can still save it as it is."
FORMAT_UNAVAILABLE = "The formatter isn't working on this server. You can still save your code as it is."


def syntax_error(line: int | None) -> str:
    """Format a user-facing syntax error message for ``POST /api/format``, including line number if known."""
    if line is None:
        return "The code has a syntax error, so it can't be formatted. Fix it and try again."
    return f"Line {line} has a syntax error, so it can't be formatted. Fix it and try again."


def _field(body: dict, key: str, kind: type | tuple[type, ...], *, required: bool = True) -> Any:
    """Extract ``body[key]`` with type check against ``kind``, returning ``None`` if optional and omitted."""
    value = body.get(key, _MISSING)
    if value is _MISSING or (value is None and not required):
        if required:
            raise Refusal(400, f"Give {key!r}.")
        return None
    if not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool):  # Reject bool for int.
        raise Refusal(400, f"{key!r} has the wrong type.")
    return value


def _strings(body: dict, key: str) -> list[str] | None:
    value = _field(body, key, list, required=False)
    if value is not None and not all(isinstance(v, str) for v in value):
        raise Refusal(400, f"{key!r} is a list of str.")
    return value


def _commands(body: dict) -> list[str] | editing.Inherit | None:
    """Parse verb command patterns from ``body``.

    Returns a pattern list, ``editing.INHERIT`` when ``"inherits": true``, or ``None`` if omitted.
    """
    commands = _strings(body, "commands")
    inherits = _field(body, "inherits", bool, required=False)
    if inherits and commands is not None:
        raise Refusal(400, "Give a verb its own 'commands', or have it inherit them, not both.")
    return editing.INHERIT if inherits else commands


def _numbers(request: Request, key: str) -> list[int]:
    """Parse repeated integer query params for ``key`` (e.g., ``from=12``), raising 400 on invalid input."""
    values = request.query_params.getlist(key)
    if not all(_NUMBER.fullmatch(v) for v in values):
        raise Refusal(400, f"Give {key!r} as an object's number, such as {key}=12.")
    return [int(v) for v in values]


def _whole(request: Request, key: str) -> int | None:
    """Parse an optional non-negative integer query param for ``key``, raising 400 if invalid."""
    value = request.query_params.get(key)
    if value is None:
        return None
    if not _NUMBER.fullmatch(value):
        raise Refusal(400, f"Give {key!r} as a whole number, such as {key}=20.")
    return int(value)


def _no_content() -> Response:
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


class EditingAPI:
    """HTTP handlers for editing objects, verbs, properties, tasks, inbox, and packages."""

    def __init__(self, gateway: Gateway):
        self.gateway = gateway
        # Limits concurrent Ruff formatting subprocesses.
        self._formatting = threading.BoundedSemaphore(gateway.limits.formats)

    async def actor(self, request: Request) -> int:
        """Return the authenticated player ID from the session, or raise 401."""
        account = await self.gateway.session_account(request)
        if account is None:
            raise Refusal(401, "Not logged in.")
        return account["obj"]

    async def world(self, fn: Callable[[Any], T]) -> T:
        """Run ``fn(server)`` on the world thread and translate world errors into HTTP ``Refusal``s."""
        try:
            return await self.gateway.on_world(fn)
        except Refusal:
            raise
        except WorldError as e:
            status = next((code for kind, code in _STATUS if isinstance(e, kind)), 400)
            raise Refusal(status, e.message) from None
        except ValueError as e:  # Raised by DB/parser validation (e.g., invalid command pattern).
            raise Refusal(400, str(e)) from None

    async def body(self, request: Request) -> dict:
        return await self.gateway.read_json(request, self.gateway.limits.max_edit_body)

    # -- objects ---------------------------------------------------------------

    async def search(self, request: Request) -> JSONResponse:
        actor = await self.actor(request)
        text = request.query_params.get("q", "")
        filters = request.query_params.getlist("filter")
        made_from, not_made_from = _numbers(request, "from"), _numbers(request, "not_from")
        return _json(
            await self.world(
                lambda server: editing.search(
                    server.db, actor, text, filters=filters, made_from=made_from, not_made_from=not_made_from
                )
            )
        )

    async def describe(self, request: Request) -> JSONResponse:
        actor, oid = await self.actor(request), request.path_params["id"]
        return _json(await self.world(lambda server: editing.describe(server.db, actor, oid)))

    async def gallery(self, request: Request) -> JSONResponse:
        actor = await self.actor(request)
        return _json(await self.world(lambda server: editing.gallery(server.db, actor)))

    async def make(self, request: Request) -> JSONResponse:
        actor = await self.actor(request)
        body = await self.body(request)
        parent = _field(body, "parent", int)
        name = _field(body, "name", str)
        where = _field(body, "where", str, required=False) or "inventory"
        props = _field(body, "props", dict, required=False) or {}

        def make(server: Any) -> dict:
            oid = server.make_object(actor, parent, name, props, where)
            return editing.describe(server.db, actor, oid)

        return _json(await self.world(make), 201)

    async def patch_object(self, request: Request) -> JSONResponse:
        actor, oid = await self.actor(request), request.path_params["id"]
        body = await self.body(request)
        if set(body) != {"fertile"} or not isinstance(body["fertile"], bool):
            raise Refusal(400, 'PATCH an object with {"fertile": true} or {"fertile": false}.')

        def change(server: Any) -> dict:
            editing.set_fertile(server.db, actor, oid, body["fertile"])
            return editing.describe(server.db, actor, oid)

        return _json(await self.world(change))

    async def move(self, request: Request) -> JSONResponse:
        actor, oid = await self.actor(request), request.path_params["id"]
        body = await self.body(request)
        if set(body) != {"to"}:
            raise Refusal(400, 'Move an object with {"to": id}, or {"to": null} for nowhere.')
        where = _field(body, "to", int, required=False)

        def move(server: Any) -> dict:
            server.move_object(actor, oid, where)
            return editing.describe(server.db, actor, oid)

        return _json(await self.world(move))

    async def connect(self, request: Request) -> JSONResponse:
        actor, oid = await self.actor(request), request.path_params["id"]
        body = await self.body(request)
        leave = "from" in body and body["from"] is None
        if not body or not set(body) <= {"from", "to"} or (leave and "to" in body):
            raise Refusal(400, CONNECT_FORMS)
        source = _field(body, "from", int, required=False)
        destination = _field(body, "to", int) if "to" in body else None

        def connect(server: Any) -> dict:
            server.connect_exit(actor, oid, source, destination, leave=leave)
            return editing.describe(server.db, actor, oid)

        return _json(await self.world(connect))

    async def chparent(self, request: Request) -> JSONResponse:
        actor, oid = await self.actor(request), request.path_params["id"]
        body = await self.body(request)
        if set(body) != {"parent"}:
            raise Refusal(400, 'Give an object a parent with {"parent": id}, or {"parent": null} for none.')
        parent = _field(body, "parent", int, required=False)

        def change(server: Any) -> dict:
            server.chparent(actor, oid, parent)
            return editing.describe(server.db, actor, oid)

        return _json(await self.world(change))

    async def chown(self, request: Request) -> JSONResponse:
        actor, oid = await self.actor(request), request.path_params["id"]
        body = await self.body(request)
        if "owner" not in body or not set(body) <= {"owner", "contents"}:
            raise Refusal(
                400, 'Give an object an owner with {"owner": id}, and "contents": true for what it holds.'
            )
        owner = _field(body, "owner", int)
        contents = _field(body, "contents", bool, required=False) or False

        def change(server: Any) -> dict:
            server.chown(actor, oid, owner, contents)
            return editing.describe(server.db, actor, oid)

        return _json(await self.world(change))

    async def recycle(self, request: Request) -> Response:
        actor, oid = await self.actor(request), request.path_params["id"]
        accounts = self.gateway.store

        def recycle(server: Any) -> None:
            server.db.obj(oid)  # Raises 404 if the object does not exist.
            # Check account ownership first so players always get 409 rather than a permission error.
            if accounts.account_for(oid) is not None:
                raise InUse(f"#{oid} is a player with an account, so it can't be recycled")
            server.recycle(actor, oid)

        await self.world(recycle)
        return _no_content()

    # -- commands and completion ----------------------------------------------

    async def commands(self, request: Request) -> JSONResponse:
        actor = await self.actor(request)

        def listed(server: Any) -> dict:
            db = server.db
            return {
                "commands": offered_commands(db, actor),
                "builtins": builtins(),
                "things": things_in_reach(db, actor, server.shown_names(actor)),
                "possessives": server.possessives(actor),
                "players": players_online(db, server.online()),
            }

        return _json(await self.world(listed))

    # -- tasks -----------------------------------------------------------------

    async def tasks(self, request: Request) -> JSONResponse:
        actor = await self.actor(request)

        def view(server: Any) -> list[dict]:
            db = server.db
            return [
                {
                    **entry,
                    "object": editing.ref(db, entry["object"]),
                    "owner": editing.ref(db, entry["owner"]),
                }
                for entry in server.inspect_tasks(actor)
            ]

        return _json(await self.world(view))

    async def cancel(self, request: Request) -> Response:
        actor, task_id = await self.actor(request), request.path_params["id"]
        await self.world(lambda server: server.cancel(actor, task_id))
        return _no_content()

    # -- verbs -----------------------------------------------------------------

    async def verb(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        view = await self.world(lambda server: editing.verb_view(server.db, actor, oid, name, server.store))
        return _json(view)

    async def version(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        version = request.path_params["version"]

        def view(server: Any) -> dict:
            return editing.version_view(server.db, actor, oid, name, version, server.store)

        return _json(await self.world(view))

    async def save_verb(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        body = await self.body(request)
        source = _field(body, "source", str)
        commands = _commands(body)
        perms = _field(body, "perms", str, required=False)
        diagnostics = await self.world(
            lambda server: server.save_verb(actor, oid, name, source, commands, perms)
        )
        return _json({"saved": True, "diagnostics": diagnostics})

    async def override_verb(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        body = await self.body(request)
        if set(body) - {"commands"}:
            raise Refusal(400, "Override a verb with its 'commands' alone, or nothing.")
        commands = _strings(body, "commands")
        diagnostics = await self.world(lambda server: server.override_verb(actor, oid, name, commands))
        return _json({"saved": True, "diagnostics": diagnostics})

    async def verb_perms(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        body = await self.body(request)
        if set(body) != {"perms"}:
            raise Refusal(400, "PATCH a verb with its 'perms' alone: PUT saves the rest.")
        perms = _field(body, "perms", str)

        def change(server: Any) -> dict:
            editing.set_verb_perms(server.db, actor, oid, name, perms)
            return editing.verb_view(server.db, actor, oid, name, server.store)

        return _json(await self.world(change))

    async def schedule(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        return _json(await self.world(lambda server: server.schedule_view(actor, oid, name)))

    async def set_schedule(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        body = await self.body(request)
        if set(body) not in ({"every"}, {"cron"}):
            raise Refusal(400, 'Send {"every": seconds} or {"cron": "minute hour day month weekday"}.')
        every = _field(body, "every", (int, float), required=False)
        cron = _field(body, "cron", str, required=False)
        if every is None and cron is None:
            raise Refusal(400, "Give a number of seconds, or a cron expression.")

        def schedule(server: Any) -> dict:
            server.schedule(actor, oid, name, every, cron)  # Enforces the same limits as schedule().
            return server.schedule_view(actor, oid, name)

        return _json(await self.world(schedule))

    async def unschedule(self, request: Request) -> Response:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]

        def unschedule(server: Any) -> None:
            server.schedule_view(actor, oid, name)  # Verify the verb exists and actor has permission.
            server.unschedule(actor, oid, name)

        await self.world(unschedule)
        return _no_content()

    async def delete_verb(self, request: Request) -> Response:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        await self.world(lambda server: editing.delete_verb(server.db, actor, oid, name))
        return _no_content()

    async def check(self, request: Request) -> JSONResponse:
        await self.actor(request)
        body = await self.body(request)
        oid = _field(body, "object", int)
        name = _field(body, "verb", str)
        source = _field(body, "source", str)
        commands = _commands(body)
        inherits = commands is editing.INHERIT

        def check(server: Any) -> list[dict]:
            listed = None if inherits else commands
            return server.check_verb(oid, name, source, listed, inherits=inherits)

        return _json({"diagnostics": await self.world(check)})

    async def format_source(self, request: Request) -> JSONResponse:
        actor = await self.actor(request)
        body = await self.body(request)  # Enforces the same body size limit as saving a verb.
        if set(body) != {"source"}:
            raise Refusal(400, FORMAT_FORM)
        source = _field(body, "source", str)
        # Require programmer or wizard grant, matching verb save permissions.
        await self.world(lambda server: permissions.check_programmer(server.db, actor))
        # Fail fast with 503 when all formatter slots are busy instead of queuing threadpool workers.
        if not self._formatting.acquire(blocking=False):
            raise Refusal(503, FORMAT_BUSY, {"Retry-After": "1"})
        try:
            # Run Ruff in a worker thread to keep subprocess I/O off the event loop and world thread.
            limit = self.gateway.limits.format_seconds
            formatted = await run_in_threadpool(formatting.format_source, source, time_limit=limit)
        except formatting.SyntaxProblem as e:
            where = {} if e.line is None else {"line": e.line}
            return _json({"error": syntax_error(e.line), **where}, 400)
        except formatting.TookTooLong:
            raise Refusal(503, FORMAT_TOO_SLOW) from None
        except formatting.Unformattable:
            raise Refusal(400, FORMAT_REFUSED) from None
        except formatting.NotRunnable:
            log.exception("Ruff could not be started to format a verb")
            raise Refusal(503, FORMAT_UNAVAILABLE) from None
        finally:
            self._formatting.release()
        return _json({"source": formatted})

    # -- properties ------------------------------------------------------------

    async def prop(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        return _json(await self.world(lambda server: editing.read_prop(server.db, actor, oid, name)))

    async def write_prop(self, request: Request) -> JSONResponse:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        body = await self.body(request)
        if "value" not in body:
            raise Refusal(400, "Give 'value'.")
        value = body["value"]
        perms = _field(body, "perms", str, required=False)

        def write(server: Any) -> dict:
            size = server.sizes.max_value
            if perms is None and server.answers_setter(actor, oid, name):
                # Route name/description/message writes through the object's setter hook for validation.
                server.write_through_setter(actor, oid, name, value)
                return editing.prop_view(server.db, actor, oid, name)
            return editing.write_prop(server.db, actor, oid, name, value, perms, max_size=size)

        return _json(await self.world(write))

    async def add_prop(self, request: Request) -> JSONResponse:
        actor, oid = await self.actor(request), request.path_params["id"]
        body = await self.body(request)
        name = _field(body, "name", str)
        if "value" not in body:
            raise Refusal(400, "Give 'value'.")
        value = body["value"]
        perms = _field(body, "perms", str, required=False)
        perms = editing.NEW_PROP_PERMS if perms is None else perms

        def add(server: Any) -> dict:
            size = server.sizes.max_value
            return editing.add_prop(server.db, actor, oid, name, value, perms, max_size=size)

        return _json(await self.world(add), 201)

    async def delete_prop(self, request: Request) -> Response:
        actor, oid, name = await self.actor(request), request.path_params["id"], request.path_params["name"]
        await self.world(lambda server: editing.delete_prop(server.db, actor, oid, name))
        return _no_content()

    # -- inbox (scoped to the authenticated actor; see moot.world.messages) -----------

    async def inbox(self, request: Request) -> JSONResponse:
        actor = await self.actor(request)
        return _json(await self.world(lambda server: messages.inbox(server, actor)))

    async def conversation(self, request: Request) -> JSONResponse:
        actor, other = await self.actor(request), request.path_params["id"]
        before, most = _whole(request, "before"), _whole(request, "limit")
        most = 50 if most is None else most
        return _json(
            await self.world(lambda server: messages.conversation(server, actor, other, before, most))
        )

    async def send_message(self, request: Request) -> JSONResponse:
        actor, other = await self.actor(request), request.path_params["id"]
        body = await self.body(request)
        if set(body) != {"text"}:
            raise Refusal(400, 'Send a message with {"text": words}.')
        text = _field(body, "text", str)
        return _json(
            await self.world(
                lambda server: messages.view(actor, messages.send_and_tell(server, actor, other, text))
            ),
            201,
        )

    async def mark_read(self, request: Request) -> JSONResponse:
        actor, other = await self.actor(request), request.path_params["id"]
        body = await self.body(request)
        if not set(body) <= {"through"}:
            raise Refusal(400, 'Mark messages read with {}, or {"through": number}.')
        through = _field(body, "through", int, required=False)
        unread = await self.world(lambda server: messages.mark_read(server, actor, other, through))
        return _json({"unread": unread})

    async def delete_conversation(self, request: Request) -> Response:
        actor, other = await self.actor(request), request.path_params["id"]
        await self.world(lambda server: messages.delete(server, actor, other))
        return _no_content()

    async def delete_message(self, request: Request) -> Response:
        actor, other, number = (
            await self.actor(request),
            request.path_params["id"],
            request.path_params["number"],
        )
        await self.world(lambda server: messages.delete(server, actor, other, number))
        return _no_content()

    async def report_message(self, request: Request) -> JSONResponse:
        actor, other, number = (
            await self.actor(request),
            request.path_params["id"],
            request.path_params["number"],
        )
        body = await self.body(request)
        if not set(body) <= {"text"}:
            raise Refusal(400, 'Report a message with {}, or {"text": why}.')
        why = _field(body, "text", str, required=False)

        def report(server: Any) -> dict:
            found = server.store.message(actor, number)
            if found is None or other not in (found["sender"], found["recipient"]):
                raise InvalidObject(f"There is no message {number} in your inbox.")
            return {"report": messages.report(server, actor, number, why)["id"]}

        return _json(await self.world(report), 201)

    # -- packages --------------------------------------------------------------

    async def export(self, request: Request) -> JSONResponse:
        actor, oid = await self.actor(request), request.path_params["id"]
        contents = request.query_params.get("contents", "").lower() in ("1", "true", "yes")

        def export(server: Any) -> dict:
            owner = server.db.owner(oid)
            if not permissions.allowed(server.db, actor, owner):
                refused = f"#{actor} may not export #{oid}, which is #{owner}'s."
                raise PermissionDenied(f"{refused} Ask #{owner} or a wizard to export it.")
            return packages.export(server.db, oid, contents=contents, actor=actor)

        return _json(await self.world(export))

    async def import_package(self, request: Request) -> JSONResponse:
        actor = await self.actor(request)
        body = await self.body(request)
        package = _field(body, "package", dict)
        where = _field(body, "where", str, required=False) or "inventory"
        owner = _field(body, "owner", int, required=False)
        if where not in editing.WHERE:
            raise Refusal(400, f"A package goes in the 'inventory' or 'here', not {where!r}.")

        def make(server: Any) -> dict:
            db = server.db
            who = actor if owner is None else owner
            db.obj(who)
            place = who
            if where == "here":
                here = db.get_value(actor, "location")
                if not is_objref(here) or not db.valid(here["__obj__"]):
                    raise InvalidValue(f"#{actor} is nowhere, so there is no here to put a package")
                place = here["__obj__"]
            made = packages.import_package(
                db,
                package,
                owner=who,
                where=place,
                actor=actor,
                max_objects=server.object_limit(who),
                providers=PROVIDERS,
            )
            server.created(*made["mapping"].values())
            server.quota_changed(who)  # Emit a quota update event for the owner.
            return {**editing.describe(db, actor, made["root"]), "warnings": made["warnings"]}

        return _json(await self.world(make), 201)


def routes(api: EditingAPI) -> list[Route]:
    one = "/api/objects/{id:int}"
    return [
        Route("/api/gallery", api.gallery, methods=["GET"]),
        Route("/api/objects", api.search, methods=["GET"]),
        Route("/api/objects", api.make, methods=["POST"]),
        Route(one, api.describe, methods=["GET"]),
        Route(one, api.patch_object, methods=["PATCH"]),
        Route(one, api.recycle, methods=["DELETE"]),
        Route(one + "/move", api.move, methods=["POST"]),
        Route(one + "/connect", api.connect, methods=["POST"]),
        Route(one + "/chparent", api.chparent, methods=["POST"]),
        Route(one + "/owner", api.chown, methods=["PUT"]),
        Route(one + "/verbs/{name}", api.verb, methods=["GET"]),
        Route(one + "/verbs/{name}", api.save_verb, methods=["PUT"]),
        Route(one + "/verbs/{name}", api.delete_verb, methods=["DELETE"]),
        Route(one + "/verbs/{name}", api.verb_perms, methods=["PATCH"]),
        Route(one + "/verbs/{name}/override", api.override_verb, methods=["POST"]),
        Route(one + "/verbs/{name}/history/{version:int}", api.version, methods=["GET"]),
        Route(one + "/verbs/{name}/schedule", api.schedule, methods=["GET"]),
        Route(one + "/verbs/{name}/schedule", api.set_schedule, methods=["PUT"]),
        Route(one + "/verbs/{name}/schedule", api.unschedule, methods=["DELETE"]),
        Route("/api/check", api.check, methods=["POST"]),
        Route("/api/format", api.format_source, methods=["POST"]),
        Route(one + "/props", api.add_prop, methods=["POST"]),
        Route(one + "/props/{name}", api.prop, methods=["GET"]),
        Route(one + "/props/{name}", api.write_prop, methods=["PUT"]),
        Route(one + "/props/{name}", api.delete_prop, methods=["DELETE"]),
        Route("/api/commands", api.commands, methods=["GET"]),
        Route("/api/tasks", api.tasks, methods=["GET"]),
        Route("/api/tasks/{id}", api.cancel, methods=["DELETE"]),
        Route(one + "/export", api.export, methods=["GET"]),
        Route("/api/import", api.import_package, methods=["POST"]),
        Route("/api/inbox", api.inbox, methods=["GET"]),
        Route("/api/inbox/{id:int}", api.conversation, methods=["GET"]),
        Route("/api/inbox/{id:int}", api.send_message, methods=["POST"]),
        Route("/api/inbox/{id:int}", api.delete_conversation, methods=["DELETE"]),
        Route("/api/inbox/{id:int}/read", api.mark_read, methods=["POST"]),
        Route("/api/inbox/{id:int}/{number:int}", api.delete_message, methods=["DELETE"]),
        Route("/api/inbox/{id:int}/{number:int}/report", api.report_message, methods=["POST"]),
    ]
