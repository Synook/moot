"""In-memory OAuth 2 / OpenID Connect test provider (OIDC, Discord, and GitHub endpoints).

Serves discovery, JWKS, authorize, token (validating client auth, single-use codes, redirect URI,
and S256 PKCE), and userinfo endpoints via an ASGI transport and Starlette TestClient. Tests
configure responses via ``next``, ``claims``, ``signing_key``, ``authorize_error``, ``token_error``,
and ``send_iss``, and inspect recorded requests in ``seen``.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import secrets
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode

import httpx2
from joserfc import jwt
from joserfc.jwk import RSAKey
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route
from starlette.testclient import TestClient

CLIENT_ID = "moot-client"
CLIENT_SECRET = "a client secret for tests"


@functools.cache  # Cached per key ID to avoid repeated 2048-bit RSA key generation.
def new_key(kid: str, whose: str = "the provider's") -> RSAKey:
    return RSAKey.generate_key(2048, parameters={"kid": kid, "use": "sig", "alg": "RS256"})


class FakeProvider:
    def __init__(self, issuer: str = "https://id.example"):
        self.issuer = issuer
        self.client_id, self.client_secret = CLIENT_ID, CLIENT_SECRET
        self.key = new_key("key-1")
        self.signing_key = self.key
        self.discovery = {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "userinfo_endpoint": f"{issuer}/userinfo",
            "jwks_uri": f"{issuer}/jwks",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        }
        self.next: dict[str, Any] = {"sub": "alice-1", "preferred_username": "alice"}
        self.userinfo: dict[str, Any] | None = None  # Override for /userinfo payload (defaults to next).
        self.claims: dict[str, Any] = {}
        self.authorize_error: str | None = None
        self.token_error: str | None = None
        self.send_iss: str | None = None
        self.seen: list[tuple[str, dict]] = []
        self._codes: dict[str, dict] = {}
        self._tokens: dict[str, dict] = {}
        routes = [
            Route("/.well-known/openid-configuration", self._discover),
            Route("/jwks", self._jwks),
            Route("/userinfo", self._userinfo),
            Route("/api/users/@me", self._user),
            Route("/user", self._user),
        ]
        for path in ("/authorize", "/oauth2/authorize", "/login/oauth/authorize"):
            routes.append(Route(path, self._authorize))
        for path in ("/token", "/api/oauth2/token", "/login/oauth/access_token"):
            routes.append(Route(path, self._token, methods=["POST"]))
        self.app = Starlette(routes=routes)
        self.transport = httpx2.ASGITransport(app=self.app)
        self.browser = TestClient(self.app)

    def paths(self) -> list[str]:
        return [path for path, _params in self.seen]

    def params(self, path: str) -> dict:
        """Return params from the most recent request to ``path``."""
        return next(params for seen, params in reversed(self.seen) if seen == path)

    # -- Endpoints -----------------------------------------------------------------

    async def _discover(self, request: Request) -> JSONResponse:
        self.seen.append((request.url.path, {}))
        return JSONResponse(self.discovery)

    async def _jwks(self, request: Request) -> JSONResponse:
        self.seen.append((request.url.path, {}))
        return JSONResponse({"keys": [self.key.as_dict(private=False)]})

    async def _authorize(self, request: Request) -> RedirectResponse:
        query = dict(request.query_params)
        self.seen.append((request.url.path, query))
        assert query["response_type"] == "code" and query["client_id"] == self.client_id
        back = {"state": query["state"]}
        if self.authorize_error is not None:
            back.update(error=self.authorize_error, error_description="The person said no. <b>Really</b>.")
        else:
            code = secrets.token_urlsafe(16)
            self._codes[code] = {**query, "person": dict(self.next)}
            back["code"] = code
        if self.send_iss is not None:
            back["iss"] = self.send_iss
        return RedirectResponse(f"{query['redirect_uri']}?{urlencode(back)}", status_code=302)

    def _client_authenticated(self, request: Request, form: dict) -> bool:
        header = request.headers.get("authorization", "")
        if header.startswith("Basic "):
            given = base64.b64decode(header[6:]).decode()
            return given == f"{self.client_id}:{self.client_secret}"
        return form.get("client_id") == self.client_id and form.get("client_secret") == self.client_secret

    async def _token(self, request: Request) -> JSONResponse:
        assert request.headers["content-type"].startswith("application/x-www-form-urlencoded")
        form = dict(parse_qsl((await request.body()).decode()))  # Parse form without python-multipart.
        self.seen.append((request.url.path, {k: v for k, v in form.items() if k != "client_secret"}))

        def refuse(error: str) -> JSONResponse:
            return JSONResponse({"error": error, "error_description": f"Refused: {error}."}, status_code=400)

        if not self._client_authenticated(request, form):
            return refuse("invalid_client")
        if self.token_error is not None:
            return refuse(self.token_error)
        given = self._codes.pop(form.get("code", ""), None)  # Authorization codes are single-use.
        if form.get("grant_type") != "authorization_code" or given is None:
            return refuse("invalid_grant")
        if form.get("redirect_uri") != given["redirect_uri"]:
            return refuse("invalid_grant")
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if given.get("code_challenge_method") != "S256" or challenge != given.get("code_challenge"):
            return refuse("invalid_grant")
        access_token = secrets.token_urlsafe(16)
        person = given["person"]
        self._tokens[access_token] = person
        github = request.url.path == "/login/oauth/access_token"
        reply = {"access_token": access_token, "token_type": "bearer" if github else "Bearer"}
        if not github:  # GitHub OAuth App tokens do not include expires_in.
            reply["expires_in"] = 3600
        if request.url.path == "/token":  # OIDC token endpoint returns a signed ID token.
            now = int(time.time())
            claims = {
                "iss": self.issuer,
                "aud": self.client_id,
                "exp": now + 300,
                "iat": now,
                "nonce": given.get("nonce"),
                **person,
                **self.claims,
            }
            claims = {k: v for k, v in claims.items() if v is not None}
            header = {"alg": "RS256", "kid": self.signing_key.kid}
            reply["id_token"] = jwt.encode(header, claims, self.signing_key)
        return JSONResponse(reply)

    def _bearer(self, request: Request) -> dict | None:
        header = request.headers.get("authorization", "")
        return self._tokens.get(header.removeprefix("Bearer ")) if header.startswith("Bearer ") else None

    async def _userinfo(self, request: Request) -> JSONResponse:
        self.seen.append((request.url.path, {}))
        person = self._bearer(request)
        if person is None:
            return JSONResponse({"error": "invalid_token"}, status_code=401)
        return JSONResponse(self.userinfo if self.userinfo is not None else person)

    async def _user(self, request: Request) -> JSONResponse:
        self.seen.append((request.url.path, dict(request.headers)))
        person = self._bearer(request)
        if person is None:
            return JSONResponse({"message": "Bad credentials"}, status_code=401)
        return JSONResponse(person)
