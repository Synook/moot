"""SQLite schema DDL, constants, and shared store types."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

SCHEMA_VERSION = 9
OLDEST_SCHEMA = SCHEMA_VERSION  # minimum supported schema version
TASK_KINDS = ("suspended", "scheduled")
FORMER_NAMES = 20  # max former names kept per player (newest first)
# Reserved keys in the meta table that DB.meta may not use; written_at tracks last world write.
STORE_META = ("schema_version", "next_id", "written_at")

_INVITES = (
    """CREATE TABLE invites (
        id INTEGER PRIMARY KEY,
        code_hash TEXT NOT NULL UNIQUE,
        code TEXT NOT NULL,
        created_by INTEGER NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL,
        uses_left INTEGER,
        note TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE invite_uses (
        invite INTEGER NOT NULL REFERENCES invites (id) ON DELETE CASCADE,
        account INTEGER NOT NULL,
        used_at REAL NOT NULL
    )""",
    "CREATE INDEX invite_uses_by_invite ON invite_uses (invite)",
)

_ACCOUNTS = (
    """CREATE TABLE accounts (
        id INTEGER PRIMARY KEY,
        obj INTEGER NOT NULL,
        login TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT,
        created_at REAL NOT NULL,
        last_seen REAL,
        accepted_at REAL,
        accepted_terms_hash TEXT,
        disabled_reason TEXT,
        webauthn_user BLOB
    )""",
    "CREATE INDEX accounts_by_obj ON accounts (obj)",
)

_PASSKEYS = (
    """CREATE TABLE passkeys (
        id INTEGER PRIMARY KEY,
        account INTEGER NOT NULL,
        credential_id BLOB NOT NULL UNIQUE,
        public_key BLOB NOT NULL,
        sign_count INTEGER NOT NULL DEFAULT 0,
        transports TEXT NOT NULL DEFAULT '[]',
        name TEXT NOT NULL,
        created_at REAL NOT NULL,
        last_used REAL
    )""",
    "CREATE INDEX passkeys_by_account ON passkeys (account)",
)

_REPORTS = (
    """CREATE TABLE reports (
        id INTEGER PRIMARY KEY,
        reporter INTEGER NOT NULL,
        text TEXT NOT NULL,
        location TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL,
        resolved_at REAL,
        message TEXT,
        resolved_by INTEGER,
        note TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX reports_by_reporter ON reports (reporter, created_at)",
)

_FORMER_NAMES = (
    """CREATE TABLE former_names (
        player INTEGER NOT NULL,
        name TEXT NOT NULL,
        until REAL NOT NULL
    )""",
    "CREATE INDEX former_names_by_player ON former_names (player, until)",
)

# Each message appears in up to two inboxes with independent per-inbox sequence numbers.
_MESSAGES = (
    """CREATE TABLE messages (
        id INTEGER PRIMARY KEY,
        sender INTEGER NOT NULL,
        recipient INTEGER NOT NULL,
        sent_at REAL NOT NULL,
        text TEXT NOT NULL,
        read_at REAL,
        sender_number INTEGER,
        recipient_number INTEGER
    )""",
    "CREATE INDEX messages_by_sender ON messages (sender, sender_number)",
    "CREATE INDEX messages_by_recipient ON messages (recipient, recipient_number)",
    "CREATE INDEX messages_new ON messages (recipient) "
    "WHERE read_at IS NULL AND recipient_number IS NOT NULL",
    "CREATE TABLE inboxes (player INTEGER PRIMARY KEY, last_number INTEGER NOT NULL)",
    "CREATE TABLE message_sends (sender INTEGER NOT NULL, sent_at REAL NOT NULL)",
    "CREATE INDEX message_sends_by_sender ON message_sends (sender, sent_at)",
)

_IDENTITIES = (
    """CREATE TABLE identities (
        id INTEGER PRIMARY KEY,
        issuer TEXT NOT NULL,
        subject TEXT NOT NULL,
        account INTEGER NOT NULL,
        username TEXT,
        created_at REAL NOT NULL
    )""",
    "CREATE UNIQUE INDEX identities_by_subject ON identities (issuer, subject)",
    "CREATE INDEX identities_by_account ON identities (account)",
)

_SCHEMA = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value)",
    """CREATE TABLE objects (
        id INTEGER PRIMARY KEY,
        parent INTEGER,
        owner INTEGER NOT NULL,
        wizard INTEGER NOT NULL DEFAULT 0,
        fertile INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE properties (
        obj INTEGER NOT NULL REFERENCES objects (id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        value TEXT NOT NULL,
        owner INTEGER NOT NULL,
        perms TEXT NOT NULL,
        PRIMARY KEY (obj, name)
    )""",
    """CREATE TABLE verbs (
        obj INTEGER NOT NULL REFERENCES objects (id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        code TEXT NOT NULL,
        owner INTEGER NOT NULL,
        perms TEXT NOT NULL,
        commands TEXT NOT NULL DEFAULT '[]',
        PRIMARY KEY (obj, name)
    )""",
    """CREATE TABLE verb_history (
        obj INTEGER NOT NULL,
        name TEXT NOT NULL,
        version INTEGER NOT NULL,
        code TEXT NOT NULL,
        author INTEGER,
        saved_at REAL NOT NULL,
        PRIMARY KEY (obj, name, version)
    )""",
    """CREATE TABLE tasks (
        id TEXT PRIMARY KEY,
        player INTEGER NOT NULL,
        resume_at REAL NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('suspended', 'scheduled')),
        data TEXT NOT NULL
    )""",
    "CREATE INDEX tasks_by_resume_at ON tasks (resume_at)",
    """CREATE TABLE schedules (
        id INTEGER PRIMARY KEY,
        obj INTEGER NOT NULL,
        verb TEXT NOT NULL,
        owner INTEGER NOT NULL,
        interval_secs REAL,
        cron TEXT,
        next_run REAL,
        enabled INTEGER NOT NULL DEFAULT 1,
        failures INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX schedules_by_next_run ON schedules (next_run) WHERE enabled",
    *_ACCOUNTS,
    *_INVITES,
    *_IDENTITIES,
    *_REPORTS,
    *_PASSKEYS,
    *_MESSAGES,
    *_FORMER_NAMES,
)

# Statements that migrate a store from schema version N to N + 1 (starting from OLDEST_SCHEMA).
_MIGRATIONS: dict[int, tuple[str, ...]] = {}

_ACCOUNT_COLUMNS = (
    "id",
    "obj",
    "login",
    "password_hash",
    "created_at",
    "last_seen",
    "accepted_at",
    "accepted_terms_hash",
    "disabled_reason",
)
_INVITE_COLUMNS = ("id", "code", "created_by", "created_at", "expires_at", "uses_left", "note")
_IDENTITY_COLUMNS = ("id", "issuer", "subject", "account", "username", "created_at")
_REPORT_COLUMNS = (
    "id",
    "reporter",
    "text",
    "location",
    "created_at",
    "resolved_at",
    "message",
    "resolved_by",
    "note",
)
# Base query selecting a message with its sequence number in player :p's inbox.
_HELD = """
    SELECT id, sender, recipient, sent_at, text, read_at,
        CASE WHEN sender = :p THEN sender_number ELSE recipient_number END AS number
    FROM messages
