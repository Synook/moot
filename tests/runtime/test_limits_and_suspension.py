"""Runtime resource limits, task time budgets, parking, and frame suspension."""

import json
import re

import pytest
from pydantic_monty import MontyRuntimeError
from runtime_helpers import (
    BUDGET_ERROR,
    BURN,
    CHATTY,
    GUARDED,
    HOG,
    SMALL,
    SPIN,
    FakeHost,
    RecordingPool,
    StingyPool,
    kill,
)

from moot.runtime import (
    DEFAULT_TASK_BUDGET_SECS,
    Runtime,
    Task,
    engine,
    make_pool,
)

# -- Resource limits ------------------------------------------------------------


def test_a_verb_may_make_more_host_calls_than_montys_default_allows(runtime):
    # Monty's built-in default cap is 1000 host round-trips per session; Moot raises it.
    host = FakeHost(
        runtime,
        {
            "v": """
            def v():
                total = 0
                for i in range(1500):
                    total += this.x
                return total
            """
        },
        props={"x": 1},
    )
    assert host.run("v") == ("done", 1500)
    assert len(host.calls) == 1500


def test_a_frame_meant_to_finish_under_a_memory_limit_here_fits_in_an_eighth_of_it(fresh_pool):
    # Memory-limit tests give 8 MiB headroom; verify baseline outer+inner execution fits comfortably
    # under 1 MiB (both cold and from the cached prelude dump).
    rt = Runtime(fresh_pool, limits={"max_memory": 1 << 20})
    verbs = {"outer": GUARDED, "inner": "def inner():\n    return getprop(this, 'x')\n"}
    host = FakeHost(rt, verbs, props={"x": 41, "caught": None})
    assert host.run("outer") == ("done", "carried on")
    assert host.run("outer") == ("done", "carried on")


@pytest.mark.parametrize(
    "inner, limits, error",
    [
        (SPIN, {"max_feed_duration_secs": 0.3}, "TimeoutError: feed time limit exceeded"),
        (SPIN, {"max_turn_duration_secs": 0.3}, "TimeoutError: turn time limit exceeded"),
        (HOG, {"max_memory": 8 << 20}, "MemoryError: memory limit exceeded"),
        (CHATTY, {"max_suspensions": 50}, "RuntimeError: suspension limit 50 exceeded"),
    ],
    ids=["feed-time", "turn-time", "memory", "suspensions"],
)
def test_a_resource_limit_in_a_callee_aborts_the_whole_task(fresh_pool, inner, limits, error):
    host = FakeHost(
        Runtime(fresh_pool, limits=limits), {"outer": GUARDED, "inner": inner}, props={"x": 1, "caught": None}
    )
    task = host.task("outer")
    kind, text = host.runtime.run(task, host)
    assert kind == "error"
    assert text.startswith("Task aborted in inner (called from outer):\n\n")
    assert error in text
    assert ("_getprop", [1, "caught"], {"depth": 0}) not in host.calls  # except block must not run.
    assert task.frames == []
    assert [f.verb for f in host.started] == ["outer", "inner"]
    assert [f.session for f in host.started] == [None, None]


def test_a_limit_hit_while_handling_a_callees_error_aborts_the_task(pool):
    host = FakeHost(
        Runtime(pool, limits={"max_turn_duration_secs": 0.3}),
        {
            "outer": """
            def outer():
                try:
                    this.inner()
                except ZeroDivisionError:
                    while True:
                        pass
            """,
            "inner": "def inner():\n    return 1 // 0\n",
        },
    )
    task = host.task("outer")
    kind, text = host.runtime.run(task, host)
    assert kind == "error"
    assert text.startswith("Task aborted in outer:\n\n")
    assert "TimeoutError: turn time limit exceeded" in text
    assert task.error_frame.verb == "outer"  # Frame that hit the limit, not the caught callee.


