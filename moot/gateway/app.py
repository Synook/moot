"""HTTP and WebSocket gateway bridging browser clients to the world service.

Defines ``Gateway``, ``World`` protocol, ``Limits``, ``Refusal``, and
``create_app()``. WebSocket transport lives in ``moot.gateway.ws`` and
security/rate-limiting helpers live in ``moot.gateway.middleware``.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import os
import re
import secrets
import threading
import time
import unicodedata
from collections import OrderedDict, deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TypeVar
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket

from moot import __version__
from moot.core import make_player
from moot.core.world import PlayerNameError, PlayerNameTaken, name_problem, player_named
from moot.gateway import accounts, consent
from moot.gateway.middleware import _Bucket, _same_origin, _SecurityHeaders
from moot.gateway.oidc import Identity, Provider
from moot.gateway.ws import (
    _KEYS,
    _deny,
    _replaced,
)
from moot.gateway.ws import (
    BOOTED as BOOTED,
)
from moot.gateway.ws import (
    DELIBERATE as DELIBERATE,
)
from moot.gateway.ws import (
    ELSEWHERE as ELSEWHERE,
)
from moot.gateway.ws import (
    LEAVING as LEAVING,
)
from moot.gateway.ws import (
    LOGGED_OUT as LOGGED_OUT,
)
from moot.gateway.ws import (
    REPLACED as REPLACED,
)
from moot.gateway.ws import (
    TOO_SLOW as TOO_SLOW,
)
from moot.gateway.ws import (
    TRY_LATER as TRY_LATER,
)
from moot.gateway.ws import (
    Connection as Connection,
)
from moot.world import invites, names, permissions
from moot.world.server import Sizes
from moot.world.store import Store

log = logging.getLogger(__name__)

T = TypeVar("T")

_PACKAGE = Path(__file__).resolve().parents[1]  # moot/


def web_dir(package: Path = _PACKAGE) -> Path:
    """Locate the web client directory for the ``moot`` package at ``package``.

    Wheel installs bundle the built client at ``moot/web/dist``; source checkouts
    use the repository's sibling ``web/`` directory.
    """
    packaged = package / "web"
    return packaged if (packaged / "dist" / "index.html").is_file() else package.parent / "web"


WEB_DIR = web_dir()


def static_dir(web: str | Path) -> Path:
    """Return ``web/dist`` if a built ``index.html`` exists there, otherwise ``web``."""
    built = Path(web) / "dist"
    return built if (built / "index.html").is_file() else Path(web)


SESSION_COOKIE = "moot_session"
SESSION_MAX_AGE = 14 * 24 * 60 * 60

# WebSocket close codes: 1008 is standard "policy violation"; 4000-4999 are application-defined.
REFUSED = 1008
RESUMED = "resumed"  # First event sent when resuming a grace-period session instead of a full greeting.
PAGE = re.compile(r"[A-Za-z0-9_-]{1,64}")  # Client-generated browser tab/page identifier.


class World(Protocol):
    """Minimal ``WorldService`` interface required by the gateway."""

    def submit(self, player: int, line: str, key: Any = None) -> None: ...
    def call(self, fn: Callable[[Any], T]) -> Any: ...  # Returns concurrent.futures.Future[T].
    def subscribe(self, player: int, callback: Callable[[dict], None], key: Any = None) -> None: ...
    def unsubscribe(self, player: int, callback: Callable[[dict], None]) -> None: ...
    def disconnect(self, player: int, key: Any = None, *, lost: bool = False) -> None: ...
    def leave(self, player: int) -> None: ...
    # Runs on the world thread. Attaches socket `key` for `page` and returns an Attachment
    # (including any Resumption state), or None if another page owns the session and `take` is False.
    def attach(self, player: int, key: Any, page: Any = None, *, take: bool = False) -> Any: ...
    # Thread-safe check whether `key` is still the player's active connection.
    def holds(self, player: int, key: Any) -> bool: ...


@dataclass(frozen=True)
class Limits:
    """Gateway rate limits, timeouts, and payload caps (in-world caps live in ``moot.world.server.Sizes``)."""

    max_line: int = Sizes.max_line  # Max characters per command line (also enforced by the world).
    commands_per_second: float = 20.0  # Sustained command rate per connection.
    burst: int = 20  # Max immediate commands before rate limiting applies.
    max_queued: int = 1000  # Max pending outbound events before disconnecting a slow client.
    max_body: int = 16 * 1024  # Max bytes for standard JSON API requests.
    max_edit_body: int = 256 * 1024  # Max bytes for editing API requests (e.g., verb source).
    max_settings_body: int = 1024 * 1024  # Max bytes for admin settings requests (e.g., terms text).
    world_timeout: float = 10.0  # Seconds to wait for a world-thread call.
    hashing: int = 4  # Max concurrent password hashing operations.
    formats: int = 4  # Max concurrent Ruff formatting subprocesses.
    format_seconds: float = 5.0  # Per-request timeout for Ruff formatting.
    attempts_per_minute: int = 10  # Auth attempts allowed per IP per minute (also burst size).
    accounts_per_day: int = 3  # Uninvited account sign-ups allowed per IP per 24 hours.
    handshakes_per_minute: int = 30  # WebSocket handshakes allowed per IP per minute.
    tracked_addresses: int = 10_000  # Max IP entries kept in LRU rate-limit tables.
    session_max_age: int = SESSION_MAX_AGE  # Session cookie lifetime in seconds.


SIGNUP_CLOSED = "Sign-up is closed. Ask a wizard for an account."
ACCOUNT_DISABLED = "This account is disabled."
NAME_TAKEN = "Another player has that name. Choose another login."
NAME_LIKE = "That name looks like {name}, another player. Choose another login."
TOO_MANY_ACCOUNTS = (
    "Too many accounts were made from here today. Come back tomorrow or ask a wizard for an invite."
)
DAY = 24 * 60 * 60  # Rolling window in seconds for Limits.accounts_per_day.
IDENTITY_TAKEN = "That {provider} account has a player here already. Log in with {provider}."
SIGNUP = "signup"  # World metadata key for open sign-up state.


def stored_signup(db: Any) -> bool | None:
    """Return the persisted sign-up open/closed setting from ``db.meta``, or ``None`` if unset."""
    value = db.meta.get(SIGNUP)
    return value if isinstance(value, bool) else None


WORLD_NAME = "world_name"  # World metadata key for the display name.
DEFAULT_WORLD_NAME = "Moot"
MAX_WORLD_NAME = 60


def check_world_name(value: Any) -> str:
    """Normalize whitespace and validate a world name (1 to ``MAX_WORLD_NAME`` non-control characters).

    Raises ``ValueError`` if invalid.
    """
    name = " ".join(value.split()) if isinstance(value, str) else ""
    if not 0 < len(name) <= MAX_WORLD_NAME or any(unicodedata.category(c)[0] == "C" for c in name):
        raise ValueError(f"A world's name is 1 to {MAX_WORLD_NAME} characters, with no control characters.")
    return name


def world_name(db: Any) -> str:
    """Return the world's display name from ``db.meta``, or ``DEFAULT_WORLD_NAME`` if unset."""
    value = db.meta.get(WORLD_NAME)
    return value if isinstance(value, str) and value else DEFAULT_WORLD_NAME