"""
_HELD_COLUMNS = ("id", "sender", "recipient", "sent_at", "text", "read_at", "number")
# Predicate matching messages currently present in player :p's inbox.
_IN_INBOX = (
    "((sender = :p AND sender_number IS NOT NULL) OR (recipient = :p AND recipient_number IS NOT NULL))"
)
# Predicate matching messages in player :p's inbox exchanged with player :o.
_WITH = (
    "((sender = :p AND recipient = :o AND sender_number IS NOT NULL) "
    "OR (recipient = :p AND sender = :o AND recipient_number IS NOT NULL))"
)
_PASSKEY_COLUMNS = (
    "id",
    "account",
    "credential_id",
    "public_key",
    "sign_count",
    "transports",
    "name",
    "created_at",
    "last_used",
)
USER_HANDLE_BYTES = 32  # byte length of random WebAuthn user handles
# Atomically decrement uses_left (if finite) for an unexpired, unexhausted invite.
_USE_INVITE = """
    UPDATE invites SET uses_left = CASE WHEN uses_left IS NULL THEN NULL ELSE uses_left - 1 END
    WHERE id = :id AND (uses_left IS NULL OR uses_left > 0) AND (expires_at IS NULL OR expires_at > :now)
"""

_OBJECT_COLUMNS = ("id", "parent", "owner", "wizard", "fertile")
_PUT_OBJECT = f"INSERT INTO objects ({', '.join(_OBJECT_COLUMNS)}) VALUES (?, ?, ?, ?, ?)"

_PUT_META = """
    INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value
