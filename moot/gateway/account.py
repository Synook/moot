"""Self-service account HTTP routes (`/api/account/*`).

Handles terms acceptance, full account JSON export, and account self-deletion.
All routes require an authenticated session (401).
"""

from __future__ import annotations

import json
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from moot.gateway import accounts, consent, passkeys
from moot.gateway.api import EditingAPI, _no_content
from moot.gateway.app import Gateway, Refusal
from moot.world import moderation
from moot.world.server import DELETED

DELETE_FIELDS = ("confirm", "password", "objects")
OBJECTS_CHOICE = 'Choose what happens to what you own: "delete" or "keep".'


def export_account(gateway: Gateway, server: Any, account: dict) -> dict:
    """Build the JSON export payload for ``account`` (runs on the world thread)."""
    db, store, oid = server.db, gateway.store, account["obj"]
    db.obj(oid)  # Returns 404 if the player object no longer exists.
    return {
        "account": {
            "login": account["login"],
            "created_at": account["created_at"],
            "identity": gateway.identity(store.identities_for(account["id"])),
            "accepted_at": account["accepted_at"],
            "passkeys": [passkeys.view(p) for p in store.passkeys_for(account["id"])],
        },
        "player": {"id": oid, "name": db.name(oid)},
        "objects": moderation.export_player(db, oid, clock=store.clock),
    }


def download(data: dict, login: str) -> Response:
    """Return ``data`` as a downloadable ``moot-<login>.json`` attachment response."""
    return Response(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="moot-{login}.json"',
            "Cache-Control": "no-store",
        },
    )


def objects_choice(body: dict) -> str:
    """Validate and return the ``objects`` disposition ("delete" or "keep") from ``body``, or raise 400."""
    objects = body.get("objects")
    if objects not in moderation.OBJECTS:
        raise Refusal(400, OBJECTS_CHOICE)
    return objects


class Account:
    """Self-service account HTTP handlers backed by a ``Gateway``."""

    def __init__(self, gateway: Gateway):
        self.gateway = gateway
        self.api = EditingAPI(gateway)  # Reused to translate WorldError exceptions into HTTP Refusals.

    async def account(self, request: Request) -> dict:
        account = await self.gateway.session_account(request)
        if account is None:
            raise Refusal(401, "Not logged in.")
        return account

    async def accept(self, request: Request) -> Response:
        gateway = self.gateway
        account = await self.account(request)
        await gateway.read_json(request)  # Require JSON body as a cross-site request safeguard.

        def accept(server: Any) -> None:
            store = gateway.store
            store.accept(account["id"], store.clock(), consent.terms_hash(consent.terms(server.db)))

        await gateway.on_world(accept)
        return _no_content()

    async def export(self, request: Request) -> Response:
        account = await self.account(request)
        data = await self.api.world(lambda server: export_account(self.gateway, server, account))
        return download(data, account["login"])

    async def delete(self, request: Request) -> Response:
        gateway = self.gateway
        account = await self.account(request)
        body = await gateway.read_json(request)
        if not set(body) <= set(DELETE_FIELDS):
            raise Refusal(400, 'Send {"confirm": your login, "objects": "delete" or "keep", "password"}.')
        confirm = body.get("confirm")
        if not isinstance(confirm, str) or confirm.strip().lower() != account["login"].lower():
            raise Refusal(400, f"Type {account['login']} to confirm.")
        objects = objects_choice(body)
        gateway.attempt(request)  # Rate-limit because this endpoint verifies the password.
        if account["password_hash"] is not None:
            password = body.get("password")
            if not isinstance(password, str):
                raise Refusal(400, "Enter your password too.")
            if await gateway.hash(accounts.check, account, password) is None:
                raise Refusal(403, "That password is wrong.")

        def delete(server: Any) -> None:
            if gateway.store.account_by_id(account["id"]) is None:
                raise Refusal(404, "This account is already deleted.")
            moderation.delete_player(server, account["obj"], objects)  # Raises 409 if protected.
            server.persist()  # Commit account deletion and player changes in one transaction.

        await self.api.world(delete)
        request.session.clear()
        gateway.close_sessions(account["id"], DELETED)
        return _no_content()


def routes(api: Account) -> list[Route]:
    return [
        Route("/api/account/accept", api.accept, methods=["POST"]),
        Route("/api/account/export", api.export, methods=["GET"]),
        Route("/api/account", api.delete, methods=["DELETE"]),
    ]
