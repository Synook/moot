"""Sandboxed verb execution runtime over Monty worker pools.

``Runtime`` drives verb call stacks (``Task`` / ``Frame``), handles host calls,
enforces per-frame and per-task resource limits, and supports suspending and
restoring tasks across process restarts.
"""

from __future__ import annotations

import keyword
from collections import OrderedDict, deque
from collections.abc import Callable, Generator
from time import perf_counter
from typing import Any

from pydantic_monty import (
    FunctionSnapshot,
    Monty,
    MontyComplete,
    MontyCrashedError,
    MontyError,
    MontyRuntimeError,
    MontySession,
    MontySyntaxError,
    NameLookupSnapshot,
)

from moot.runtime.host import FAILURE, FailTask, Host, HostError, SuspendTask, VerbError
from moot.runtime.models import (
    _ON_DEMAND_LINE,
    _TEXT_HELD,
    DEFAULT_LIMITS,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_PARKED_BYTES,
    DEFAULT_TASK_BUDGET_SECS,
    DEFAULT_WARM_SESSIONS,
    DEFAULT_WARM_TEXT_SESSIONS,
    EXC_TYPES,
    FOLDED_MOST,
    MONTY_MAX_SUSPENSIONS,
    RAISED_LENGTH,
    RAISED_MOST,
    REWRITE_CACHE_SIZE,
    Fault,
    Frame,
    Outcome,
    Task,
    _Abort,
    _DumpRefused,
    _fold,
    _HostCall,
    _keep,
    _NoWorker,
    _OverBudget,
    _OverParked,
    _OverSuspended,
    _Printer,
    _Rewritten,
    _waiting,
)
from moot.runtime.prelude import (
    HOST_FUNCTIONS,
    SLIM_PRELUDE,
    TEXT_HELD,
    WHOLE_ONLY,
    WHOLE_PRELUDE,
    entry_call,
    fed_text,
    on_demand,
    prelude_needs,
)
from moot.runtime.rewriter import rewrite_with_map
from moot.runtime.tracebacks import (
    _check_verb_args,
    _exception,
    _expect,
    _fault,
    _join,
    _line_map,
    _source_fault,
    _stack,
    _verb_request,
    _written,
    trace_report,
)
from moot.runtime.values import UnsupportedValue, decode

__all__ = [
    "DEFAULT_LIMITS",
    "DEFAULT_MAX_DEPTH",
    "DEFAULT_MAX_PARKED_BYTES",
    "DEFAULT_TASK_BUDGET_SECS",
    "DEFAULT_WARM_SESSIONS",
    "DEFAULT_WARM_TEXT_SESSIONS",
    "EXC_TYPES",
    "FOLDED_MOST",
    "MONTY_MAX_SUSPENSIONS",
    "RAISED_LENGTH",
    "RAISED_MOST",
    "REWRITE_CACHE_SIZE",
    "Fault",
    "Frame",
    "Outcome",
    "Runtime",
    "Task",
    "no_rewrite",
    "trace_report",
]


def _stub(*args, **kwargs):  # pragma: no cover - never called, see _EXTERNALS
    raise AssertionError("host functions are answered by Runtime.run")


# External names exposed to the sandbox. Under feed_start, calls produce
# FunctionSnapshots rather than invoking these callables directly, so stubs suffice.
_EXTERNALS = dict.fromkeys(HOST_FUNCTIONS, _stub)


def no_rewrite(source: str) -> str:
    """Pass-through rewriter for ``Runtime`` that feeds verb source to Monty unchanged."""
    return source


