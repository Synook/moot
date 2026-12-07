"""OIDC sign-in callback, account linking, and post-provider name-selection routes.

Bridges `moot.gateway.oidc` callbacks to `Store` accounts and sessions, handling
new-user signup completion, existing-account login, and provider linking/unlinking.
"""

from __future__ import annotations

import hmac
import logging
import secrets
from collections import OrderedDict
from typing import Any
from urllib.parse import urlencode

from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from moot.core.world import name_problem
from moot.gateway import accounts, consent, passkeys
from moot.gateway.api import _no_content
from moot.gateway.app import SIGNUP_CLOSED, Gateway, Refusal, _json, _me, disabled, version, world_name
from moot.gateway.oidc import FLOW_SECONDS, LEEWAY, Identity, Provider, SignInFailed, _said, suggested_login
from moot.world import invites

log = logging.getLogger(__name__)

LOGIN = "oidc_login"  # Session key for an in-progress OIDC login/link flow.
PENDING = "oidc_signup"  # Session key for an OIDC signup awaiting login selection.
USED_STATES = 10_000  # Max consumed state tokens retained to prevent callback replay.
MAX_CODE = 2048  # Max length for an OAuth2 authorization code.
NO_PROVIDER = "This world has no provider to log in with."
NOT_LOGGED_IN = "Not logged in."
# Refusal messages when removing an account's last remaining login method.
UNLINK_LAST = "Set a password or add a passkey first. Otherwise you can't log in."
REMOVE_LAST = "Add a passkey first. Otherwise you can't log in."


def _redirect(path: str, **query: str) -> RedirectResponse:
    url = f"{path}?{urlencode(query)}" if query else path
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})


def _fresh(record: Any, at: float, keys: tuple[str, ...]) -> bool:
    """Return whether ``record`` is a dict containing string ``keys`` created within ``FLOW_SECONDS``."""
    if not isinstance(record, dict) or not all(isinstance(record.get(k), str) for k in keys):
        return False
    made = record.get("at")
    return isinstance(made, (int, float)) and at - FLOW_SECONDS < made <= at + LEEWAY


