"""Monty worker pool management, warm sessions, and prelude loading."""

import ast
import importlib
import json
import os
import re
import sys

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
    Runtime,
    Task,
    engine,
    make_check_pool,
    make_pool,
    objref,
    prelude,
)
from moot.runtime import pool as pool_module
from moot.runtime.prelude import PRELUDE, SLIM_PRELUDE
from moot.runtime.rewriter import rewrite

# -- Worker pool configuration --------------------------------------------------


def test_make_pool_defaults(monkeypatch):
    made = []
    monkeypatch.setattr(pool_module, "Monty", lambda **kwargs: made.append(kwargs))
    make_pool()
    make_pool(max_processes=2, request_timeout=5)
    # Default pool sizes leave room for warm sessions of both kinds on top of active worker capacity.
    most = max(8, os.cpu_count() or 1) + engine.DEFAULT_WARM_SESSIONS + engine.DEFAULT_WARM_TEXT_SESSIONS
    assert made == [
        {"min_processes": 1, "max_processes": most, "checkout_timeout": 30.0},
        {"min_processes": 1, "max_processes": 2, "checkout_timeout": 30.0, "request_timeout": 5},
    ]


def test_a_runtime_keeps_only_the_warm_text_sessions_a_pool_has_room_for():
    # Warm Text sessions only use leftover capacity after plain warm sessions and TASK_WORKERS (2),
    # so they never starve active tasks.
    assert pool_module.TASK_WORKERS == 2
    least = engine.DEFAULT_WARM_SESSIONS + pool_module.TASK_WORKERS
    assert [pool_module.warm_text_room(n) for n in range(least - 1, least + 5)] == [0, 0, 1, 2, 3, 3]
    assert pool_module.warm_text_room() == engine.DEFAULT_WARM_TEXT_SESSIONS == 3


def test_make_check_pool_is_make_pool_with_two_workers_each_replaced_after_a_few_dozen_sessions(monkeypatch):
    made = []
    monkeypatch.setattr(pool_module, "Monty", lambda **kwargs: made.append(kwargs))
    make_check_pool()
    make_check_pool(max_processes=1)
    defaults = {"min_processes": 1, "checkout_timeout": 30.0, "max_checkouts_per_worker": 32}
    assert made == [{**defaults, "max_processes": 2}, {**defaults, "max_processes": 1}]
    assert pool_module.CHECKS_PER_WORKER == 32


class ImportSpy:
    """``sys.meta_path`` finder that records every requested module name without loading anything."""

    def __init__(self):
        self.asked = []

    def find_spec(self, name, path=None, target=None):
        self.asked.append(name)
        return None


def test_a_missing_opentelemetry_is_not_searched_for_at_each_feed(runtime, monkeypatch):
    # Monty 1.3.0 imports opentelemetry.context on every feed_start and load_snapshot. Caching None in
    # sys.modules avoids repeated meta_path lookups across 3 frame starts + 1 parked reload.
    if sys.modules.get("opentelemetry.context", True) is not None:
        pytest.skip("opentelemetry is installed, and imported as Monty asks for it")
    verbs = {
        "outer": "def outer():\n    return this.middle() + 1\n",
        "middle": "def middle():\n    return this.inner()\n",
        "inner": "def inner():\n    return 1\n",
    }
    spy = ImportSpy()
    monkeypatch.setattr(sys, "meta_path", [spy, *sys.meta_path])
    assert FakeHost(runtime, verbs).run("outer") == ("done", 2)
    assert [name for name in spy.asked if name.startswith("opentelemetry")] == []
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("opentelemetry.context")
    # Without the sentinel, all 4 calls trigger meta_path searches. (If this fails after a Monty upgrade,
    # Monty stopped importing opentelemetry.context on every feed and pool._skip_absent can be removed.)
    monkeypatch.delitem(sys.modules, "opentelemetry.context")
    assert FakeHost(runtime, verbs).run("outer") == ("done", 2)
    assert [name for name in spy.asked if name.startswith("opentelemetry")] == ["opentelemetry"] * 4


def test_skip_absent_stands_none_for_a_module_that_cannot_be_found_and_leaves_the_rest(monkeypatch):
    missing = "moot_no_such_package.context"
    try:
        assert pool_module._skip_absent(missing) is True
        assert sys.modules[missing] is None
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(missing)
    finally:
        sys.modules.pop(missing, None)
    monkeypatch.delitem(sys.modules, "this", raising=False)
    assert pool_module._skip_absent("this") is False  # Exists on disk: neither imported nor marked None.
    assert "this" not in sys.modules
    assert pool_module._skip_absent("json") is False  # Already imported.
    assert sys.modules["json"] is json


def test_a_worker_charges_its_later_sessions_for_its_type_checks():
    # Contract check explaining why type checks run on a dedicated recycled pool (and why memory-limit
    # tests use fresh_pool): Monty 1.3.0 retains ~3.3 MB of type-checker allocations on a worker across
    # subsequent sessions. If this fails after a Monty upgrade, type checks may share the main pool again.
    with make_pool(max_processes=1) as one:

        def plain():
            with one.checkout(limits={"max_memory": 2 << 20}) as session:
                return session.feed_run("1")

        assert plain() == 1
        with one.checkout(type_check=True) as session:
            session.feed_run("x: int = 1")
        with pytest.raises(
            MontyRuntimeError, match=r"^MemoryError: memory limit exceeded: \d+ bytes > 2097152 bytes$"
        ):
            plain()


