"""Admin and wizard HTTP API routes (`/api/admin/*`).

Provides player listing, role grants, object/schedule quotas, boot/disable/delete
actions, invite management, moderation report triage, world settings, and core
lock toggling. Enforces wizard vs. admin oversight boundaries (`moderation`).
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from moot.core.world import (
    NEW_PLAYER_FEATURES,
    NEW_PLAYER_PROTOTYPE,
    check_new_player_features,
    check_new_player_prototype,
    feature_problem,
    new_player_features,
    new_player_prototype,
    prototype_problem,
)
from moot.gateway import accounts, consent
from moot.gateway.account import download, export_account, objects_choice
from moot.gateway.api import EditingAPI, _no_content
from moot.gateway.app import (
    BOOTED,
    MOTD,
    SIGNUP,
    WORLD_NAME,
    Gateway,
    Refusal,
    _json,
    check_motd,
    check_world_name,
    disabled,
    motd,
    world_name,
)
from moot.world import editing, invites, moderation, permissions
from moot.world.db import CORE
from moot.world.errors import InvalidObject, InvalidValue, PermissionDenied
from moot.world.permissions import ADMIN, WIZARD_GRANT
from moot.world.server import (
    DELETED,
    DISABLED,
    MAX_QUOTA,
    OFFLINE,
    QUOTA_OBJECTS,
    QUOTA_SCHEDULES,
    SYS,
    quota_number,
)

SETTINGS = (
    "default_quota",
    "default_schedules",
    "signup",
    "default_grants",
    # Wizard-only settings for new-player prototype and starter features.
    NEW_PLAYER_PROTOTYPE,
    NEW_PLAYER_FEATURES,
    "public_url",
    "world_name",
    "terms",
    "min_age",
    "motd",
    # Password policy settings (see moot.gateway.accounts).
    "password_min_length",
    "password_classes",
    "core_locked",  # Wizard-only.
)
INVITE_FIELDS = ("uses", "expires_in_days", "note")
ONLY_ADMINS = "Only a wizard or an admin can do that."
ONLY_WIZARDS_GRANT = "Only a wizard can give or take the wizard and admin grants."
ONLY_WIZARDS_CORE = "Only a wizard can lock or unlock the core."
ONLY_WIZARDS_NEW_PLAYERS = "Only a wizard can change what new players are made from and start with."
PLAYER_FIELDS = ("quota", "grants", "disabled", "disabled_reason")
RANKS = (WIZARD_GRANT, ADMIN)  # Grants that only a wizard may assign or revoke.

log = logging.getLogger(__name__)


def _grants(value: Any) -> list[str]:
    """Validate a list of grant names via ``permissions.check_grants``, raising 400 on error."""
    try:
        return permissions.check_grants(value)
    except ValueError as e:
        text = str(e)
        raise Refusal(400, f"{text[:1].upper()}{text[1:]}.") from None


class AdminAPI:
    """Admin and wizard HTTP API handlers backed by a ``Gateway``."""

    def __init__(self, gateway: Gateway):
        self.gateway = gateway
        self.api = EditingAPI(gateway)  # Reused for session auth and WorldError-to-Refusal translation.

    async def admin(self, request: Request) -> int:
        """Return the authenticated player ID if they hold ``admin`` (or wizard), else raise 401 or 403."""
        actor = await self.api.actor(request)
        if not await self.gateway.on_world(lambda server: permissions.has_grant(server.db, actor, ADMIN)):
            raise Refusal(403, ONLY_ADMINS)
        return actor

    # -- players -----------------------------------------------------------------

    def _rows(self, server: Any, accounts: list[dict]) -> list[dict]:
        """Serialize player rows for ``GET /api/admin/players`` (runs on the world thread)."""
        db, gateway = server.db, self.gateway
        owned = Counter(o["owner"] for oid, o in db.objects.items() if o["owner"] != oid)
        scheduled = Counter(s["owner"] for s in server.schedules.values())  # Matches Server.quota counting.
        identities: dict[int, list[dict]] = {}
        for identity in gateway.store.all_identities():
            identities.setdefault(identity["account"], []).append(identity)
        former = gateway.store.former_names()
        rows = []
        for account in accounts:
            oid = account["obj"]
            there = db.valid(oid)
            own = db.get_value(oid, QUOTA_OBJECTS) if there else None
            own_schedules = db.get_value(oid, QUOTA_SCHEDULES) if there else None
            rows.append(
                {
                    "id": oid,
                    "name": db.name(oid),
                    "login": account["login"],
                    "created_at": account["created_at"],
                    "last_seen": account["last_seen"],
                    "wizard": db.is_wizard(oid),
                    "grants": permissions.grants(db, oid) if there else [],
                    "objects": owned[oid],
                    "schedules": scheduled[oid],
                    "quota": {"objects": quota_number(own), "schedules": quota_number(own_schedules)},
                    "identity": gateway.identity(identities.get(account["id"], [])),
                    "disabled": disabled(account),
                    "disabled_reason": account["disabled_reason"],
                    "status": server.status(oid) if there else OFFLINE,
                    "former_names": former.get(oid, []),
                }
            )
        return rows

    @staticmethod
    def _quotas(body: dict) -> dict[str, int | None]:
        """Parse and validate optional ``quota`` updates into player property names, or raise 400."""
        if "quota" not in body:
            return {}
        quota, kinds = body["quota"], {"objects": QUOTA_OBJECTS, "schedules": QUOTA_SCHEDULES}
        if not isinstance(quota, dict) or not quota or not set(quota) <= set(kinds):
            raise Refusal(
                400,
                'Send {"quota": {"objects": n, "schedules": n}}, either or both. Each n is a number, or '
                "null for the default.",
            )
        for kind, value in quota.items():
            if value is not None and quota_number(value) is None:
                raise Refusal(400, f"A quota is a whole number of {kind}, from 0 to {MAX_QUOTA}, or null.")
        return {kinds[kind]: value for kind, value in quota.items()}

    async def players(self, request: Request) -> JSONResponse:
        await self.admin(request)
        store = self.gateway.store
        return _json(await self.api.world(lambda server: self._rows(server, store.all_accounts())))

    async def set_player(self, request: Request) -> JSONResponse:
        actor, oid = await self.admin(request), request.path_params["id"]
        body = await self.gateway.read_json(request)
        if not body or not set(body) <= set(PLAYER_FIELDS):
            raise Refusal(
                400, 'Send any of {"quota": {"objects": n}}, {"grants": [...]}, {"disabled": bool}.'
            )
        quotas = self._quotas(body)
        grants = None
        if "grants" in body:
            grants = _grants(body["grants"])
        off = body.get("disabled")
        if "disabled" in body and not isinstance(off, bool):
            raise Refusal(400, "'disabled' is true or false.")
        reason = None
        if "disabled_reason" in body:
            if off is not True:
                raise Refusal(400, "A 'disabled_reason' goes with 'disabled': true.")
            try:
                reason = moderation.check_reason(body["disabled_reason"])
            except InvalidValue as e:
                raise Refusal(400, f"{e.message[:1].upper()}{e.message[1:]}.") from None
        store, gateway = self.gateway.store, self.gateway
        ended: list[int] = []  # Account IDs whose active sessions must close after the update.

        def change(server: Any) -> dict:
            db = server.db
            account = store.account_for(oid)
            if account is None or not db.valid(oid):
                raise InvalidObject(f"#{oid} is not a player with an account")
            if off is not None:  # Check permissions before mutating any state.
                moderation.check_may(db, actor, oid, "disable" if off else "enable")
            if grants is not None:
                db.find_prop(oid, permissions.GRANTS)  # Raises 404 if the object lacks a grants property.
                changed = set(permissions.grants(db, oid)) ^ set(grants)
                if changed & set(RANKS) and not db.is_wizard(actor):
                    raise PermissionDenied(ONLY_WIZARDS_GRANT)
                if (WIZARD_GRANT in grants) != db.is_wizard(oid):
                    server.set_wizard(actor, oid, WIZARD_GRANT in grants)  # Raises 409 for last wizard.
                db.set_value(oid, permissions.GRANTS, [g for g in grants if g != WIZARD_GRANT])
            for name, value in quotas.items():  # Owned by SYS's owner, matching @quota.
                db.set_value(oid, name, value, default_owner=db.owner(SYS))
            if off is not None:
                if not off:
                    store.set_disabled(account["id"], None)
                elif reason is not None or not disabled(account):
                    store.set_disabled(account["id"], reason or "")
                    ended.append(account["id"])
            updated = store.account_by_id(account["id"])
            if updated is None:
                raise RuntimeError(f"account {account['id']} missing after update")
            return self._rows(server, [updated])[0]

        row = await self.api.world(change)
        for account_id in ended:
            gateway.close_sessions(account_id, DISABLED)
        return _json(row)

    async def export_player(self, request: Request) -> Response:
        await self.admin(request)
        oid, gateway = request.path_params["id"], self.gateway

        def export(server: Any) -> tuple[dict, str]:
            account = moderation.account_for(gateway.store, server.db, oid)
            return export_account(gateway, server, account), account["login"]

        data, login = await self.api.world(export)
        return download(data, login)

    async def delete_player(self, request: Request) -> Response:
        actor, oid, gateway = await self.admin(request), request.path_params["id"], self.gateway
        body = await gateway.read_json(request)
        if not set(body) <= {"objects"}:
            raise Refusal(400, 'Send {"objects": "delete" or "keep"}.')
        objects = objects_choice(body)

        def delete(server: Any) -> tuple[int, dict]:
            moderation.account_for(gateway.store, server.db, oid)
            moderation.check_may(server.db, actor, oid, "delete")
            done = moderation.delete_player(server, oid, objects)
            server.persist()  # Commit account deletion and player cleanup in one transaction.
            toad = None if done["toad"] is None else editing.ref(server.db, done["toad"])
            said = {key: done[key] for key in ("recycled", "kept", "returned")}
            return done["account"]["id"], {**said, "toad": toad}

        account_id, said = await self.api.world(delete)
        gateway.close_sessions(account_id, DELETED)
        return _json(said)

    async def boot(self, request: Request) -> Response:
        actor, oid, gateway = await self.admin(request), request.path_params["id"], self.gateway

        def boot(server: Any) -> tuple[int, str]:
            account = moderation.account_for(gateway.store, server.db, oid)
            moderation.check_may(server.db, actor, oid, "boot")
            return account["id"], server.db.name(actor)

        account_id, name = await self.api.world(boot)
        gateway.close_sessions(account_id, f"{name} disconnected you.", code=BOOTED)
        return _no_content()

    # -- reports -----------------------------------------------------------------

    async def reports(self, request: Request) -> JSONResponse:
        await self.admin(request)
        store = self.gateway.store

        def view(server: Any) -> list[dict]:
            return [moderation.report_view(server.db, store, r) for r in store.all_reports()]

        return _json(await self.api.world(view))

    async def resolve_report(self, request: Request) -> Response:
        actor = await self.admin(request)
        report_id, store = request.path_params["id"], self.gateway.store
        body = await self._optional_json(request)
        if not set(body) <= {"note"}:
            raise Refusal(400, 'Send {"note"}, what you did, or nothing.')
        try:
            note = moderation.check_note(body.get("note", ""))
        except InvalidValue as e:
            raise Refusal(400, e.message) from None

        def resolve(server: Any) -> None:
            if not store.resolve_report(report_id, store.clock(), actor, note):
                raise Refusal(404, f"There is no report {report_id}.")
            server.tell_reports()

        await self.api.world(resolve)
        return _no_content()

    async def delete_report(self, request: Request) -> Response:
        await self.admin(request)
        report_id, store = request.path_params["id"], self.gateway.store

        def delete(server: Any) -> None:
            if not store.delete_report(report_id):
                raise Refusal(404, f"There is no report {report_id}.")
            server.tell_reports()

        await self.api.world(delete)
        return _no_content()

    async def _optional_json(self, request: Request) -> dict:
        """Parse a JSON request body, returning ``{}`` when the request body is empty."""
        if request.headers.get("content-length", "0") == "0" and "transfer-encoding" not in request.headers:
            return {}
        return await self.gateway.read_json(request)

    # -- usage -------------------------------------------------------------------

    async def usage(self, request: Request) -> JSONResponse:
        await self.admin(request)

        def view(server: Any) -> list[dict]:
            db = server.db
            connected = [oid for oid in sorted(set(server.online())) if db.valid(oid)]
            quotas = server.quotas_of(connected)  # Compute all quotas in a single pass.
            return [
                {"id": oid, "name": db.name(oid), "status": server.status(oid), "quota": quotas[oid]}
                for oid in connected
            ]

        return _json(await self.api.world(view))

    # -- settings ----------------------------------------------------------------

    def _settings(self, server: Any) -> dict:
        db = server.db
        return {
            "default_quota": server.default_quota,
            "default_schedules": server.default_schedules,
            "signup": self.gateway.signup_open,
            "default_grants": permissions.default_grants(db),
            NEW_PLAYER_PROTOTYPE: _chosen(db, new_player_prototype(db), prototype_problem),
            NEW_PLAYER_FEATURES: [_chosen(db, oid, feature_problem) for oid in new_player_features(db)],
            "public_url": invites.public_url(server.db),
            "world_name": world_name(server.db),
            "terms": consent.terms(server.db),
            "min_age": consent.min_age(server.db),
            "motd": motd(server.db),
            **self._password_settings(server),
            "core_locked": server.db.core_is_locked,
            "core_changes": moderation.core_changes(server.db),
        }

    @staticmethod
    def _password_settings(server: Any) -> dict:
        """Return current password policy fields for the settings payload."""
        rules = accounts.password_rules(server.db)
        return {"password_min_length": rules.min_length, "password_classes": rules.classes}

    @staticmethod
    def _check_password_settings(body: dict) -> dict:
        """Validate password policy fields from ``body`` and map them to metadata keys, or raise 400."""
        checks = {
            "password_min_length": (accounts.PASSWORD_MIN_LENGTH, accounts.check_min_length),
            "password_classes": (accounts.PASSWORD_CLASSES, accounts.check_classes),
        }
        try:
            return {key: check(body[name]) for name, (key, check) in checks.items() if name in body}
        except ValueError as e:
            raise Refusal(400, str(e)) from None

    @staticmethod
    def _new_players(db: Any, actor: int, body: dict) -> dict:
        """Validate new-player prototype/feature settings on the world thread.

        Requires wizard status (403) and raises 400 for invalid object references.
        """
        if NEW_PLAYER_PROTOTYPE not in body and NEW_PLAYER_FEATURES not in body:
            return {}
        if not db.is_wizard(actor):
            raise PermissionDenied(ONLY_WIZARDS_NEW_PLAYERS)
        checks = {
            NEW_PLAYER_PROTOTYPE: check_new_player_prototype,
            NEW_PLAYER_FEATURES: check_new_player_features,
        }
        try:
            return {key: check(db, body[key]) for key, check in checks.items() if key in body}
        except ValueError as e:
            raise Refusal(400, str(e)) from None

    def _gate_everyone(self, server: Any) -> None:
        """Notify all connected players who must re-accept updated terms (runs on the world thread)."""
        for player in sorted(set(server.online())):
            event = consent.gate(server.db, self.gateway.store, player)
            if event is not None:
                server.notify_event(player, event)

    async def settings(self, request: Request) -> JSONResponse:
        await self.admin(request)
        return _json(await self.api.world(self._settings))

    async def set_settings(self, request: Request) -> JSONResponse:
        actor = await self.admin(request)
        body = await self.gateway.read_json(request, self.gateway.limits.max_settings_body)
        if not body or not set(body) <= set(SETTINGS):
            raise Refusal(400, f"Send the settings to change: any of {', '.join(SETTINGS)}.")
        signup = body.get("signup", self.gateway.signup_open)
        if not isinstance(signup, bool):
            raise Refusal(400, "'signup' is true or false.")
        grants = None
        if "default_grants" in body:
            grants = _grants(body["default_grants"])
            if WIZARD_GRANT in grants:
                raise Refusal(400, "Wizard can't be a default grant.")
        url = None
        if "public_url" in body:
            try:
                url = invites.check_public_url(body["public_url"])
            except InvalidValue as e:
                raise Refusal(400, f"{e.message[:1].upper()}{e.message[1:]}.") from None
        name = None
        if "world_name" in body:
            try:
                name = check_world_name(body["world_name"])
            except ValueError as e:
                raise Refusal(400, str(e)) from None
        try:
            terms = consent.check_terms(body["terms"]) if "terms" in body else None
            age = consent.check_min_age(body["min_age"]) if "min_age" in body else None
            message = check_motd(body["motd"]) if "motd" in body else None
        except ValueError as e:
            raise Refusal(400, str(e)) from None
        password_rules = self._check_password_settings(body)
        if "default_schedules" in body and quota_number(body["default_schedules"]) is None:
            raise Refusal(400, f"A quota is a whole number of schedules, from 0 to {MAX_QUOTA}.")
        core_locked = body.get("core_locked")
        if "core_locked" in body and not isinstance(core_locked, bool):
            raise Refusal(400, "'core_locked' is true or false.")

        def change(server: Any) -> dict:
            db = server.db
            if core_locked is not None:  # Validate wizard-only preconditions before mutating settings.
                if not db.is_wizard(actor):
                    raise PermissionDenied(ONLY_WIZARDS_CORE)
                if CORE not in db.meta:
                    unknown = "This world has no record of its core. Upgrade it with python -m moot upgrade."
                    raise Refusal(400, unknown)
            if grants is not None:
                had = permissions.default_grants(db)
                if (ADMIN in had) != (ADMIN in grants) and not db.is_wizard(actor):
                    raise PermissionDenied(ONLY_WIZARDS_GRANT)
            new_players = self._new_players(db, actor, body)  # Validate before applying any changes.
            if "default_quota" in body:
                server.set_default_quota(body["default_quota"])  # Raises 400 on invalid quota.
            if "default_schedules" in body:
                server.set_default_schedules(body["default_schedules"])
            for key, value in password_rules.items():
                db.set_meta(key, value)
            if grants is not None:
                db.set_meta(permissions.DEFAULT_GRANTS_KEY, grants)
            for key, value in new_players.items():
                db.set_meta(key, value)
            if "public_url" in body:
                db.set_meta(invites.PUBLIC_URL, url)
            if name is not None:
                db.set_meta(WORLD_NAME, name)
            if terms is not None:
                before = consent.terms_hash(consent.terms(db))
                db.set_meta(consent.TERMS, terms)
                if consent.terms_hash(terms) not in (None, before):
                    self._gate_everyone(server)
            if age is not None:
                db.set_meta(consent.MIN_AGE, age)
            if message is not None:
                db.set_meta(MOTD, message)
            if "signup" in body:
                db.set_meta(SIGNUP, signup)  # Persist across server restarts.
            if core_locked is not None and core_locked != db.core_is_locked:
                db.set_core_locked(core_locked)
                moderation.core_changed(db, actor, core_locked, self.gateway.store.clock())
                done = "locked" if core_locked else "unlocked"
                log.warning("%s (#%d) %s the core", db.name(actor), actor, done)
                for admin in server.admins_online():  # Notify online admins immediately.
                    server.tell_parts(admin, [actor, f" {done} the core."])
            self.gateway.signup_open = signup  # Update live flag only after all writes succeed.
            return self._settings(server)

        return _json(await self.api.world(change))

    # -- invites -----------------------------------------------------------------

    def _invite(self, server: Any, invite: dict) -> dict:
        """Format a stored invite record for the admin API (runs on the world thread)."""
        db = server.db
        return {
            **invites.brief(db, invite),
            "created_by": editing.ref(db, invite["created_by"]),
            "created_at": invite["created_at"],
            "used_by": invite["used_by"],
            "valid": invites.problem(invite, self.gateway.store.clock()) is None,
        }

    async def invites(self, request: Request) -> JSONResponse:
        await self.admin(request)
        store = self.gateway.store
        return _json(
            await self.api.world(lambda server: [self._invite(server, i) for i in store.all_invites()])
        )

    async def make_invite(self, request: Request) -> JSONResponse:
        actor = await self.admin(request)
        body = await self.gateway.read_json(request)
        if not set(body) <= set(INVITE_FIELDS):
            raise Refusal(400, f"Send any of {', '.join(INVITE_FIELDS)}. An invite needs none of them.")
        uses, days, note = body.get("uses", 1), body.get("expires_in_days"), body.get("note") or ""
        store = self.gateway.store

        def make(server: Any) -> dict:
            return self._invite(server, invites.make(store, actor, uses=uses, days=days, note=note))

        return _json(await self.api.world(make), 201)

    async def delete_invite(self, request: Request) -> Response:
        await self.admin(request)
        invite_id, store = request.path_params["id"], self.gateway.store

        def delete(server: Any) -> None:
            if not store.delete_invite(invite_id):
                raise Refusal(404, f"There is no invite {invite_id}.")

        await self.api.world(delete)
        return _no_content()


def _chosen(db: Any, oid: int | None, problem: Any) -> dict | None:
    """Serialize a configured prototype or feature object ID with any validation problem, or ``None``."""
    if oid is None:
        return None
    return {"id": oid, "name": db.name(oid) if db.valid(oid) else None, "problem": problem(db, oid)}


def routes(api: AdminAPI) -> list[Route]:
    return [
        Route("/api/admin/invites", api.invites, methods=["GET"]),
        Route("/api/admin/invites", api.make_invite, methods=["POST"]),
        Route("/api/admin/invites/{id:int}", api.delete_invite, methods=["DELETE"]),
        Route("/api/admin/players", api.players, methods=["GET"]),
        Route("/api/admin/players/{id:int}", api.set_player, methods=["PUT"]),
        Route("/api/admin/players/{id:int}", api.delete_player, methods=["DELETE"]),
        Route("/api/admin/players/{id:int}/export", api.export_player, methods=["GET"]),
        Route("/api/admin/players/{id:int}/boot", api.boot, methods=["POST"]),
        Route("/api/admin/reports", api.reports, methods=["GET"]),
        Route("/api/admin/reports/{id:int}/resolve", api.resolve_report, methods=["POST"]),
        Route("/api/admin/reports/{id:int}", api.delete_report, methods=["DELETE"]),
        Route("/api/admin/settings", api.settings, methods=["GET"]),
        Route("/api/admin/settings", api.set_settings, methods=["PUT"]),
        Route("/api/admin/usage", api.usage, methods=["GET"]),
    ]
