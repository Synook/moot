"""WebAuthn passkey registration, login, and passwordless sign-up routes (`/api/passkeys/*`).

Uses `py_webauthn` to issue and verify short-lived registration and authentication
challenges, enforcing per-account passkey limits and last-login-method safety.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import os
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import (
    base64url_to_bytes,
    bytes_to_base64url,
    options_to_json_dict,
    parse_authentication_credential_json,
)
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from moot.core.world import name_problem
from moot.gateway import accounts
from moot.gateway.api import _no_content
from moot.gateway.app import (
    ACCOUNT_DISABLED,
    SIGNUP_CLOSED,
    Gateway,
    Refusal,
    _json,
    _me,
    disabled,
    world_name,
)
from moot.gateway.oidc import LEEWAY
from moot.world import invites
from moot.world.store import USER_HANDLE_BYTES

log = logging.getLogger(__name__)

PASSKEY = "passkey"  # Session key holding the active WebAuthn ceremony state.
CHALLENGE_SECONDS = 5 * 60  # Ceremony challenge lifetime in seconds.
TIMEOUT_MS = CHALLENGE_SECONDS * 1000  # Browser WebAuthn prompt timeout in milliseconds.
USED_CHALLENGES = 10_000  # Max consumed challenges retained to prevent cookie replay.
MAX_NAME = 60
MAX_PASSKEYS = 20
DEFAULT_NAME = "Passkey"
NO_ACCOUNT = 0  # Sentinel for unknown logins (no account has ID 0, so verification always fails).
TRANSPORTS = frozenset(t.value for t in AuthenticatorTransport)
LOCALHOST = "localhost"
NOT_LOGGED_IN = "Not logged in."
# User-facing refusal messages.
NO_ADDRESS = "Passkeys need an https address with a domain name. An admin sets it as the public URL."
TOO_MANY = f"You have {MAX_PASSKEYS} passkeys, the most allowed. Delete one first."
LAST_WAY = "This is your only way to log in. Set a password or add another passkey first."
BAD_NAME = f"A passkey's name is up to {MAX_NAME} characters, with no control characters."
SEND_JSON = "Send the credential as JSON, from credential.toJSON()."
REGISTER_EXPIRED = (
    f"Adding the passkey took too long. Start again and finish within {CHALLENGE_SECONDS // 60} minutes."
)
NOT_REGISTERED = "Adding this passkey failed. Try again."
REGISTERED_ALREADY = "This passkey is already added here."
SIGN_IN_EXPIRED = (
    f"Logging in took too long. Start again and finish within {CHALLENGE_SECONDS // 60} minutes."
)
NOT_A_PASSKEY = "This is not a passkey credential."
UNKNOWN = "This passkey is unknown here."
NOT_THEIRS = "This passkey is for another account."
DID_NOT_SIGN_IN = "This passkey can't log in here."
TWICE = "This passkey was used twice at once. Try again."
LOGGED_IN = "You are logged in already. Log out to sign up."
SIGNUP_EXPIRED = f"Signing up took too long. Start again and finish within {CHALLENGE_SECONDS // 60} minutes."
LOGIN_TAKEN = "That login is taken."


@dataclass(frozen=True)
class RelyingParty:
    """WebAuthn Relying Party metadata for this world."""

    id: str  # Domain/host (rpId).
    origin: str  # Serialized browser origin (scheme, host, and non-default port).
    name: str


def _origin(url: str) -> tuple[str, str] | None:
    """Parse ``url`` into ``(host, serialized_origin)`` without default ports, or ``None`` if invalid."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        return None
    default = 443 if parts.scheme == "https" else 80
    return host, f"{parts.scheme}://{host}" + ("" if port in (None, default) else f":{port}")


def request_origin(conn: HTTPConnection) -> str | None:
    """Extract the request's origin from the ``Origin`` header, falling back to scheme and ``Host``."""
    origin = conn.headers.get("origin")
    if origin is None:
        host = conn.headers.get("host")
        origin = None if host is None else f"{conn.url.scheme}://{host}"
    return origin


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def relying_party(db: Any, origin: str | None) -> RelyingParty | None:
    """Resolve the WebAuthn ``RelyingParty`` from ``public_url`` or a ``localhost`` request ``origin``.

    Returns ``None`` if the host is an IP address or uses plain HTTP on a non-localhost domain.
    """
    address = invites.public_url(db)
    found = _origin(address) if address is not None else (_origin(origin) if origin else None)
    if found is None:
        return None
    host, serialized = found
    if address is None and host != LOCALHOST:
        return None
    if _is_ip(host) or (not serialized.startswith("https://") and host != LOCALHOST):
        return None
    return RelyingParty(host, serialized, world_name(db))