@pytest.mark.parametrize(
    "lent, where, frame",
    [
        (0, "outer", "outer"),
        (1, "inner (called from outer)", "inner"),
        (2, "small (called from inner, outer)", "small"),
        (3, "outer", "outer"),
    ],
    ids=["first frame", "callee", "callee of a callee", "caller restored"],
)
def test_a_checkout_that_times_out_aborts_the_task(pool, lent, where, frame):
    verbs = {"outer": GUARDED, "inner": "def inner():\n    return this.small()\n", "small": SMALL}
    host = FakeHost(Runtime(StingyPool(pool, lent)), verbs, props={"caught": None})
    task = host.task("outer")
    assert host.runtime.run(task, host) == (
        "error",
        f"Task aborted in {where}:\n\nRuntimeError: no Monty worker came free to run {frame} "
        "within the pool's checkout timeout",
    )
    assert host.calls == []
    assert task.frames == []
    assert all(f.session is None for f in host.started)
    # 4 checkouts suffice: outer, inner, small, then restoring parked outer (inner stays held under small).
    assert FakeHost(Runtime(StingyPool(pool, 4)), verbs).run("outer") == ("done", "carried on")


PRELUDE_CALLS = ("feed_run", "load_session", "dump")


def test_the_prelude_is_fed_once_then_loaded_from_a_dump_made_under_the_runtimes_limits(fresh_pool):
    recording = RecordingPool(fresh_pool)
    rt = Runtime(recording, limits={"max_memory": 8 << 20})
    verbs = {
        "outer": "def outer():\n    return this.inner() + 1\n",
        "inner": "def inner():\n    return getprop(this, 'x')\n",
        "big": "def big():\n    return len([0] * (2 << 20))\n",  # ~33 MB allocation.
    }
    host = FakeHost(rt, verbs, props={"x": 41})
    assert host.run("outer") == ("done", 42)
    assert host.run("outer") == ("done", 42)
    assert recording.made(*PRELUDE_CALLS) == ["feed_run", "dump"] + ["load_session"] * 3
    # Prelude dumps embed the limits active when dumped; raising rt.limits must rebuild the dump so
    # subsequent runs are not capped at the old 8 MiB limit.
    kind, text = host.run("big")
    assert kind == "error" and text.split("\n")[-1].startswith("MemoryError: memory limit exceeded")
    rt.limits = {**rt.limits, "max_memory": 64 << 20}
    del recording.calls[:]
    assert host.run("big") == ("done", 2 << 20)
    assert host.run("outer") == ("done", 42)
    assert recording.made(*PRELUDE_CALLS) == ["feed_run", "dump"] + ["load_session"] * 2
    assert not any(s.open for s in recording.sessions)


WARM_VERBS = {
    "outer": """
    def outer(n):
        print('outer', n)
        try:
            getprop(n, 'x')
        except TypeError as e:
            caught = str(e)
        return [this.inner(n + 1), caught, this.x]
    """,
    "inner": "def inner(n):\n    print('inner')\n    return [n, caller, argstr, verb]\n",
    "broken": "def broken():\n    return getprop(this.x, 'y')\n",  # Raises inside prelude helper.
}


def test_a_frame_takes_a_warm_session_when_one_waits_and_runs_as_it_would_cold(pool):
    def play(warm):
        recording = RecordingPool(pool)
        rt = Runtime(recording, warm_sessions=warm, warm_text_sessions=0)
        assert rt.warm_up() == warm
        host = FakeHost(rt, WARM_VERBS, props={"x": 7})
        return rt, recording, host, [host.run("outer", 5), host.run("broken")]

    cold_rt, cold_pool, cold, cold_results = play(0)
    warm_rt, warm_pool, warm, warm_results = play(3)
    assert cold_results[0] == (
        "done",
        [[6, objref(1), "the argstr", "inner"], "getprop() needs an object, not int", 7],
    )
    kind, text = cold_results[1]
    assert kind == "error" and 'File "broken", line 2' in text and 'File "<prelude>"' not in text
    assert text.endswith("TypeError: getprop() needs an object, not int")
    assert warm_results == cold_results
    assert (warm.printed, warm.calls) == (cold.printed, cold.calls)
    # outer, inner, and broken each used a pre-warmed session with no prelude loads at runtime.
    assert warm_rt.stats["warm_frames"] == 3 and warm_rt.warm_count == 0
    assert cold_rt.stats["warm_frames"] == 0
    first_feed = warm_pool.calls.index(("feed_start", 0))
    assert warm_pool.made(*PRELUDE_CALLS) == ["feed_run", "dump", "load_session", "load_session"]
    assert all(m not in PRELUDE_CALLS for m, _n in warm_pool.calls[first_feed:])
    # Cold runs loaded the prelude dump on demand for outer, inner, and broken.
    assert cold_pool.made(*PRELUDE_CALLS) == ["feed_run", "dump", "load_session", "load_session"]
    assert not any(s.open for s in warm_pool.sessions + cold_pool.sessions)


def test_a_crashed_warm_session_is_discarded_and_its_frame_starts_cold(pool):
    recording = RecordingPool(pool)
    rt = Runtime(recording, warm_sessions=2, warm_text_sessions=0)
    assert rt.warm_up() == 2
    dead, alive = recording.sessions
    kill(dead.worker_pid)
    host = FakeHost(rt, {"v": "def v():\n    return this.x\n"}, props={"x": 1})
    assert host.run("v") == ("done", 1)
    assert (rt.stats["warm_frames"], rt.stats["warm_discarded"]) == (0, 1)

    # The dead warm session fails on feed_start and is closed; the frame retries cold on a fresh
    # checkout while the healthy warm session stays queued.
    def calls(session):
        return [m for m, n in recording.calls if n == session.n]

    assert calls(dead)[-2:] == ["feed_start", "__exit__"]
    fresh = recording.sessions[2]
    assert calls(fresh) == ["__enter__", "load_session", "feed_start", "__exit__"]
    assert rt.warm_count == 1 and alive.open and not dead.open
    assert host.run("v") == ("done", 1)
    assert (rt.stats["warm_frames"], rt.stats["warm_discarded"]) == (1, 1)
    assert calls(alive)[-2:] == ["feed_start", "__exit__"] and len(recording.sessions) == 3
    assert rt.warm_count == 0 and not any(s.open for s in recording.sessions)


