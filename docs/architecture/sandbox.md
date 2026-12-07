# Sandboxed Runtime (`moot/runtime/`)

The runtime executes untrusted Python verb source inside [Monty](https://github.com/pydantic/monty) worker subprocesses and has zero dependency on `moot/world/`, `moot/core/`, or `moot/gateway/`.

## Module Layout

- [`engine.py`](../../moot/runtime/engine.py) — `Runtime` execution loop, frame stack management, task budgets, and snapshot dump/restore.
- [`models.py`](../../moot/runtime/models.py) — `Task`, `Frame`, `Fault`, `Outcome`, exception attribution (`Task.raised`/`Task.folded`), and stack/budget constants.
- [`tracebacks.py`](../../moot/runtime/tracebacks.py) — Traceback trimming, prelude-frame filtering, and rewritten-to-source line-number remapping.
- [`host.py`](../../moot/runtime/host.py) — `Host` protocol, `HostError`, `VerbError`, `SuspendTask`, `FailTask`, and `FAILURE` (`SystemExit` alias).
- [`prelude.py`](../../moot/runtime/prelude.py), [`prelude_source.py`](../../moot/runtime/prelude_source.py), [`stubs.py`](../../moot/runtime/stubs.py) — Sandbox prelude definitions (`Obj`, `Text`, helper builtins), warm-session caching, and `BUILTIN_STUBS` for static type checking.
- [`rewriter.py`](../../moot/runtime/rewriter.py) — AST transformation rewriting attribute access on `Obj` instances into host-function calls while recording a line map.
- [`values.py`](../../moot/runtime/values.py) — Boundary codec (`encode`/`decode`) enforcing JSON + object-ref + `Text` values and nesting/integer bounds.
- [`pool.py`](../../moot/runtime/pool.py) — Subprocess worker pool factories (`make_pool`, `make_check_pool`, `warm_text_room`) for warm pre-booted sessions.

## Frames, Tasks, and Worker Parking

Each verb invocation runs in its own isolated Monty session (`Frame`) so callers and callees cannot access each other's locals or globals. A `Task` holds a stack of frames up to `max_depth` (default 50).

To bound process count and memory:

1. At most **two workers** are held simultaneously by an active task (the currently executing callee and its immediate caller).
2. Deeper caller frames are **parked** by calling `session.dump()` into bytes and releasing their worker back to the pool.
3. Total bytes held across parked/suspended frames in a task are capped at `max_parked_bytes` (64 MiB). Exceeding the cap aborts the task cleanly.
4. When a task calls `suspend(seconds)` or `ask()`, every active frame is dumped to bytes so the entire call stack can be persisted to SQLite and resumed later (even after a server restart or on a different worker).

## Prelude & Warm Sessions

Every frame runs a small Python prelude defining `Obj` (wrapping `{"__obj__": id}`), frame globals (`this`, `player`, `caller`, `argstr`, `verb`), and prelude builtins (`move`, `create`, `inherited`, `fail`, `make_text`, `english_list`, `name_of`, etc.).

- **Slim vs. full prelude**: to avoid paying the snapshot-deserialization cost of the `Text` class on every verb call (such as room `tell` listeners), `Text`, `make_text`, and `link` are loaded on demand only into frames whose source references them. The worker pool maintains dedicated warm sessions for both the slim prelude and the `Text`-enabled prelude.
- **Name collisions**: every new prelude builtin must be declared in `BUILTIN_STUBS` ([`stubs.py`](../../moot/runtime/stubs.py)) and use a multi-word name unlikely to collide with player variables.

## Attribute Rewriter (`rewriter.py`)

Monty does not support custom `__getattr__` or host calls inside dunder methods. Before execution, [`rewriter.py`](../../moot/runtime/rewriter.py) transforms Python AST attribute operations so that MOO `Obj` instances dispatch to host functions while regular Python objects keep native behavior:

| Author writes | Rewritten form |
|---|---|
| `x.a` | `x._get('a') if isinstance(x, Obj) else x.a` |
| `x.m(a, k=v)` | `x._call('m', a, k=v) if isinstance(x, Obj) else x.m(a, k=v)` |
| `x.a = v` | `if isinstance(x, Obj): x._set('a', v)` / `else: x.a = v` |
| `x.a += v` | Read into temporary, apply `+=`, write back |
| `x.a[k] = v` | Read `x.a` into temporary, store item, write back |
| `x.a.append(v)` | Read `x.a` into temporary, call mutating method, write back |

Only mutating list and dict methods (`append`, `extend`, `insert`, `pop`, `remove`, `clear`, `reverse`, `sort`, `update`, `setdefault`, `popitem`) write back. Every rewritten statement records its original source line number in a line map so tracebacks and error links point back to the player's exact source line.

## Value Boundary (`values.py`)

Only three kinds of values may cross between Monty and the host:

1. **JSON primitives & containers**: `None`, `bool`, `int` (signed 64-bit), finite `float`, `str`, `list`, `dict` (string keys), nested at most 100 levels deep (`MAX_NESTING`).
2. **Object references**: `{"__obj__": id}` (wrapped as `Obj` inside the sandbox).
3. **Rich `Text` values**: `{"__text__": [parts]}` (wrapped as `Text` in frames that reference `Text`, passed through untouched as tagged dicts otherwise).

Any other Python object (functions, custom class instances, `set`, `bytes`, non-finite floats, oversized ints) is rejected with `TypeError` inside the verb.

## Limits, Exceptions, and `Failure`

- **Hard limits abort the task**: memory limit (64 MiB/frame), turn time limit (2 s between host calls), suspension count (100,000 host calls/frame), task wall-clock budget (5 s between suspends, including host-call duration), parked snapshot bytes (64 MiB), and worker crashes are **fatal**—they cannot be caught by calling frames and unwind the whole task.
- **Normal exceptions propagate across frames**: standard Python exceptions raised in a callee (or returned as `HostError` by the host) re-raise inside the caller where `try`/`except` can catch them.
- **`Failure` (`fail()`)**: aliased to `SystemExit` inside Monty so `except Failure` catches deliberate vetoes/refusals while `except Exception` lets them propagate cleanly. Uncaught `Failure` ends the task and displays its message without a traceback.
- **Exception attribution (`Task.raised` / `Task.folded`)**: when any exception unwinds a frame, the runtime records its message and originating verb stack (up to 64 distinct messages before folding) so the world server can preserve `via` attribution even if a core verb catches and re-raises or prints a builder's error message.