VERSION_VARIABLE = "MOOT_VERSION"


def version() -> str:
    """Return the reported Moot version (``$MOOT_VERSION`` if set, otherwise ``moot.__version__``)."""
    return os.environ.get(VERSION_VARIABLE) or __version__


MOTD = "motd"  # World metadata key for the message of the day.
MAX_MOTD = 4000


def check_motd(value: Any) -> str:
    """Validate a message of the day (up to ``MAX_MOTD`` chars, ``""`` if blank), or raise ``ValueError``."""
    if not isinstance(value, str):
        raise ValueError("The message of the day is text, or '' for none.")
    if len(value) > MAX_MOTD:
        raise ValueError(f"The message of the day is {MAX_MOTD} characters at most, not {len(value)}.")
    return value if value.strip() else ""


def motd(db: Any) -> str:
    """Return the world's message of the day from ``db.meta``, or ``""`` if unset."""
    value = db.meta.get(MOTD)
    return value if isinstance(value, str) else ""


class Refusal(Exception):
    """HTTP error exception rendered as ``{"error": text}`` with ``status`` and optional ``headers``."""

    def __init__(self, status: int, text: str, headers: dict[str, str] | None = None):
        super().__init__(text)
        self.status = status
        self.text = text
        self.headers = headers or {}