def test_warm_up_stops_when_told_or_when_no_worker_is_free_and_close_gives_every_session_back(pool):
    recording = RecordingPool(pool)
    rt = Runtime(recording)
    assert rt.warm_sessions == engine.DEFAULT_WARM_SESSIONS == 4
    assert rt.warm_text_sessions == engine.DEFAULT_WARM_TEXT_SESSIONS == 3
    asked = []
    # warm_up fills warm Text sessions first, then plain warm sessions.
    assert rt.warm_up(until=lambda: asked.append(len(asked)) or len(asked) > 2) == 2
    assert (rt.warm_count, rt.warm_text_count) == (0, 2)
    assert rt.warm_up(until=lambda: asked.append(len(asked)) or len(asked) > 5) == 2
    assert (rt.warm_count, rt.warm_text_count) == (1, 3)
    assert rt.warm_up() == 3 and (rt.warm_count, rt.warm_text_count) == (4, 3)
    assert rt.warm_up() == 0 and rt.warm_up(3, texts=1) == 0
    # Explicit overrides can warm more sessions than the defaults.
    assert rt.warm_up(6, texts=4) == 3 and (rt.warm_count, rt.warm_text_count) == (6, 4)
    assert rt.stats["warm_discarded"] == rt.stats["warm_text_discarded"] == 0
    rt.close()
    assert (rt.warm_count, rt.warm_text_count) == (0, 0) and not any(s.open for s in recording.sessions)
    # After close(), frames run cold until warm_up() is called again.
    host = FakeHost(rt, {"v": "def v():\n    return 1\n", "t": "def t():\n    return type(Text).__name__\n"})
    assert host.run("v") == ("done", 1) and host.run("t") == ("done", "type")
    assert rt.stats["warm_frames"] == rt.stats["warm_text_frames"] == 0
    assert rt.warm_up(1, texts=1) == 2
    assert host.run("v") == ("done", 1) and host.run("t") == ("done", "type")
    assert rt.stats["warm_frames"] == rt.stats["warm_text_frames"] == 1
    # If the pool runs out of free workers mid-warmup, already-warmed sessions are kept.
    stingy = Runtime(StingyPool(pool, 2))
    assert stingy.warm_up() == 2 and (stingy.warm_count, stingy.warm_text_count) == (0, 2)
    stingy.close()
    with pytest.raises(ValueError):
        Runtime(pool, warm_sessions=-1)
    with pytest.raises(ValueError):
        Runtime(pool, warm_text_sessions=-1)


def test_a_warm_session_made_under_other_limits_is_given_back_unused(fresh_pool):
    recording = RecordingPool(fresh_pool)
    rt = Runtime(recording, warm_sessions=2, warm_text_sessions=0)
    assert rt.warm_up() == 2
    rt.limits = {**rt.limits, "max_memory": 16 << 20}
    host = FakeHost(rt, {"big": "def big():\n    return len([0] * (2 << 20))\n"})
    kind, text = host.run("big")  # Must not reuse a stale 64 MiB warm session.
    assert kind == "error" and text.split("\n")[-1].startswith("MemoryError: memory limit exceeded")
    assert (rt.stats["warm_frames"], rt.stats["warm_discarded"]) == (0, 2)
    assert rt.warm_count == 0 and not any(s.open for s in recording.sessions)
    assert rt.warm_up(1) == 1 and rt.stats["warm_discarded"] == 2
    rt.close()


def test_a_warm_text_session_made_under_other_limits_is_given_back_unused(fresh_pool):
    recording = RecordingPool(fresh_pool)
    rt = Runtime(recording, warm_sessions=1, warm_text_sessions=1)
    assert rt.warm_up() == 2
    rt.limits = {**rt.limits, "max_memory": 16 << 20}
    big = "def big():\n    made = Text\n    return len([0] * (2 << 20))\n"
    kind, text = FakeHost(rt, {"big": big}).run("big")  # Must not reuse a stale 64 MiB warm session.
    assert kind == "error" and text.split("\n")[-1].startswith("MemoryError: memory limit exceeded")
    # Discards both the stale Text session and fallback plain session, then runs cold.
    assert (rt.stats["warm_text_frames"], rt.stats["warm_text_discarded"]) == (0, 1)
    assert (rt.stats["warm_frames"], rt.stats["warm_discarded"]) == (0, 1)
    assert (rt.warm_count, rt.warm_text_count) == (0, 0) and not any(s.open for s in recording.sessions)
    # warm_up() also discards stale sessions of both kinds and recreates them under the new limits.
    assert rt.warm_up() == 2
    rt.limits = {**rt.limits, "max_memory": 32 << 20}
    assert rt.warm_up() == 2 and (rt.warm_count, rt.warm_text_count) == (1, 1)
    assert (rt.stats["warm_discarded"], rt.stats["warm_text_discarded"]) == (2, 2)
    assert sum(s.open for s in recording.sessions) == 2
    assert FakeHost(rt, {"t": "def t():\n    return type(Text).__name__\n"}).run("t") == ("done", "type")
    assert rt.stats["warm_text_frames"] == 1
    rt.close()


