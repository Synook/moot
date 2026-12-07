# Agent Contribution Guide

Moot is a Python MOO: a persistent text world that players build and program in Python from a browser. Player code runs inside [Monty](https://github.com/pydantic/monty), Pydantic's sandboxed Python interpreter, never directly in CPython.

See [docs/design.md](docs/design.md) for architecture and rationale, [docs/host-functions.md](docs/host-functions.md) for the sandbox API and resource limits, and [docs/writing.md](docs/writing.md) for player-facing copy guidelines.

## Repository Layout

- `moot/runtime/` — Sandboxed verb execution in Monty (sessions, frames, tasks, snapshots, prelude, AST rewriter). Has no dependency on world/core/gateway.
- `moot/world/` — Object database, permissions, host functions, command parser, events, scheduler, SQLite store, verb editing, and verb type checking.
- `moot/core/` — Core world library (objects and verbs installed into a fresh world) and upgrade machinery.
- `moot/bundled/` — Optional bundled prototypes (containers, doors, notes, details, poses, examples).
- `moot/gateway/` — Starlette HTTP APIs, accounts/OIDC/passkeys, WebSocket transport, and guide server.
- `web/` — React + TypeScript + Vite + CodeMirror 6 browser client. `web/src/api/` (re-exported via `web/src/moot.ts`) handles server communication; `web/src/mock/` provides an in-browser mock server for unit tests and `npm run dev:mock`.
- `tests/` — Pytest suite using session-scoped Monty worker pools (`tests/conftest.py`).

## Security & Architecture Invariants

- **Monty version pinning**: `pydantic-monty` is pinned to an exact version (`1.3.0`). Bump it deliberately in its own PR and re-run the entire test suite (including `tests/runtime/test_monty_contract.py`).
- **Host functions are the security boundary**: Untrusted player code can only reach the world through host functions. Keep the host API minimal, validate all arguments, and enforce permission checks on every operation.
- **Sandbox values**: Only JSON values, object references (`{"__obj__": id}`), and `Text` values (`{"__text__": [parts]}`) cross the sandbox boundary.
- **Prelude builtins**: Every new prelude builtin must also be declared in `BUILTIN_STUBS` (`moot/runtime/stubs.py`) and given a multi-word name unlikely to collide with player variables (e.g., `make_text`, `name_of`, `english_list`).
- **Resource limits vs exceptions**: Resource limits abort the entire task; only normal exceptions cross verb call frames. `fail()` raises `Failure` (a `SystemExit` alias), which `except Failure` catches and `except Exception` does not.
- **Tests required**: Every change ships with tests—especially anything touching the runtime, rewriter, or permission checks.
- **Keep docs in sync**: Update architecture docs in the same PR when changing system behavior.

## Writing & Comment Style

- **Player-facing text** must follow [docs/writing.md](docs/writing.md) (enforced by `tests/docs/test_writing.py`).
- **Code comments, docstrings, and developer docs** should be concise, plain modern technical English. Keep module docstrings short (what the module owns and its main entrypoints) and place deep design rationale in `docs/`. Explain *why* and non-obvious invariants rather than restating code or narrating past commits.

## Common Commands

Backend (from repo root):

```bash
uv sync --group dev        # install Python dependencies
uv run pytest -q           # run Python tests
uv run ruff check .        # lint Python
uv run ruff format .       # format Python
```

Frontend (from `web/`):

```bash
npm ci                     # install Node dependencies
npm test                   # unit tests (Vitest + Testing Library)
npm run lint               # TypeScript check + ESLint
npm run build              # build web/dist/
npm run e2e                # build and run Chromium E2E tests (MOOT_E2E=1)
```
