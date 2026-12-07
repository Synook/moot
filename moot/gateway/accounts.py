"""Account credential helpers: login validation, scrypt password hashing, and session stamps.

Validates passwords against configurable length and character-class rules, hashes
them with salted scrypt, and computes session invalidation stamps.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from moot.world.store import Store

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32
_MAXMEM = 64 * 1024 * 1024  # n=2**14, r=8 requires 16 MiB; OpenSSL's default cap is 32 MiB.

LOGIN = re.compile(r"[A-Za-z][A-Za-z0-9_]{1,23}")
MIN_PASSWORD = 8  # Lower bound for configurable minimum password length.
DEFAULT_MIN_PASSWORD = 10  # Default minimum length when the world sets no override.
MAX_MIN_PASSWORD = 128  # Upper bound for configurable minimum password length.
MAX_PASSWORD = 1024
CLASSES = ("lowercase", "uppercase", "digits", "symbols")
PASSWORD_MIN_LENGTH = "password_min_length"  # World metadata keys read by password_rules().
PASSWORD_CLASSES = "password_classes"

# Common leaked passwords of 8 or more characters.
COMMON_PASSWORDS = frozenset(
    """
    password password1 password12 password123 passw0rd p@ssword p@ssw0rd 12345678 123456789
    1234567890 0123456789 87654321 987654321 11111111 00000000 12341234 11223344 123123123
    qwertyui qwertyuiop qwerty12 qwerty123 1q2w3e4r 1qaz2wsx zaq12wsx qazwsxedc asdfghjk
    asdfasdf abcd1234 abc12345 iloveyou sunshine princess football baseball welcome welcome1
    letmein1 trustno1 superman starwars whatever dragon12 michael1 computer internet monkey12
    shadow12 master12 jennifer hello123 charlie1 changeme admin123 administrator secret12
    mootmoot moot1234
    """.split()
)


class AccountError(ValueError):
    """Raised for an invalid login or password; the message is shown directly to the user."""


class LoginTaken(AccountError):
    """Raised when another account already uses the login (case-insensitive)."""


def check_login(login: str) -> None:
    if not isinstance(login, str) or not LOGIN.fullmatch(login):
        raise AccountError("A login is 2 to 24 letters, digits or underscores. It starts with a letter.")


@dataclass(frozen=True)
class PasswordRules:
    """Password policy for new passwords: minimum length and required character classes."""

    min_length: int = DEFAULT_MIN_PASSWORD
    classes: int = 0

    def text(self) -> str:
        """Format the policy as a user-facing requirement sentence."""
        rule = f"At least {self.min_length} characters"
        if self.classes:
            rule += f", with {self.classes} of: {', '.join(CLASSES)}"
        return rule + "."

    def to_json(self) -> dict:
        """Serialize the rules for ``GET /api/auth``."""
        return {"min_length": self.min_length, "classes": self.classes}


def _whole(value: Any, low: int, high: int) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and low <= value <= high


def check_min_length(value: Any) -> int:
    """Validate a minimum password length in ``[MIN_PASSWORD, MAX_MIN_PASSWORD]``, or raise ``ValueError``."""
    if not _whole(value, MIN_PASSWORD, MAX_MIN_PASSWORD):
        raise ValueError(
            f"A password's minimum length is a whole number from {MIN_PASSWORD} to {MAX_MIN_PASSWORD}."
        )
    return value


def check_classes(value: Any) -> int:
    """Validate the required character-class count (0 to 4), or raise ``ValueError``."""
    if not _whole(value, 0, len(CLASSES)):
        raise ValueError(
            f"A password's classes are a whole number from 0 to {len(CLASSES)}. It is how many of "
            f"{', '.join(CLASSES[:-1])} and {CLASSES[-1]} a password needs."
        )
    return value


def password_rules(db: Any) -> PasswordRules:
    """Read password rules from ``db.meta``, falling back to defaults for missing or invalid values."""
    length, classes = db.meta.get(PASSWORD_MIN_LENGTH), db.meta.get(PASSWORD_CLASSES)
    default = PasswordRules()
    return PasswordRules(
        length if _whole(length, MIN_PASSWORD, MAX_MIN_PASSWORD) else default.min_length,
        classes if _whole(classes, 0, len(CLASSES)) else default.classes,
    )


def classes_of(password: str) -> int:
    """Count how many distinct character classes (from ``CLASSES``) appear in ``password``."""
    lower = upper = digit = symbol = False
    for c in password:
        if c.isdigit():
            digit = True
        elif c.isupper():
            upper = True
        elif c.isalpha():  # Lowercase or caseless script letter.
            lower = True
        else:
            symbol = True
    return lower + upper + digit + symbol


def check_new_password(password: str, login: str | None = None, rules: PasswordRules | None = None) -> None:
    """Validate a new password against ``rules`` (or defaults), raising ``AccountError`` on failure."""
    rules = rules or PasswordRules()
    if not isinstance(password, str) or len(password) < rules.min_length:
        raise AccountError(rules.text())
    if len(password) > MAX_PASSWORD:
        raise AccountError(f"A password is at most {MAX_PASSWORD} characters.")
    if classes_of(password) < rules.classes:
        raise AccountError(rules.text())
    folded = unicodedata.normalize("NFKC", password).casefold()
    if folded in COMMON_PASSWORDS or len(set(folded)) == 1:
        raise AccountError("That password is too easy to guess. Choose another.")
    if login is not None and folded == login.casefold():
        raise AccountError("A password can't be the login. Choose another.")


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    # Normalize Unicode so equivalent input compositions hash identically.
    data = unicodedata.normalize("NFKC", password).encode("utf-8")
    return hashlib.scrypt(data, salt=salt, n=n, r=r, p=p, dklen=dklen, maxmem=_MAXMEM)


def hash_password(password: str) -> str:
    """Return a salted scrypt hash of ``password`` for storage."""
    salt = os.urandom(SALT_BYTES)
    key = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, KEY_BYTES)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(key)}"


def check_password(password_hash: str, password: str) -> bool:
    """Verify ``password`` against a stored scrypt hash. Returns False for malformed hashes."""
    try:
        scheme, n, r, p, salt, key = password_hash.split("$")
        if scheme != "scrypt":
            return False
        salt_bytes, key_bytes = base64.b64decode(salt, validate=True), base64.b64decode(key, validate=True)
        got = _scrypt(password, salt_bytes, int(n), int(r), int(p), len(key_bytes))
    except ValueError:  # Malformed hash or unsupported scrypt parameters.
        return False
    return hmac.compare_digest(got, key_bytes)


@functools.cache
def _dummy_hash() -> str:
    return hash_password("not a password anyone has")


def check(account: dict | None, password: str) -> dict | None:
    """Return ``account`` if ``password`` matches its hash, else ``None``.

    Runs a dummy scrypt check when the account is missing or passwordless to keep
    failure timing consistent and avoid account enumeration.
    """
    if account is None or account["password_hash"] is None:
        check_password(_dummy_hash(), password)
        return None
    return account if check_password(account["password_hash"], password) else None


def create_account(store: Store, login: str, password: str, player_obj: int) -> dict:
    """Create and return an account for ``player_obj``.

    Raises ``AccountError`` for an invalid login or password, or ``LoginTaken`` if
    the login is already in use (case-insensitive).
    """
    check_login(login)
    check_new_password(password, login)
    account = store.create_account(login, hash_password(password), player_obj)
    if account is None:
        raise LoginTaken("That login is taken.")
    return account


def verify(store: Store, login: str, password: str) -> dict | None:
    """Look up ``login`` (case-insensitive) and return the account if ``password`` matches, else ``None``."""
    return check(store.account_by_login(login), password)


def session_stamp(account: dict) -> str:
    """Return a 32-hex-char session stamp derived from the account's credentials.

    Changing or setting a password rotates the stamp and invalidates existing
    sessions. Passwordless accounts derive the stamp from their id, login, and
    creation time so cookies from another world with the same account id cannot
    be reused.
    """
    secret = account["password_hash"]
    if secret is None:
        secret = f"no password${account['id']}${account['login']}${account['created_at']!r}"
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:32]