def test_a_crashed_warm_text_session_is_discarded_and_its_frame_starts_cold(pool):
    recording = RecordingPool(pool)
    rt = Runtime(recording, warm_sessions=1, warm_text_sessions=1)
    assert rt.warm_up() == 2
    [(dead, _made)], [(alive, _made)] = rt._warm_text, rt._warm
    kill(dead.worker_pid)
    host = FakeHost(rt, {"t": "def t():\n    return type(Text).__name__\n"})
    assert host.run("t") == ("done", "type")
    # Dead warm Text session fails on feed_start and is closed; the frame retries cold from the slim+Text
    # dump while the plain warm session stays untouched.
    assert (rt.stats["warm_text_frames"], rt.stats["warm_text_discarded"]) == (0, 1)
    assert (rt.stats["warm_frames"], rt.stats["warm_discarded"]) == (0, 0)

    def calls(session):
        return [m for m, n in recording.calls if n == session.n]

    assert calls(dead)[-2:] == ["feed_start", "__exit__"]
    fresh = recording.sessions[2]
    assert calls(fresh) == ["__enter__", "load_session", "feed_start", "__exit__"]
    assert (rt.warm_count, rt.warm_text_count) == (1, 0) and alive.open and not dead.open
    rt.close()
    assert not any(s.open for s in recording.sessions)


TEXT_KINDS = {
    # Builtins that depend on the Text class (triggering warm Text session selection).
    "classy": ("def classy():\n    return type(Text).__name__\n", "type", True),
    "texty": ("def texty():\n    return type(make_text).__name__\n", "function", True),
    "linky": ("def linky():\n    return type(link).__name__\n", "function", True),
    "joiny": ("def joiny():\n    return type(_text_join).__name__\n", "function", True),
    # english_list and fill return tagged Text via slim _wrap and do not require the Text class.
    "listy": (
        "def listy():\n    return [type(english_list).__name__, type(fill).__name__]\n",
        ["function", "function"],
        False,
    ),
    "plain": ("def plain():\n    return 'plain'\n", "plain", False),
    # Shadowed local variables/parameters do not count as builtin references.
    "local": ("def local(make_text=1):\n    Text = 2\n    return [make_text, Text]\n", [1, 2], False),
}


@pytest.mark.parametrize("name", list(TEXT_KINDS))
def test_a_frame_takes_a_warm_text_session_if_it_is_fed_the_class_and_else_a_plain_one(pool, name):
    source, value, fed = TEXT_KINDS[name]
    rt = Runtime(pool, warm_sessions=1, warm_text_sessions=1)
    assert rt.warm_up() == 2
    host = FakeHost(rt, {name: source})
    assert host.run(name) == ("done", value)
    assert prelude.fed_text(prelude.prelude_needs(rewrite(source))[1] | {name}) is fed
    assert (rt.stats["warm_frames"], rt.stats["warm_text_frames"]) == ((0, 1) if fed else (1, 0))
    assert (rt.warm_count, rt.warm_text_count) == ((1, 0) if fed else (0, 1))
    # Without a warm Text session, a Text-using frame falls back to a plain warm session, then cold.
    rt.close()
    assert rt.warm_up(1, texts=0) == 1
    assert host.run(name) == ("done", value)
    assert (rt.stats["warm_frames"], rt.stats["warm_text_frames"]) == ((1, 1) if fed else (2, 0))
    assert host.run(name) == ("done", value)
    assert (rt.stats["warm_frames"], rt.stats["warm_text_frames"]) == ((1, 1) if fed else (2, 0))
    rt.close()


def test_a_frame_fed_the_whole_prelude_takes_no_warm_session_of_either_kind(pool):
    rt = Runtime(pool, warm_sessions=1, warm_text_sessions=1)
    assert rt.warm_up() == 2
    verbs = {
        "later": "def later():\n    return [type(suspend).__name__, type(Text).__name__]\n",
        "reach": 'def reach():\n    return eval("type(make_text).__name__")\n',
        "plain": "def plain():\n    return getprop(this, 'x')\n",
    }
    host = FakeHost(rt, verbs, props={"x": 1})
    assert host.run("later") == ("done", ["function", "type"])
    assert host.run("reach") == ("done", "function")
    assert (rt.stats["full_frames"], rt.stats["warm_frames"], rt.stats["warm_text_frames"]) == (2, 0, 0)
    assert (rt.warm_count, rt.warm_text_count) == (1, 1)
    assert host.run("plain") == ("done", 1)
    assert (rt.stats["warm_frames"], rt.stats["warm_text_frames"], rt.warm_text_count) == (1, 0, 1)
    rt.close()


def test_what_a_frame_does_to_the_class_on_a_warm_text_session_is_gone_for_the_next_frame(pool):
    rt = Runtime(pool, warm_sessions=0, warm_text_sessions=2)
    assert rt.warm_up() == 2
    meddle = """
    def meddle():
        global Text, _text_join, _wrap, fail
        Text = _text_join = _wrap = fail = None
        return 'meddled'
    """
    verbs = {
        "meddle": meddle,
        "check": "def check():\n    return [type(Text).__name__, str(Text() + 'a'), type(_wrap).__name__]\n",
    }
    host = FakeHost(rt, verbs)
    assert host.run("meddle") == ("done", "meddled")
    assert host.run("check") == ("done", ["type", "a", "function"])
    assert rt.stats["warm_text_frames"] == 2 and rt.warm_text_count == 0
    rt.close()


# -- Slim prelude and on-demand builtins ---------------------------------------------


def _binds(source):
    """Return the set of names bound by each top-level statement in ``source``, in order."""
    out = []
    for node in ast.parse(source).body:
        out.append({node.name} if hasattr(node, "name") else {t.id for t in node.targets})
    return out


