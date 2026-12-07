"""Data models, limits, and resource-abort exceptions for the Monty runtime.

Defines ``Outcome``, ``Fault``, ``Frame``, ``Task``, resource-limit constants,
and internal abort exception types used by ``moot.runtime.engine.Runtime``.
"""

from __future__ import annotations

import base64
import re
import typing
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any, Literal, NamedTuple

from pydantic_monty import ExcType, MontyError

from moot.runtime.host import Host
from moot.runtime.prelude import TEXT_HELD, on_demand

EXC_TYPES = frozenset(typing.get_args(ExcType))

# Per-frame VM limits. max_turn_duration_secs bounds computation between host calls,
# while max_memory caps heap usage. Because neither counts time waiting on the host,
# max_suspensions bounds total host calls (~10 s at 0.1 ms each); Monty's default of
# 1000 would abort verbs that read properties across 1000 objects.
DEFAULT_LIMITS = {
    "max_memory": 64 << 20,
    "max_turn_duration_secs": 2.0,
    "max_suspensions": 100_000,
}

# Cumulative Monty CPU time allowed per task between suspensions (matches LambdaMOO's 5 s).
DEFAULT_TASK_BUDGET_SECS = 5.0

# Monty's built-in per-session suspension cap when max_suspensions is omitted or None.
MONTY_MAX_SUSPENSIONS = 1000

# Maximum nested verb call frames per task (matches LambdaMOO); deeper calls raise RecursionError.
DEFAULT_MAX_DEPTH = 50

# Maximum total serialized snapshot bytes a task may keep parked or suspended at once.
DEFAULT_MAX_PARKED_BYTES = 64 << 20

# Bounds on exception history retained per task for error attribution:
# - RAISED_MOST: max recent (message, stack) entries kept before folding the oldest.
# - RAISED_LENGTH: max message length kept verbatim; longer messages are folded immediately.
# - FOLDED_MOST: max distinct (object_id, label) frames retained in Task.folded before aborting.
RAISED_MOST = 64
RAISED_LENGTH = 16 << 10
FOLDED_MOST = 1024

# LRU cache size for rewritten verb source. Rewriting a core verb takes ~1.1 ms (comparable
# to loading the prelude), and walking through an exit runs ~20 frames across ~12 verbs.
REWRITE_CACHE_SIZE = 256
# Cached rewrite entry: (rewritten_code, line_map, needs_whole_prelude, on_demand_names).
_Rewritten = tuple[str, tuple[int, ...] | None, bool, frozenset[str]]

# Pre-warmed worker sessions kept checked out by Runtime: plain slim prelude and slim + Text.
# Each warm session occupies one ~10 MB worker process; moot.runtime.pool sizes the pool for them.
DEFAULT_WARM_SESSIONS = 4
DEFAULT_WARM_TEXT_SESSIONS = 3
# On-demand code loaded after SLIM_PRELUDE in warm Text sessions (Text, make_text, link, overrides).
_TEXT_HELD = on_demand(TEXT_HELD)

# Monty labels the prelude (feed 0) and verb (feed 1) with synthetic filenames in tracebacks;
# tracebacks.py trims prelude frames and renames verb frames to readable labels.
_PRELUDE_INPUT = "<python-input-0>"
_PRELUDE_FILE = f'File "{_PRELUDE_INPUT}"'
_VERB_INPUT = "<python-input-1>"
_VERB_FILE = f'File "{_VERB_INPUT}"'
_VERB_LINE = re.compile(r"^(\s*)" + re.escape(_VERB_FILE) + r", line (\d+)", re.M)
# Matches a single traceback frame header line produced by Monty.
_FRAME = re.compile(r'^  File "([^"]*)", line (\d+), in (.+)$')
_HEADER = "Traceback (most recent call last):"
# Line-map sentinel marking on-demand prelude lines prepended to a verb's feed.
_ON_DEMAND_LINE = -1


class Outcome(NamedTuple):
    """Result of ``Runtime.run()``: ``('done', value)``, ``('suspended', seconds)``,
    ``('error', traceback_text)``, or ``('failed', message)``."""

    kind: Literal["done", "suspended", "error", "failed"]
    detail: Any


@dataclass
class Fault:
    """An uncaught exception that ended a frame."""

    text: str  # formatted traceback shown to users
    exc_type: str  # exception class name re-raised in the caller
    message: str
    fatal: bool = False  # True for resource limits or crashes that abort the task
    line: int | None = None  # 1-based source line where the error occurred, if known


# Exception types indicating a frame hit a fatal resource limit rather than a catchable error.
_LIMIT_ERRORS = frozenset({"TimeoutError", "MemoryError"})
_SUSPENSION_LIMIT = re.compile(r"suspension limit \d+ exceeded")


class _Abort(Exception):
    """Internal signal that aborts the task immediately without raising ``fault`` in callers.

    ``origin`` records the offending frame when it is not the top of the stack.
    """

    def __init__(self, fault: Fault, origin: Frame | None = None):
        super().__init__(fault.message)
        self.fault, self.origin = fault, origin