"""
_DB_META = f"SELECT key, value FROM meta WHERE key NOT IN {STORE_META} ORDER BY rowid"
_PUT_PROP = """
    INSERT INTO properties (obj, name, value, owner, perms) VALUES (?, ?, ?, ?, ?)
    ON CONFLICT (obj, name) DO UPDATE SET
        value = excluded.value, owner = excluded.owner, perms = excluded.perms
"""
_PUT_VERB = """
    INSERT INTO verbs (obj, name, code, owner, perms, commands) VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT (obj, name) DO UPDATE SET
        code = excluded.code, owner = excluded.owner, perms = excluded.perms, commands = excluded.commands
"""
_ADD_HISTORY = """
    INSERT INTO verb_history (obj, name, version, code, author, saved_at)
    SELECT :obj, :name, COALESCE(MAX(version), 0) + 1, :code, :author, :saved_at
    FROM verb_history WHERE obj = :obj AND name = :name
"""
_HISTORY = """
    SELECT version, code, author, saved_at FROM verb_history WHERE obj = ? AND name = ? ORDER BY version
"""
_VERSION = """
    SELECT version, code, author, saved_at FROM verb_history WHERE obj = ? AND name = ? AND version = ?
"""
_LATEST_CODE = """
    SELECT code FROM verb_history WHERE obj = ? AND name = ? ORDER BY version DESC LIMIT 1
"""
_SCHEDULE_COLUMNS = ("id", "obj", "verb", "owner", "interval_secs", "cron", "next_run", "enabled", "failures")
_PUT_SCHEDULE = f"""
    INSERT INTO schedules ({", ".join(_SCHEDULE_COLUMNS)})
    VALUES ({", ".join(":" + c for c in _SCHEDULE_COLUMNS)})
    ON CONFLICT (id) DO UPDATE SET {", ".join(f"{c} = excluded.{c}" for c in _SCHEDULE_COLUMNS[1:])}
"""
_PUT_TASK = """
    INSERT INTO tasks (id, player, resume_at, kind, data) VALUES (?, ?, ?, ?, ?)
    ON CONFLICT (id) DO UPDATE SET
        player = excluded.player, resume_at = excluded.resume_at, kind = excluded.kind, data = excluded.data
"""


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class StoreError(Exception):
    """Raised when a store file is incompatible or a persistence operation violates invariants."""


def _lastrowid(cursor: sqlite3.Cursor) -> int:
    if cursor.lastrowid is None:
        raise StoreError("insert did not produce a row id")
    return cursor.lastrowid


def _require_row[T](row: T | None, what: str) -> T:
    if row is None:
        raise StoreError(f"{what} not found after write")
    return row


if TYPE_CHECKING:

    class _StoreBase:
        path: str | os.PathLike
        clock: Callable[[], float]
        migrate: bool
        _db: sqlite3.Connection

        def transaction(self) -> AbstractContextManager[None]: ...
        def _meta(self, key: str) -> Any: ...
        def drop_inbox(self, player: int) -> None: ...
        def drop_former_names(self, player: int) -> None: ...