def test_an_error_records_the_first_frame_to_die(runtime):
    def passing_on(frame, args):
        yield ("call", 1, "inner", [], {})  # Uncaught VerbError re-raises in the caller.

    host = FakeHost(
        runtime,
        {
            "outer": "def outer():\n    return this.middle()\n",
            "middle": "def middle():\n    return this.inner()\n",
            "inner": "def inner():\n    return 1 // 0\n",
            "replace": """
            def replace():
                try:
                    this.inner()
                except ZeroDivisionError:
                    raise ValueError('instead')
            """,
            "caught": """
            def caught():
                try:
                    this.inner()
                except ZeroDivisionError:
                    return 'caught'
            """,
            "moving": "def moving():\n    _move()\n",
        },
        gens={"_move": passing_on},
    )
    # Even when a caller replaces the exception, error_frame points to the original failing callee.
    cases = [("outer", "inner"), ("replace", "inner"), ("caught", None), ("moving", "moving")]
    for verb, came_from in cases:
        task = host.task(verb)
        kind, text = runtime.run(task, host)
        assert kind == ("done" if came_from is None else "error")
        assert (task.error_frame and task.error_frame.verb) == came_from, verb
        if came_from is not None:
            assert text.startswith(f'Traceback (most recent call last):\n  File "{came_from}"')


def test_an_aborted_task_reports_its_stack(pool):
    dive = """
    def dive(n):
        if n == 0:
            while True:
                pass
        return this.dive(n - 1)
    """
    host = FakeHost(Runtime(pool, limits={"max_turn_duration_secs": 0.3}), {"dive": dive})
    kind, text = host.run("dive", 3)
    assert kind == "error"
    assert text.startswith("Task aborted in dive (called from dive x3):\n\n")


@pytest.mark.parametrize("warm", [0, 2], ids=["cold", "warm"])
def test_a_worker_crash_in_a_callee_aborts_the_whole_task(warm):
    # Disable sandbox time limits so the pool's request_timeout kills the spinning worker instead.
    no_time_limits = {"max_feed_duration_secs": None, "max_turn_duration_secs": None}
    with make_pool(max_processes=2, request_timeout=0.5) as crashy:
        recording = RecordingPool(crashy)
        rt = Runtime(recording, limits=no_time_limits, warm_sessions=warm, warm_text_sessions=0)
        assert rt.warm_up() == warm  # outer and inner each claim one warm session.
        host = FakeHost(
            rt,
            {"outer": GUARDED, "inner": SPIN, "v": "def v():\n    return 1\n"},
            props={"caught": None},
        )
        kind, text = host.run("outer")
        assert kind == "error"
        assert text.startswith("Task aborted in inner (called from outer):\n\n")
        assert "RuntimeError: the worker running inner crashed" in text
        assert host.calls == []
        assert [f.session for f in host.started] == [None, None]
        # A timeout crash during verb execution must not be retried as a stale warm session.
        assert recording.made("feed_start") == ["feed_start"] * 2
        assert rt.stats["warm_frames"] == warm and rt.stats["warm_discarded"] == 0
        assert host.run("v") == ("done", 1)  # Pool replaces the crashed worker.


def test_the_task_budget_counts_every_frame_and_aborts_the_task(pool):
    # Each individual burn fits well inside per-frame limits; only the cumulative task budget runs out.
    generous = {"max_feed_duration_secs": 30.0, "max_turn_duration_secs": 30.0}
    loop = """
    def outer():
        for i in range(1000):
            try:
                this.burn()
            except BaseException:
                this.caught
        return 'finished'
    """
    host = FakeHost(
        Runtime(pool, limits=generous, task_budget_secs=0.5),
        {"outer": loop, "burn": BURN},
        props={"caught": None},
    )
    task = host.task("outer")
    kind, text = host.runtime.run(task, host)
    assert kind == "error"
    assert text.startswith("Task aborted in ")
    assert re.fullmatch(BUDGET_ERROR, text.split("\n")[-1])
    assert ("_getprop", [1, "caught"], {"depth": 0}) not in host.calls  # except block must not run.
    assert [f.verb for f in host.started].count("burn") >= 4
    assert task.spent > 0.5
    assert task.frames == []
    assert all(f.session is None for f in host.started)


