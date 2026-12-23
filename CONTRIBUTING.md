# Contributing to Moot

Thanks for your interest in contributing to Moot! This guide covers local setup, architecture, coding standards, and how to submit changes. Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before You Start

- **Bug fixes and small improvements:** go ahead and open a PR.
- **Breaking changes, new dependencies, and large features:** open an issue first, so the approach can be agreed before you build it.

## Prerequisites

- **Python 3.12+** and [uv](https://docs.astral.sh/uv/)
- **Node.js 26+** and npm (for the web client in `web/`)

## Local Setup

```bash
# 1. Install Python dependencies (including dev/test tools)
uv sync --group dev

# 2. Install and build the browser client
cd web && npm ci && npm run build && cd ..

# 3. Initialize a local world and start the server
uv run python -m moot init --db world.sqlite --wizard merlin
uv run python -m moot serve --db world.sqlite
```

For fast frontend development without running the Python server:

```bash
cd web && npm run dev:mock
```

Or run Vite against a live local backend on `127.0.0.1:8000`:

```bash
cd web && npm run dev
```

## Architecture Overview

Moot is organized into cleanly layered packages:

- `moot/runtime/` — Sandboxed verb execution in Monty (`pydantic-monty`): frames, tasks, snapshots, prelude, and AST rewriter. Independent of world/core/gateway.
- `moot/world/` — Object database (`DB`), SQLite persistence (`Store`), permissions, host functions, command parser, event system, scheduler, verb editing, and verb type checking.
- `moot/core/` — Core world library (generic object, thing, room, exit, player, command sets) and in-place core/package upgrade logic.
- `moot/bundled/` — Optional bundled prototypes (`containers`, `doors`, `notes`, `details`, `poses`, `examples`).
- `moot/gateway/` — Starlette HTTP API, WebSocket server, authentication (passwords, passkeys, OIDC), and guide renderer.
- `web/` — React + TypeScript + Vite + CodeMirror 6 browser client.
- `docs/` — Architecture docs, security audit (`docs/host-functions.md`), player copy guide (`docs/writing.md`), self-hosting guide (`docs/deploy.md`), and in-game player/builder guides (`docs/guide/`).

## Running Checks & Tests

After the local setup above, `make check` from the repository root runs every check CI runs. To run them one at a time:

### Backend

```bash
uv run ruff check .          # lint
uv run ruff format --check . # formatting check
uv run pyright               # static type checking
uv run pytest -q             # test suite
```

### Frontend (from `web/`)

```bash
npm run lint                 # TypeScript type check + ESLint
npm test                     # Vitest + Testing Library unit tests
npm run build                # production build
npm run e2e                  # full-stack Chromium E2E test (needs Playwright, installed separately; not run in CI)
```

## Security-Boundary Rules

Because Moot runs untrusted player code:

1. **Every change ships with tests**, especially in `moot/runtime/` and permission/host-function paths in `moot/world/`.
2. **Host functions are the only authority player code has.** Validate every argument coming from the sandbox and enforce permission checks on every operation. Document new host functions or limits in `docs/host-functions.md`.
3. **Monty version pinning:** `pydantic-monty` is pinned to an exact version. Bumps belong in dedicated PRs verified against the full test suite, including Monty behavioral contract tests.
4. **Core library upgrades:** Changing any object or verb in `moot/core/` or `moot/bundled/` requires bumping its version and recording the new fingerprints (enforced by tests).

## Writing & Comment Guidelines

- **Player-facing text** (in-game messages, errors, help text, UI labels, guides) must follow [docs/writing.md](docs/writing.md). Automated checks in `tests/docs/test_writing.py` verify mechanical rules.
- **Code comments, docstrings, and developer docs** should be written in clear, direct, modern technical English. Keep module docstrings brief (what the module owns and its main entrypoints) and place deeper rationale in `docs/`. Explain *why* and non-obvious invariants rather than restating code.

## Pull Requests

1. Fork the repository and create a topic branch from `main`.
2. Keep PRs focused on a single concern.
3. Ensure `make check` passes locally before opening the PR.
4. Update relevant documentation in the same PR when changing architecture, APIs, or behavior.
5. Add an entry under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md) for changes that players or self-hosters will notice.
6. Give the PR a short, imperative title (e.g., "Upgrade Node.js to 26 LTS"), and fill in the PR template with what changed and why. PRs are squash-merged into a single commit on `main`.
7. The `test` and `web` CI jobs must pass before a PR can be merged.

For security vulnerabilities, see [SECURITY.md](SECURITY.md) instead of opening a public PR or issue.