def test_the_slim_prelude_is_the_prelude_without_the_rare_builtins_and_needs_none_of_them():
    full = set().union(*_binds(PRELUDE))
    slim = set().union(*_binds(SLIM_PRELUDE))
    assert prelude.RARE <= full  # Every name in RARE exists in PRELUDE.
    assert prelude.SLIM_LACKS == full - slim and prelude.RARE <= prelude.SLIM_LACKS
    assert {"Obj", "sys", "fail", "valid", "getprop", "notify_event", "move", "verbs", "inherited"} <= slim
    used = prelude.global_names(SLIM_PRELUDE)  # Free global refs (excludes local parameters like "text").
    assert not used & prelude.SLIM_LACKS
    # Slim statements come verbatim from PRELUDE in their original order.
    kept = [s for s in SLIM_PRELUDE.strip("\n").split("\n\n") if s.strip()]
    assert all(s in PRELUDE for s in kept)
    assert [PRELUDE.index(s) for s in kept] == sorted(PRELUDE.index(s) for s in kept)
    # Reject removing a builtin still referenced by the remaining slim prelude (has_grant calls grants).
    with pytest.raises(ValueError, match="the slim prelude needs grants"):
        prelude._without(PRELUDE, frozenset({"grants"}))
    # SLIM_LACKS partitions cleanly into WHOLE_ONLY and ON_DEMAND.
    assert prelude.SLIM_LACKS == prelude.WHOLE_ONLY | prelude.ON_DEMAND
    assert not prelude.WHOLE_ONLY & prelude.ON_DEMAND and prelude.RARE <= prelude.WHOLE_ONLY
    assert {"fill", "english_list", "match_things"} <= prelude.ON_DEMAND <= full
    # WHOLE_PRELUDE contains everything except ON_DEMAND, preserving PRELUDE statement order.
    whole = [s for s in prelude.WHOLE_PRELUDE.strip("\n").split("\n\n") if s.strip()]
    assert set().union(*_binds(prelude.WHOLE_PRELUDE)) == full - prelude.ON_DEMAND
    assert [PRELUDE.index(s) for s in whole] == sorted(PRELUDE.index(s) for s in whole)


def test_what_a_frame_is_fed_on_demand_is_what_it_names_and_what_that_needs_and_no_more():
    def defined(code):
        return set().union(*_binds(code)) if code else set()

    assert prelude.on_demand([]) == "" and prelude.on_demand(["notify_event", "suspend", "x"]) == ""
    texts: set[str] = set()  # english_list, fill, and one_line use slim _wrap, not Text.
    assert defined(prelude.on_demand(["english_list"])) == {"english_list"} | texts
    assert defined(prelude.on_demand(["match_things", "notify_event"])) == {"match_things"}
    fill = {
        "fill",
        "_PRONOUN_FIELDS",
        "_fill_name",
        "_fill_pronouns",
        "_fill_too_wide",
        "_fill_words",
        "_fill_each",
    }
    fill |= {"one_line"} | texts  # fill uses one_line to sanitize each substituted field.
    assert defined(prelude.on_demand(["fill"])) == fill
    assert defined(prelude.on_demand(["_fill_words"])) == {"_fill_words"}  # Callees only, not callers.
    assert defined(prelude.on_demand(["one_line"])) == {"one_line"}
    # Loading Text also appends TEXT_OVERRIDES (_wrap, _text_of, _text_listing, _text_held, fail)
    # to replace the slim prelude's Text-unaware implementations.
    the_class = {"Text", "_text_join", "_wrap", "_text_of", "_text_listing", "_text_held", "fail"}
    assert defined(prelude.on_demand(["Text"])) == the_class
    assert prelude.on_demand(["Text"]).endswith(prelude.TEXT_OVERRIDES + "\n")
    assert defined(prelude.on_demand(["make_text"])) == the_class | {"make_text"}
    assert defined(prelude.on_demand(["link", "fill"])) == the_class | {"link"} | fill
    assert "Text(" not in prelude.SLIM_PRELUDE and "Text" not in prelude.WHOLE_PRELUDE.split("def _unwrap")[0]
    # Warm Text sessions preload TEXT_HELD (Text, make_text, link, and TEXT_OVERRIDES); feeding only
    # the remaining on-demand names must produce identical final bindings.
    assert defined(prelude.on_demand(prelude.TEXT_HELD)) == the_class | {"make_text", "link"}
    assert prelude.on_demand(prelude.TEXT_HELD) == prelude.on_demand(["Text", "make_text", "link"])
    for alone in (["Text"], ["make_text"], ["link"], ["Text", "make_text", "link"]):
        assert prelude.on_demand(alone, prelude.TEXT_HELD) == "", alone
    assert defined(prelude.on_demand(["link", "fill"], prelude.TEXT_HELD)) == fill
    assert prelude.OVERRIDDEN == {"_wrap", "_text_of", "_text_listing", "_text_held", "fail"}
    assert not prelude.OVERRIDDEN & prelude.ON_DEMAND

    def bound(code):
        """Map each top-level name bound in ``code`` to the unparsed AST of its last binding."""
        return {
            name: ast.unparse(node)
            for node, names in zip(ast.parse(code).body, _binds(code), strict=True)
            for name in names
        }

    for names in (["make_text"], ["link", "fill", "english_list"], ["Text", "match_things", "one_line"]):
        held = (
            SLIM_PRELUDE + prelude.on_demand(prelude.TEXT_HELD) + prelude.on_demand(names, prelude.TEXT_HELD)
        )
        whole = SLIM_PRELUDE + prelude.on_demand(set(names) | prelude.TEXT_HELD)
        assert bound(held) == bound(whole), names
        # Every name bound by standalone on_demand(names) matches, plus preloaded make_text/link.
        alone = bound(SLIM_PRELUDE + prelude.on_demand(names))
        assert {name: bound(held)[name] for name in alone} == alone, names
        assert set(bound(held)) - set(alone) <= {"make_text", "link"}, names
        assert bound(held)["_wrap"] == bound(prelude.TEXT_OVERRIDES)["_wrap"] != bound(SLIM_PRELUDE)["_wrap"]
    fed = ["Text", "make_text", "link", "_text_join"]
    assert [n for n in sorted(prelude.ON_DEMAND) if prelude.fed_text([n])] == sorted(fed)
    assert prelude.fed_text(["fill", "english_list", "one_line", "x"]) is False
    both = prelude.on_demand(["english_list", "fill"])
    assert defined(both) == fill | {"english_list"}
    # On-demand snippets keep PRELUDE order and end with a newline so verb source starts on a fresh line.
    kept = [s for s in both.strip("\n").split("\n\n") if s.strip()]
    assert [PRELUDE.index(s) for s in kept] == sorted(PRELUDE.index(s) for s in kept)
    assert both.endswith("\n")
    # On-demand statements cannot depend on WHOLE_ONLY builtins or bind names missing from ON_DEMAND.
    with pytest.raises(ValueError, match="needs suspend, which only the whole prelude has"):
        prelude._on_demand_statements(
            PRELUDE + "\ndef late():\n    return suspend(0)\n",
            prelude.ON_DEMAND | {"late"},
            prelude.WHOLE_ONLY,
        )
    with pytest.raises(ValueError, match="ON_DEMAND lacks extra"):
        prelude._on_demand_statements(PRELUDE + "\nfill = extra = 1\n", prelude.ON_DEMAND, prelude.WHOLE_ONLY)