@pytest.mark.parametrize("clock_delay", [0.0, 0.0005], ids=["prompt host", "slow host"])
def test_suspend_gives_the_task_a_fresh_budget(pool, clock_delay):
    # Each stretch uses ~0.25s (half the 0.5s budget), so three stretches succeed across suspends
    # (0.75s total) with plenty of timing margin, while running them back-to-back exceeds the budget.
    napper = """
    def napper():
        this.burn(0.25)
        suspend(0)
        this.burn(0.25)
        suspend(0)
        this.burn(0.25)
        return 'rested'
    """
    insomniac = """
    def insomniac():
        this.burn(0.25)
        this.burn(0.25)
        this.burn(0.25)
        return 'rested'
    """
    host = FakeHost(
        Runtime(pool, task_budget_secs=0.5), {"napper": napper, "insomniac": insomniac, "burn": BURN}
    )
    host.clock_delay = clock_delay
    task = host.task("napper")
    for _ in range(2):
        assert host.runtime.run(task, host) == ("suspended", 0)
        assert task.spent == 0.0
        task = Task.from_json(json.loads(json.dumps(task.to_json())))
    assert host.runtime.run(task, host) == ("done", "rested")
    assert 0.1 < task.spent < 0.5  # Reflects only the final post-suspend stretch.
    # Running the same total work without suspending exceeds the budget.
    kind, text = host.run("insomniac")
    assert kind == "error"
    assert re.fullmatch(BUDGET_ERROR, text.split("\n")[-1])


def test_a_cheap_task_is_unaffected_by_the_budget(pool):
    assert Runtime(pool).task_budget_secs == DEFAULT_TASK_BUDGET_SECS == 5.0
    outer = """
    def outer():
        out = []
        for i in range(20):
            out.append(this.inner(i))
        return out
    """
    host = FakeHost(
        Runtime(pool, task_budget_secs=0.5),
        {"outer": outer, "inner": "def inner(n):\n    return n + this.x\n"},
        props={"x": 1},
    )
    task = host.task("outer")
    assert host.runtime.run(task, host) == ("done", list(range(1, 21)))
    assert 0 < task.spent < 0.5


def test_spent_survives_to_json_and_a_restored_task_keeps_its_count(runtime):
    host = FakeHost(runtime, {"v": "def v():\n    suspend(0)\n    return this.x\n"})
    task = host.task("v")
    assert runtime.run(task, host) == ("suspended", 0)
    task.spent = 0.25  # Simulate non-zero spent time serialized into JSON.
    record = json.loads(json.dumps(task.to_json()))
    assert record["spent"] == 0.25
    assert Task.from_json(record).spent == 0.25
    assert Task.from_json(record).to_json() == record
    assert Task.from_json({k: v for k, v in record.items() if k != "spent"}).spent == 0.0
    # A restored task already over budget aborts immediately before executing.
    over = Task.from_json({**record, "spent": 10.0})
    assert runtime.run(over, host) == (
        "error",
        "Task aborted in v:\n\nTimeoutError: task time budget of 5s exceeded (10.000s spent)",
    )
    assert [fn for fn, _args, _meta in host.calls] == ["_suspend"]
    assert over.frames == []


# -- Parked and suspended frames --------------------------------------------------

# Recursive verb allocating ~1 MiB per frame (~1.01 MiB snapshot) and optionally suspending at ``depth``.
PACKRAT = """
def inner(depth=1, suspend_at=0):
    hoard = ['x' * 1000 for i in range(1000)]
    if depth == suspend_at:
        suspend(0)
        return len(hoard)
    return this.inner(depth + 1, suspend_at) + len(hoard)
"""


# Allows outer + 4 parked inner frames (~4.08 MiB) while rejecting a 5th (~5.09 MiB).
PACKRAT_CAP = int(4.5 * (1 << 20))


PARKED_ERROR = r"MemoryError: task parked frame limit of 4\.5 MiB exceeded \(5\.\d\d MiB parked\)"


def test_parked_frames_past_the_cap_abort_the_task_and_the_next_task_runs(pool):
    assert Runtime(pool).max_parked_bytes == engine.DEFAULT_MAX_PARKED_BYTES == 64 << 20
    host = FakeHost(
        Runtime(pool, max_parked_bytes=PACKRAT_CAP),
        {"outer": GUARDED, "inner": PACKRAT, "small": SMALL},
        props={"caught": None},
    )
    task = host.task("outer")
    kind, text = host.runtime.run(task, host)
    assert kind == "error"
    # Frame 5 stays held while frame 6 runs, then fails to park when frame 6 calls frame 7.
    assert text.startswith("Task aborted in inner (called from inner x5, outer):\n\n")
    assert re.fullmatch(PARKED_ERROR, text.split("\n")[-1])
    assert [f.verb for f in host.started] == ["outer"] + ["inner"] * 6
    assert task.error_frame is host.started[-2]
    assert ("_getprop", [1, "caught"], {"depth": 0}) not in host.calls  # except block must not run.
    assert task.frames == [] and task.parked_bytes == 0
    assert all(f.session is None and f.blob is None for f in host.started)
    assert host.run("small") == ("done", 1)