class Runtime:
    """Execute verb source in Monty sessions checked out from ``pool``.

    Parameters:
    - ``limits``: per-frame overrides merged onto ``DEFAULT_LIMITS``.
    - ``rewrite``: source transform run before feeding code to Monty. Returns either
      transformed code or ``(code, line_map)`` mapping output lines to source lines
      for tracebacks. Defaults to ``moot.runtime.rewriter.rewrite_with_map`` (pass
      ``no_rewrite`` to skip rewriting). May raise ``SyntaxError``,
      ``NotImplementedError``, or ``RecursionError`` to reject source. Must be pure
      with respect to source text because results are cached up to
      ``REWRITE_CACHE_SIZE`` entries.
    - ``max_depth``: maximum nested verb call frames per task.
    - ``task_budget_secs``: cumulative Monty CPU seconds allowed per task between suspensions.
    - ``max_parked_bytes``: maximum total serialized snapshot bytes parked by a task.
    - ``warm_sessions`` / ``warm_text_sessions``: counts of pre-booted sessions
      maintained by ``warm_up()`` with the slim prelude, or with the slim prelude
      plus ``Text``. Each warm session holds a pool worker until claimed or released
      by ``close()``, so ``pool``'s ``max_processes`` must accommodate both counts
      plus the two workers a running task can hold at once (see
      ``moot.runtime.pool.warm_text_room``). If no worker becomes free within the
      pool's ``checkout_timeout``, warming or frame startup stops.
    - ``check_pool``: optional separate Monty pool for type-checking verbs
      (``Server.check_verb``), isolated from ``pool`` because type-checking retains
      extra memory in Monty workers. ``Runtime`` does not draw from it.

    ``stats`` tracks:
    - ``frames`` and ``host_calls``: total frames started and host calls handled.
    - ``warm_frames`` / ``warm_discarded``: frames served from plain warm sessions,
      and warm sessions discarded unused (crashed or stale limits).
    - ``warm_text_frames`` / ``warm_text_discarded``: same for warm ``Text`` sessions.
    - ``full_frames``: frames fed ``WHOLE_PRELUDE`` instead of ``SLIM_PRELUDE``.
    - ``on_demand_frames``: frames fed extra definitions via
      ``moot.runtime.prelude.on_demand``.
    - ``held_resumes``: callers resumed in their kept session after a nested verb
      call without reloading a snapshot.
    """

    def __init__(
        self,
        pool: Monty,
        limits: dict | None = None,
        rewrite: Callable[[str], str | tuple[str, list[int]]] | None = None,
        max_depth: int = DEFAULT_MAX_DEPTH,
        task_budget_secs: float = DEFAULT_TASK_BUDGET_SECS,
        warm_sessions: int = DEFAULT_WARM_SESSIONS,
        max_parked_bytes: int = DEFAULT_MAX_PARKED_BYTES,
        check_pool: Monty | None = None,
        warm_text_sessions: int = DEFAULT_WARM_TEXT_SESSIONS,
    ):
        if warm_sessions < 0:
            raise ValueError(f"warm_sessions must be 0 or more, not {warm_sessions}")
        if warm_text_sessions < 0:
            raise ValueError(f"warm_text_sessions must be 0 or more, not {warm_text_sessions}")
        self.pool = pool
        self.check_pool = check_pool
        self.limits = {**DEFAULT_LIMITS, **(limits or {})}
        self.rewrite = rewrite_with_map if rewrite is None else rewrite
        self.max_depth = max_depth
        self.task_budget_secs = task_budget_secs
        self.max_parked_bytes = max_parked_bytes
        self.warm_sessions = warm_sessions
        self.warm_text_sessions = warm_text_sessions
        self.stats = {
            "frames": 0,
            "host_calls": 0,
            "warm_frames": 0,
            "warm_discarded": 0,
            "warm_text_frames": 0,
            "warm_text_discarded": 0,
            "full_frames": 0,
            "on_demand_frames": 0,
            "held_resumes": 0,
        }
        self._rewrites: OrderedDict[str, _Rewritten] = OrderedDict()  # LRU cache keyed by raw verb source
        # Cache of prepared prelude snapshots keyed by (use_whole_prelude, on_demand_code),
        # storing (limits_used, dumped_session_bytes).
        self._preludes: dict[tuple[bool, str], tuple[dict, bytes]] = {}
        # FIFO queues of pre-warmed (session, limits) pairs: slim prelude only, and slim + Text.
        self._warm: deque[tuple[MontySession, dict]] = deque()
        self._warm_text: deque[tuple[MontySession, dict]] = deque()

    # -- warm sessions -----------------------------------------------------

    @property
    def warm_count(self) -> int:
        """Number of queued warm sessions preloaded with the slim prelude."""
        return len(self._warm)

    @property
    def warm_text_count(self) -> int:
        """Number of queued warm sessions preloaded with the slim prelude and ``Text``."""
        return len(self._warm_text)

    def warm_up(
        self, n: int | None = None, *, texts: int | None = None, until: Callable[[], bool] | None = None
    ) -> int:
        """Pre-warm sessions up to ``n`` plain sessions and ``texts`` ``Text`` sessions.

        Defaults to ``self.warm_sessions`` and ``self.warm_text_sessions``. Returns the
        number of new sessions created. Stale sessions created under different limits are
        discarded first, then ``Text`` sessions are warmed before plain ones.

        If ``until`` is given, warming checks it before each checkout and stops once it
        returns true. Warming also stops early (keeping sessions already made) if no
        worker is available or a session fails to load the prelude. Warming does not
        charge any task's time budget.
        """
        want = self.warm_sessions if n is None else n
        want_text = self.warm_text_sessions if texts is None else texts
        self._stale(self._warm, "warm_discarded")
        self._stale(self._warm_text, "warm_text_discarded")
        made = 0
        while not (until is not None and until()):
            text = len(self._warm_text) < want_text
            if not text and len(self._warm) >= want:
                break
            try:
                session = self._prepared("a warm session", False, _TEXT_HELD if text else "")
            except (_NoWorker, MontyError):
                break
            (self._warm_text if text else self._warm).append((session, dict(self.limits)))
            made += 1
        return made

    def close(self) -> None:
        """Return all queued warm sessions (both plain and ``Text``) to the pool.

        The runtime remains usable; subsequent frames start cold until ``warm_up()`` runs
        again. Call this from the task-running thread before closing the pool.
        """
        for warm in (self._warm, self._warm_text):
            while warm:
                session, _limits = warm.popleft()
                session.__exit__(None, None, None)

    def _stale(self, warm: deque[tuple[MontySession, dict]], counter: str) -> None:
        """Release sessions in ``warm`` whose limits differ from ``self.limits`` and record them."""
        fresh = [(session, limits) for session, limits in warm if limits == self.limits]
        if len(fresh) == len(warm):
            return
        for session, limits in warm:
            if limits != self.limits:
                session.__exit__(None, None, None)
                self.stats[counter] += 1
        warm.clear()
        warm.extend(fresh)

    def _take_warm(self, warm: deque[tuple[MontySession, dict]], counter: str) -> MontySession | None:
        """Pop the oldest usable session from ``warm``, discarding any built under stale limits."""
        while warm:
            session, limits = warm.popleft()
            if limits == self.limits:
                return session
            session.__exit__(None, None, None)
            self.stats[counter] += 1
        return None

    # -- frame lifecycle ---------------------------------------------------

    def start_frame(
        self,
        task: Task,
        host: Host,
        *,
        this: int,
        verb: str,
        source: str,
        caller: int,
        args: list | tuple = (),
        kwargs: dict | None = None,
        argstr: str = "",
        meta: dict | None = None,
        label: str | None = None,
        first_line: int = 1,
        listing: str | None = None,
        player: int | None = None,
    ) -> Frame:
        """Start ``verb`` in a fresh or warm session and run it to its first pause.

        Calls the function named ``verb`` as ``verb(*args, **kwargs)`` with ``this``,
        ``player`` (defaulting to ``task.player``), ``caller``, ``argstr``, and ``verb``
        bound as globals (see ``moot.runtime.prelude.entry_call``). If the frame fails
        before pausing, it is returned with ``fault`` set so ``run()`` can unwind it.

        Uses a matching warm session when available and the slim prelude suffices;
        otherwise checks out a cold session. ``first_line`` sets the traceback line
        number for line 1 of ``source`` (pass 0 when the host wraps console input in a
        synthetic ``def`` header). ``listing`` supplies the original 1-based source text
        quoted in tracebacks (defaults to ``source``).
        """
        if not verb.isidentifier() or keyword.iskeyword(verb):
            raise ValueError(f"{verb!r} cannot name a verb function")
        player = task.player if player is None else player
        frame = Frame(
            this=this, verb=verb, caller=caller, player=player, meta=dict(meta or {}), label=label or verb
        )
        self.stats["frames"] += 1
        try:
            code, line_map, full, demand = self._rewrite(source)
        except (SyntaxError, NotImplementedError, RecursionError) as e:
            # Untrusted source must not crash the host; treat rewriter failures and
            # excessive AST nesting as verb errors.
            frame.fault = _source_fault(e, frame.label, source)
            if frame.fault.line is not None:
                frame.fault.line += first_line - 1
            return frame
        # If the verb name matches a whole-prelude builtin and the source doesn't define
        # a function of that name, entry_call would resolve the builtin.
        full = full or verb in WHOLE_ONLY
        # Include any on-demand prelude definitions referenced by the rewritten code or verb name.
        names = demand | {verb}
        extra = on_demand(names)
        entry = entry_call(verb)
        numbers = None if line_map is None else _line_map(line_map, code, source, entry)
        code += "\n" + entry
        if first_line != 1:
            numbers = [n + first_line - 1 for n in numbers or range(1, code.count("\n") + 2)]

        def laid_out(before: str) -> str:
            """Assemble code to feed after ``before``, updating the frame's line map and source quotes.

            ``before`` holds any on-demand definitions not already loaded in the session
            (all of them on a plain warm session, the remainder on a warm ``Text`` session,
            or empty on a cold session whose prelude already includes them).
            """
            fed, frame.line_map, frame.written = code, numbers, None
            if before:
                fed = before + code
                frame.line_map = [_ON_DEMAND_LINE] * before.count("\n") + list(
                    numbers or range(1, code.count("\n") + 2)
                )
            if (
                frame.line_map is not None
            ):  # rewritten or prefixed code differs from source; store original lines for tracebacks
                lines, offset = (
                    (source.split("\n"), 1 - first_line) if listing is None else (listing.split("\n"), 0)
                )
                frame.written = _written(fed, frame.line_map, lines, offset)
            return fed

        inputs = {
            "__this__": this,
            "__player__": player,
            "__caller__": caller,
            "__args__": list(args),
            "__kwargs__": dict(kwargs or {}),
            "__argstr__": argstr,
            "__verb__": verb,
        }
        if full:
            self.stats["full_frames"] += 1
        if extra:
            self.stats["on_demand_frames"] += 1
        # Frames needing Text prefer a warm Text session, falling back to a plain warm session.
        # Non-Text frames never take a warm Text session so they keep the raw tagged-dict form.
        # On a cold start, Text frames load TEXT_HELD so they share the same cached prelude dump.
        frame.session, kind, before, cold = None, "warm", extra, extra
        if not full and fed_text(names):
            frame.session, kind = self._take_warm(self._warm_text, "warm_text_discarded"), "warm_text"
            before, cold = on_demand(names, TEXT_HELD), on_demand(names | TEXT_HELD)
        if frame.session is None and not full:
            frame.session, kind, before = self._take_warm(self._warm, "warm_discarded"), "warm", extra
        if frame.session is not None:
            if not self._begin(task, frame, host, laid_out(before), inputs):
                self.stats[f"{kind}_frames"] += 1
                return frame
            # The warm worker died before producing output (likely while idle); retry cold.
            self.stats[f"{kind}_discarded"] += 1
            frame.fault = None
        try:
            frame.session = self._prepared(frame.label, full, cold)
        except _NoWorker as e:
            frame.fault = e.fault
            return frame
        except (MontyRuntimeError, MontySyntaxError, MontyCrashedError) as e:
            frame.fault = _fault(e, frame)
            return frame
        self._begin(task, frame, host, laid_out(""), inputs)
        return frame

    def _begin(self, task: Task, frame: Frame, host: Host, code: str, inputs: dict) -> bool:
        """Run ``code`` in ``frame.session`` (prelude already loaded) until its first pause.

        On error, releases the session and records ``frame.fault``. Returns ``True`` only
        when the worker crashed without timing out and before printing anything, indicating
        the caller may safely retry on a fresh session.
        """
        printer = _Printer(task, frame, host)
        start = perf_counter()  # charged to task.spent and checked on the first pause
        try:
            frame.snap = frame.session.feed_start(
                code, inputs=inputs, external_lookup=_EXTERNALS, print_callback=printer
            )
        except (MontyRuntimeError, MontySyntaxError, MontyCrashedError) as e:
            self.release(frame)
            frame.fault = _fault(e, frame)
            return isinstance(e, MontyCrashedError) and not e.timed_out and not printer.used
        except BaseException:
            self.release(frame)
            raise
        finally:
            task.spent += perf_counter() - start
        frame.pauses = frame.stretch = 0 if isinstance(frame.snap, MontyComplete) else 1
        return False

    def _prepared(self, label: str, full: bool = False, extra: str = "") -> MontySession:
        """Check out a fresh session loaded with the requested prelude and ``extra`` definitions.

        Uses ``WHOLE_PRELUDE`` when ``full`` is true and ``SLIM_PRELUDE`` otherwise, plus
        any on-demand definitions in ``extra``. Caches a dumped session snapshot per
        ``(full, extra)`` under the current ``self.limits`` so subsequent checkouts load
        from bytes instead of re-executing the prelude. Releases the session before
        re-raising ``_NoWorker`` or any Monty error.
        """
        session = self._checkout(label)
        key = (full, extra)
        try:
            prelude = self._preludes.get(key)
            if prelude is not None and prelude[0] == self.limits:
                session.load_session(prelude[1])
            else:
                session.feed_run((WHOLE_PRELUDE if full else SLIM_PRELUDE) + extra)
                self._preludes[key] = (dict(self.limits), session.dump())
        except BaseException:
            session.__exit__(None, None, None)
            raise
        return session

    def rewritten(self, source: str) -> tuple[str, tuple[int, ...] | None]:
        """Return ``(code, line_map)`` from ``self.rewrite(source)`` with trailing newlines stripped.

        Valid results are LRU-cached by raw source text; rejected source is not cached and
        re-raises on each call. Also used by the world's type checker so checked verbs are
        already cached on first execution.
        """
        code, line_map, _full, _demand = self._rewrite(source)
        return code, line_map

    def _rewrite(self, source: str) -> _Rewritten:
        """Rewrite ``source`` and compute its ``prelude_needs`` (LRU-cached by source text)."""
        cache = self._rewrites
        found = cache.get(source)
        if found is not None:
            cache.move_to_end(source)
            return found
        code = self.rewrite(source)
        code, line_map = (code, None) if isinstance(code, str) else code
        code = code.rstrip("\n")
        full, demand = prelude_needs(code)
        found = cache[source] = (code, None if line_map is None else tuple(line_map), full, demand)
        while len(cache) > REWRITE_CACHE_SIZE:
            cache.popitem(last=False)
        return found

    def materialize(self, task: Task, frame: Frame, host: Host) -> None:
        """Ensure a paused frame has a live session and deliver any pending ``resume_with`` answer.

        Reloads dumped frames into a fresh session. Held frames already keep a live session
        across a nested verb call and simply resume in place.
        """
        if frame.held:
            frame.held = False
            frame.stretch = 1  # reset stretch to match a parked-and-reloaded baseline
            self.stats["held_resumes"] += 1
        elif frame.session is None:
            if frame.blob is None:
                raise RuntimeError(f"frame {frame.label} has neither a session nor a snapshot")
            frame.session = self._checkout(frame.label)
            frame.snap = frame.session.load_snapshot(
                frame.blob, external_lookup=_EXTERNALS, print_callback=_Printer(task, frame, host)
            )
            frame.pauses = frame.stretch = 1  # Monty counts the restored pause point as suspension 1
            task.parked_bytes -= len(frame.blob)
            frame.blob = None
        if frame.resume_with is not None:
            answer, frame.resume_with = frame.resume_with, None
            self._resume(task, frame, host, "resume", answer)

    def park(self, task: Task, frame: Frame) -> None:
        """Serialize a paused frame to ``frame.blob`` and return its worker session to the pool.

        Adds the snapshot size to ``task.parked_bytes`` until materialized again. Raises
        ``_OverParked`` if the task would exceed ``max_parked_bytes``, ``_DumpRefused`` if
        Monty refuses to dump the snapshot, or ``_Abort`` if the worker crashed. On failure,
        the frame stays live so the task abort path can clean it up.
        """
        try:
            blob = frame.snap.dump()
        except MontyCrashedError as e:  # worker died under the frame; abort the task
            raise _Abort(_fault(e, frame), frame) from None
        except MontyError as e:  # Monty refused to serialize the frame (e.g. snapshot too large)
            raise _DumpRefused(frame, e) from None
        held = task.parked_bytes + len(blob)
        if held > self.max_parked_bytes:
            raise _OverParked(frame, held, self.max_parked_bytes)
        frame.blob, task.parked_bytes = blob, held
        self._checkin(frame)

    def release(self, frame: Frame) -> None:
        """Return the frame's worker session to the pool and close any active host-call generator."""
        self._checkin(frame)
        if frame.host_call is not None:
            host_call, frame.host_call = frame.host_call, None
            host_call.gen.close()

    def _checkin(self, frame: Frame) -> None:
        frame.snap = None
        frame.held = False
        if frame.session is not None:
            session, frame.session = frame.session, None
            session.__exit__(None, None, None)

    def _release_all(self, task: Task) -> None:
        for f in task.frames:  # release sessions first so a failing generator.close() cannot leak workers
            self._checkin(f)
        for f in reversed(task.frames):  # close host-call generators innermost first
            self.release(f)

    def _drop_all(self, task: Task) -> None:
        """Release all frames in ``task``, clear their snapshots, and reset ``parked_bytes``."""
        self._release_all(task)
        for f in task.frames:
            f.blob = None
        task.frames.clear()
        task.parked_bytes = 0

    def _pop(self, task: Task) -> None:
        """Pop and release the top frame, subtracting its snapshot bytes if still parked."""
        frame = task.frames.pop()
        if frame.blob is not None:  # frame failed while being restored from its snapshot
            task.parked_bytes -= len(frame.blob)
            frame.blob = None
        self.release(frame)

    def _checkout(self, label: str):
        try:
            session = self.pool.checkout(limits=self.limits)  # type: ignore[arg-type]
            session.__enter__()
        except TimeoutError:  # pool checkout_timeout expired; all workers are busy
            raise _NoWorker(label) from None
        return session

    def _answer(self, task: Task, frame: Frame, host: Host, answer: dict) -> None:
        self.materialize(task, frame, host)
        self._resume(task, frame, host, "resume", answer)

    def _resume(self, task: Task, frame: Frame, host: Host, how: str, *args: Any) -> None:
        """Resume a live paused frame via ``frame.snap.<how>(*args)`` if within task budget.

        If the session has reached Monty's per-session suspension cap while the frame's
        ``stretch`` (pauses since its last call return or load) is still below the cap,
        parks and reloads the frame into a fresh session first. If ``stretch`` exceeds the
        cap, raises ``_OverSuspended`` to abort the task.
        """
        self._check_budget(task)
        cap = self.limits.get("max_suspensions") or MONTY_MAX_SUSPENSIONS
        if frame.pauses >= cap > frame.stretch:
            stretch = frame.stretch
            self.park(task, frame)
            self.materialize(task, frame, host)
            frame.stretch = stretch
        start = perf_counter()
        try:
            frame.snap = getattr(frame.snap, how)(*args)
        finally:
            task.spent += perf_counter() - start
        if not isinstance(frame.snap, MontyComplete):
            frame.pauses += 1
            frame.stretch += 1
            if frame.stretch > cap:
                raise _OverSuspended(frame, cap)

    def _check_budget(self, task: Task) -> None:
        if task.spent > self.task_budget_secs:
            raise _OverBudget(task.spent, self.task_budget_secs)

    # -- the drive loop ----------------------------------------------------

    def run(self, task: Task, host: Host) -> Outcome:
        """Drive ``task`` until it completes, suspends, fails, or aborts with an error.

        Unexpected host exceptions (outside ``moot.runtime.host``) indicate host bugs:
        all sessions are released and the exception propagates.
        """
        try:
            while task.frames:
                outcome = self._step(task, host)
                if outcome is not None:
                    return outcome
        except _Abort as e:  # fatal runtime limits: no worker, over budget, or unparkable frame
            return self._abort(task, e.fault, e.origin)
        except BaseException:
            self._release_all(task)
            raise
        return Outcome("done", None)

    def _step(self, task: Task, host: Host) -> Outcome | None:
        frame = task.frames[-1]
        if frame.fault is not None:
            return self._unwind(task, host, frame.fault)
        try:
            self.materialize(task, frame, host)
            snap = frame.snap
            if isinstance(snap, MontyComplete):
                return self._complete(task, host, snap.output)
            self._check_budget(task)  # enforce task time budget before acting on any pause
            if isinstance(snap, NameLookupSnapshot):
                self._resume(task, frame, host, "resume_auto")
                return None
            if isinstance(snap, FunctionSnapshot):
                if snap.is_os_function:
                    # Verbs get no OS access; Monty raises its default error
                    # (PermissionError for files, RuntimeError otherwise).
                    self._resume(task, frame, host, "resume_not_handled")
                    return None
                return self._host_call(task, frame, host, snap)
            message = f"{frame.label} paused in an unsupported way ({type(snap).__name__})"
            return self._unwind(task, host, Fault(f"RuntimeError: {message}", "RuntimeError", message))
        except (MontyRuntimeError, MontyCrashedError) as e:
            # The top frame is always the one that just resumed and raised.
            return self._unwind(task, host, _fault(e, task.frames[-1]))

    def _complete(self, task: Task, host: Host, output: Any) -> Outcome | None:
        frame = task.frames[-1]
        try:
            value = decode(output)
        except UnsupportedValue as e:
            message = f"{frame.label} returned a value that cannot leave the sandbox: {e}"
            return self._unwind(task, host, Fault(f"TypeError: {message}", "TypeError", message))
        self.release(frame)
        task.frames.pop()
        if not task.frames:
            return Outcome("done", value)
        caller = task.frames[-1]
        if caller.host_call is not None:
            return self._advance(task, caller, host, value)
        self._answer(task, caller, host, {"return_value": value})
        return None

    def _host_call(self, task: Task, frame: Frame, host: Host, snap: FunctionSnapshot) -> Outcome | None:
        fn = snap.function_name
        self.stats["host_calls"] += 1
        callee: Frame | None = None
        answer: dict = {}
        try:
            if snap.kwargs:
                raise HostError("TypeError", f"{fn}() takes no keyword arguments")
            args = decode(snap.args)
            if fn == "_callverb":
                oid, verb, vargs, vkwargs = _expect(fn, args, 4)
                self._before_call(task, frame, vargs, vkwargs)
                callee = host.start_verb(task, frame, oid, verb, vargs, vkwargs)
            elif fn == "_inherited":
                vargs, vkwargs = _expect(fn, args, 2)
                self._before_call(task, frame, vargs, vkwargs)
                callee = host.start_inherited(task, frame, vargs, vkwargs)
            else:
                result = host.call(fn, frame, args)
                if isinstance(result, Generator):
                    frame.host_call = _HostCall(fn, result)
                else:
                    answer = {"return_value": result}
        except UnsupportedValue as e:
            answer = _exception("TypeError", str(e))
        except HostError as e:
            answer = _exception(e.exc_type, e.message)
        except SuspendTask as e:
            waiting = _waiting(task)
            if waiting is None or waiting.host_call is None:
                return self._suspend(task, e.seconds)
            answer = _exception(
                "RuntimeError",
                f"cannot suspend while {waiting.label} waits on {waiting.host_call.fn}(), "
                "which is running verbs and cannot be saved",
            )
        except FailTask as e:
            return self._fail(task, e.message)
        if frame.host_call is not None:
            return self._advance(task, frame, host)
        if callee is not None:
            task.frames.append(callee)  # caller stays paused at the verb call beneath the callee
            return None
        self._answer(task, frame, host, answer)
        return None

    def _advance(
        self, task: Task, frame: Frame, host: Host, value: Any = None, error: HostError | None = None
    ) -> Outcome | None:
        """Advance ``frame``'s active host-call generator with ``value`` or ``error``.

        Runs the generator until it yields a nested verb call (pushed above ``frame``),
        returns a final value, or raises ``HostError``/``FailTask``.
        """
        host_call = frame.host_call
        if host_call is None:
            raise RuntimeError(f"{frame.label} has no active host call")
        while True:
            try:
                request = host_call.gen.send(value) if error is None else host_call.gen.throw(error)
            except StopIteration as stop:
                frame.host_call = None
                self._answer(task, frame, host, {"return_value": stop.value})
                return None
            except HostError as e:
                frame.host_call = None
                self._answer(task, frame, host, _exception(e.exc_type, e.message))
                return None
            except FailTask as e:
                return self._fail(task, e.message)
            except SuspendTask:
                raise RuntimeError(f"{host_call.fn}() cannot suspend the task while it runs verbs") from None
            oid, verb, args, kwargs = _verb_request(host_call.fn, request)
            value = error = None
            try:
                self._before_call(task, frame, args, kwargs)
                callee = host.start_verb(task, frame, oid, verb, args, kwargs)
            except HostError as e:
                error = e  # let the generator decide how to handle a verb that failed to start
                continue
            task.frames.append(callee)  # caller stays paused beneath the newly pushed callee
            return None

    def _before_call(self, task: Task, frame: Frame, args: Any, kwargs: Any) -> None:
        """Validate verb call arguments and depth, then hold the caller's session.

        Any older frame still holding a session is parked first so a task holds at most
        two workers simultaneously (the active callee and its immediate caller).
        """
        _check_verb_args(args, kwargs)
        if len(task.frames) >= self.max_depth:
            raise HostError("RecursionError", f"verb calls nested more than {self.max_depth} deep")
        for f in task.frames:
            if f is not frame and f.session is not None:
                self.park(task, f)
        if frame.session is not None:
            frame.held = True

    def _fail(self, task: Task, message: str) -> Outcome:
        self._drop_all(task)
        return Outcome("failed", message)

    def _suspend(self, task: Task, seconds: float) -> Outcome:
        for _message, stack in task.raised:  # fold recorded exception stacks before dropping messages
            _fold(task, stack)
        task.raised.clear()
        for f in task.frames:
            if f.blob is None:  # park the top frame and any held caller; deeper frames are already parked
                self.park(task, f)
        task.spent = 0.0  # suspended tasks resume with a fresh CPU budget
        task.frames[-1].resume_with = {"return_value": None}
        return Outcome("suspended", seconds)

    def _unwind(self, task: Task, host: Host, fault: Fault) -> Outcome | None:
        """Pop a failed top frame and propagate its exception to callers until handled.

        Fatal faults (resource limits or worker crashes) skip callers and abort the task
        immediately. If a caller is waiting on a host-call generator, the exception is
        thrown into that generator as a ``VerbError``.
        """
        traces = [(task.frames[-1], fault.text)]
        origin, line = task.frames[-1], fault.line
        if not fault.fatal:
            _keep(task, fault.message)
        while not fault.fatal:
            self._pop(task)
            if not task.frames:
                if fault.exc_type == FAILURE:  # uncaught fail() (SystemExit) ends the task like FailTask
                    return Outcome("failed", fault.message)
                task.error_frame, task.error_line, task.error_trace = origin, line, traces
                return Outcome("error", _join([text for _frame, text in traces]))
            caller = task.frames[-1]
            try:
                if caller.host_call is not None:
                    text = _join([text for _frame, text in traces])
                    error = VerbError(fault.exc_type, fault.message, text, origin, line, traces)
                    traces = []  # host gets this trace; any new error from the caller starts a fresh trace
                    return self._advance(task, caller, host, error=error)
                self._answer(task, caller, host, _exception(fault.exc_type, fault.message))
                return None
            except (MontyRuntimeError, MontyCrashedError) as e:
                fault = _fault(e, caller)
                if not fault.fatal:  # caller re-raised or raised a new error
                    _keep(task, fault.message)
                if not traces or fault.fatal:  # track origin from this caller for a fresh trace or abort
                    origin, line = caller, fault.line
                traces.append((caller, fault.text))
        return self._abort(task, fault, origin)

    def _abort(self, task: Task, fault: Fault, origin: Frame | None = None) -> Outcome:
        """Abort the task immediately, releasing all frames without propagating ``fault``.

        ``origin`` identifies the offending frame (defaults to the top frame).
        """
        task.error_frame = origin if origin is not None else task.frames[-1] if task.frames else None
        task.error_line = fault.line
        where = _stack(task.frames)
        self._drop_all(task)
        return Outcome("error", f"Task aborted in {where}:\n\n{fault.text}")