class SignIn:
    """HTTP handlers for auth discovery, OIDC flows, provider linking, and password updates."""

    def __init__(self, gateway: Gateway):
        self.gateway = gateway
        self._used: OrderedDict[str, float] = OrderedDict()  # Maps used state token -> timestamp.

    def provider(self) -> Provider:
        if self.gateway.oidc is None:
            raise Refusal(404, NO_PROVIDER)
        return self.gateway.oidc

    async def account(self, request: Request) -> dict:
        account = await self.gateway.session_account(request)
        if account is None:
            raise Refusal(401, NOT_LOGGED_IN)
        return account

    # -- auth discovery ------------------------------------------------------------

    async def auth(self, request: Request) -> JSONResponse:
        gateway = self.gateway
        oidc = None if gateway.oidc is None else {"name": gateway.oidc.name}
        world, asked, rules, keys = await gateway.on_world(
            lambda server: (
                world_name(server.db),
                consent.asked(server.db),
                accounts.password_rules(server.db).to_json(),
                passkeys.available(server.db, request),
            )
        )
        return _json(
            {
                "world": world,
                "password": not gateway.oidc_only,
                "oidc": oidc,
                "signup": gateway.signup_open,
                "consent": asked,
                "version": version(),
                "password_rules": rules,
                "passkeys": keys,
            }
        )

    # -- OIDC login and callback -------------------------------------------------

    async def login(self, request: Request) -> Response:
        provider = self.provider()
        try:
            self.gateway.attempt(request)
        except Refusal as refused:
            if refused.status != 429:
                raise
            return _redirect("/", error="rate-limited")
        code = request.query_params.get("invite") or None
        if code is not None and not invites.looks_like_code(code):
            return _redirect("/", error="invite")
        state, nonce, verifier = (
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(48),
        )
        try:
            url = await provider.authorization_url(state, nonce, verifier)
        except SignInFailed as e:
            log.warning("Could not start signing in with %s: %s", provider.name, e)
            return _redirect("/", error="oidc")
        request.session[LOGIN] = {
            "state": state,
            "nonce": nonce,
            "verifier": verifier,
            "invite": code,
            "link": request.query_params.get("link") == "1",
            "at": provider.clock(),
        }
        return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})

    def _first_use(self, state: str, now: float) -> bool:
        """Record ``state`` as consumed; returns False if replayed (even with an older session cookie)."""
        while self._used and next(iter(self._used.values())) <= now - FLOW_SECONDS - LEEWAY:
            self._used.popitem(last=False)  # Already expired by timestamp check.
        if state in self._used:
            return False
        self._used[state] = now
        while len(self._used) > USED_STATES:
            self._used.popitem(last=False)
        return True

    def _check(self, started: Any, params: Any, now: float) -> dict:
        """Validate OIDC callback ``params`` against session flow ``started``, or raise ``SignInFailed``."""
        if not _fresh(started, now, ("state", "nonce", "verifier")):
            raise SignInFailed("no sign-in was under way in this session, or it took too long")
        state = params.get("state", "")
        if not hmac.compare_digest(state.encode(), started["state"].encode()):
            raise SignInFailed("the state is not the one this session sent")
        if not self._first_use(started["state"], now):
            raise SignInFailed("the state has been used already")
        if "error" in params:
            raise SignInFailed(
                f"the provider refused: {_said(params['error'])} {_said(params.get('error_description', ''))}"
            )
        code = params.get("code", "")
        if not code or len(code) > MAX_CODE:
            raise SignInFailed("the provider sent no code")
        return started

    async def callback(self, request: Request) -> Response:
        provider = self.provider()
        started = request.session.pop(LOGIN, None)  # Consume flow state unconditionally.
        params = request.query_params
        try:
            flow = self._check(started, params, provider.clock())
            identity = await provider.identify(
                params["code"], flow["verifier"], flow["nonce"], params.get("iss")
            )
        except SignInFailed as e:
            log.warning("Signing in with %s failed: %s", provider.name, e)
            return _redirect("/", error="oidc")
        return await self._arrived(request, provider, identity, flow)

    async def _arrived(
        self, request: Request, provider: Provider, identity: Identity, flow: dict
    ) -> Response:
        """Complete an OIDC callback by logging in, linking an account, or starting name selection."""
        gateway, store = self.gateway, self.gateway.store
        linking = await gateway.session_account(request) if flow.get("link") is True else None
        code = flow.get("invite") if isinstance(flow.get("invite"), str) else None

        def decide(server: Any) -> tuple[dict[str, str], dict | None]:
            found = store.identity(identity.issuer, identity.subject)
            if linking is not None:
                if found is not None:
                    mine = found["account"] == linking["id"]
                    return ({"linked": "1"} if mine else {"error": "identity-taken"}), None
                if any(i["issuer"] == identity.issuer for i in store.identities_for(linking["id"])):
                    return {"error": "already-linked"}, None
                made = store.create_identity(
                    identity.issuer, identity.subject, linking["id"], identity.username
                )
                return ({"linked": "1"} if made else {"error": "identity-taken"}), None
            if found is not None:
                account = gateway._account(server, account_id=found["account"])
                if account is None:
                    log.warning("Identity %s at %s is no account's", found["id"], identity.issuer)
                    return {"error": "oidc"}, None
                if disabled(account):
                    return {"error": "disabled"}, None
                if identity.username is not None and identity.username != found["username"]:
                    store.set_identity_username(found["id"], identity.username)
                return {}, account
            if code is not None:
                if invites.problem(invites.find(store, code), store.clock()) is not None:
                    return {"error": "invite", "invite": code}, None
            elif not gateway.signup_open:
                return {"error": "signup-closed"}, None
            return {"signup": "oidc"}, None

        query, account = await gateway.on_world(decide)
        if account is not None:
            gateway.log_in(request, account)
        elif query == {"signup": "oidc"}:
            request.session[PENDING] = {
                "issuer": identity.issuer,
                "subject": identity.subject,
                "username": identity.username,
                "invite": code,
                "at": provider.clock(),
            }
        return _redirect("/", **query)

    # -- pending OIDC sign-up ----------------------------------------------------

    def _pending(self, request: Request, provider: Provider) -> dict | None:
        """Return the valid pending OIDC sign-up from the session, clearing it if expired or mismatched."""
        pending = request.session.get(PENDING)
        if (
            not isinstance(pending, dict)
            or not _fresh(pending, provider.clock(), ("issuer", "subject"))
            or pending["issuer"] != provider.issuer
        ):
            request.session.pop(PENDING, None)
            return None
        return pending

    async def pending(self, request: Request) -> JSONResponse:
        provider = self.provider()
        pending = self._pending(request, provider)
        if pending is None:
            raise Refusal(404, f"There is no sign-up with {provider.name} to finish.")
        username = pending.get("username") if isinstance(pending.get("username"), str) else None
        return _json(
            {
                "provider": provider.name,
                "username": username,
                "login": suggested_login(username),
                "invite": pending.get("invite") if isinstance(pending.get("invite"), str) else None,
                "expires_at": pending["at"] + FLOW_SECONDS,
            }
        )

    async def complete(self, request: Request) -> JSONResponse:
        provider, gateway = self.provider(), self.gateway
        body = await gateway.read_json(request)
        pending = self._pending(request, provider)
        if pending is None:
            raise Refusal(
                403,
                f"Log in with {provider.name} first. A sign-up waits {FLOW_SECONDS // 60} minutes at most.",
            )
        code = body["invite"] if "invite" in body else pending.get("invite")
        if code == "":
            code = None
        if code is not None and not isinstance(code, str):
            raise Refusal(400, "An invite is a code.")
        if not gateway.signup_open and code is None:
            raise Refusal(403, SIGNUP_CLOSED)
        await gateway.check_consent(body)
        gateway.attempt(request)
        login = body.get("login")
        if not isinstance(login, str):
            raise Refusal(400, "Choose a login. It is the name you play as.")
        login = login.strip()
        try:
            accounts.check_login(login)
            problem = name_problem(login)  # Initial player name matches login.
            if problem is not None:
                raise accounts.AccountError(problem)
        except accounts.AccountError as e:
            raise Refusal(400, str(e)) from None
        if code is not None:
            problem = await gateway.on_world(lambda server: gateway._invite_problem(code))
            if problem is not None:
                raise Refusal(403, problem)
        with gateway.new_account(request, code):
            taken = await gateway.on_world(lambda server: gateway._taken(server, login))
            if taken is not None:
                raise Refusal(409, taken)
            identity = Identity(pending["issuer"], pending["subject"], pending.get("username"))
            accept = body.get("accept") is True
            account = await gateway.on_world(
                lambda server: gateway._signup(server, login, None, code, identity, accept=accept)
            )
            if account is None:
                raise Refusal(409, "That login is taken.")
        gateway.log_in(request, account)  # Clears PENDING signup state along with the old session.
        return _json(_me(account), 201)

    # -- account credentials -----------------------------------------------------

    async def unlink(self, request: Request) -> Response:
        gateway, store = self.gateway, self.gateway.store
        account = await self.account(request)

        def unlink(server: Any) -> None:
            identity = gateway.identity_of(store.identities_for(account["id"]))
            if identity is None:
                raise Refusal(404, "This account has no provider linked.")
            current = store.account_by_id(account["id"])
            no_password = current is None or current["password_hash"] is None
            if no_password and not store.count_passkeys(account["id"]):
                raise Refusal(409, UNLINK_LAST)
            store.delete_identity(identity["id"])

        await gateway.on_world(unlink)
        return _no_content()

    async def set_password(self, request: Request) -> Response:
        gateway, store = self.gateway, self.gateway.store
        account = await self.account(request)
        body = await gateway.read_json(request)
        if not set(body) <= {"password", "current"}:
            raise Refusal(400, 'Send {"password"}, with {"current"} when the account has one.')
        gateway.attempt(request)
        password, current = body.get("password"), body.get("current")
        if password is None and "password" in body:
            return await self._remove_password(request, account, current)
        if not isinstance(password, str):
            raise Refusal(400, "Give the new password, or null for none.")
        rules = await gateway.on_world(lambda server: accounts.password_rules(server.db))
        try:
            accounts.check_new_password(password, account["login"], rules)
        except accounts.AccountError as e:
            raise Refusal(400, str(e)) from None
        if account["password_hash"] is not None:
            if not isinstance(current, str):
                raise Refusal(400, "Enter your current password too.")
            if await gateway.hash(accounts.check, account, current) is None:
                raise Refusal(403, "That is not your current password.")
        password_hash = await gateway.hash(accounts.hash_password, password)

        def change(server: Any) -> dict | None:
            if not store.set_password(account["id"], password_hash, account["password_hash"]):
                return None
            return gateway._account(server, account_id=account["id"])

        changed = await gateway.on_world(change)
        if changed is None:
            raise Refusal(409, "The password changed in the meantime. Try again.")
        sid = request.session.get("sid")
        request.session["stamp"] = accounts.session_stamp(changed)  # Keep current session valid.
        gateway.close_sessions(changed["id"], "Your password changed. Log in again.", but=sid)
        return _no_content()

    async def _remove_password(self, request: Request, account: dict, current: Any) -> Response:
        """Remove the account's password (when ``"password": null``) if another login method exists."""
        gateway, store = self.gateway, self.gateway.store
        if account["password_hash"] is None:
            return _no_content()
        if not isinstance(current, str):
            raise Refusal(400, "Enter your current password too.")
        if await gateway.hash(accounts.check, account, current) is None:
            raise Refusal(403, "That is not your current password.")

        def remove(server: Any) -> dict | None:
            identities = store.identities_for(account["id"])
            if not store.count_passkeys(account["id"]) and not passkeys.identity_signs_in(
                gateway, identities
            ):
                raise Refusal(409, REMOVE_LAST)
            if not store.set_password(account["id"], None, account["password_hash"]):
                return None
            return gateway._account(server, account_id=account["id"])

        changed = await gateway.on_world(remove)
        if changed is None:
            raise Refusal(409, "The password changed in the meantime. Try again.")
        sid = request.session.get("sid")
        request.session["stamp"] = accounts.session_stamp(changed)  # Keep current session valid.
        gateway.close_sessions(changed["id"], "Your password was removed. Log in again.", but=sid)
        return _no_content()


def routes(api: SignIn) -> list[Route]:
    return [
        Route("/api/auth", api.auth, methods=["GET"]),
        Route("/auth/oidc/login", api.login, methods=["GET"]),
        Route("/auth/oidc/callback", api.callback, methods=["GET"]),
        Route("/api/signup/oidc", api.pending, methods=["GET"]),
        Route("/api/signup/oidc", api.complete, methods=["POST"]),
        Route("/api/account/identity", api.unlink, methods=["DELETE"]),
        Route("/api/account/password", api.set_password, methods=["PUT"]),
    ]