def test_a_task_suspends_within_the_cap_and_is_aborted_past_it(pool):
    host = FakeHost(
        Runtime(pool, max_parked_bytes=PACKRAT_CAP),
        {"inner": PACKRAT, "small": SMALL},
        props={"caught": None},
    )
    task = host.task("inner", 1, 4)  # 3 parked + 1 suspended frame (~4.04 MiB): fits under cap.
    assert host.runtime.run(task, host) == ("suspended", 0)
    assert task.parked_bytes == sum(len(f.blob) for f in task.frames)
    assert 4_000_000 < task.parked_bytes < PACKRAT_CAP
    task = host.task("inner", 1, 5)  # 5th frame pushes total to ~5.05 MiB: exceeds cap.
    kind, text = host.runtime.run(task, host)
    assert kind == "error"
    assert text.startswith("Task aborted in inner (called from inner x4):\n\n")
    assert re.fullmatch(PARKED_ERROR, text.split("\n")[-1])
    assert task.frames == [] and task.parked_bytes == 0
    assert host.run("small") == ("done", 1)


def test_parked_bytes_survive_to_json_and_a_restored_task_keeps_its_count(runtime):
    host = FakeHost(runtime, {"inner": PACKRAT})
    task = host.task("inner", 1, 3)
    assert runtime.run(task, host) == ("suspended", 0)
    record = json.loads(json.dumps(task.to_json()))
    assert record["parked_bytes"] == task.parked_bytes == sum(len(f.blob) for f in task.frames) > 3_000_000
    assert Task.from_json(record).parked_bytes == record["parked_bytes"]
    assert Task.from_json(record).to_json() == record
    # Records without an explicit parked_bytes field recompute it from frame blobs.
    older = Task.from_json({k: v for k, v in record.items() if k != "parked_bytes"})
    assert older.parked_bytes == record["parked_bytes"]
    # Reloading frames clears parked_bytes; finished tasks hold 0 parked bytes.
    restored = Task.from_json(record)
    assert runtime.run(restored, host) == ("done", 3000)
    assert restored.parked_bytes == 0
    # Restored parked_bytes above the cap aborts the next time a frame must be parked (when middle
    # calls small, forcing again to park); calling small directly leaves again held and succeeds.
    again = FakeHost(
        runtime,
        {
            "again": "def again():\n    suspend(0)\n    return this.small() + this.middle()\n",
            "middle": "def middle():\n    return this.small()\n",
            "small": SMALL,
        },
    )
    task = again.task("again")
    assert runtime.run(task, again) == ("suspended", 0)
    over = Task.from_json({**task.to_json(), "parked_bytes": 2 * runtime.max_parked_bytes})
    kind, text = runtime.run(over, again)
    assert kind == "error"
    assert text.startswith(
        "Task aborted in middle (called from again):\n\n"
        "MemoryError: task parked frame limit of 64 MiB exceeded ("
    )
    assert over.error_frame.verb == "again"
    assert [f.verb for f in again.started] == ["again", "small", "middle"]
    assert over.frames == [] and over.parked_bytes == 0


# ~25 MB live allocation: fits under 64 MiB max_memory while running, but exceeds it during snapshot dump.
HOARD = "def inner():\n    hoard = ['x' * 1000 for i in range(25000)]\n"


HOARDER = {
    "call deeper": HOARD + "    return this.middle()\n",  # middle calls small, forcing inner to park.
    "suspend": HOARD + "    suspend(0)\n",
}


MIDDLE = "def middle():\n    return this.small()\n"