@pytest.mark.parametrize(
    "code, full, demand",
    [
        ("def v():\n    return fill('{x}', {'x': 1})\n", False, {"fill"}),
        (
            "x = english_list\ndef v():\n    return match_things('a', [])\n",
            False,
            {"english_list", "match_things"},
        ),
        ("def v():\n    return [fill, suspend]\n", True, {"fill"}),  # Needs full prelude plus fill.
        ("def v():\n    return this.fill\n", False, set()),  # Attribute access, not the builtin.
        # Local bindings (parameters, comprehensions, closures) do not trigger on-demand loading,
        # whereas explicit ``global`` declarations do.
        ("def tell(text):\n    return [str(text) for fill in text] + [lambda: text]\n", False, set()),
        ("def v():\n    return make_text('{x}', x=1)\n", False, {"make_text"}),
        ("def v():\n    global fill\n    fill = 1\n", False, {"fill"}),
        # Dynamic global lookups (eval/exec/locals) force loading all on-demand builtins.
        ("def v():\n    return eval('1')\n", True, prelude.ON_DEMAND),
        ("def v(thing:\n", True, prelude.ON_DEMAND),  # Unparseable code falls back to full prelude.
    ],
)
def test_prelude_needs_says_what_of_the_builtins_fed_on_demand_code_names(code, full, demand):
    try:
        fed = rewrite(code)  # Match runtime behavior by analyzing rewritten source.
    except SyntaxError:
        fed = code
    assert prelude.prelude_needs(fed) == (full, frozenset(demand))


def test_a_verb_fed_the_whole_prelude_is_fed_what_it_names_of_on_demand_too_and_one_that_reaches_any_all(
    runtime,
):
    # WHOLE_PRELUDE excludes ON_DEMAND, so frames needing WHOLE_PRELUDE still load only the on-demand
    # builtins they reference (or all of them when using eval/exec/locals).
    host = FakeHost(
        runtime,
        {
            "both": "def both():\n    return [english_list(['a', 'b']), type(suspend).__name__]\n",
            "rare": "def rare():\n    return type(suspend).__name__\n",
            "reach": "def reach():\n    return eval(\"fill('{x}', {'x': 'a or b'})\")\n",
        },
    )
    assert host.run("both") == ("done", ["a and b", "function"])
    assert (runtime.stats["full_frames"], runtime.stats["on_demand_frames"]) == (1, 1)
    assert host.run("rare") == ("done", "function")
    assert (runtime.stats["full_frames"], runtime.stats["on_demand_frames"]) == (2, 1)
    assert host.run("reach") == ("done", "a or b")
    assert (runtime.stats["full_frames"], runtime.stats["on_demand_frames"]) == (3, 2)


@pytest.mark.parametrize(
    "code, full",
    [
        ("def v():\n    return this.x\n", False),
        ("def v():\n    notify(player, 'hi')\n", False),
        ("def v():\n    return english_list(['a'])\n", False),  # Loaded on demand, not full prelude.
        ("def v():\n    return ask('Ready?')\n", True),
        ("def v():\n    f = confirm\n", True),
        ("def v():\n    return f'{tasks()}'\n", True),
        ("import random\ndef v():\n    return random.randint(1, 6)\n", False),  # Stdlib module, not builtin.
        ("def v():\n    return eval('1')\n", True),
        ("exec('x = 1')\n", True),
        ("seen = locals()\n", True),
        ("def v():\n    return this.ask\n", False),  # Property access, not the builtin.
        ("def v(thing:\n", True),  # Unparseable code falls back to full prelude so Monty reports the error.
    ],
)
def test_full_prelude_is_for_code_that_names_a_rare_builtin_or_can_reach_one_unnamed(code, full):
    try:
        fed = rewrite(code)  # Match runtime behavior by analyzing rewritten source.
    except SyntaxError:
        fed = code
    assert prelude.full_prelude(fed) is full


@pytest.mark.parametrize("name", sorted(prelude.WHOLE_ONLY))
def test_a_verb_that_names_a_rare_builtin_has_it(runtime, name):
    source = f"def v():\n    found = {name}\n    return type(found).__name__\n"
    host = FakeHost(runtime, {"v": source})
    assert host.run("v") == ("done", "function")
    assert runtime.stats["full_frames"] == 1


class WarmHost(FakeHost):
    """``FakeHost`` subclass that optionally tops up warm sessions before starting each task."""

    def __init__(self, runtime, verbs, warm, **kw):
        super().__init__(runtime, verbs, **kw)
        self.warm = warm

    def task(self, verb, *args, **kwargs):
        if self.warm:
            rt = self.runtime
            rt.warm_up()
            assert (rt.warm_count, rt.warm_text_count) == (rt.warm_sessions, rt.warm_text_sessions)
        return super().task(verb, *args, **kwargs)


