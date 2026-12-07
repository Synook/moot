"""Invite code creation, validation, and URL helpers.

Invites are stored in the ``invites`` table (``moot.world.store``) and created by
admins via the admin API or ``@invite`` (``invite()`` builtin):

- ``code``: ``CODE_LENGTH`` URL-safe random characters, indexed by SHA-256
  (``code_hash``) and stored in plaintext for the admin listing.
- ``uses_left``: remaining sign-ups (up to ``MAX_USES``), or ``None`` for unlimited.
- ``expires_at``: expiration timestamp (up to ``MAX_DAYS`` days from creation),
  or ``None`` for no expiration.
- ``note``: optional note (up to ``MAX_NOTE`` characters) shown on the sign-up page.

Each sign-up atomically consumes one use in the account-creation transaction
(``Store.use_invite``). Invite links are formatted as relative paths
(``/?invite=<code>``), or full URLs when ``meta["public_url"]`` is configured.
"""

from __future__ import annotations

import hashlib
import math
import re
import secrets
from typing import Any
from urllib.parse import urlsplit

from moot.world.db import DB
from moot.world.errors import InvalidValue

CODE_BYTES = 15  # random bytes yielding CODE_LENGTH URL-safe base64 characters
CODE_LENGTH = 20
MAX_USES = 1000  # max uses per finite invite
MAX_DAYS = 3650  # max lifetime in days for an expiring invite
MAX_NOTE = 200  # max characters in an invite note
DAY = 24 * 60 * 60
PUBLIC_URL = "public_url"  # meta key storing the world's base URL for full links
MAX_URL = 200
_CODE = re.compile(r"[A-Za-z0-9_-]{1,64}")

# Player-facing refusal messages for invalid, expired, or exhausted invites.
UNKNOWN = "This world doesn't know that invite. Ask for another."
EXPIRED = "That invite has expired. Ask for another."
SPENT = "That invite is used up. Ask for another."


def new_code() -> str:
    return secrets.token_urlsafe(CODE_BYTES)


def code_hash(code: str) -> str:
    """Return the SHA-256 hex digest used to look up an invite code in the store."""
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def looks_like_code(text: Any) -> bool:
    """Return whether ``text`` has valid invite-code syntax."""
    return isinstance(text, str) and _CODE.fullmatch(text) is not None


def check_uses(value: Any) -> int | None:
    """Validate an invite's ``uses`` limit (1..``MAX_USES``, or ``None`` for unlimited)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_USES:
        raise InvalidValue(f"an invite admits 1 to {MAX_USES} sign-ups, or any number with none given")
    return value


def check_days(value: Any) -> float | None:
    """Validate an invite's lifetime in days (``0 < days <= MAX_DAYS``, or ``None`` for never)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidValue(f"an invite lasts a number of days, not {type(value).__name__}")
    try:
        days = float(value)
    except OverflowError:
        days = math.inf
    if not 0 < days <= MAX_DAYS:  # also rejects NaN
        raise InvalidValue(f"an invite lasts more than 0 days and at most {MAX_DAYS}, or for ever")
    return days


def check_note(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidValue(f"an invite's note is a str, not {type(value).__name__}")
    if len(value) > MAX_NOTE:
        raise InvalidValue(f"an invite's note is at most {MAX_NOTE} characters, not {len(value)}")
    return value.strip()


def make(store: Any, created_by: int, *, uses: Any = 1, days: Any = None, note: Any = "") -> dict:
    """Create and persist a new invite authored by ``created_by``.

    Validates ``uses``, ``days``, and ``note`` and timestamps the invite using
    ``store.clock()``. Returns the stored invite record including its plaintext code.
    """
    uses, days, note = check_uses(uses), check_days(days), check_note(note)
    now = store.clock()
    code = new_code()
    return store.create_invite(
        code_hash(code),
        code,
        created_by,
        created_at=now,
        expires_at=None if days is None else now + days * DAY,
        uses_left=uses,
        note=note,
    )


def problem(invite: dict | None, now: float) -> str | None:
    """Return a player-facing refusal message if ``invite`` is unusable at ``now``, else ``None``."""
    if invite is None:
        return UNKNOWN
    if invite["expires_at"] is not None and invite["expires_at"] <= now:
        return EXPIRED
    if invite["uses_left"] is not None and invite["uses_left"] <= 0:
        return SPENT
    return None


def find(store: Any, code: Any) -> dict | None:
    """Look up an invite by plaintext ``code``, returning ``None`` if invalid or missing."""
    return store.invite_by_hash(code_hash(code)) if looks_like_code(code) else None


def path(code: str) -> str:
    """Return the relative client URL path for ``code``."""
    return f"/?invite={code}"


def public_url(db: DB) -> str | None:
    """Return the configured ``public_url`` from world metadata, or ``None``."""
    value = db.meta.get(PUBLIC_URL)
    return value if isinstance(value, str) and value else None


def check_public_url(value: Any) -> str | None:
    """Validate and normalize ``value`` as an http/https base URL without query or fragment, or ``None``."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > MAX_URL or any(c.isspace() for c in value):
        raise InvalidValue(f"the world's address is a URL of at most {MAX_URL} characters, or null")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.query or parts.fragment:
        raise InvalidValue("the world's address is an http or https URL, as https://moot.example")
    return value.rstrip("/")


def link(db: DB, code: str) -> str | None:
    """Return the full invite URL if ``public_url`` is configured, else ``None``."""
    base = public_url(db)
    return None if base is None else base + path(code)


def brief(db: DB, invite: dict) -> dict:
    """Return the summary dict returned to verbs that create an invite."""
    return {
        "id": invite["id"],
        "code": invite["code"],
        "path": path(invite["code"]),
        "url": link(db, invite["code"]),
        "uses_left": invite["uses_left"],
        "expires_at": invite["expires_at"],
        "note": invite["note"],
    }