@pytest.mark.parametrize("parked_by", ["call deeper", "suspend"])
def test_a_frame_too_large_to_dump_aborts_the_task_cleanly(runtime, parked_by):
    host = FakeHost(
        runtime,
        {"outer": GUARDED, "inner": HOARDER[parked_by], "middle": MIDDLE, "small": SMALL},
        props={"caught": None},
    )
    task = host.task("outer")
    kind, text = runtime.run(task, host)
    assert kind == "error"
    where = "middle (called from inner, outer)" if parked_by == "call deeper" else "inner (called from outer)"
    assert text.startswith(f"Task aborted in {where}:\n\n")
    last = text.split("\n")[-1]
    assert last.startswith("MemoryError: inner is too large to park or suspend: Monty could not dump it (")
    assert task.error_frame.verb == "inner"
    assert ("_getprop", [1, "caught"], {"depth": 0}) not in host.calls  # except block must not run.
    # For "call deeper", inner fails to park when middle tries to call small, so small never starts.
    assert [f.verb for f in host.started] == ["outer", "inner"] + ["middle"] * (parked_by == "call deeper")
    assert task.frames == [] and task.parked_bytes == 0
    assert all(f.session is None for f in host.started)
    assert host.run("small") == ("done", 1)  # Pool replaces the worker killed during dump.


def test_a_frame_too_large_to_dump_may_call_a_verb_held(runtime):
    # A leaf call keeps the caller held in its worker without dumping, so large frames can call leaf verbs.
    calls_once = HOARD + "    return this.small() + len(hoard)\n"
    host = FakeHost(
        runtime,
        {"outer": "def outer():\n    return this.inner()\n", "inner": calls_once, "small": SMALL},
    )
    task = host.task("outer")
    assert runtime.run(task, host) == ("done", 25001)
    assert [f.verb for f in host.started] == ["outer", "inner", "small"]
    assert runtime.stats["held_resumes"] == 1  # inner stayed held under small; outer parked.
    assert task.parked_bytes == 0 and all(f.session is None for f in host.started)


REFUSAL = "result frame of 300000000 bytes exceeds the maximum of 268435456 bytes"


def test_a_dump_refused_as_a_plain_runtime_error_aborts_the_task_too(runtime, pool):
    # Monty rejects dumps >256 MiB with RuntimeError; stub frame.snap.dump() to simulate that refusal
    # and verify it aborts the task instead of being catchable by callers.
    with pool.checkout() as session:
        with pytest.raises(MontyRuntimeError) as refused:
            session.feed_run(f"raise RuntimeError({REFUSAL!r})")

    class Refusing:
        def dump(self):
            raise refused.value

    def moving(frame, args):
        frame.snap = Refusing()
        yield ("call", 1, "middle", [], {})

    host = FakeHost(
        runtime,
        {
            "outer": GUARDED,
            "inner": "def inner():\n    _move()\n",
            "middle": MIDDLE,
            "small": SMALL,
        },
        props={"caught": None},
        gens={"_move": moving},
    )
    task = host.task("outer")
    kind, text = runtime.run(task, host)
    assert kind == "error"
    assert text == (
        "Task aborted in middle (called from inner, outer):\n\nMemoryError: inner is too large to park or "
        f"suspend: Monty could not dump it (RuntimeError: {REFUSAL})"
    )
    assert task.error_frame.verb == "inner"
    assert ("_getprop", [1, "caught"], {"depth": 0}) not in host.calls
    assert task.frames == [] and all(f.session is None for f in host.started)
    assert host.run("small") == ("done", 1)


# -- Holding callers under callees ------------------------------------------------------

# Recursive verb allocating ~15 MB (~14.65 MiB dump): 4 dumps fit under the 64 MiB default cap, 5 exceed it.
HOARD_15 = """
def inner(depth=1):
    hoard = ['x' * 1000 for i in range(15000)]
    return this.inner(depth + 1) + len(hoard)
"""


