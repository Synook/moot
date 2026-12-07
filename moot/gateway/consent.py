"""Terms-of-service rendering (`/terms`) and sign-up consent/age validation.

Tracks the current terms content hash so players who signed up under earlier
terms are gated in the console until they explicitly accept the updated text.
"""

from __future__ import annotations

import functools
import hashlib
from typing import Any

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from moot.gateway import guide

TERMS, MIN_AGE = "terms", "min_age"  # World metadata keys.
MAX_TERMS = 100_000  # Max Markdown characters.
MAX_AGE = 21
TITLE = "Terms"
NO_TERMS = "This world has no terms."
ACCEPT_TERMS = "accept_terms"  # System event kind emitted by gate().
GATE = {
    "type": "system",
    "kind": ACCEPT_TERMS,
    "text": "The terms have changed. Read and accept them to go on.",
}


def terms(db: Any) -> str:
    """Return the world's Markdown terms from ``db.meta``, or ``""`` if unset."""
    value = db.meta.get(TERMS)
    return value if isinstance(value, str) else ""


def min_age(db: Any) -> int:
    """Return the configured minimum sign-up age from ``db.meta``, or 0 if unset."""
    value = db.meta.get(MIN_AGE)
    return value if type(value) is int and 0 <= value <= MAX_AGE else 0


@functools.lru_cache(maxsize=8)  # Cached because gate() checks this on every command line.
def terms_hash(text: str) -> str | None:
    """Return the hex SHA-256 digest of ``text``, or ``None`` if empty."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None


def check_terms(value: Any) -> str:
    """Validate terms Markdown (up to ``MAX_TERMS`` chars, ``""`` if blank), or raise ``ValueError``."""
    if not isinstance(value, str):
        raise ValueError("The terms are markdown text, or '' for none.")
    if len(value) > MAX_TERMS:
        raise ValueError(f"The terms are {MAX_TERMS} characters at most, not {len(value)}.")
    return value if value.strip() else ""


def check_min_age(value: Any) -> int:
    """Validate a minimum age integer in ``0..MAX_AGE``, or raise ``ValueError``."""
    if type(value) is not int or not 0 <= value <= MAX_AGE:
        raise ValueError(f"The minimum age is a whole number of years from 0 to {MAX_AGE}. Use 0 for none.")
    return value


def asked(db: Any) -> dict | None:
    """Return sign-up consent requirements ``{"min_age", "terms"}``, or ``None`` if none are configured."""
    age, text = min_age(db), terms(db)
    return {"min_age": age, "terms": bool(text)} if age or text else None


def problem(db: Any, body: dict) -> str | None:
    """Return a refusal message if ``body`` lacks required ``"accept": true`` consent, else ``None``."""
    ask = asked(db)
    if ask is None or body.get("accept") is True:
        return None
    if ask["min_age"] and ask["terms"]:
        return f"You must be at least {ask['min_age']} and accept the terms to sign up."
    if ask["min_age"]:
        return f"You must be at least {ask['min_age']} to sign up."
    return "You must accept the terms to sign up."


def accepted(db: Any, now: float) -> tuple[float | None, str | None]:
    """Return ``(accepted_at, terms_hash)`` for a new account, or ``(None, None)`` if none required."""
    if asked(db) is None:
        return None, None
    return now, terms_hash(terms(db))


def status(db: Any, account: dict) -> dict:
    """Return ``account``'s consent status ``{"accepted_at", "terms_changed"}`` for ``GET /api/me``."""
    current = terms_hash(terms(db))
    changed = current is not None and account.get("accepted_terms_hash") != current
    return {"accepted_at": account.get("accepted_at"), "terms_changed": changed}


def gate(db: Any, store: Any, player: int) -> dict | None:
    """Return a copy of ``GATE`` if ``player`` must accept updated terms, else ``None`` (world thread)."""
    if not terms(db):
        return None
    account = store.account_for(player)
    if account is None or not status(db, account)["terms_changed"]:
        return None
    return dict(GATE)


class Consent:
    """HTTP handlers for viewing world terms (HTML and JSON)."""

    def __init__(self, gateway: Any):
        self.gateway = gateway

    async def page(self, request: Request) -> Response:
        text = await self.gateway.on_world(lambda server: terms(server.db))
        if not text:
            return _html(guide.page("No terms", f"# No terms\n\n{NO_TERMS}\n"), 404)
        return _html(guide.page(TITLE, text))

    async def terms(self, request: Request) -> JSONResponse:
        text = await self.gateway.on_world(lambda server: terms(server.db))
        if not text:
            return JSONResponse({"error": NO_TERMS}, status_code=404, headers={"Cache-Control": "no-store"})
        body = {"terms": text, "hash": terms_hash(text)}
        return JSONResponse(body, headers={"Cache-Control": "no-store"})


def _html(text: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(text, status_code=status, headers={"Cache-Control": "no-cache"})


def routes(consent: Consent) -> list[Route]:
    return [
        Route("/terms", consent.page, methods=["GET"]),
        Route("/api/terms", consent.terms, methods=["GET"]),
    ]