@pytest.fixture(params=["cold", "warm", "warm text"])
def warmed(pool, request):
    """Yield ``(runtime, use_warm)`` across cold, warm-plain, and warm-text configurations."""
    rt = Runtime(pool, warm_sessions=1, warm_text_sessions=int(request.param == "warm text"))
    yield rt, request.param != "cold"
    rt.close()


@pytest.mark.parametrize("name", sorted(prelude.ON_DEMAND))
def test_a_verb_that_names_a_builtin_fed_on_demand_has_it_from_a_warm_session_or_a_cold_one(warmed, name):
    # On-demand builtins load on top of the slim prelude (never WHOLE_PRELUDE), picking a warm Text
    # session when available for Text-dependent names and a plain warm session otherwise.
    rt, warm = warmed
    source = f"def v():\n    found = {name}\n    return type(found).__name__\n"
    assert WarmHost(rt, {"v": source}, warm).run("v") == (
        "done",
        {"_PRONOUN_FIELDS": "tuple", "Text": "type"}.get(name, "function"),
    )
    assert (rt.stats["full_frames"], rt.stats["on_demand_frames"]) == (0, 1)
    text = warm and rt.warm_text_sessions > 0 and name in {"Text", "_text_join", "make_text", "link"}
    assert (rt.stats["warm_frames"], rt.stats["warm_text_frames"]) == ((0, 1) if text else (warm, 0))


def test_a_verb_fed_builtins_on_demand_runs_as_if_they_were_in_the_prelude(warmed):
    rt, warm = warmed
    host = WarmHost(
        rt,
        {
            # Top-level verb code sees on-demand builtins defined before line 1.
            "top": "LISTED = english_list(['a', 'b', 'c'])\n\ndef top():\n    return LISTED\n",
            # A verb's own def shadows an on-demand builtin just like a preloaded one.
            "mine": "def english_list(words):\n    return 'mine'\n\ndef mine():\n"
            "    return [english_list(['a']), fill('{x} and {y}', {'x': 'this', 'y': 'that'})]\n",
            # A verb sharing an on-demand builtin's name without defining it calls that builtin.
            "english_list": "x = 1\n",
            "plain": "def plain():\n    return 'plain'\n",
        },
        warm,
    )
    assert host.run("top") == ("done", "a, b and c")
    assert host.run("mine") == ("done", ["mine", "this and that"])
    kind, text = host.run("english_list")
    assert kind == "error" and "NameError" not in text and "TypeError" in text
    assert host.run("plain") == ("done", "plain")
    assert (rt.stats["full_frames"], rt.stats["on_demand_frames"]) == (0, 3)
    assert rt.stats["warm_frames"] == (4 if warm else 0)


def test_an_error_in_a_builtin_fed_on_demand_is_the_verbs_at_its_call_numbered_as_its_source(warmed):
    # On-demand definitions are omitted from tracebacks and do not shift verb source line numbers,
    # including across suspend/restore.
    rt, warm = warmed
    # Uses raw _suspend() because suspend() is in RARE and would force the full prelude.
    source = """
    def v(wait=False):
        if wait:
            _suspend(0)
        words = this.words
        return english_list(5)
    """
    host = WarmHost(rt, {"v": source}, warm, props={"words": ["a"]})
    for wait in (False, True):
        task = host.task("v", wait)
        if wait:
            assert rt.run(task, host) == ("suspended", 0)
            task = Task.from_json(json.loads(json.dumps(task.to_json())))
        kind, text = rt.run(task, host)
        assert kind == "error" and task.error_line == 6
        assert text.split("\n") == [
            "Traceback (most recent call last):",
            '  File "v", line 6, in v',
            "    return english_list(5)",
            "           ~~~~~~~~~~~~~~~",
            "TypeError: 'int' object is not iterable",
        ]
    # Top-level module errors also report their original line number.
    host = WarmHost(rt, {"w": "def w():\n    return english_list(['a'])\n\nx = nowhere\n"}, warm)
    task = host.task("w")
    kind, text = rt.run(task, host)
    assert kind == "error" and task.error_line == 4
    assert text.split("\n")[1:3] == ['  File "w", line 4, in <module>', "    x = nowhere"]
    assert (rt.stats["full_frames"], rt.stats["on_demand_frames"]) == (0, 3)
    assert rt.stats["warm_frames"] == (3 if warm else 0)


def test_a_verb_fed_the_slim_prelude_has_every_builtin_it_names(runtime):
    names = sorted(set().union(*_binds(SLIM_PRELUDE)))
    source = "def v():\n    return [type(x).__name__ for x in [" + ", ".join(names) + "]]\n"
    kind, found = FakeHost(runtime, {"v": source}).run("v")
    assert kind == "done" and len(found) == len(names)
    assert runtime.stats["full_frames"] == 0


@pytest.mark.parametrize(
    "source",
    [
        "def v():\n    return eval('type(suspend).__name__')\n",
        "exec('when = type(suspend).__name__')\ndef v():\n    return when\n",
        "made = locals()['suspend']\ndef v():\n    return type(made).__name__\n",
    ],
    ids=["eval", "exec", "locals"],
)
def test_a_verb_that_reaches_a_rare_builtin_without_naming_it_has_it(runtime, source):
    assert FakeHost(runtime, {"v": source}).run("v") == ("done", "function")
    assert runtime.stats["full_frames"] == 1