class Parking(Runtime):
    """Runtime subclass that records ``task.parked_bytes`` after every ``park()`` call."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.parked: list[int] = []

    def park(self, task, frame):
        super().park(task, frame)
        self.parked.append(task.parked_bytes)


def test_a_verb_that_holds_15_mb_and_calls_itself_is_aborted_as_its_sixth_frame_calls(pool):
    recording = RecordingPool(pool)
    rt = Parking(recording)
    host = FakeHost(rt, {"inner": HOARD_15})
    task = host.task("inner")
    kind, text = rt.run(task, host)
    assert kind == "error"
    # Frames 1-4 park (~58.6 MiB); frame 5 stays held under frame 6 until frame 6 calls frame 7,
    # where parking frame 5 would exceed 64 MiB.
    assert text.startswith("Task aborted in inner (called from inner x5):\n\n")
    assert re.fullmatch(
        r"MemoryError: task parked frame limit of 64 MiB exceeded \(7\d\.\d\d MiB parked\)",
        text.split("\n")[-1],
    )
    assert len(host.started) == 6
    assert task.error_frame is host.started[4]
    # At most 4 dumps are held in host RAM and at most 2 workers are open simultaneously.
    assert len(rt.parked) == 4 and (4 * 14) << 20 < rt.parked[-1] <= rt.max_parked_bytes
    assert recording.most_open == 2
    assert task.frames == [] and task.parked_bytes == 0
    assert not any(s.open for s in recording.sessions)


class KillingHost(FakeHost):
    """``FakeHost`` subclass where reading ``this.kill`` SIGKILLs the held outer frame's worker."""

    def call(self, fn, frame, args):
        if fn == "_getprop" and args[1] == "kill":
            held = self.started[0]
            assert held.held and held.session is not None
            kill(held.session.worker_pid)
            return None
        return super().call(fn, frame, args)


KILLED_THEN = {
    "returns": "def inner():\n    this.kill\n    return 1\n",
    "raises": "def inner():\n    this.kill\n    return 1 // 0\n",
    "calls a verb": "def inner():\n    this.kill\n    return this.small()\n",
    "suspends": "def inner():\n    this.kill\n    suspend(0)\n",
}


@pytest.mark.parametrize("then", list(KILLED_THEN))
def test_a_held_callers_worker_that_dies_aborts_the_task_as_a_crash(pool, then):
    # A held caller has no snapshot to restore, so losing its worker aborts the task as a worker crash
    # on its next resume (callee return/raise) or park (callee call/suspend).
    recording = RecordingPool(pool)
    host = KillingHost(
        Runtime(recording),
        {"outer": GUARDED, "inner": KILLED_THEN[then], "small": SMALL},
        props={"caught": None},
    )
    task = host.task("outer")
    kind, text = host.runtime.run(task, host)
    assert kind == "error"
    where = "outer" if then in ("returns", "raises") else "inner (called from outer)"
    assert text.startswith(f"Task aborted in {where}:\n\nRuntimeError: the worker running outer crashed: ")
    assert task.error_frame.verb == "outer"
    assert ("_getprop", [1, "caught"], {"depth": 0}) not in host.calls  # except block must not run.
    assert [f.verb for f in host.started] == ["outer", "inner"]  # small never started.
    assert task.frames == [] and task.parked_bytes == 0
    assert not any(s.open for s in recording.sessions)
    assert host.run("small") == ("done", 1)  # Pool replaces the killed worker.


def test_the_pools_own_limits_end_no_held_callers_worker():
    # Pool request_timeout, grace periods, and max_checkouts_per_worker only apply to in-flight requests
    # or returned checkouts, so an idle held caller survives slow callees on the same worker PID.
    pids = []

    class Watching(FakeHost):
        def call(self, fn, frame, args):
            if fn == "_clock":
                pids.append(self.started[0].session.worker_pid)
            return super().call(fn, frame, args)

    limits = {"max_feed_duration_secs": 0.2, "max_turn_duration_secs": 0.2}
    graces = {"feed_duration_limit_grace": 0.1, "turn_duration_limit_grace": 0.1}
    with make_pool(max_processes=2, request_timeout=0.2, max_checkouts_per_worker=1, **graces) as strict:
        rt = Runtime(strict, limits=limits)
        verbs = {
            "outer": "def outer():\n    return [this.inner() for i in range(3)]\n",
            "inner": "def inner():\n    _clock()\n    return 1\n",
        }
        host = Watching(rt, verbs)
        host.clock_delay = 0.4  # Exceeds pool request_timeout and graces while outer stays idle/held.
        assert host.run("outer") == ("done", [1, 1, 1])
        assert len(pids) == 3 and len(set(pids)) == 1 and None not in pids
        assert rt.stats["held_resumes"] == 3
    # Closing the pool also lets an already-checked-out session finish cleanly (contract for shutdown).
    closing = make_pool(max_processes=1)
    closing.__enter__()
    with closing.checkout() as session:
        paused = session.feed_start("x = ext()\nx + 1", external_lookup={"ext": lambda: 0})
        closing.__exit__(None, None, None)
        assert paused.resume({"return_value": 41}).output == 42


# Low per-session suspension cap for testing held-frame rollover behavior.
CAPPED = {"max_suspensions": 50}