class _OverBudget(_Abort):
    """Raised when a task exceeds its Monty CPU time budget."""

    def __init__(self, spent: float, budget: float):
        message = f"task time budget of {budget:g}s exceeded ({spent:.3f}s spent)"
        super().__init__(Fault(f"TimeoutError: {message}", "TimeoutError", message, fatal=True))


class _NoWorker(_Abort):
    """Raised when no pool worker becomes free within checkout_timeout for ``label``."""

    def __init__(self, label: str):
        message = f"no Monty worker came free to run {label} within the pool's checkout timeout"
        super().__init__(Fault(f"RuntimeError: {message}", "RuntimeError", message, fatal=True))


def _mib(n: int) -> str:
    return f"{n / (1 << 20):.2f} MiB"


class _OverParked(_Abort):
    """Raised when parking ``frame`` would push ``task.parked_bytes`` past ``cap``."""

    def __init__(self, frame: Frame, held: int, cap: int):
        message = f"task parked frame limit of {cap / (1 << 20):g} MiB exceeded ({_mib(held)} parked)"
        super().__init__(Fault(f"MemoryError: {message}", "MemoryError", message, fatal=True), frame)


class _DumpRefused(_Abort):
    """Raised when Monty refuses to serialize ``frame`` for parking or suspension."""

    def __init__(self, frame: Frame, error: MontyError):
        message = f"{frame.label} is too large to park or suspend: Monty could not dump it ({error})"
        super().__init__(Fault(f"MemoryError: {message}", "MemoryError", message, fatal=True), frame)


class _OverSuspended(_Abort):
    """Raised when ``frame`` exceeds ``cap`` pauses since its last call return or load.

    Enforces the same suspension cap for held sessions that Monty would enforce if the
    session had been parked and reloaded on every call.
    """

    def __init__(self, frame: Frame, cap: int):
        message = f"suspension limit {cap} exceeded"
        super().__init__(Fault(f"RuntimeError: {message}", "RuntimeError", message, fatal=True), frame)


class _OverFolded(_Abort):
    """Raised when folding an exception stack would exceed ``cap`` entries in ``Task.folded``."""

    def __init__(self, cap: int):
        message = f"task limit of {cap} verbs that exceptions came through exceeded"
        super().__init__(Fault(f"RuntimeError: {message}", "RuntimeError", message, fatal=True))


@dataclass
class _HostCall:
    """Active host call running nested verbs via generator ``gen`` for host function ``fn``."""

    fn: str
    gen: Generator


class _Printer:
    """Per-frame print callback that forwards output to the host and tracks whether output occurred."""

    __slots__ = ("task", "frame", "host", "used")

    def __init__(self, task: Task, frame: Frame, host: Host):
        self.task, self.frame, self.host = task, frame, host
        self.used = False

    def __call__(self, stream: str, text: str) -> None:
        self.used = True
        self.host.output(self.task, self.frame, text)


def _waiting(task: Task) -> Frame | None:
    """Return the innermost frame in ``task`` waiting on a verb-running host call, or ``None``."""
    return next((f for f in reversed(task.frames) if f.host_call is not None), None)


@dataclass
class Frame:
    """Single verb execution frame on a ``Task`` call stack.

    ``meta`` holds host-defined metadata (for example, effective permissions and
    verb owner); the runtime treats it as opaque JSON for persistence.
    """

    this: int
    verb: str
    caller: int
    player: int  # player object visible as the ``player`` global in this frame
    meta: dict = field(default_factory=dict)
    label: str = ""  # display label used in tracebacks
    session: Any = None  # live MontySession, or None while parked/suspended
    snap: Any = None  # current Monty pause snapshot or MontyComplete
    blob: bytes | None = None  # serialized snapshot bytes while parked/suspended
    resume_with: dict | None = None  # pending host answer delivered on next materialize()
    fault: Fault | None = None  # error encountered before the frame's first pause
    line_map: list[int] | None = None  # maps each fed line to its original source line
    # Original author-written source lines keyed by traceback line number, used to replace
    # rewritten expressions when formatting tracebacks.
    written: dict[int, str] | None = None
    host_call: _HostCall | None = None  # active verb-running host-call generator; transient
    held: bool = False  # True while keeping its session alive under a direct callee; transient
    # pauses: total pauses in the current MontySession (subject to Monty's cap).
    # stretch: pauses since start, reload, or resume after a held call (enforces the cap
    # consistently across held sessions). Both are transient.
    pauses: int = 0
    stretch: int = 0


