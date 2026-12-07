"""OAuth2 / OpenID Connect provider configuration and token/profile exchange.

Supports Google, Discord, GitHub, and generic OIDC discovery issuers with PKCE
and signed state cookies. Used by `moot.gateway.signin`.
"""

from __future__ import annotations

import hmac
import logging
import math
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx2
from authlib.common.errors import AuthlibBaseError
from authlib.integrations.httpx_client import AsyncOAuth2Client
from authlib.oidc.core import CodeIDToken
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError, JoseError
from joserfc.jwk import KeySet
from joserfc.jws import JWSRegistry

from moot.gateway import accounts

log = logging.getLogger(__name__)

SECRET_ENV = "MOOT_OIDC_CLIENT_SECRET"
CALLBACK = "/auth/oidc/callback"  # Redirect URI path appended to the world's public URL.
FLOW_SECONDS = 10 * 60  # Lifetime for in-progress OIDC sign-in and pending sign-up flows.
METADATA_SECONDS = 60 * 60  # Cache TTL for OIDC discovery documents.
LEEWAY = 60  # Clock skew tolerance (seconds) when validating ID token timestamps.
TIMEOUT = 10.0  # HTTP timeout (seconds) for provider requests.
USER_AGENT = "Moot"
MAX_USERNAME = 64  # Max length for provider-supplied display usernames.
MAX_SUBJECT = 255
MAX_NAME = 40  # Max length for the sign-in button label.
MAX_URL = 200
MAX_CLIENT_ID = 200
# Allowed asymmetric ID token signing algorithms (explicitly excludes "none" and HMAC).
SIGNING_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA", "Ed25519"}
)
USERNAME_CLAIMS = ("preferred_username", "name", "nickname")


@dataclass(frozen=True)
class Profile:
    """Protocol configuration for a built-in OAuth2/OIDC provider type."""

    name: str | None  # Default button label when --oidc-name is omitted (None uses issuer host).
    issuer: str | None  # Default issuer URL (None requires --oidc-issuer).
    scope: str  # Minimal OAuth scope needed to identify the user.
    # Explicit OAuth2 endpoints; when omitted, OIDC discovery and ID tokens are used instead.
    authorize_url: str | None = None
    token_url: str | None = None
    user_url: str | None = None
    subject: str = "id"  # Stable user-ID field in the OAuth2 user endpoint response.
    username: str = "username"  # Display username field in the OAuth2 user endpoint response.
    token_auth: str = "client_secret_basic"  # Token endpoint client authentication method.
    user_headers: tuple[tuple[str, str], ...] = ()
    # If true, verify any RFC 9207 `iss` callback parameter matches `issuer`.
    iss_is_issuer: bool = True
    # Extra query parameters for the authorization URL (e.g., Discord's prompt=none).
    authorize_params: tuple[tuple[str, str], ...] = ()

    @property
    def discovery(self) -> bool:
        """Return True if this profile uses OIDC discovery and ID tokens."""
        return self.authorize_url is None


PROFILES = {
    "oidc": Profile(name=None, issuer=None, scope="openid profile"),
    "google": Profile(name="Google", issuer="https://accounts.google.com", scope="openid profile"),
    "discord": Profile(
        name="Discord",
        issuer="https://discord.com",
        scope="identify",
        authorize_url="https://discord.com/oauth2/authorize",
        token_url="https://discord.com/api/oauth2/token",
        user_url="https://discord.com/api/users/@me",
        authorize_params=(("prompt", "none"),),  # Skip Discord's consent screen after first grant.
    ),
    "github": Profile(
        name="GitHub",
        issuer="https://github.com",
        scope="",
        authorize_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",
        user_url="https://api.github.com/user",
        username="login",
        token_auth="client_secret_post",
        iss_is_issuer=False,  # GitHub does not send RFC 9207 `iss`; issuer is only a local identifier.
        user_headers=(("Accept", "application/vnd.github+json"), ("X-GitHub-Api-Version", "2022-11-28")),
    ),
}


@dataclass(frozen=True)
class Settings:
    """Validated OIDC/OAuth2 provider configuration constructed from CLI flags."""

    provider: str  # Key in PROFILES.
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    name: str  # Sign-in button label.
    only: bool = False  # Disable password and passkey sign-ups; require this provider.


@dataclass(frozen=True)
class Identity:
    """Verified external user identity: stable ``subject`` at ``issuer`` plus optional ``username``."""

    issuer: str
    subject: str
    username: str | None