@pytest.mark.parametrize(
    "source",
    [
        "def v():\n    return repr(globals())\n",
        "def v():\n    return repr(vars())\n",
        "def v():\n    return repr(dir())\n",
        "def v():\n    return repr(__import__('builtins'))\n",
        "def v():\n    return repr(__builtins__)\n",
        "def v():\n    return repr(v.__globals__)\n",
        "import sys as s\ndef v():\n    return repr(s._getframe)\n",
        "import sys as s\ndef v():\n    return repr(s.modules)\n",
        "import __main__\ndef v():\n    return 1\n",
        "import builtins\ndef v():\n    return 1\n",
        "import inspect\ndef v():\n    return 1\n",
        "import gc\ndef v():\n    return 1\n",
    ],
)
def test_code_reaches_no_global_unnamed_but_by_eval_exec_or_locals(runtime, source):
    # Contract check for prelude.DYNAMIC in Monty 1.3.0: if a future Monty release enables any of these
    # reflective global lookups, add it to DYNAMIC so slim frames cannot miss hidden builtins.
    kind, text = FakeHost(runtime, {"v": source}).run("v")
    assert kind == "error"
    assert text.split("\n")[-1].split(":")[0] in ("NameError", "AttributeError", "ModuleNotFoundError")


def test_a_verb_named_like_a_rare_builtin_that_it_does_not_define_is_that_builtin_as_before(runtime):
    # If a verb named "suspend" does not define def suspend(), the entry call resolves the prelude's
    # suspend() builtin, so the frame must still load the full prelude.
    assert FakeHost(runtime, {"suspend": "x = 1\n"}).run("suspend") == ("suspended", 0)
    assert runtime.stats["full_frames"] == 1


def test_warm_sessions_are_slim_and_a_frame_that_needs_the_whole_prelude_starts_cold(pool):
    rt = Runtime(pool, warm_sessions=1, warm_text_sessions=0)
    assert rt.warm_up() == 1
    verbs = {
        "later": "def later():\n    return type(suspend).__name__\n",
        "plain": "def plain():\n    return getprop(this, 'x')\n",
    }
    host = FakeHost(rt, verbs, props={"x": 1})
    assert host.run("later") == ("done", "function")
    assert (rt.stats["warm_frames"], rt.stats["full_frames"], rt.warm_count) == (0, 1, 1)
    assert host.run("plain") == ("done", 1)
    assert (rt.stats["warm_frames"], rt.stats["full_frames"], rt.warm_count) == (1, 1, 0)


@pytest.mark.parametrize("warm", [0, 2], ids=["cold", "warm"])
def test_what_a_frame_does_to_its_prelude_is_gone_for_the_next_frame(pool, warm):
    rt = Runtime(pool, warm_sessions=warm)
    rt.warm_up()
    meddle = """
    def meddle():
        global notify, suspend, sys
        notify = suspend = None
        sys = 'mine'
        return 'meddled'
    """
    verbs = {
        "meddle": meddle,
        "slim": "def slim():\n    return [notify is None, sys == Obj(0)]\n",
        "full": "def full():\n    return [notify is None, suspend is None, sys == Obj(0)]\n",
    }
    host = FakeHost(rt, verbs)
    assert host.run("meddle") == ("done", "meddled")
    assert host.run("slim") == ("done", [False, True])
    assert host.run("full") == ("done", [False, False, True])
    assert host.run("meddle") == ("done", "meddled")
    assert host.run("full") == ("done", [False, False, True])
    assert rt.stats["full_frames"] == 4 and rt.stats["warm_frames"] == min(warm, 1)


# References a rare builtin so the frame loads WHOLE_PRELUDE.
WHOLE = "\nlater = suspend\n"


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
def test_a_frame_fed_the_whole_prelude_under_a_slim_one_is_held_to_the_same_limits(
    fresh_pool, inner, limits, error
):
    rt = Runtime(fresh_pool, limits=limits)
    host = FakeHost(rt, {"outer": GUARDED, "inner": inner + WHOLE}, props={"x": 1, "caught": None})
    task = host.task("outer")
    kind, text = rt.run(task, host)
    assert kind == "error"
    assert text.startswith("Task aborted in inner (called from outer):\n\n")
    assert error in text
    assert ("_getprop", [1, "caught"], {"depth": 0}) not in host.calls  # except block must not run.
    assert task.frames == [] and [f.session for f in host.started] == [None, None]
    assert rt.stats["full_frames"] == 1  # inner ran full prelude under slim outer.


def test_the_task_budget_counts_frames_fed_either_prelude(pool):
    generous = {"max_feed_duration_secs": 30.0, "max_turn_duration_secs": 30.0}
    loop = """
    def outer():
        for i in range(1000):
            try:
                this.burn()
                this.whole()
            except BaseException:
                this.caught
        return 'finished'
    """
    whole = BURN.replace("def burn(", "def whole(") + WHOLE
    rt = Runtime(pool, limits=generous, task_budget_secs=0.5)
    host = FakeHost(rt, {"outer": loop, "burn": BURN, "whole": whole}, props={"caught": None})
    task = host.task("outer")
    kind, text = rt.run(task, host)
    assert kind == "error" and re.fullmatch(BUDGET_ERROR, text.split("\n")[-1])
    assert ("_getprop", [1, "caught"], {"depth": 0}) not in host.calls
    assert [f.verb for f in host.started].count("whole") >= 2 and rt.stats["full_frames"] >= 2
    assert task.spent > 0.5 and task.frames == []


def test_a_worker_crash_under_a_frame_fed_the_whole_prelude_aborts_the_task_and_is_replaced():
    no_time_limits = {"max_feed_duration_secs": None, "max_turn_duration_secs": None}
    with make_pool(max_processes=2, request_timeout=0.5) as crashy:
        rt = Runtime(crashy, limits=no_time_limits, warm_sessions=0)
        verbs = {
            "outer": GUARDED,
            "inner": SPIN + WHOLE,
            "v": "def v():\n    return type(suspend).__name__\n",
        }
        host = FakeHost(rt, verbs, props={"caught": None})
        kind, text = host.run("outer")
        assert kind == "error" and text.startswith("Task aborted in inner (called from outer):\n\n")
        assert "RuntimeError: the worker running inner crashed" in text
        assert host.calls == [] and [f.session for f in host.started] == [None, None]
        assert host.run("v") == ("done", "function")  # Pool replaces the crashed worker.
        assert rt.stats["full_frames"] == 2