def available(db: Any, conn: HTTPConnection) -> bool:
    """Return whether WebAuthn passkeys are available for the world and ``conn``'s origin."""
    return relying_party(db, request_origin(conn)) is not None


def check_name(value: Any) -> str:
    """Normalize and validate a passkey label (defaulting to ``DEFAULT_NAME``), or raise 400."""
    if value is None:
        return DEFAULT_NAME
    name = " ".join(value.split()) if isinstance(value, str) else None
    if name is None or len(name) > MAX_NAME or any(unicodedata.category(c)[0] == "C" for c in name):
        raise Refusal(400, BAD_NAME)
    return name or DEFAULT_NAME


def view(passkey: dict) -> dict:
    """Serialize a passkey record for API responses."""
    return {key: passkey[key] for key in ("id", "name", "created_at", "last_used", "transports")}


def _transports(credential: dict) -> list[str]:
    """Extract valid WebAuthn authenticator transport names from a registration credential."""
    response = credential.get("response")
    said = response.get("transports") if isinstance(response, dict) else None
    if not isinstance(said, list):
        return []
    return sorted({t for t in said if isinstance(t, str) and t in TRANSPORTS})


def _descriptors(passkeys: list[dict]) -> list[PublicKeyCredentialDescriptor]:
    return [
        PublicKeyCredentialDescriptor(
            id=p["credential_id"],
            transports=[AuthenticatorTransport(t) for t in p["transports"] if t in TRANSPORTS] or None,
        )
        for p in passkeys
    ]


def identity_signs_in(gateway: Gateway, identities: list[dict]) -> bool:
    """Return whether any identity in ``identities`` matches the currently configured OIDC provider."""
    return gateway.oidc is not None and any(i["issuer"] == gateway.oidc.issuer for i in identities)