# 30 host calls, a nested verb call, then 60 host calls: should hit the 50-suspension cap after the call.
STOPPED = """
def outer():
    for i in range(30):
        this.x
    this.small()
    for i in range(60):
        this.x
"""


def test_a_held_caller_may_pause_as_often_as_when_each_call_parked_it(pool):
    # Each verb call resets the per-segment suspension allowance. Because a held session keeps Monty's
    # raw counter across verb calls, the runtime dumps and reloads the session whenever Monty's counter
    # approaches max_suspensions so 10 segments of 31 pauses (310 total) succeed.
    outer = """
    def outer():
        total = 0
        for i in range(10):
            total += this.small()
            for j in range(30):
                total += this.x
        return total
    """
    recording = RecordingPool(pool)
    rt = Runtime(recording, limits=CAPPED)
    host = FakeHost(rt, {"outer": outer, "small": SMALL}, props={"x": 1})
    assert host.run("outer") == ("done", 310)
    assert rt.stats["held_resumes"] == 10
    assert recording.made("load_snapshot") == ["load_snapshot"] * 6
    assert not any(s.open for s in recording.sessions)


def test_a_held_caller_is_stopped_at_the_pause_it_was_when_each_call_parked_it(pool):
    # Even after rolling over the session mid-segment, the runtime enforces the 50-suspension cap per
    # segment and aborts the task at the 50th pause after this.small().
    recording = RecordingPool(pool)
    rt = Runtime(recording, limits=CAPPED)
    host = FakeHost(rt, {"outer": STOPPED, "small": SMALL}, props={"x": 1})
    task = host.task("outer")
    assert rt.run(task, host) == (
        "error",
        "Task aborted in outer:\n\nRuntimeError: suspension limit 50 exceeded",
    )
    assert task.error_frame.verb == "outer"
    assert len(host.calls) == 30 + 49
    assert recording.made("load_snapshot") == ["load_snapshot"]
    assert task.frames == [] and not any(s.open for s in recording.sessions)
    # Without any nested verb call, Monty itself stops the frame at 50 suspensions.
    host = FakeHost(rt, {"chatty": "def chatty():\n    while True:\n        this.x\n"}, props={"x": 1})
    kind, text = host.run("chatty")
    assert kind == "error" and 'File "chatty", line 3, in chatty' in text
    assert text.endswith("RuntimeError: suspension limit 50 exceeded")
    assert len(host.calls) == 50


# References a rare builtin so the frame requires the full prelude and starts cold.
RARELY = "    if player is None:\n        suspend()\n"


COLD = {
    "outer": "def outer():\n" + RARELY + "    return this.middle()\n",
    "middle": "def middle():\n" + RARELY + "    return this.inner()\n",
    "inner": "def inner():\n" + RARELY + "    return 1\n",
}


@pytest.mark.parametrize("workers, outcome", [(5, "done"), (4, "error")], ids=["warm + 2", "warm + 1"])
def test_a_task_needs_two_workers_beside_the_warm_sessions(workers, outcome):
    # Cold frames bypass idle warm sessions and need 2 free workers (held caller + active callee);
    # with only 1 worker left over, the callee hits checkout_timeout.
    with make_pool(max_processes=workers, checkout_timeout=0.5) as small_pool:
        recording = RecordingPool(small_pool)
        rt = Runtime(recording, warm_sessions=2, warm_text_sessions=1)
        assert rt.warm_up() == 3
        kind, text = FakeHost(rt, COLD).run("outer")
        assert kind == outcome
        if outcome == "done":
            assert recording.most_open == 5 and rt.stats["warm_frames"] == rt.stats["warm_text_frames"] == 0
        else:
            assert text == (
                "Task aborted in middle (called from outer):\n\nRuntimeError: no Monty worker came free to "
                "run middle within the pool's checkout timeout"
            )
        rt.close()
        assert not any(s.open for s in recording.sessions)


