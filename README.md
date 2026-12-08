# Moot

A browser-based Python MOO: a persistent text world where players build rooms, craft interactive objects, and program behaviors in Python.

Player code runs inside [Monty](https://github.com/pydantic/monty), Pydantic's sandboxed Python interpreter, never directly in CPython. Verbs can suspend across restarts, runaway code is stopped by per-task resource limits, and every access to the world passes through permission-checked host functions.

> **Status:** Early pre-release (`v0.1.0`). Expect rough edges and breaking changes as the project matures.

![Moot browser workspace showing the Objects browser, interactive room console with an object action menu, and the CodeMirror Python verb editor](docs/screenshot.png)

## Key Features

- **Sandboxed Python verbs:** Players write real Python with attribute syntax (`this.name`, `player.tell(...)`), per-owner permissions, snapshots for `suspend()` / `ask()` / `confirm()`, and per-task CPU, memory, and suspension budgets.
- **No-code building + live IDE:** Build rooms, exits, and prototypes from generated forms, or open the split-pane workspace (`Ctrl+B`) to browse objects, inspect properties, edit verbs in CodeMirror 6 with live type checking and Ruff formatting, manage scheduled tasks, and read built-in guides.
- **Declarative command parser:** Bind verb patterns (`l*ook [at|in|on] <thing>`, `put <things> in|into <container>`) with typed slots (`Obj`, `Person`, `Player`, `int`, `str`, `list[Obj]`, `Re(...)`), nested object matching (`note in drawer on desk`), disambiguation prompts, and Tab completion.
- **Self-contained deployment:** One Python process (Starlette + Uvicorn) and one SQLite database file, plus a React/TypeScript web client.
- **Modern auth & moderation:** Password accounts, WebAuthn passkeys, OpenID Connect / OAuth 2 (Discord, Google, GitHub, custom OIDC), invite links, terms/age consent, quotas, grants (`programmer`, `admin`, `wizard`), reports, and in-world messaging.

## Quick Start

Requires **Python 3.12+**, [uv](https://docs.astral.sh/uv/), and **Node.js 26+** (to build the web client).

```bash
# Install backend dependencies and build the browser client
uv sync
(cd web && npm ci && npm run build)

# Initialize a new world and start the server
uv run python -m moot init --db world.sqlite --wizard merlin
uv run python -m moot serve --db world.sqlite
```

Open **http://127.0.0.1:8000/** in your browser and log in as `merlin`.

Try a few commands once inside:
- `help` and `help @dig` to explore available commands
- `look`, `say hello`, `@who`, `@exits`
- `@dig north to The Garden`, `north`, `@sethome`
- `@create a lamp`, `@examine lamp`, `@commands look`
- `;me.name` (evaluates Python directly from the command line if you have the `programmer` grant)
- Press **Build** (`Ctrl+B`) to open the Objects browser, Verb editor, Tasks, Admin, and Guide panes

Built-in player, builder, programmer, and reference guides are served at **http://127.0.0.1:8000/guide/** (source in [`docs/guide/`](docs/guide)).

## Development

### Backend

```bash
uv sync --group dev          # install dev dependencies
uv run pytest -q             # run test suite
uv run ruff check .          # lint
uv run ruff format --check . # check formatting
uv run pyright               # static type check
uv run python -m moot bench  # benchmark core commands
```

### Frontend (`web/`)

```bash
cd web
npm ci               # install dependencies
npm run dev          # Vite dev server proxying API/WS to 127.0.0.1:8000
npm run dev:mock     # Vite dev server with an in-browser mock backend (no Python server needed)
npm run lint         # TypeScript check + ESLint
npm test             # unit tests (Vitest + Testing Library)
npm run build        # production build into web/dist/
npm run e2e          # full-stack Chromium E2E test (Playwright)
```

## Self-Hosting

Container images are published to `ghcr.io/synook/moot:<tag>` on each `v*` tag, and [`deploy/compose.yaml`](deploy/compose.yaml) provides a ready-to-use Docker Compose + Caddy stack with automatic HTTPS. See [docs/deploy.md](docs/deploy.md) for setup, authentication ([OIDC & passkeys](docs/deploy.md#who-gets-in)), upgrades, and backups.

## Documentation

- [Architecture & Design](docs/design.md) — runtime, world model, parser, gateway, and web client
- [Host Functions & Limits](docs/host-functions.md) — sandbox authority and security audit
- [Player & Programmer Guides](docs/guide) — in-game documentation served at `/guide/`
- [Deploying Moot](docs/deploy.md) — Docker, reverse proxies, OIDC, passkeys, and upgrades
- [Writing Style Guide](docs/writing.md) — voice and rules for player-facing text
- [Contributing](CONTRIBUTING.md) — setup, conventions, and PR workflow
- [Security Policy](SECURITY.md) — threat model and vulnerability reporting

## License

MIT — see [LICENSE](LICENSE).