class SignInFailed(Exception):
    """Raised on OIDC/OAuth2 failure; message is logged server-side and never sent to browsers."""


def check_issuer(value: Any) -> str:
    """Validate an issuer URL (``https``, or ``http`` on localhost, with no query/fragment).

    Raises ``ValueError`` if invalid.
    """
    problem = "--oidc-issuer is the provider's https URL, such as https://accounts.google.com"
    if not isinstance(value, str) or len(value) > MAX_URL or any(c.isspace() for c in value):
        raise ValueError(problem)
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 -- triggers ValueError if port is non-numeric
    except ValueError:
        raise ValueError(problem) from None
    local = parts.hostname in ("localhost", "127.0.0.1", "::1")
    secure = parts.scheme == "https" or (parts.scheme == "http" and local)
    if not secure or not parts.hostname or parts.query or parts.fragment:
        raise ValueError(problem)
    return value


def _printable(value: str) -> bool:
    return all(unicodedata.category(c)[0] != "C" for c in value)


def settings(
    *,
    provider: str | None = None,
    issuer: str | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
    name: str | None = None,
    only: bool = False,
) -> Settings:
    """Validate OIDC CLI configuration and return a ``Settings`` object, raising ``ValueError`` on error.

    Defaults ``provider`` to ``"oidc"`` (which requires ``issuer``). Built-in profiles supply
    their own issuer and button label unless ``name`` overrides the label.
    """
    provider = provider or "oidc"
    if provider not in PROFILES:
        raise ValueError(f"--oidc-provider is one of {', '.join(PROFILES)}, not {provider!r}")
    profile = PROFILES[provider]
    if issuer is not None:
        issuer = check_issuer(issuer)
        if profile.issuer is not None and issuer != profile.issuer:
            raise ValueError(
                f"--oidc-provider {provider} signs in at {profile.issuer}: leave out --oidc-issuer"
            )
    issuer = issuer or profile.issuer
    if issuer is None:
        raise ValueError(
            "--oidc-issuer is needed: the provider's address, such as https://accounts.google.com. "
            "Or give --oidc-provider google, discord or github."
        )
    client_id = (client_id or "").strip()
    if not client_id or len(client_id) > MAX_CLIENT_ID or not _printable(client_id):
        raise ValueError("--oidc-client-id is needed: the client ID the provider gave this world")
    if not client_secret:
        raise ValueError(
            f"${SECRET_ENV} is needed, in the environment: the client secret the provider gave this world"
        )
    if name is not None:
        name = " ".join(name.split())
        if not name or len(name) > MAX_NAME or not _printable(name):
            raise ValueError(f"--oidc-name is what the button says: 1 to {MAX_NAME} characters")
    else:
        name = profile.name or urlsplit(issuer).hostname or issuer
    return Settings(provider, issuer, client_id, client_secret, name, only)


def clean_username(value: Any) -> str | None:
    """Sanitize a provider username: strip control chars, collapse spaces, and cap at ``MAX_USERNAME``."""
    if not isinstance(value, str):
        return None
    words = unicodedata.normalize("NFC", value).split()
    text = " ".join("".join(c for c in word if unicodedata.category(c)[0] != "C") for word in words)
    text = " ".join(text.split())[:MAX_USERNAME].strip()
    return text or None


def suggested_login(username: str | None) -> str | None:
    """Derive a valid default Moot login from a provider username, or return ``None``."""
    word = re.sub(r"[^A-Za-z0-9_]", "", username or "").lstrip("0123456789_")[:24]
    return word if accounts.LOGIN.fullmatch(word) else None


def _said(text: Any) -> str:
    """Quote and truncate provider-supplied text for safe single-line logging."""
    return repr(str(text)[:200])