def test_a_traceback_through_held_and_parked_callers_reads_as_their_sources(runtime):
    # Both held (middle) and parked (outer) callers preserve their source line maps, including
    # on-demand prelude definitions, when an exception propagates out of inner.
    verbs = {
        "outer": """
        def outer():
            names = english_list(['a', 'b'])
            return this.middle(names)
        """,
        "middle": """
        def middle(names):
            print(caller, names)
            return this.inner()
        """,
        "inner": "def inner():\n    return 1 // 0\n",
    }
    host = FakeHost(runtime, verbs)
    task = host.task("outer")
    kind, text = runtime.run(task, host)
    assert kind == "error"
    reports = text.split("\n\nThe above exception propagated to the calling verb:\n\n")
    assert [r.split("\n")[1:3] for r in reports] == [
        ['  File "inner", line 2, in inner', "    return 1 // 0"],
        ['  File "middle", line 4, in middle', "    return this.inner()"],
        ['  File "outer", line 4, in outer', "    return this.middle(names)"],
    ]
    [last] = {r.split("\n")[-1] for r in reports}
    assert last.startswith("ZeroDivisionError: ")
    assert "<prelude>" not in text and "python-input" not in text
    assert (task.error_frame.verb, task.error_line) == ("inner", 2)
    assert host.printed == [("middle", "#1 a and b\n")]
    assert runtime.stats["held_resumes"] == 1 and runtime.stats["on_demand_frames"] == 1


CALLS_INNER = "def outer():\n    return this.inner()\n"


# Termination scenarios (verbs, runtime kwargs including optional "lent" cap, expected outcome/exception)
# verified to release all held/parked workers back to the pool.
TASK_ENDS = {
    "done": ({"outer": GUARDED, "inner": "def inner():\n    return this.small()\n"}, {}, "done"),
    "uncaught error": (
        {"outer": CALLS_INNER, "inner": "def inner():\n    return 1 // 0\n"},
        {},
        "error",
    ),
    "fail()": ({"outer": CALLS_INNER, "inner": "def inner():\n    fail('no')\n"}, {}, "failed"),
    "resource limit": (
        {"outer": GUARDED, "inner": SPIN},
        {"limits": {"max_turn_duration_secs": 0.3}},
        "error",
    ),
    "task budget": (
        {"outer": GUARDED, "inner": "def inner():\n    this.burn(1.0)\n", "burn": BURN},
        {"task_budget_secs": 0.2},
        "error",
    ),
    "parked frame cap": ({"outer": GUARDED, "inner": PACKRAT}, {"max_parked_bytes": PACKRAT_CAP}, "error"),
    "dump refused": ({"outer": GUARDED, "inner": HOARDER["call deeper"], "middle": MIDDLE}, {}, "error"),
    "suspension cap": (
        {"outer": GUARDED, "inner": STOPPED.replace("outer", "inner")},
        {"limits": CAPPED},
        "error",
    ),
    "held worker killed": ({"outer": GUARDED, "inner": KILLED_THEN["returns"]}, {}, "error"),
    "no worker": (
        {"outer": GUARDED, "inner": "def inner():\n    return this.small()\n"},
        {"lent": 2},
        "error",
    ),
    "suspended": (
        {"outer": GUARDED, "inner": "def inner():\n    suspend(0)\n    return this.small()\n"},
        {},
        "suspended",
    ),
    "host bug": (
        {"outer": GUARDED, "inner": "def inner():\n    return this.boom\n"},
        {},
        KeyError,
    ),
}


@pytest.mark.parametrize("end", list(TASK_ENDS))
def test_every_worker_is_back_in_the_pool_however_a_task_ends(pool, end):
    verbs, settings, outcome = TASK_ENDS[end]
    settings = dict(settings)
    lent = settings.pop("lent", None)
    recording = RecordingPool(pool if lent is None else StingyPool(pool, lent))
    rt = Runtime(recording, **settings)
    host = KillingHost(rt, {"small": SMALL, **verbs}, props={"caught": None, "x": 1})
    task = host.task("outer")
    if isinstance(outcome, type):
        with pytest.raises(outcome):
            rt.run(task, host)
    else:
        assert rt.run(task, host)[0] == outcome
    assert recording.most_open == 2  # Confirms a caller was held under its callee.
    assert not any(s.open for s in recording.sessions)
    assert all(not f.held for f in host.started)
    if outcome == "suspended":  # Verify round-trip JSON save/restore and completion.
        assert all(f.blob is not None and f.session is None for f in task.frames)
        restored = Task.from_json(json.loads(json.dumps(task.to_json())))
        assert rt.run(restored, host) == ("done", "carried on")
        assert not any(s.open for s in recording.sessions)