class Passkeys:
    """WebAuthn passkey HTTP handlers backed by a ``Gateway``."""

    def __init__(self, gateway: Gateway):
        self.gateway = gateway
        self._used: OrderedDict[str, float] = OrderedDict()  # Maps used challenge -> timestamp.

    async def account(self, request: Request) -> dict:
        account = await self.gateway.session_account(request)
        if account is None:
            raise Refusal(401, NOT_LOGGED_IN)
        return account

    async def _optional_json(self, request: Request) -> dict:
        """Parse a JSON request body, returning ``{}`` when the request body is empty."""
        if request.headers.get("content-length", "0") == "0" and "transfer-encoding" not in request.headers:
            return {}
        return await self.gateway.read_json(request)

    def _relying_party(self, server: Any, origin: str | None) -> RelyingParty:
        """Resolve the relying party for ``origin`` on the world thread, or raise 409."""
        rp = relying_party(server.db, origin)
        if rp is None:
            raise Refusal(409, NO_ADDRESS)
        return rp

    # -- ceremony state ------------------------------------------------------------

    def _begin(
        self,
        request: Request,
        kind: str,
        challenge: bytes,
        rp: RelyingParty,
        account: int | None,
        **more: Any,
    ):
        """Store an in-progress WebAuthn ceremony in the session cookie."""
        request.session[PASSKEY] = {
            "kind": kind,
            "challenge": bytes_to_base64url(challenge),
            "rp_id": rp.id,
            "origin": rp.origin,
            "account": account,
            "at": self.gateway.clock(),
            **more,
        }

    def _end(self, request: Request, kind: str) -> dict | None:
        """Pop and validate an unexpired, single-use ``kind`` ceremony from the session, else ``None``."""
        pending = request.session.pop(PASSKEY, None)
        now = self.gateway.clock()
        if (
            not isinstance(pending, dict)
            or pending.get("kind") != kind
            or not all(isinstance(pending.get(k), str) for k in ("challenge", "rp_id", "origin"))
            or not isinstance(pending.get("at"), (int, float))
            or not now - CHALLENGE_SECONDS < pending["at"] <= now + LEEWAY
        ):
            return None
        account = pending.get("account")
        if account is not None and type(account) is not int:
            return None
        return pending if self._first_use(pending["challenge"], now) else None

    def _first_use(self, challenge: str, now: float) -> bool:
        """Record ``challenge`` as consumed; returns False if replayed (even with an older session cookie)."""
        while self._used and next(iter(self._used.values())) <= now - CHALLENGE_SECONDS - LEEWAY:
            self._used.popitem(last=False)  # Already expired by timestamp check.
        if challenge in self._used:
            return False
        self._used[challenge] = now
        while len(self._used) > USED_CHALLENGES:
            self._used.popitem(last=False)
        return True

    # -- registration --------------------------------------------------------------

    async def register_options(self, request: Request) -> JSONResponse:
        gateway, store = self.gateway, self.gateway.store
        account = await self.account(request)
        if await self._optional_json(request):
            raise Refusal(400, "Send nothing, or {}.")
        origin = request_origin(request)

        def look(server: Any) -> tuple[RelyingParty, bytes, list[dict]]:
            rp = self._relying_party(server, origin)
            handle = store.webauthn_user(account["id"])
            if handle is None:
                raise Refusal(401, NOT_LOGGED_IN)  # Account was deleted.
            mine = store.passkeys_for(account["id"])
            if len(mine) >= MAX_PASSKEYS:
                raise Refusal(409, TOO_MANY)
            return rp, handle, mine

        rp, handle, mine = await gateway.on_world(look)
        options = generate_registration_options(
            rp_id=rp.id,
            rp_name=rp.name,
            user_name=account["login"],
            user_id=handle,
            user_display_name=account["login"],
            timeout=TIMEOUT_MS,
            attestation=AttestationConveyancePreference.NONE,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.PREFERRED,
            ),
            exclude_credentials=_descriptors(mine),
        )
        self._begin(request, "register", options.challenge, rp, account["id"])
        return _json({"options": options_to_json_dict(options)})

    async def register(self, request: Request) -> JSONResponse:
        gateway, store = self.gateway, self.gateway.store
        account = await self.account(request)
        body = await gateway.read_json(request)
        if not set(body) <= {"name", "credential"}:
            raise Refusal(400, 'Send {"name", "credential"}, with the credential from the browser.')
        name = check_name(body.get("name"))
        credential = body.get("credential")
        if not isinstance(credential, dict):
            raise Refusal(400, SEND_JSON)
        pending = self._end(request, "register")
        if pending is None or pending["account"] != account["id"]:
            raise Refusal(400, REGISTER_EXPIRED)
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(pending["challenge"]),
                expected_rp_id=pending["rp_id"],
                expected_origin=pending["origin"],
            )
        except Exception as e:  # Client input is untrusted; reject any verification error.
            log.warning("Registering a passkey for %s failed: %s", account["login"], e)
            raise Refusal(400, NOT_REGISTERED) from None
        transports = _transports(credential)

        def keep(server: Any) -> dict:
            if store.account_by_id(account["id"]) is None:
                raise Refusal(401, NOT_LOGGED_IN)
            if store.count_passkeys(account["id"]) >= MAX_PASSKEYS:
                raise Refusal(409, TOO_MANY)
            made = store.create_passkey(
                account["id"],
                verified.credential_id,
                verified.credential_public_key,
                sign_count=verified.sign_count,
                transports=transports,
                name=name,
            )
            if made is None:
                raise Refusal(409, REGISTERED_ALREADY)
            return made

        return _json(view(await gateway.on_world(keep)), 201)

    # -- passkey management -----------------------------------------------------------

    async def list_passkeys(self, request: Request) -> JSONResponse:
        account, store = await self.account(request), self.gateway.store
        found = await self.gateway.on_world(lambda server: store.passkeys_for(account["id"]))
        return _json([view(p) for p in found])

    async def delete(self, request: Request) -> Response:
        gateway, store = self.gateway, self.gateway.store
        account = await self.account(request)
        passkey_id = request.path_params["id"]

        def delete(server: Any) -> None:
            mine = store.passkeys_for(account["id"])
            if not any(p["id"] == passkey_id for p in mine):
                raise Refusal(404, f"You have no passkey {passkey_id}.")
            current = store.account_by_id(account["id"])
            others = (
                len(mine) > 1
                or (current is not None and current["password_hash"] is not None)
                or identity_signs_in(gateway, store.identities_for(account["id"]))
            )
            if not others:
                raise Refusal(409, LAST_WAY)
            store.delete_passkey(passkey_id, account["id"])

        await gateway.on_world(delete)
        return _no_content()

    # -- authentication -----------------------------------------------------------------

    async def login_options(self, request: Request) -> JSONResponse:
        gateway, store = self.gateway, self.gateway.store
        gateway.attempt(request)
        body = await self._optional_json(request)
        if not set(body) <= {"login"}:
            raise Refusal(400, 'Send {"login"}, or nothing for a discoverable passkey.')
        login = body.get("login")
        if login is not None and not isinstance(login, str):
            raise Refusal(400, "A login is text.")
        login = (login or "").strip() or None
        origin = request_origin(request)

        def look(server: Any) -> tuple[RelyingParty, int | None]:
            # Always run the same DB lookup and return identical discoverable-credential options so
            # responses do not reveal whether a login exists or has passkeys registered.
            rp = self._relying_party(server, origin)
            account = store.account_by_login(login or "")  # Keep DB work uniform when login is omitted.
            if login is None:
                return rp, None
            return rp, NO_ACCOUNT if account is None else account["id"]

        rp, account_id = await gateway.on_world(look)
        options = generate_authentication_options(
            rp_id=rp.id,
            timeout=TIMEOUT_MS,
            allow_credentials=[],
            user_verification=UserVerificationRequirement.PREFERRED,
        )
        self._begin(request, "login", options.challenge, rp, account_id)
        return _json({"options": options_to_json_dict(options)})

    async def login(self, request: Request) -> JSONResponse:
        gateway, store = self.gateway, self.gateway.store
        gateway.attempt(request)
        body = await gateway.read_json(request)
        if not set(body) <= {"credential"}:
            raise Refusal(400, 'Send {"credential"} from the browser.')
        credential = body.get("credential")
        if not isinstance(credential, dict):
            raise Refusal(400, SEND_JSON)
        pending = self._end(request, "login")
        if pending is None:
            raise Refusal(400, SIGN_IN_EXPIRED)
        try:
            parsed = parse_authentication_credential_json(credential)
        except Exception:
            raise Refusal(400, NOT_A_PASSKEY) from None

        def find(server: Any) -> tuple[dict | None, bytes | None]:
            passkey = store.passkey(parsed.raw_id)
            if passkey is None or store.account_by_id(passkey["account"]) is None:
                return None, None
            return passkey, store.webauthn_user(passkey["account"])

        passkey, handle = await gateway.on_world(find)
        if passkey is None:
            raise Refusal(401, UNKNOWN)
        if pending["account"] is not None and passkey["account"] != pending["account"]:
            raise Refusal(401, NOT_THEIRS)
        given = parsed.response.user_handle
        if given is not None and (handle is None or not hmac.compare_digest(given, handle)):
            raise Refusal(401, NOT_THEIRS)
        try:
            verified = verify_authentication_response(
                credential=parsed,
                expected_challenge=base64url_to_bytes(pending["challenge"]),
                expected_rp_id=pending["rp_id"],
                expected_origin=pending["origin"],
                credential_public_key=passkey["public_key"],
                credential_current_sign_count=passkey["sign_count"],
            )
        except Exception as e:  # Client input is untrusted; reject any verification error.
            log.warning("Signing in with passkey %s failed: %s", passkey["id"], e)
            raise Refusal(401, DID_NOT_SIGN_IN) from None

        def use(server: Any) -> dict | None:
            if not store.use_passkey(
                passkey["id"], verified.new_sign_count, passkey["sign_count"], store.clock()
            ):
                return None
            return gateway._account(server, account_id=passkey["account"])

        account = await gateway.on_world(use)
        if account is None:
            raise Refusal(401, TWICE)
        if disabled(account):  # Check only after verification to avoid leaking account status.
            raise Refusal(403, ACCOUNT_DISABLED)
        gateway.log_in(request, account)
        return _json(_me(account))

    # -- passwordless sign-up -----------------------------------------------------------

    async def signup_options(self, request: Request) -> JSONResponse:
        gateway = self.gateway
        if await gateway.session_account(request) is not None:
            raise Refusal(409, LOGGED_IN)
        gateway.refuse_oidc_only()
        body = await gateway.read_json(request)
        if not set(body) <= {"login", "invite", "accept"}:
            raise Refusal(400, 'Send {"login"}, and "invite" and "accept" where they are needed.')
        code = await gateway.admit(request, body)
        login = body.get("login")
        if not isinstance(login, str):
            raise Refusal(400, "Enter a login.")
        login = login.strip()
        try:
            accounts.check_login(login)
            problem = name_problem(login)  # Initial player name matches login.
            if problem is not None:
                raise accounts.AccountError(problem)
        except accounts.AccountError as e:
            raise Refusal(400, str(e)) from None
        gateway.check_new_account(request, code)  # Pre-check daily cap; slot is reserved on completion.
        await gateway.check_free(login, code)
        origin = request_origin(request)
        rp = await gateway.on_world(lambda server: self._relying_party(server, origin))
        handle = os.urandom(USER_HANDLE_BYTES)  # Assigned to the account on signup completion.
        options = generate_registration_options(
            rp_id=rp.id,
            rp_name=rp.name,
            user_name=login,
            user_id=handle,
            user_display_name=login,
            timeout=TIMEOUT_MS,
            attestation=AttestationConveyancePreference.NONE,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.PREFERRED,
            ),
        )
        more = {"login": login, "invite": code, "accept": body.get("accept") is True}
        self._begin(request, "signup", options.challenge, rp, None, handle=bytes_to_base64url(handle), **more)
        return _json({"options": options_to_json_dict(options)})

    async def signup(self, request: Request) -> JSONResponse:
        gateway, store = self.gateway, self.gateway.store
        gateway.attempt(request)
        body = await gateway.read_json(request)
        if not set(body) <= {"name", "credential"}:
            raise Refusal(400, 'Send {"credential"} from the browser, and a "name" if you like.')
        name = check_name(body.get("name"))
        credential = body.get("credential")
        if not isinstance(credential, dict):
            raise Refusal(400, SEND_JSON)
        pending = _signing_up(self._end(request, "signup"))
        if pending is None:
            raise Refusal(400, SIGNUP_EXPIRED)
        login, code, accept, handle = (pending[k] for k in ("login", "invite", "accept", "handle"))
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(pending["challenge"]),
                expected_rp_id=pending["rp_id"],
                expected_origin=pending["origin"],
            )
        except Exception as e:  # Client input is untrusted; reject any verification error.
            log.warning("Signing up %s with a passkey failed: %s", login, e)
            raise Refusal(400, NOT_REGISTERED) from None
        transports = _transports(credential)

        def keep(account: dict) -> Refusal | None:
            # Runs inside the account-creation transaction to bind user handle and passkey atomically.
            store.set_webauthn_user(account["id"], handle)
            made = store.create_passkey(
                account["id"],
                verified.credential_id,
                verified.credential_public_key,
                sign_count=verified.sign_count,
                transports=transports,
                name=name,
            )
            return None if made is not None else Refusal(409, REGISTERED_ALREADY)

        def make(server: Any) -> dict | None:
            gateway.refuse_oidc_only()
            if not gateway.signup_open and code is None:
                raise Refusal(403, SIGNUP_CLOSED)
            if store.passkey(verified.credential_id) is not None:  # Fail before creating a player object.
                raise Refusal(409, REGISTERED_ALREADY)
            return gateway._signup(server, login, None, code, accept=accept, keep=keep)

        with gateway.new_account(request, code):
            account = await gateway.on_world(make)
            if account is None:
                raise Refusal(409, LOGIN_TAKEN)
        gateway.log_in(request, account)
        return _json(_me(account), 201)