def _subject(value: Any) -> str:
    """Validate a provider subject identifier (non-empty string or integer, e.g. GitHub user ID)."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not 0 < len(value) <= MAX_SUBJECT:
        raise SignInFailed(f"the provider named no subject, but {_said(value)}")
    return value


class Provider:
    """OAuth2/OIDC client handling discovery, authorization URLs, token exchange, and ID verification.

    Caches OIDC discovery metadata for ``METADATA_SECONDS`` and JWKS keys until an unknown
    ``kid`` forces a refresh. ``transport`` and ``clock`` allow dependency injection in tests.
    """

    def __init__(
        self,
        settings: Settings,
        redirect_uri: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.settings = settings
        self.profile = PROFILES[settings.provider]
        self.issuer = settings.issuer
        self.name = settings.name
        self.redirect_uri = redirect_uri
        self.transport = transport
        self.clock = clock
        self._metadata: dict | None = None
        self._metadata_at = -math.inf
        self._jwks: dict | None = None

    def __repr__(self) -> str:
        return f"Provider({self.settings.provider!r}, {self.issuer!r}, {self.redirect_uri!r})"

    # -- provider discovery and HTTP client --------------------------------------

    def _http(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            transport=self.transport, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}
        )

    async def _get_json(self, url: str) -> Any:
        async with self._http() as client:
            try:
                response = await client.get(url, headers={"Accept": "application/json"})
                response.raise_for_status()
                return response.json()
            except (httpx2.HTTPError, ValueError) as e:
                raise SignInFailed(f"{url} answered {_said(e)}") from None

    async def metadata(self) -> dict:
        """Return provider endpoint metadata, fetching and caching OIDC discovery if applicable."""
        profile = self.profile
        if not profile.discovery:
            return {
                "issuer": self.issuer,
                "authorization_endpoint": profile.authorize_url,
                "token_endpoint": profile.token_url,
                "token_endpoint_auth_methods_supported": [profile.token_auth],
            }
        now = time.monotonic()
        if self._metadata is not None and now - self._metadata_at < METADATA_SECONDS:
            return self._metadata
        url = self.issuer.rstrip("/") + "/.well-known/openid-configuration"
        found = await self._get_json(url)
        if not isinstance(found, dict):
            raise SignInFailed(f"{url} is not a discovery document")
        if found.get("issuer") != self.issuer:  # OIDC Discovery 1.0 §4.3 requires exact match.
            raise SignInFailed(f"{url} names the issuer {_said(found.get('issuer'))}, not {self.issuer!r}")
        schemes = ("https", "http") if self.issuer.startswith("http:") else ("https",)
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            value = found.get(key)
            if not isinstance(value, str) or urlsplit(value).scheme not in schemes:
                raise SignInFailed(f"{url} gives no {key} to use, but {_said(value)}")
        self._metadata, self._metadata_at, self._jwks = found, now, None
        return found

    async def _keys(self, metadata: dict, *, again: bool = False) -> KeySet:
        if self._jwks is None or again:
            found = await self._get_json(metadata["jwks_uri"])
            if not isinstance(found, dict) or not isinstance(found.get("keys"), list):
                raise SignInFailed(f"{metadata['jwks_uri']} is not a key set")
            self._jwks = found
        try:
            return KeySet.import_key_set(self._jwks)  # type: ignore[arg-type]
        except (JoseError, ValueError, TypeError, KeyError) as e:
            raise SignInFailed(f"the provider's keys will not do: {_said(e)}") from None

    def _client(self, metadata: dict) -> Any:
        methods = metadata.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
        method = "client_secret_post" if "client_secret_basic" not in methods else "client_secret_basic"
        return AsyncOAuth2Client(
            client_id=self.settings.client_id,
            client_secret=self.settings.client_secret,
            token_endpoint_auth_method=method,
            scope=self.profile.scope or None,
            redirect_uri=self.redirect_uri,
            code_challenge_method="S256",
            transport=self.transport,
            timeout=TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )

    # -- signing in --------------------------------------------------------------

    async def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        """Build the provider authorization redirect URL with PKCE, raising ``SignInFailed`` on error."""
        metadata = await self.metadata()
        extra = dict(self.profile.authorize_params)
        if self.profile.discovery:
            extra["nonce"] = nonce
        async with self._client(metadata) as client:
            url, _ = client.create_authorization_url(
                metadata["authorization_endpoint"], state=state, code_verifier=verifier, **extra
            )
        return url

    async def identify(self, code: str, verifier: str, nonce: str, iss: str | None = None) -> Identity:
        """Exchange authorization ``code`` for a verified ``Identity``, raising ``SignInFailed`` on error.

        Validates RFC 9207 ``iss`` against ``self.issuer`` when ``Profile.iss_is_issuer`` is true.
        """
        metadata = await self.metadata()
        if iss is not None and self.profile.iss_is_issuer and iss != self.issuer:
            raise SignInFailed(f"the authorization response is from {_said(iss)}, not {self.issuer!r}")
        async with self._client(metadata) as client:
            try:
                token = await client.fetch_token(
                    metadata["token_endpoint"],
                    grant_type="authorization_code",
                    code=code,
                    code_verifier=verifier,
                )
            except AuthlibBaseError as e:
                raise SignInFailed(
                    f"the token endpoint refused the code: {_said(e.error)} {_said(e.description or '')}"
                ) from None
            except (httpx2.HTTPError, ValueError) as e:
                raise SignInFailed(f"the token endpoint failed: {_said(e)}") from None
            if self.profile.discovery:
                return await self._from_id_token(client, metadata, token, nonce)
            return await self._from_user_endpoint(client)

    async def _from_id_token(self, client: Any, metadata: dict, token: dict, nonce: str) -> Identity:
        raw = token.get("id_token")
        if not isinstance(raw, str):
            raise SignInFailed("the token endpoint gave no ID token")
        offered = metadata.get("id_token_signing_alg_values_supported") or ["RS256"]
        algorithms = [a for a in offered if a in SIGNING_ALGORITHMS]
        if not algorithms:
            raise SignInFailed(f"the provider signs ID tokens with none of ours, but {_said(offered)}")
        registry = JWSRegistry(algorithms=algorithms, strict_check_header=False)
        try:
            try:
                decoded = jwt.decode(raw, await self._keys(metadata), registry=registry)
            except InvalidKeyIdError:  # Provider rotated keys; refresh JWKS once and retry.
                decoded = jwt.decode(raw, await self._keys(metadata, again=True), registry=registry)
        except (JoseError, ValueError, TypeError) as e:
            raise SignInFailed(f"the ID token does not verify: {_said(e)}") from None
        client_id = self.settings.client_id
        claims = CodeIDToken(
            decoded.claims,
            decoded.header,
            {
                "iss": {"essential": True, "value": self.issuer},
                "aud": {"essential": True, "value": client_id},
                "sub": {"essential": True},
                "exp": {"essential": True},
                "iat": {"essential": True},
            },
            {"client_id": client_id, "access_token": token.get("access_token")},  # Nonce checked below.
        )
        try:
            claims.validate(now=int(self.clock()), leeway=LEEWAY)
        except JoseError as e:
            raise SignInFailed(f"the ID token will not do: {_said(e)}") from None
        sent = claims.get("nonce")
        if not isinstance(sent, str) or not hmac.compare_digest(sent.encode(), nonce.encode()):
            raise SignInFailed("the ID token's nonce is not the one sent")
        subject = _subject(claims.get("sub"))
        username = next((n for n in map(clean_username, map(claims.get, USERNAME_CLAIMS)) if n), None)
        if username is None and isinstance(metadata.get("userinfo_endpoint"), str):
            username = await self._userinfo(client, metadata["userinfo_endpoint"], subject)
        return Identity(self.issuer, subject, username)

    async def _userinfo(self, client: Any, url: str, subject: str) -> str | None:
        """Fetch a fallback display username from the OIDC userinfo endpoint for ``subject``."""
        try:
            response = await client.get(url, headers={"Accept": "application/json"})
            response.raise_for_status()
            info = response.json()
        except (AuthlibBaseError, httpx2.HTTPError, ValueError) as e:
            log.warning(
                "The userinfo endpoint of %s failed, so the username is unknown: %s", self.name, _said(e)
            )
            return None
        if not isinstance(info, dict) or info.get("sub") != subject:  # OIDC Core 1.0 §5.3.2 sub check.
            log.warning("The userinfo endpoint of %s answered for another subject: ignored", self.name)
            return None
        return next((n for n in map(clean_username, map(info.get, USERNAME_CLAIMS)) if n), None)

    async def _from_user_endpoint(self, client: Any) -> Identity:
        url = self.profile.user_url
        if url is None:
            raise SignInFailed("the provider has no user endpoint configured")
        try:
            response = await client.get(url, headers=dict(self.profile.user_headers))
            response.raise_for_status()
            user = response.json()
        except (AuthlibBaseError, httpx2.HTTPError, ValueError) as e:
            raise SignInFailed(f"{url} failed: {_said(e)}") from None
        if not isinstance(user, dict):
            raise SignInFailed(f"{url} gave no user, but {_said(user)}")
        subject = _subject(user.get(self.profile.subject))
        return Identity(self.issuer, subject, clean_username(user.get(self.profile.username)))
