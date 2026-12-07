"""Account, OIDC identity, WebAuthn passkey, and invite code storage."""

from __future__ import annotations

import json
import os
import sqlite3
from typing import TYPE_CHECKING, Any

from moot.world.store.schema import (
    _ACCOUNT_COLUMNS,
    _IDENTITY_COLUMNS,
    _INVITE_COLUMNS,
    _PASSKEY_COLUMNS,
    _PUT_META,
    _USE_INVITE,
    USER_HANDLE_BYTES,
    _json,
    _lastrowid,
    _require_row,
)

if TYPE_CHECKING:
    from moot.world.store.schema import _StoreBase as _Base
else:
    _Base = object


class AccountStoreMixin(_Base):
    # -- accounts ----------------------------------------------------------

    def create_account(
        self,
        login: str,
        password_hash: str | None,
        obj: int,
        *,
        accepted_at: float | None = None,
        terms_hash: str | None = None,
    ) -> dict | None:
        """Create an account linked to player ``obj``, returning the dict or ``None`` if ``login`` is taken.

        Logins are case-insensitively unique. Pass ``password_hash=None`` for external-provider
        accounts (``create_identity``). Optionally records terms acceptance time and ``terms_hash``.
        """
        row = (obj, login, password_hash, self.clock(), accepted_at, terms_hash)
        try:
            with self.transaction():
                cursor = self._db.execute(
                    "INSERT INTO accounts (obj, login, password_hash, created_at, accepted_at, "
                    "accepted_terms_hash) VALUES (?, ?, ?, ?, ?, ?)",
                    row,
                )
        except sqlite3.IntegrityError:
            return None
        return self.account_by_id(_lastrowid(cursor))

    def delete_account(self, account_id: int) -> None:
        """Delete ``account_id``, its OIDC identities, and its passkeys (keeping moderation reports)."""
        with self.transaction():
            self._db.execute("DELETE FROM identities WHERE account = ?", (account_id,))
            self._db.execute("DELETE FROM passkeys WHERE account = ?", (account_id,))
            self._db.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    def accept(self, account_id: int, at: float, terms_hash: str | None) -> bool:
        """Record terms acceptance at ``at`` and ``terms_hash`` for ``account_id``; return if found."""
        with self.transaction():
            cursor = self._db.execute(
                "UPDATE accounts SET accepted_at = ?, accepted_terms_hash = ? WHERE id = ?",
                (at, terms_hash, account_id),
            )
        return cursor.rowcount == 1

    def set_disabled(self, account_id: int, reason: str | None) -> bool:
        """Set ``disabled_reason`` on ``account_id`` (or ``None`` to re-enable); return if found."""
        with self.transaction():
            cursor = self._db.execute(
                "UPDATE accounts SET disabled_reason = ? WHERE id = ?", (reason, account_id)
            )
        return cursor.rowcount == 1

    def set_password(self, account_id: int, password_hash: str | None, was: str | None) -> bool:
        """Compare-and-swap ``password_hash`` for ``account_id`` when it currently matches ``was``."""
        with self.transaction():
            cursor = self._db.execute(
                "UPDATE accounts SET password_hash = ? WHERE id = ? AND password_hash IS ?",
                (password_hash, account_id, was),
            )
        return cursor.rowcount == 1

    def account_by_login(self, login: str) -> dict | None:
        """Return the account matching ``login`` case-insensitively, or ``None``."""
        return self._account("login = ?", login)

    def account_by_id(self, account_id: int) -> dict | None:
        return self._account("id = ?", account_id)

    def account_for(self, obj: int) -> dict | None:
        """Return the account bound to player object ``obj``, or ``None``."""
        return self._account("obj = ?", obj)

    def all_accounts(self) -> list[dict]:
        """Return all accounts ordered oldest-first."""
        sql = f"SELECT {', '.join(_ACCOUNT_COLUMNS)} FROM accounts ORDER BY id"
        return [dict(zip(_ACCOUNT_COLUMNS, row, strict=True)) for row in self._db.execute(sql)]

    def wrote(self, when: float) -> None:
        """Record ``when`` as the world's latest write timestamp in store metadata."""
        with self.transaction():
            self._db.execute(_PUT_META, ("written_at", _json(when)))

    def last_write(self) -> float | None:
        """Return the latest write timestamp, falling back to max account ``last_seen`` or ``None``."""
        written = self._meta("written_at")
        if written is not None:
            return float(json.loads(written))
        row = self._db.execute("SELECT MAX(last_seen) FROM accounts").fetchone()
        return None if row is None or row[0] is None else float(row[0])

    def seen(self, obj: int, when: float | None = None) -> None:
        """Update ``last_seen`` for player ``obj``'s account to ``when`` (defaults to ``self.clock()``)."""
        when = self.clock() if when is None else when
        with self.transaction():
            self._db.execute("UPDATE accounts SET last_seen = ? WHERE obj = ?", (when, obj))

    def _account(self, where: str, param) -> dict | None:
        sql = f"SELECT {', '.join(_ACCOUNT_COLUMNS)} FROM accounts WHERE {where}"
        row = self._db.execute(sql, (param,)).fetchone()
        return None if row is None else dict(zip(_ACCOUNT_COLUMNS, row, strict=True))

    # -- identities --------------------------------------------------------

    def create_identity(
        self, issuer: str, subject: str, account_id: int, username: str | None
    ) -> dict | None:
        """Link OIDC ``(issuer, subject)`` to ``account_id``; return the row or ``None`` on conflict."""
        row = (issuer, subject, account_id, username, self.clock())
        try:
            with self.transaction():
                cursor = self._db.execute(
                    "INSERT INTO identities (issuer, subject, account, username, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    row,
                )
        except sqlite3.IntegrityError:
            return None
        return self._identities("id = ?", (cursor.lastrowid,))[0]

    def identity(self, issuer: str, subject: str) -> dict | None:
        """Return the identity dict for ``(issuer, subject)``, or ``None`` if not linked."""
        found = self._identities("issuer = ? AND subject = ?", (issuer, subject))
        return found[0] if found else None

    def identities_for(self, account_id: int) -> list[dict]:
        """Return all OIDC identities linked to ``account_id``, oldest-first."""
        return self._identities("account = ?", (account_id,))

    def all_identities(self) -> list[dict]:
        """Return all OIDC identities ordered oldest-first."""
        return self._identities("1", ())

    def set_identity_username(self, identity_id: int, username: str | None) -> None:
        """Update the provider-reported ``username`` cached on ``identity_id``."""
        with self.transaction():
            self._db.execute("UPDATE identities SET username = ? WHERE id = ?", (username, identity_id))

    def delete_identity(self, identity_id: int) -> bool:
        """Delete ``identity_id``, returning ``True`` if a row was removed."""
        with self.transaction():
            return self._db.execute("DELETE FROM identities WHERE id = ?", (identity_id,)).rowcount == 1

    def _identities(self, where: str, params: tuple) -> list[dict]:
        sql = f"SELECT {', '.join(_IDENTITY_COLUMNS)} FROM identities WHERE {where} ORDER BY id"
        return [dict(zip(_IDENTITY_COLUMNS, row, strict=True)) for row in self._db.execute(sql, params)]

    # -- passkeys ----------------------------------------------------------

    def webauthn_user(self, account_id: int) -> bytes | None:
        """Return ``account_id``'s ``USER_HANDLE_BYTES`` WebAuthn handle, generating and saving one if unset.

        Returns ``None`` if ``account_id`` does not exist.
        """
        with self.transaction():
            row = self._db.execute(
                "SELECT webauthn_user FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
            if row is None:
                return None
            if row[0] is not None:
                return bytes(row[0])
            handle = os.urandom(USER_HANDLE_BYTES)
            self._db.execute("UPDATE accounts SET webauthn_user = ? WHERE id = ?", (handle, account_id))
        return handle

    def set_webauthn_user(self, account_id: int, handle: bytes) -> bool:
        """Assign a pre-generated WebAuthn ``handle`` to ``account_id`` if it does not already have one.

        Returns ``True`` if updated, or ``False`` if the account is missing or already has a handle.
        """
        if not isinstance(handle, bytes) or len(handle) != USER_HANDLE_BYTES:
            raise ValueError(f"a user handle is {USER_HANDLE_BYTES} bytes")
        with self.transaction():
            cursor = self._db.execute(
                "UPDATE accounts SET webauthn_user = ? WHERE id = ? AND webauthn_user IS NULL",
                (handle, account_id),
            )
        return cursor.rowcount == 1

    def create_passkey(
        self,
        account_id: int,
        credential_id: bytes,
        public_key: bytes,
        *,
        sign_count: int,
        transports: list[str],
        name: str,
    ) -> dict | None:
        """Save a passkey for ``account_id``, returning the row or ``None`` on duplicate credential."""
        row = (account_id, credential_id, public_key, sign_count, _json(transports), name, self.clock())
        try:
            with self.transaction():
                cursor = self._db.execute(
                    "INSERT INTO passkeys (account, credential_id, public_key, sign_count, transports, "
                    "name, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    row,
                )
        except sqlite3.IntegrityError:
            return None
        return self._passkeys("id = ?", (cursor.lastrowid,))[0]

    def passkey(self, credential_id: bytes) -> dict | None:
        """Return the passkey dict for ``credential_id`` (with decoded fields), or ``None``."""
        found = self._passkeys("credential_id = ?", (credential_id,))
        return found[0] if found else None

    def passkeys_for(self, account_id: int) -> list[dict]:
        """Return all passkeys registered to ``account_id``, oldest-first."""
        return self._passkeys("account = ?", (account_id,))

    def count_passkeys(self, account_id: int) -> int:
        """Return the number of passkeys registered to ``account_id``."""
        sql = "SELECT COUNT(*) FROM passkeys WHERE account = ?"
        return self._db.execute(sql, (account_id,)).fetchone()[0]

    def use_passkey(self, passkey_id: int, sign_count: int, was: int, at: float) -> bool:
        """Compare-and-swap ``sign_count`` from ``was`` and update ``last_used`` to ``at``."""
        with self.transaction():
            cursor = self._db.execute(
                "UPDATE passkeys SET sign_count = ?, last_used = ? WHERE id = ? AND sign_count = ?",
                (sign_count, at, passkey_id, was),
            )
        return cursor.rowcount == 1

    def delete_passkey(self, passkey_id: int, account_id: int) -> bool:
        """Delete ``passkey_id`` if owned by ``account_id``, returning ``True`` if deleted."""
        with self.transaction():
            sql = "DELETE FROM passkeys WHERE id = ? AND account = ?"
            return self._db.execute(sql, (passkey_id, account_id)).rowcount == 1

    def _passkeys(self, where: str, params: tuple) -> list[dict]:
        sql = f"SELECT {', '.join(_PASSKEY_COLUMNS)} FROM passkeys WHERE {where} ORDER BY id"
        found = [dict(zip(_PASSKEY_COLUMNS, row, strict=True)) for row in self._db.execute(sql, params)]
        for passkey in found:
            passkey["credential_id"], passkey["public_key"] = (
                bytes(passkey["credential_id"]),
                bytes(passkey["public_key"]),
            )
            passkey["transports"] = json.loads(passkey["transports"])
        return found

    # -- invites -----------------------------------------------------------

    def create_invite(
        self,
        code_hash: str,
        code: str,
        created_by: int,
        *,
        created_at: float,
        expires_at: float | None,
        uses_left: int | None,
        note: str,
    ) -> dict:
        """Persist a new invite indexed by ``code_hash`` and return the stored record.

        ``expires_at=None`` means no expiration; ``uses_left=None`` means unlimited uses.
        """
        row = (code_hash, code, created_by, created_at, expires_at, uses_left, note)
        with self.transaction():
            cursor = self._db.execute(
                "INSERT INTO invites (code_hash, code, created_by, created_at, expires_at, uses_left, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                row,
            )
        return _require_row(self.invite_by_id(_lastrowid(cursor)), "invite")

    def invite_by_hash(self, code_hash: str) -> dict | None:
        """Return the invite matching ``code_hash``, or ``None``."""
        return self._invite("code_hash = ?", code_hash)

    def invite_by_id(self, invite_id: int) -> dict | None:
        """Return invite ``invite_id`` including its ordered ``used_by`` login list, or ``None``."""
        return self._invite("id = ?", invite_id)

    def all_invites(self) -> list[dict]:
        """Return all invites newest-first, each populated with its ``used_by`` logins."""
        sql = f"SELECT {', '.join(_INVITE_COLUMNS)} FROM invites ORDER BY id DESC"
        invites: list[dict[str, Any]] = [
            dict(zip(_INVITE_COLUMNS, row, strict=True)) for row in self._db.execute(sql)
        ]
        used = self._uses(None)
        for invite in invites:
            invite["used_by"] = used.get(invite["id"], [])
        return invites

    def delete_invite(self, invite_id: int) -> bool:
        """Delete ``invite_id`` and its usage history, returning ``True`` if found."""
        with self.transaction():
            return self._db.execute("DELETE FROM invites WHERE id = ?", (invite_id,)).rowcount == 1

    def use_invite(self, invite_id: int, account_id: int, now: float) -> bool:
        """Atomically consume one use of ``invite_id`` for ``account_id`` at ``now`` and log its use.

        Returns ``False`` if the invite is missing, expired, or exhausted.
        """
        with self.transaction():
            if self._db.execute(_USE_INVITE, {"id": invite_id, "now": now}).rowcount != 1:
                return False
            self._db.execute(
                "INSERT INTO invite_uses (invite, account, used_at) VALUES (?, ?, ?)",
                (invite_id, account_id, now),
            )
        return True

    def _invite(self, where: str, param) -> dict | None:
        sql = f"SELECT {', '.join(_INVITE_COLUMNS)} FROM invites WHERE {where}"
        row = self._db.execute(sql, (param,)).fetchone()
        if row is None:
            return None
        invite: dict[str, Any] = dict(zip(_INVITE_COLUMNS, row, strict=True))
        invite["used_by"] = self._uses(invite["id"]).get(invite["id"], [])
        return invite

    def _uses(self, invite_id: int | None) -> dict[int, list[str]]:
        """Map invite IDs to ordered lists of account logins that redeemed each invite."""
        sql = (
            "SELECT u.invite, a.login FROM invite_uses u JOIN accounts a ON a.id = u.account"
            + ("" if invite_id is None else " WHERE u.invite = ?")
            + " ORDER BY u.used_at, u.rowid"
        )
        used: dict[int, list[str]] = {}
        for invite, login in self._db.execute(sql, () if invite_id is None else (invite_id,)):
            used.setdefault(invite, []).append(login)
        return used