@dataclass
class Task:
    """Verb call stack executing on behalf of a single player."""

    player: int
    frames: list[Frame] = field(default_factory=list)
    resume_at: float = 0.0
    spent: float = 0.0  # Monty CPU seconds used since start or last suspension
    parked_bytes: int = 0  # total bytes of serialized snapshots held by this task
    error_frame: Frame | None = None  # originating frame of the task's fatal error; transient
    error_line: int | None = None  # source line in error_frame, if known; transient
    error_trace: list[tuple[Frame, str]] | None = None  # per-frame error tracebacks; transient
    # Recent non-fatal exceptions that ended frames, oldest first (up to RAISED_MOST),
    # stored as (message, stack_snapshot). Transient; folded into ``folded`` on suspend.
    raised: list[tuple[str, list[Frame]]] = field(default_factory=list)
    # Lightweight frame records folded out of ``raised``, keyed by (object_id, label),
    # persisted across suspensions for error attribution.
    folded: dict[tuple[int, str], Frame] = field(default_factory=dict)

    def to_json(self) -> dict:
        """Serialize a suspended task to JSON.

        Every frame must already be parked (``blob`` populated and no active
        ``host_call``). Any un-folded entries in ``raised`` are merged into
        ``folded`` without their messages.
        """
        frames = []
        for f in self.frames:
            if f.host_call is not None:
                raise ValueError(f"frame {f.label} waits on {f.host_call.fn}(), which is running verbs")
            if f.blob is None:
                raise ValueError(f"frame {f.label} is live; only a suspended task can be saved")
            frames.append(
                {
                    "this": f.this,
                    "verb": f.verb,
                    "caller": f.caller,
                    "player": f.player,
                    "meta": f.meta,
                    "label": f.label,
                    "resume_with": f.resume_with,
                    "line_map": f.line_map,
                    "written": None if f.written is None else {str(n): t for n, t in f.written.items()},
                    "blob": base64.b64encode(f.blob).decode(),
                }
            )
        out = {
            "player": self.player,
            "resume_at": self.resume_at,
            "spent": self.spent,
            "parked_bytes": self.parked_bytes,
            "frames": frames,
        }
        folded = dict(self.folded)
        for _message, stack in self.raised:
            for f in stack:
                folded.setdefault((f.this, f.label), f)
        if folded:
            out["folded"] = [{key: getattr(f, key) for key in _LIGHT} for f in folded.values()]
        return out

    @classmethod
    def from_json(cls, d: dict) -> Task:
        """Restore a ``Task`` previously serialized by ``to_json()``."""
        task = cls(player=d["player"], resume_at=d["resume_at"], spent=d.get("spent", 0.0))
        for f in d.get("folded") or ():
            light = Frame(**{key: f[key] for key in _LIGHT})
            task.folded[(light.this, light.label)] = light
        for f in d["frames"]:
            task.frames.append(
                Frame(
                    this=f["this"],
                    verb=f["verb"],
                    caller=f["caller"],
                    player=f.get("player", d["player"]),  # backfill for snapshots predating per-frame player
                    meta=f["meta"],
                    label=f["label"],
                    resume_with=f["resume_with"],
                    line_map=f.get("line_map"),
                    written=_numbered(f.get("written")),
                    blob=base64.b64decode(f["blob"]),
                )
            )
        task.parked_bytes = d.get("parked_bytes", sum(len(f.blob) for f in task.frames if f.blob is not None))
        return task


def _numbered(saved: Any) -> dict[int, str] | None:
    """Decode a serialized ``Frame.written`` map (stringified line numbers), or ``None`` if absent."""
    if not isinstance(saved, dict):
        return None
    return {int(n): t for n, t in saved.items() if isinstance(n, str) and n.isdigit() and isinstance(t, str)}


# Frame fields preserved in lightweight folded copies (enough to identify object, verb, and perms).
_LIGHT = ("this", "verb", "caller", "player", "meta", "label")


def _keep(task: Task, message: str) -> None:
    """Record a non-fatal exception ending the top frame of ``task`` in ``task.raised``.

    Skips duplicate consecutive entries when the same message propagates down the
    same stack. Messages longer than ``RAISED_LENGTH`` are folded immediately, and
    the oldest entry is folded once ``task.raised`` exceeds ``RAISED_MOST``.
    """
    raised, frames = task.raised, task.frames
    if raised:
        was, stack = raised[-1]
        depth = len(frames)
        if was == message and len(stack) >= depth and stack[depth - 1] is frames[-1]:
            return
    if len(message) > RAISED_LENGTH:
        _fold(task, frames)
        return
    raised.append((message, list(frames)))
    if len(raised) > RAISED_MOST:
        _fold(task, raised.pop(0)[1])


def _fold(task: Task, stack: list[Frame]) -> None:
    """Merge lightweight copies of frames in ``stack`` into ``task.folded``, capped at ``FOLDED_MOST``."""
    folded = task.folded
    for frame in stack:
        key = (frame.this, frame.label)
        if key in folded:
            continue
        if len(folded) >= FOLDED_MOST:
            raise _OverFolded(FOLDED_MOST)
        folded[key] = Frame(**{name: getattr(frame, name) for name in _LIGHT})