def _signing_up(pending: dict | None) -> dict | None:
    """Validate and decode the signup-specific fields of a pending passkey ceremony, or return ``None``."""
    if pending is None:
        return None
    login, code, handle = pending.get("login"), pending.get("invite"), pending.get("handle")
    if not isinstance(login, str) or not (code is None or isinstance(code, str)):
        return None
    if not isinstance(pending.get("accept"), bool) or not isinstance(handle, str):
        return None
    try:
        raw = base64url_to_bytes(handle)
    except ValueError:  # Includes binascii.Error.
        return None
    return {**pending, "handle": raw} if len(raw) == USER_HANDLE_BYTES else None


def routes(api: Passkeys) -> list[Route]:
    return [
        Route("/api/passkeys", api.list_passkeys, methods=["GET"]),
        Route("/api/passkeys/{id:int}", api.delete, methods=["DELETE"]),
        Route("/api/passkeys/register/options", api.register_options, methods=["POST"]),
        Route("/api/passkeys/register", api.register, methods=["POST"]),
        Route("/api/passkeys/login/options", api.login_options, methods=["POST"]),
        Route("/api/passkeys/login", api.login, methods=["POST"]),
        Route("/api/passkeys/signup/options", api.signup_options, methods=["POST"]),
        Route("/api/passkeys/signup", api.signup, methods=["POST"]),
    ]
