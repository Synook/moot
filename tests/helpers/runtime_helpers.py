"""Shared minimal host, mock pools, and test snippets for runtime tests."""

from __future__ import annotations

import os
import signal
import textwrap
import time

from moot.runtime import FailTask, HostError, SuspendTask, Task


class FakeHost:
    """Minimal test host that dispatches verbs by name, serves ``_getprop`` from ``props``, and
    exposes a test-only ``_clock`` host call. Entries in ``gens`` handle host calls as generators.
    """

    def __init__(self, runtime, verbs, props=None, gens=None):
        self.runtime = runtime
        self.verbs = {name: textwrap.dedent(src) for name, src in verbs.items()}
        self.props = props or {}
        self.gens = gens or {}
        self.calls = []
        self.printed = []
        self.started = []  # Track started frames so tests can verify session release.
        self.clock_delay = 0.0  # Artificial host delay for _clock to test time-budget accounting.

    def call(self, fn, frame, args):
        self.calls.append((fn, args, frame.meta))
        if fn in self.gens:
            return self.gens[fn](frame, args)
        if fn == "_suspend":
            raise SuspendTask(args[0])
        if fn == "_fail":
            raise FailTask(args[0])
        if fn == "_getprop":
            if args[1] == "boom":
                raise KeyError("a bug in the host")
            if args[1] == "odd":
                raise HostError("NoSuchError", "made-up exception type")
            return self.props[args[1]]
        if fn == "_notify":
            return None
        if fn == "_clock":
            time.sleep(self.clock_delay)
            return time.monotonic()
        raise HostError("NameError", f"{fn} is not handled here")

    def start_verb(self, task, frame, oid, verb, args, kwargs):
        if verb not in self.verbs:
            raise HostError("AttributeError", f"no verb {verb!r}")
        return self.start(
            task, oid, verb, args, kwargs, caller=frame.this, meta={"depth": frame.meta["depth"] + 1}
        )

    def start_inherited(self, task, frame, args, kwargs):
        name = frame.verb + "_parent"
        return self.start(task, frame.this, name, args, kwargs, caller=frame.this, meta=frame.meta)

    def output(self, task, frame, text):
        self.printed.append((frame.verb, text))

    def start(self, task, this, verb, args=(), kwargs=None, caller=0, meta=None):
        frame = self.runtime.start_frame(
            task,
            self,
            this=this,
            verb=verb,
            source=self.verbs[verb],
            caller=caller,
            args=args,
            kwargs=kwargs,
            meta=meta or {"depth": 0},
            argstr="the argstr",
        )
        self.started.append(frame)
        return frame

    def task(self, verb, *args, **kwargs):
        task = Task(player=2)
        task.frames.append(self.start(task, 1, verb, list(args), kwargs, caller=2))
        return task

    def run(self, verb, *args, **kwargs):
        return self.runtime.run(self.task(verb, *args, **kwargs), self)


SPIN = "def inner():\n    while True:\n        pass\n"
HOG = "def inner():\n    x = []\n    while True:\n        x.append('a' * 10000)\n"
CHATTY = "def inner():\n    while True:\n        this.x\n"
GUARDED = """
def outer():
    try:
        this.inner()
    except BaseException:
        this.caught
    return 'carried on'
"""

# Burn roughly ``secs`` of interpreter time in multi-ms chunks so host _clock call overhead
# stays small relative to the interpreter time budget.
BURN = """
def burn(secs=0.1):
    end = _clock() + secs
    while _clock() < end:
        for i in range(200000):
            pass
"""
BUDGET_ERROR = r"TimeoutError: task time budget of 0\.5s exceeded \(\d+\.\d{3}s spent\)"

SMALL = "def small():\n    return 1\n"


class StingyPool:
    """Pool wrapper that allows ``n`` checkouts before timing out like an exhausted Monty pool."""

    def __init__(self, pool, n):
        self.pool, self.n = pool, n

    def checkout(self, **kwargs):
        if self.n == 0:
            return Exhausted()
        self.n -= 1
        return self.pool.checkout(**kwargs)


class Exhausted:
    def __enter__(self):
        raise TimeoutError("no monty worker became available within the checkout timeout")


class RecordingPool:
    """Pool wrapper that records session method calls as ``(method, session_index)`` in ``calls``."""

    def __init__(self, pool):
        self.pool = pool
        self.calls: list[tuple[str, int]] = []
        self.sessions: list[RecordingSession] = []
        self.most_open = 0  # Peak number of concurrently checked-out sessions.

    def checkout(self, **kwargs):
        session = RecordingSession(self.pool.checkout(**kwargs), self, len(self.sessions))
        self.sessions.append(session)
        return session

    def made(self, *methods):
        """Return recorded call names filtered to ``methods``, in order."""
        return [method for method, _n in self.calls if method in methods]


class RecordingSession:
    def __init__(self, session, recorder, n):
        self.session, self.recorder, self.n = session, recorder, n
        self.open = False  # True while entered as a context manager.

    def _call(self, method, *args, **kwargs):
        self.recorder.calls.append((method, self.n))
        return getattr(self.session, method)(*args, **kwargs)

    def __enter__(self):
        self._call("__enter__")
        self.open = True
        self.recorder.most_open = max(self.recorder.most_open, sum(s.open for s in self.recorder.sessions))
        return self

    def __exit__(self, *exc):
        self.open = False
        return self._call("__exit__", *exc)

    def feed_run(self, *args, **kwargs):
        return self._call("feed_run", *args, **kwargs)

    def feed_start(self, *args, **kwargs):
        return self._call("feed_start", *args, **kwargs)

    def load_session(self, *args, **kwargs):
        return self._call("load_session", *args, **kwargs)

    def load_snapshot(self, *args, **kwargs):
        return self._call("load_snapshot", *args, **kwargs)

    def dump(self):
        return self._call("dump")

    @property
    def worker_pid(self):
        return self.session.worker_pid


def kill(pid):
    """Send SIGKILL to a worker process and wait until it exits or becomes a zombie."""
    os.kill(pid, signal.SIGKILL)
    if not os.path.exists("/proc"):
        time.sleep(0.1)
        return
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rpartition(")")[2].split()[0] in ("Z", "X"):  # Zombie or dead, not yet reaped.
                    return
        except OSError:  # Already reaped.
            return
        time.sleep(0.001)
