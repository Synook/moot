"""HTTP security-header middleware, origin checking, and token-bucket rate limiting."""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def _same_origin(conn: HTTPConnection) -> bool:
    """Check whether a WebSocket handshake's ``Origin`` matches ``Host`` or ``X-Forwarded-Host``.

    Non-browser clients without an ``Origin`` header are allowed. Browsers cannot forge
    ``Host`` or ``X-Forwarded-Host`` during a WebSocket handshake.
    """
    origin = conn.headers.get("origin")
    if origin is None:
        return True
    hosts = [conn.headers.get("host", ""), *conn.headers.get("x-forwarded-host", "").split(",")]
    netloc = urlsplit(origin).netloc.lower()
    return any(netloc == host.strip().lower() for host in hosts if host.strip())


class _Bucket:
    """Token-bucket rate limiter with capacity ``burst`` refilling at ``rate`` tokens/sec."""

    def __init__(self, rate: float, burst: int, clock: Callable[[], float]):
        self.rate, self.burst, self.clock = rate, burst, clock
        self.tokens = float(burst)
        self.at = clock()

    def take(self) -> bool:
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.at) * self.rate)
        self.at = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True


# Strict Host header validation (hostname, IPv4, or bracketed IPv6, plus optional port)
# to prevent CSP directive injection via a crafted Host header.
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?|\[[0-9a-f:.]{2,45}\])(?::[0-9]{1,5})?")


class _SecurityHeaders:
    """ASGI middleware that applies security headers to every HTTP response.

    Builds ``Content-Security-Policy`` per request from ``POLICY``, adding explicit
    ``wss://`` and ``ws://`` origins for a validated ``Host`` header (some browsers do not
    match ``'self'`` for WebSocket connections).

    Sets ``Cross-Origin-Opener-Policy: same-origin`` so third-party navigations cannot
    retain ``window.opener`` references to Moot tabs (the guide tab relies on same-origin
    ``window.opener`` to detect the world tab). OIDC uses full-page redirects and WebAuthn
    is browser-native, so cross-origin popups are not needed.
    """

    POLICY = (
        "default-src 'self'",
        "img-src 'self' data:",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
    HEADERS = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Opener-Policy": "same-origin",
        # Disable unused browser hardware and sensor APIs.
        "Permissions-Policy": ", ".join(
            f"{feature}=()"
            for feature in (
                "accelerometer",
                "camera",
                "display-capture",
                "geolocation",
                "gyroscope",
                "magnetometer",
                "microphone",
                "payment",
                "usb",
            )
        ),
    }

    def __init__(self, app: ASGIApp):
        self.app = app

    @classmethod
    def policy(cls, host: str | None) -> str:
        """Build the ``Content-Security-Policy`` header value for ``host``."""
        connect = ["'self'"]
        host = (host or "").strip().lower()
        if _HOST.fullmatch(host):
            connect += [f"wss://{host}", f"ws://{host}"]
        return "; ".join([cls.POLICY[0], "connect-src " + " ".join(connect), *cls.POLICY[1:]])

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        policy = self.policy(Headers(scope=scope).get("host"))

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Content-Security-Policy", policy)
                for name, value in self.HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)