def _json(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


async def _refused(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, Refusal)
    response = _json({"error": exc.text}, exc.status)
    response.headers.update(exc.headers)
    return response


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")  # Reject non-standard JSON constants (NaN, Infinity).


def _me(account: dict) -> dict:
    return {"login": account["login"], "player": account["obj"], "name": account["name"]}


def disabled(account: dict) -> bool:
    """Return whether ``account`` has been disabled by an admin."""
    return account.get("disabled_reason") is not None


class Gateway:
    """Core HTTP/WebSocket gateway state, auth helpers, rate limits, and active connections."""

    def __init__(
        self,
        world: World,
        store: Store,
        limits: Limits,
        clock: Callable[[], float],
        *,
        signup: bool = True,
        trust_proxy: bool = False,
        client_ip_header: str | None = None,
        oidc: Provider | None = None,
    ):
        self.world = world
        self.store = store
        self.limits = limits
        self.clock = clock
        self.signup_open = signup
        self.trust_proxy = trust_proxy
        self.client_ip_header = client_ip_header
        self.oidc = oidc
        self.oidc_only = oidc is not None and oidc.settings.only
        # Maps player ID to active Connection(s), including superseded ones still closing.
        self.connections: dict[int, set[Connection]] = {}
        # Maps connected account ID to player ID so logout/boot can cancel grace periods.
        self.players: dict[int, int] = {}
        self._hashing = threading.BoundedSemaphore(limits.hashing)
        # Per-IP LRU rate-limit tables (least-recently-used first).
        self._attempts: OrderedDict[str, _Bucket] = OrderedDict()
        self._handshakes: OrderedDict[str, _Bucket] = OrderedDict()
        self._accounts: OrderedDict[str, deque[float]] = OrderedDict()

    # -- helpers -----------------------------------------------------------

    async def on_world(self, fn: Callable[[Any], T]) -> T:
        """Execute ``fn(server)`` on the world thread, raising 503 on timeout."""
        future = self.world.call(fn)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), self.limits.world_timeout)
        except TimeoutError:
            raise Refusal(503, "The world is busy. Try again in a moment.") from None

    async def hash(self, fn: Callable[..., T], *args: Any) -> T:
        """Run slow password hashing ``fn(*args)`` in the thread pool with bounded concurrency."""

        def run() -> T:
            with self._hashing:
                return fn(*args)

        return await run_in_threadpool(run)

    async def read_json(self, request: Request, limit: int | None = None) -> dict:
        """Read and validate a JSON object body up to ``limit`` bytes (default: ``Limits.max_body``)."""
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise Refusal(415, "Send JSON.")
        limit = self.limits.max_body if limit is None else limit
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                raise Refusal(413, "That request is too large.")
        try:
            data = json.loads(body, parse_constant=_no_constant)
        except (ValueError, RecursionError):
            raise Refusal(400, "That is not JSON.") from None
        if not isinstance(data, dict):
            raise Refusal(400, "Send a JSON object.")
        return data

    def address(self, conn: HTTPConnection) -> str:
        """Determine the client IP from ``client_ip_header``, ``X-Forwarded-For`` (when trusted),
        or the socket peer address."""
        if self.client_ip_header:
            named = conn.headers.get(self.client_ip_header, "").strip()
            if named:
                return named
        if self.trust_proxy:
            hops = [hop.strip() for hop in conn.headers.get("x-forwarded-for", "").split(",")]
            hops = [hop for hop in hops if hop]
            if hops:
                return hops[-1]  # Use the rightmost hop added by our proxy; earlier entries can be spoofed.
        return conn.client.host if conn.client is not None else ""

    def attempt(self, request: Request) -> None:
        """Record an auth attempt for the client IP, raising 429 if the rate limit is exceeded."""
        too_many = "Too many attempts to log in or sign up. Try again in {wait} seconds."
        self._count(self._attempts, request, self.limits.attempts_per_minute, too_many)

    def handshake(self, websocket: WebSocket) -> None:
        """Record a WebSocket handshake for the client IP in its own bucket, raising 429 if over limit."""
        too_many = "Too many connections. Try again in {wait} seconds."
        self._count(self._handshakes, websocket, self.limits.handshakes_per_minute, too_many)

    def _count(self, buckets: OrderedDict[str, _Bucket], conn: HTTPConnection, limit: int, text: str) -> None:
        """Consume one token for ``conn``'s IP from ``buckets`` (``limit``/min), or raise 429."""
        key = self.address(conn)
        bucket = buckets.get(key)
        if bucket is None:
            bucket = buckets[key] = _Bucket(limit / 60.0, limit, self.clock)
            while len(buckets) > self.limits.tracked_addresses:
                buckets.popitem(last=False)
        else:
            buckets.move_to_end(key)
        if not bucket.take():
            wait = math.ceil((1 - bucket.tokens) / bucket.rate) if bucket.rate > 0 else 60
            raise Refusal(429, text.format(wait=wait), {"Retry-After": str(wait)})

    def check_new_account(self, conn: HTTPConnection, code: str | None) -> None:
        """Raise 429 if the IP reached ``Limits.accounts_per_day`` (bypassed with an invite)."""
        if code is not None:
            return
        made, now = self._made(conn), self.clock()
        if len(made) >= self.limits.accounts_per_day:
            wait = max(1, math.ceil(made[0] + DAY - now)) if made else DAY
            raise Refusal(429, TOO_MANY_ACCOUNTS, {"Retry-After": str(wait)})

    @contextmanager
    def new_account(self, conn: HTTPConnection, code: str | None) -> Iterator[None]:
        """Reserve a daily sign-up slot for ``conn``'s IP, rolling it back if the block raises.

        Invited sign-ups bypass the daily cap and are not counted. Reserving before
        yielding prevents concurrent requests from exceeding ``Limits.accounts_per_day``.
        """
        self.check_new_account(conn, code)
        if code is not None:
            yield
            return
        made, now = self._made(conn), self.clock()
        made.append(now)
        try:
            yield
        except BaseException:
            with suppress(ValueError):  # Already evicted past the 24-hour window.
                made.remove(now)
            raise

    def _made(self, conn: HTTPConnection) -> deque[float]:
        """Return recent (within 24h) account creation timestamps for ``conn``'s IP, oldest first."""
        key = self.address(conn)
        made = self._accounts.get(key)
        if made is None:
            made = self._accounts[key] = deque()
            while len(self._accounts) > self.limits.tracked_addresses:
                self._accounts.popitem(last=False)
        else:
            self._accounts.move_to_end(key)
        since = self.clock() - DAY
        while made and made[0] <= since:
            made.popleft()
        return made

    @staticmethod
    def credentials(body: dict) -> tuple[str, str]:
        login, password = body.get("login"), body.get("password")
        if not isinstance(login, str) or not isinstance(password, str):
            raise Refusal(400, "Enter a login and a password.")
        return login.strip(), password

    def _account(self, server: Any, *, login: str | None = None, account_id: int | None = None):
        """Look up an account by login or ID and attach its player name (runs on the world thread)."""
        if login is not None:
            account = self.store.account_by_login(login)
        elif account_id is not None:
            account = self.store.account_by_id(account_id)
        else:
            account = None
        if account is None:
            return None
        return {**account, "name": server.db.name(account["obj"])}

    def _taken(self, server: Any, login: str) -> str | None:
        """Return a conflict message if ``login`` is taken or confusable with a player, else ``None``."""
        if self.store.account_by_login(login) is not None:
            return "That login is taken."
        if player_named(server.db, login) is not None:
            return NAME_TAKEN
        other = names.like(server.db, login)
        if other is not None:
            return NAME_LIKE.format(name=server.db.name(other))
        return None

    def _invite_problem(self, code: str) -> str | None:
        """Return the error message if invite ``code`` is invalid/unusable, else ``None`` (world thread)."""
        return invites.problem(invites.find(self.store, code), self.store.clock())

    def _signup(
        self,
        server: Any,
        login: str,
        password_hash: str | None,
        code: str | None = None,
        identity: Identity | None = None,
        *,
        accept: bool = False,
        keep: Callable[[dict], Refusal | None] | None = None,
    ) -> dict | None:
        """Create a player object and account on the world thread, or return ``None`` if ``login`` is taken.

        Validates consent, invite code, player name, and OIDC identity uniqueness before creating
        the player. Links ``identity`` and invokes ``keep(account)`` (used for passkey registration)
        in the same store transaction; if ``keep`` returns a ``Refusal``, the account is deleted and
        the refusal is raised.
        """
        problem = consent.problem(server.db, {"accept": accept})
        if problem is not None:
            raise Refusal(400, problem)
        accepted_at, terms_hash = consent.accepted(server.db, self.store.clock())
        if self.store.account_by_login(login) is not None:
            return None
        if identity is not None and self.store.identity(identity.issuer, identity.subject) is not None:
            raise Refusal(409, self._identity_taken(identity))
        invite = None
        if code is not None:
            invite = invites.find(self.store, code)
            problem = invites.problem(invite, self.store.clock())
            if problem is not None:
                raise Refusal(403, problem)
        first = server.db.next_id
        try:
            player = make_player(server.db, login)
        except PlayerNameTaken:
            raise Refusal(409, self._taken(server, login) or NAME_TAKEN) from None
        except PlayerNameError as e:
            raise Refusal(400, str(e)) from None
        server.created(*range(first, server.db.next_id))
        # Persist the player with its account in one transaction when they share a store,
        # or before the account when stores are separate. This guarantees we never leave
        # an account pointing at a nonexistent player.
        changes = server.db.drain_changes()
        together = server.store is self.store
        if server.store is not None and not together:
            server.store.apply(changes)
        refused = None
        with self.store.transaction():
            if together:
                self.store.apply(changes)
            account = self.store.create_account(
                login, password_hash, player, accepted_at=accepted_at, terms_hash=terms_hash
            )
            # Handle concurrent identity linking or invite redemption by deleting the new account
            # instead of rolling back the transaction (which would also revert the persisted player).
            if account is not None and identity is not None:
                linked = self.store.create_identity(
                    identity.issuer, identity.subject, account["id"], identity.username
                )
                if linked is None:
                    refused = Refusal(409, self._identity_taken(identity))
            if account is not None and invite is not None and refused is None:
                if not self.store.use_invite(invite["id"], account["id"], self.store.clock()):
                    refused = Refusal(403, invites.SPENT)
            if account is not None and keep is not None and refused is None:
                refused = keep(account)
            if refused is not None and account is not None:
                self.store.delete_account(account["id"])  # Cascades to linked identities and passkeys.
        if refused is not None:
            raise refused
        return None if account is None else {**account, "name": server.db.name(player)}

    def _identity_taken(self, identity: Identity) -> str:
        return IDENTITY_TAKEN.format(provider=self.provider_name(identity.issuer))

    def provider_name(self, issuer: str) -> str:
        """Return the display name for ``issuer`` (configured OIDC name if matching, else hostname)."""
        if self.oidc is not None and issuer == self.oidc.issuer:
            return self.oidc.name
        return urlsplit(issuer).hostname or issuer

    def identity_of(self, identities: list[dict]) -> dict | None:
        """Pick the primary OIDC identity to display or unlink: current provider first, else first record."""
        if not identities:
            return None
        ours = [i for i in identities if self.oidc is not None and i["issuer"] == self.oidc.issuer]
        return (ours or identities)[0]

    def identity(self, identities: list[dict]) -> dict | None:
        """Format an account's primary OIDC identity as ``{"provider", "username"}``, or ``None``."""
        shown = self.identity_of(identities)
        if shown is None:
            return None
        return {"provider": self.provider_name(shown["issuer"]), "username": shown["username"]}

    def close_sessions(
        self, account_id: int, text: str, *, but: str | None = None, code: int = LOGGED_OUT
    ) -> None:
        """Close active WebSocket connections for ``account_id`` (except session ``but``).

        When ``but`` is ``None``, also ends any pending disconnect grace period in the world.
        """
        player = self.players.get(account_id)
        for conn in list(self.connections.get(player, ())) if player is not None else ():
            if conn.sid != but:
                conn.close(text, code)
        if but is None and player is not None:
            self.world.leave(player)

    @staticmethod
    def log_in(request: Request, account: dict) -> None:
        request.session.clear()
        request.session.update(
            {
                "account": account["id"],
                "stamp": accounts.session_stamp(account),
                "sid": secrets.token_urlsafe(12),
            }
        )

    async def session_account(self, conn: HTTPConnection) -> dict | None:
        """Return the active, non-disabled account for the session cookie, or ``None``."""
        account_id, stamp = conn.session.get("account"), conn.session.get("stamp")
        if type(account_id) is not int or not isinstance(stamp, str):
            return None
        account = await self.on_world(lambda server: self._account(server, account_id=account_id))
        if account is None or not hmac.compare_digest(stamp, accounts.session_stamp(account)):
            return None
        return None if disabled(account) else account

    # -- endpoints ---------------------------------------------------------

    async def signup(self, request: Request) -> JSONResponse:
        self.refuse_oidc_only()
        body = await self.read_json(request)
        code = await self.admit(request, body)
        login, password = self.credentials(body)
        rules = await self.on_world(lambda server: accounts.password_rules(server.db))
        try:
            accounts.check_login(login)
            accounts.check_new_password(password, login, rules)
            problem = name_problem(login)  # Initial player name matches login.
            if problem is not None:
                raise accounts.AccountError(problem)
        except accounts.AccountError as e:
            raise Refusal(400, str(e)) from None
        with self.new_account(request, code):
            await self.check_free(login, code)  # Pre-check before slow scrypt hashing; _signup re-checks.
            password_hash = await self.hash(accounts.hash_password, password)
            accept = body.get("accept") is True
            account = await self.on_world(
                lambda server: self._signup(server, login, password_hash, code, accept=accept)
            )
            if account is None:
                raise Refusal(409, "That login is taken.")
        self.log_in(request, account)
        return _json(_me(account), 201)

    def refuse_oidc_only(self) -> None:
        """Raise 403 if the world is in ``--oidc-only`` mode and forbids non-OIDC sign-ups."""
        if self.oidc is not None and self.oidc_only:
            raise Refusal(403, f"This world has no password accounts. Sign up with {self.oidc.name}.")

    async def admit(self, request: Request, body: dict) -> str | None:
        """Validate sign-up eligibility (invite code, open sign-up, consent, and rate limit).

        Returns the invite code string, or ``None`` if uninvited.
        """
        code = body.get("invite")
        if code == "":  # Treat empty form submission as no invite.
            code = None
        if code is not None and not isinstance(code, str):
            raise Refusal(400, "An invite is a code.")
        if not self.signup_open and code is None:
            raise Refusal(403, SIGNUP_CLOSED)
        await self.check_consent(body)
        self.attempt(request)
        return code

    async def check_free(self, login: str, code: str | None) -> None:
        """Pre-check invite validity (403) and login availability (409) before expensive signup steps."""
        if code is not None:
            problem = await self.on_world(lambda server: self._invite_problem(code))
            if problem is not None:
                raise Refusal(403, problem)
        taken = await self.on_world(lambda server: self._taken(server, login))
        if taken is not None:
            raise Refusal(409, taken)

    async def check_consent(self, body: dict) -> None:
        """Validate required consent/age acceptance in ``body``, raising 400 if unsatisfied."""
        problem = await self.on_world(lambda server: consent.problem(server.db, body))
        if problem is not None:
            raise Refusal(400, problem)

    async def login(self, request: Request) -> JSONResponse:
        self.attempt(request)
        login, password = self.credentials(await self.read_json(request))
        found = await self.on_world(lambda server: self._account(server, login=login))
        account = await self.hash(accounts.check, found, password)
        if account is None:
            if found is not None and found["password_hash"] is None:
                if await self.on_world(lambda server: self.store.count_passkeys(found["id"])):
                    raise Refusal(401, "That account has no password. Log in with a passkey.")
                if self.oidc is not None:
                    raise Refusal(401, f"That account has no password. Log in with {self.oidc.name}.")
                raise Refusal(401, "That account has no password. It can't log in here.")
            raise Refusal(401, "Wrong login or password.")
        if disabled(account):  # Check only after password verification to avoid leaking account status.
            raise Refusal(403, ACCOUNT_DISABLED)
        self.log_in(request, account)
        return _json(_me(account))

    async def invite(self, request: Request) -> JSONResponse:
        """Return whether an invite code is currently valid for the invite landing page."""
        self.attempt(request)  # Rate-limit invite probing to prevent brute-force guessing.
        code = request.path_params["code"]

        def look(server: Any) -> dict:
            invite = invites.find(self.store, code)
            if invite is None or invites.problem(invite, self.store.clock()) is not None:
                return {"valid": False}
            return {"valid": True, "note": invite["note"], "world": world_name(server.db)}

        return _json(await self.on_world(look))

    async def logout(self, request: Request) -> JSONResponse:
        """Clear the session, close any WebSocket owned by this session, and end any grace period."""
        sid, account_id = request.session.get("sid"), request.session.get("account")
        request.session.clear()
        player = self.players.get(account_id) if type(account_id) is int else None
        for conn in list(self.connections.get(player, ())) if player is not None else ():
            if conn.sid == sid:
                conn.close("You are logged out.", LOGGED_OUT)
        if player is not None:
            self.world.leave(player)
        return _json({})

    async def me(self, request: Request) -> JSONResponse:
        account = await self.session_account(request)
        if account is None:
            raise Refusal(401, "Not logged in.")
        player = account["obj"]

        def standing(server: Any) -> dict:
            there = server.db.valid(player)
            out = {
                "wizard": server.db.is_wizard(player),
                "grants": permissions.grants(server.db, player) if there else [],
                "quota": server.quota(player) if there else None,
                "identity": self.identity(self.store.identities_for(account["id"])),
                "has_password": account["password_hash"] is not None,
                "passkeys": self.store.count_passkeys(account["id"]),
                "consent": consent.status(server.db, account),
                "status": server.status(player) if there else "offline",
            }
            if there and permissions.has_grant(server.db, player, permissions.ADMIN):
                out["open_reports"] = self.store.open_reports()
            return out

        return _json({**_me(account), **await self.on_world(standing)})

    def _gate(self, server: Any) -> Callable[[int], dict | None]:
        """Build the ``Server.gate`` callback blocking commands from players with unaccepted terms."""
        return lambda player: consent.gate(server.db, self.store, player)

    def _greeting(
        self, player: int, key: Any, page: str | None, take: bool = False
    ) -> Callable[[Any], tuple[bool, bool, list[dict]]]:
        """Build the world-thread attach/greeting callback for a new WebSocket connection.

        Returns ``(admitted, resumed, events)``:
        - Refused sockets (another page owns the session and ``take`` is False) return ``(False, False, [])``.
        - Same-page reconnects omit the greeting/MOTD (``resumed=True``) and replay buffered events
          after a ``resumed`` notice.
        - Fresh connections and takeovers include the MOTD (if set) plus any buffered grace events.
        - Admitted connections also receive any pending terms gate and active prompt event.

        Installs ``server.gate`` before attaching so no command can bypass terms enforcement.
        """

        def greeting(server: Any) -> tuple[bool, bool, list[dict]]:
            server.gate = self._gate(server)
            attached = self.world.attach(player, key, page, take=take)
            if attached is None:
                return False, False, []
            events = []
            greeted = take or attached.resumed is None  # Send full greeting/MOTD unless silently resuming.
            if greeted:
                text = motd(server.db)
                if text:
                    events.append({"type": "system", "kind": MOTD, "text": text})
            resumed = attached.resumed
            if resumed is not None:
                missed = {"type": RESUMED, "missed": len(resumed.events), "dropped": resumed.dropped}
                events += [missed, *resumed.events]
            gated = consent.gate(server.db, self.store, player)
            if gated is not None:
                events.append(gated)
            prompt = server.prompt_event(player)
            if prompt is not None:
                events.append(prompt)
            return True, not greeted, events

        return greeting

    async def websocket(self, websocket: WebSocket) -> None:
        try:
            self.handshake(websocket)  # Rate-limit before touching the world thread.
        except Refusal as refused:
            await _deny(websocket, refused)
            return
        if not _same_origin(websocket):
            await websocket.close(REFUSED)
            return
        key = next(_KEYS)  # Unique connection token tracked by the world service.
        query = websocket.query_params
        page = query.get("page") if PAGE.fullmatch(query.get("page", "")) else None
        # Fresh tab loads and explicit takeovers claim the player session from other tabs.
        take = query.get("fresh") == "1" or query.get("takeover") == "1"
        account = None
        admitted = resumed = False
        events: list[dict] = []
        try:
            account = await self.session_account(websocket)
            if account is not None:
                self.players[account["id"]] = account["obj"]
                greeting = self._greeting(account["obj"], key, page, take)
                admitted, resumed, events = await self.on_world(greeting)
        except Refusal:
            if account is not None:  # Clean up in case the timed-out greeting finishes attaching later.
                self.world.disconnect(account["obj"], key, lost=True)
            await websocket.close(TRY_LATER)
            return
        if account is None:
            await websocket.close(REFUSED)
            return
        player = account["obj"]
        if not admitted or not self.world.holds(player, key):  # Another tab holds or claimed the session.
            await _replaced(websocket)
            return
        # No await between holds() and registering conn, preventing a concurrent socket from interleaving.
        sid = websocket.session.get("sid", "")
        conn = Connection(self, websocket, account, events, key=key, resumed=resumed, sid=sid)
        for old in list(self.connections.get(player, ())):
            old.close(ELSEWHERE, REPLACED)
        self.connections.setdefault(player, set()).add(conn)
        try:
            try:
                await websocket.accept()
            except BaseException:
                self.world.disconnect(player, key, lost=True)  # Release attachment if accept() failed.
                raise
            await conn.run()
        finally:
            conns = self.connections.get(player, set())
            conns.discard(conn)
            if not conns:
                self.connections.pop(player, None)


