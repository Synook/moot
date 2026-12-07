# Architecture Overview

Moot is a persistent, browser-based text world in the LambdaMOO tradition where players build objects and program behavior in Python from inside the world. Untrusted player code runs inside [Monty](https://github.com/pydantic/monty) (Pydantic's sandboxed Python interpreter), never directly in CPython.

## Design Goals

- **Live in-browser Python programming**: players edit verbs in a browser code editor with static type checking, Ruff formatting, and version history, and run them immediately.
- **Strict sandbox boundary**: player code runs in Monty worker subprocesses under hard memory, time, and suspension budgets. It can only interact with the world through host functions that validate arguments and check permissions on every call.
- **Persistent suspended tasks**: verbs can `suspend()` for seconds or days and resume across server restarts by serializing Monty execution frames to SQLite.
- **No-code building**: creating rooms, exits, containers, doors, notes, and declarative properties works through forms without writing Python.
- **Single-process footprint**: one Python process and one SQLite database file serve tens to low hundreds of concurrent players.

### Non-Goals

- Running LambdaMOO databases or MOO-language verbs (see [mooR](https://github.com/rdaum/moor)).
- Full CPython compatibility or third-party packages inside player verbs.
- Built-in RPG/combat mechanics in the core library (game systems belong in optional packages).
- Telnet/MUD protocols (the browser client uses structured JSON events for room cards, clickable object chips, and editor links).

## Why Monty

Previous Python MOOs embedded CPython and relied on trusting programmers or on `RestrictedPython`, which lacks cooperative task suspension and serializable execution frames. Monty runs untrusted Python in worker subprocesses, communicates with the host strictly via host-function traps, enforces VM-level memory and time limits, and dumps paused frames to bytes.

Because Monty is actively evolving, `pydantic-monty` is pinned to an exact version (`1.7.0`) in [`pyproject.toml`](../../pyproject.toml), and only [`moot/runtime/`](../../moot/runtime/) and [`moot/world/typecheck/`](../../moot/world/typecheck/) depend on it.

## Process & Threading Model

A single Python process hosts the web gateway and the world engine:

```text
browser ── HTTP + single WebSocket ──▶ gateway (Starlette / asyncio)
                                            │ queued commands & API calls
                                            ▼
                                   world thread: Server over DB ──▶ Store (SQLite)
                                            │ frames & host-function calls
                                            ▼
                                   runtime ──▶ Monty worker pool (subprocesses)
```

- **Gateway (`asyncio` loop)**: serves static assets, REST APIs, authentication, guides, and WebSockets; never mutates the world database directly.
- **World thread**: single-threaded owner of the in-memory object database (`DB`) and SQLite connection (`Store`). Every command, scheduled run, and API mutation executes sequentially on this thread, making host calls atomic without fine-grained locking.
- **Monty worker pool**: long-lived subprocess pool driving sandboxed verb execution; a task holds at most two workers simultaneously (caller and callee) and parks deeper frames as serialized bytes.

## Repository Map

| Path | Responsibility | Architecture Doc |
|---|---|---|
| [`moot/runtime/`](../../moot/runtime/) | Sandboxed Monty execution: sessions, frames, tasks, snapshots, prelude, AST rewriter, worker pool. No dependency on `world`/`core`/`gateway`. | [sandbox.md](sandbox.md) |
| [`moot/world/`](../../moot/world/) | Object DB, permissions, host functions, command parser, events, scheduler, SQLite store, verb editing, and type checking. | [world-model.md](world-model.md), [commands.md](commands.md), [persistence.md](persistence.md) |
| [`moot/core/`](../../moot/core/) | Core world library installed into fresh worlds and upgraded cleanly across versions. | [world-model.md](world-model.md) |
| [`moot/bundled/`](../../moot/bundled/) | Optional prototype packages (containers, doors, notes, details, poses, examples). | [world-model.md](world-model.md) |
| [`moot/gateway/`](../../moot/gateway/) | Starlette HTTP APIs, accounts/OIDC/passkeys/consent, single-connection WebSocket transport, and guide server. | [gateway.md](gateway.md) |
| [`moot/cli/`](../../moot/cli/) & [`moot/__main__.py`](../../moot/__main__.py) | CLI entrypoints (`init`, `serve`, `upgrade`, `core`, `export`/`import`, `bench`). | [persistence.md](persistence.md) |
| [`web/src/`](../../web/src/) | React + TypeScript + Vite + CodeMirror 6 client and in-browser mock server. | [frontend.md](frontend.md) |
| [`docs/guide/`](../guide/) | Player, builder, programmer, and admin guides served at `/guide/`. | [gateway.md](gateway.md) |

## Key Design Decisions vs. LambdaMOO

| LambdaMOO | Moot | Rationale |
|---|---|---|
| Custom MOO language & bytecode | Python in Monty | Familiar language with VM-enforced limits and serializable frames. |
| `dobj prep iobj` + 15 prepositions | Explicit command patterns with typed slots | Predictable parsing without running untrusted code; enables `help` and Tab completion. |
| First matching verb wins | Fixed precedence order, then disambiguation prompt | Prevents object creation order from silently shadowing commands. |
| Player inheritance classes (`$builder`, `$prog`) | Grants attaching command sets | Keeps inheritance chains shallow; revoking a grant cleanly removes its commands. |
| Instruction ticks | Per-frame time/memory caps + per-task wall budget | Matches Monty's metering model and includes host-call execution time. |
| `fork` blocks | `fork()` verb calls + persistent schedules | Fits Python syntax; schedules are inspectable and never self-multiply. |
| Error values + `d` flag | Python exceptions + `Failure` (`fail()`) | Standard exception semantics; `Failure` bypasses `except Exception` for clean vetoes. |
| `$name` / `pass()` / `player = who` | `sys.name` / `inherited()` / `set_player(who)` | Valid Python syntax; frame globals stay immutable within a verb. |
| In-place core editing | Locked core + child prototypes + tracked upgrades | Worlds upgrade cleanly without overwriting local customizations. |
| Optional `@paranoid` spoofing guard | Mandatory server-stamped `via` tags & rich `Text` | Attribution is on by default and cannot be forged by player code. |
