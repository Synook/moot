"""SQLite persistence package for world objects, tasks, accounts, and messages.

Submodules:
- ``schema`` — DDL definitions, schema version constants, and ``StoreError``.
- ``store`` — ``Store`` connection lifecycle, transactions, and schema migrations.
- ``world`` — world DB snapshots, incremental commits, tasks, and schedules.
- ``accounts`` — accounts, OIDC identities, WebAuthn passkeys, and invites.
- ``messages`` — moderation reports, player inboxes, and former-name history.
"""

from moot.world.store.schema import (
    FORMER_NAMES,
    OLDEST_SCHEMA,
    SCHEMA_VERSION,
    STORE_META,
    TASK_KINDS,
    USER_HANDLE_BYTES,
    StoreError,
)
from moot.world.store.store import Store

__all__ = [
    "FORMER_NAMES",
    "OLDEST_SCHEMA",
    "SCHEMA_VERSION",
    "STORE_META",
    "Store",
    "StoreError",
    "TASK_KINDS",
    "USER_HANDLE_BYTES",
]
