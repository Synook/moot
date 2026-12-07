# Persistence, World Thread, and Upgrades

Moot persists its entire state—world objects, suspended/scheduled tasks, verb version history, accounts, OIDC identities, passkeys, invites, direct messages, and moderation reports—in a single SQLite database file.

## World Thread & Serialization (`moot/world/service.py`)

[`WorldService`](../../moot/world/service.py) owns a single dedicated background thread running [`Server`](../../moot/world/server/server.py):

- **All mutations are serialized**: player commands, scheduled tasks, suspended-task wakeups (polled every 0.25 s), and gateway HTTP API calls queue onto the world thread. This eliminates locking bugs inside host functions and ensures every task observes a consistent database snapshot.
- **One transaction per task**: when a task finishes or suspends, [`DB`](../../moot/world/db.py) flushes its dirty objects, deleted objects, updated tasks, and metadata to [`Store`](../../moot/world/store/store.py) inside a single SQLite transaction. If an unexpected host error aborts a task, changes are rolled back cleanly.
- **Presence grace**: disconnecting a WebSocket without an explicit `@quit` or logout keeps the player online for a configurable grace window (`PRESENCE_GRACE`, default 90 s) while buffering up to 500 events / 256 KiB for seamless reconnect replay.

## SQLite Store (`moot/world/store/`)

The storage layer is split into focused mixins over SQLite in WAL mode (`SCHEMA_VERSION = 9`):

- [`schema.py`](../../moot/world/store/schema.py) — DDL schema (`meta`, `objects`, `properties`, `verbs`, `verb_history`, `tasks`, `schedules`, `accounts`, `identities`, `passkeys`, `invites`, `invite_uses`, `former_names`, `reports`, `messages`, `inboxes`, `message_sends`), JSON helpers, and typed `_StoreBase`.
- [`store.py`](../../moot/world/store/store.py) — Connection lifecycle, schema version checks, migrations, and transaction context manager.
- [`world.py`](../../moot/world/store/world.py) — World load/save (`load`, `save_db`, `apply`), verb version history, core lock audit log, and world settings metadata.
- [`accounts.py`](../../moot/world/store/accounts.py) — Accounts, OIDC identities, WebAuthn passkeys, invite codes, and account deletion/export.
- [`messages.py`](../../moot/world/store/messages.py) — Per-player numbered private messages, conversation pagination, read tracking, and moderation reports.

### Backups & Snapshots

Because Moot uses SQLite WAL mode, online backups use SQLite's backup API (`sqlite3` `.backup`) rather than raw file copies while the server is running. Suspended Monty frames are stored as opaque binary blobs inside the `tasks` table and restored on startup.

## Core & Package Upgrades

Implemented in [`moot/core/upgrade.py`](../../moot/core/upgrade.py) and [`moot/world/packages.py`](../../moot/world/packages.py):

- Each fresh world records its installed `core_version` (`CORE_VERSION = 32`) and bundled package versions in `meta`.
- **Fingerprint tracking**: upgrades compare each installed core/bundled verb against expected fingerprints. Unmodified stock objects upgrade automatically; locally customized objects are flagged rather than silently clobbered.
- **Override safety checks**: upgrades inspect player-written verb overrides (e.g., `say`/`whisper` overrides) and refuse to proceed if an incompatible signature would break silently, listing exact object/verb locations in `--dry-run`.
- **CLI workflow** ([`moot/__main__.py`](../../moot/__main__.py) and [`moot/cli/parser.py`](../../moot/cli/parser.py)):
  - `moot init` — initialize a new SQLite world and wizard account.
  - `moot upgrade [--dry-run] [--packages ...]` — upgrade an existing world's core and requested bundled packages before serving.
  - `moot serve` — run the gateway and world thread (in Docker, set `MOOT_UPGRADE=1` in [`docker-entrypoint.sh`](../../deploy/docker-entrypoint.sh) to run `moot upgrade` before serving).
  - `moot core [--lock | --unlock]` — inspect, lock, or unlock core objects offline.
  - `moot export` / `moot import` — move object subtrees between worlds as JSON packages (excluding private messages and accounts).
  - `moot bench` — run repeatable runtime/world latency benchmarks ([`moot/bench.py`](../../moot/bench.py)).
