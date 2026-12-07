# Moot Design & Architecture

This directory documents how Moot is structured, how its security boundaries work, and the rationale behind key design choices. Where documentation and code disagree, the code is authoritative—please update the relevant doc in the same pull request when changing behavior.

## Architecture Guides

- [Overview & Design Decisions](architecture/overview.md) — Goals, non-goals, why Monty, process/threading model, repository map, and key differences from LambdaMOO.
- [Sandboxed Runtime (`moot/runtime/`)](architecture/sandbox.md) — Monty worker pools, frames and tasks, cooperative suspension, prelude/stubs, AST attribute rewriter, value boundary, and limits.
- [World Model & Core (`moot/world/`, `moot/core/`, `moot/bundled/`)](architecture/world-model.md) — Prototype objects, permissions and grants, `via` attribution, rich `Text` values, events, private messages, editing, type checking, core lock, and bundled packages.
- [Command Parser (`moot/world/commands/`)](architecture/commands.md) — Pattern syntax, typed slots, RE2 regex slots, object reach, containers, pronouns, disambiguation, and resolution precedence.
- [Persistence & Upgrades (`moot/world/store/`, `moot/core/upgrade.py`)](architecture/persistence.md) — World thread serialization, SQLite WAL schema, task snapshots, backups, and fingerprint-tracked upgrades.
- [Gateway (`moot/gateway/`)](architecture/gateway.md) — Starlette HTTP APIs, sessions, passwords/OIDC/passkeys/consent, single-connection WebSockets with presence grace, and guide server.
- [Browser Client (`web/`)](architecture/frontend.md) — React + TypeScript client structure, API/WebSocket layer, Vite code-splitting boundaries, responsive/mobile layout, and mock server.

## Reference & Operational Docs

- [Host Functions & Limits](host-functions.md) — Security boundary specification: every host function's arguments, permission checks, side effects, and system-wide resource limits.
- [Deployment & Self-Hosting](deploy.md) — Docker, Docker Compose + Caddy, reverse-proxy configuration, OIDC/passkeys, backups, and upgrades.
- [Player-Facing Writing Guide](writing.md) — Copy rules enforced across backend and frontend player-visible strings.
- [In-App Guides](guide/) — Player, builder, programmer, and admin documentation served at `/guide/`.