def create_app(
    world: World,
    store: Store,
    *,
    secret: str,
    web: str | Path = WEB_DIR,
    limits: Limits | None = None,
    https_only: bool = False,
    clock: Callable[[], float] = time.monotonic,
    signup: bool = True,
    trust_proxy: bool = False,
    client_ip_header: str | None = None,
    guides: str | Path | None = None,
    oidc: Provider | None = None,
) -> Starlette:
    """Create the Starlette ASGI application bridging HTTP/WebSocket clients to ``world``.

    ``store`` is accessed exclusively on the world thread via ``world.call``. ``secret`` signs
    session cookies (marked ``Secure`` when ``https_only`` is true). ``web`` and ``guides`` locate
    static frontend and Markdown guide files. ``signup`` sets the initial ``Gateway.signup_open``
    state. ``trust_proxy`` and ``client_ip_header`` control client IP extraction behind reverse
    proxies. ``oidc`` enables external OAuth2/OIDC sign-in when configured.
    """
    # Imported locally to avoid circular imports with Gateway and Refusal.
    from moot.gateway import account, admin, api, guide, passkeys, signin

    limits = limits or Limits()
    gateway = Gateway(
        world,
        store,
        limits,
        clock,
        signup=signup,
        trust_proxy=trust_proxy,
        client_ip_header=client_ip_header,
        oidc=oidc,
    )
    app = Starlette(
        routes=[
            Route("/api/signup", gateway.signup, methods=["POST"]),
            Route("/api/login", gateway.login, methods=["POST"]),
            Route("/api/logout", gateway.logout, methods=["POST"]),
            Route("/api/invite/{code}", gateway.invite, methods=["GET"]),
            Route("/api/me", gateway.me, methods=["GET"]),
            *signin.routes(signin.SignIn(gateway)),
            *passkeys.routes(passkeys.Passkeys(gateway)),
            *account.routes(account.Account(gateway)),
            *consent.routes(consent.Consent(gateway)),
            *api.routes(api.EditingAPI(gateway)),
            *admin.routes(admin.AdminAPI(gateway)),
            *guide.routes(guide.Guides(guide.GUIDE_DIR if guides is None else guides)),
            WebSocketRoute("/ws", gateway.websocket),
            Mount("/", StaticFiles(directory=static_dir(web), html=True)),
        ],
        middleware=[
            Middleware(_SecurityHeaders),
            Middleware(
                SessionMiddleware,
                secret_key=secret,
                session_cookie=SESSION_COOKIE,
                max_age=limits.session_max_age,
                same_site="lax",
                https_only=https_only,
            ),
        ],
        exception_handlers={Refusal: _refused},
    )
    app.state.gateway = gateway
    return app
