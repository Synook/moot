"""Runtime engine execution, calls, exceptions, tracebacks, and host callbacks."""

import json
import textwrap
import time

import pytest
from runtime_helpers import (
    SPIN,
    FakeHost,
    RecordingPool,
)

from moot.runtime import (
    DEFAULT_LIMITS,
    HostError,
    Outcome,
    Runtime,
    Task,
    VerbError,
    engine,
    make_pool,
    no_rewrite,
    objref,
)
from moot.runtime.rewriter import rewrite, rewrite_with_map
from moot.runtime.tracebacks import _trim


def sessions(task):
    return [f.session for f in task.frames]


def test_outcome_compares_equal_to_a_tuple():
    assert Outcome("done", 1) == ("done", 1)
    kind, detail = Outcome("error", "text")
    assert (kind, detail) == ("error", "text")


def test_limits_override_the_defaults(pool):
    rt = Runtime(pool, limits={"max_feed_duration_secs": 0.5})
    assert rt.limits == {**DEFAULT_LIMITS, "max_feed_duration_secs": 0.5}


def test_entry_point_is_the_function_named_like_the_verb(runtime):
    host = FakeHost(
        runtime,
        {
            "hello": """
            def helper(x):
                return x + 1

            def hello(a, b=0, **kw):
                return [this, player, caller, argstr, verb, helper(a), b, kw]
            """
        },
    )
    assert host.run("hello", 41, b=2, c=3) == (
        "done",
        [objref(1), objref(2), objref(2), "the argstr", "hello", 42, 2, {"c": 3}],
    )


@pytest.mark.parametrize("name", ["verb", "caller", "argstr"])
def test_a_verb_may_share_its_name_with_an_injected_global(runtime, name):
    host = FakeHost(runtime, {name: f"def {name}():\n    return [verb, argstr, caller]\n"})
    assert host.run(name) == ("done", [name, "the argstr", objref(2)])


def test_rewrite_is_applied_to_the_source(pool):
    seen = []

    def rewrite(source):
        seen.append(source)
        return source.replace("41", "42")

    rt = Runtime(pool, rewrite=rewrite)
    host = FakeHost(rt, {"answer": "def answer():\n    return 41\n"})
    assert host.run("answer") == ("done", 42)
    assert seen == [host.verbs["answer"]]


def test_each_source_is_rewritten_once_while_the_cache_keeps_it(pool, monkeypatch):
    rewritten = []

    def counting(source):
        rewritten.append(source)
        if "nope" in source:
            raise SyntaxError("not this one")
        return rewrite_with_map(source)

    monkeypatch.setattr(engine, "REWRITE_CACHE_SIZE", 2)
    verbs = {name: f"def {name}():\n    return '{name}'\n" for name in ["a", "b", "c"]}
    verbs["nope"] = "def nope():\n    return 'nope'\n"
    host = FakeHost(Runtime(pool, rewrite=counting), verbs)
    for name in ["a", "a", "b", "a", "b"]:
        assert host.run(name) == ("done", name)
    assert rewritten == [verbs["a"], verbs["b"]]
    # LRU keeps the two most recently used sources: "c" evicts "a".
    for name in ["c", "b", "a"]:
        assert host.run(name) == ("done", name)
    assert rewritten[2:] == [verbs["c"], verbs["a"]]
    # Sources rejected by the rewriter are not cached and fail on every run.
    for _ in range(2):
        assert host.run("nope").kind == "error"
    assert rewritten[4:] == [verbs["nope"]] * 2


def test_the_attribute_rewriter_is_the_default(pool):
    assert Runtime(pool).rewrite is rewrite_with_map
    raw = FakeHost(Runtime(pool, rewrite=no_rewrite), {"v": "def v():\n    return this.id\n"})
    assert raw.run("v") == ("done", 1)


def test_a_syntax_error_from_the_rewriter_is_an_error_outcome(pool):
    def rewrite(source):
        raise SyntaxError("no thanks")

    host = FakeHost(Runtime(pool, rewrite=rewrite), {"v": "def v():\n    return 1\n"})
    assert host.run("v") == ("error", "SyntaxError: no thanks (v)")


@pytest.mark.parametrize("rewriter", [rewrite, no_rewrite])
def test_a_syntax_error_in_the_source_is_an_error_outcome(pool, rewriter):
    # Caught by the rewriter's parser when enabled, or by Monty when rewriting is disabled.
    host = FakeHost(Runtime(pool, rewrite=rewriter), {"v": "def v():\n    return 1 +\n"})
    kind, text = host.run("v")
    assert kind == "error"
    assert 'File "v", line 2' in text
    assert "SyntaxError" in text


@pytest.mark.parametrize("rewriter", [rewrite_with_map, no_rewrite, rewrite])
def test_traceback_lines_are_numbered_as_in_the_source(pool, rewriter):
    # Only rewrite_with_map maps rewritten lines back to original source line numbers.
    source = "def v():\n    # Divide.\n\n    return this.n / 0\n"
    host = FakeHost(Runtime(pool, rewrite=rewriter), {"v": source}, props={"n": 1})
    kind, text = host.run("v")
    assert kind == "error"
    if rewriter is rewrite:
        assert 'File "v", line 2, in v' in text
    else:
        assert 'File "v", line 4, in v' in text
    assert "in <module>" not in text  # Runtime entry wrapper is trimmed from tracebacks.


def test_a_traceback_leaves_out_the_runtimes_frames_and_keeps_the_verbs(runtime):
    # Tracebacks omit prelude builtins and the runtime entry call, keeping only verb frames and module code.
    host = FakeHost(
        runtime,
        {
            "v": "def v():\n    return helper()\n\ndef helper():\n    return getprop(3, 'x')\n",
            "top": "x = getprop(3, 'x')\n\ndef top():\n    return x\n",
            "two": "def two():\n    return 1\n",
        },
    )
    kind, text = host.run("v")
    assert kind == "error"
    assert text.split("\n") == [
        "Traceback (most recent call last):",
        '  File "v", line 2, in v',
        "    return helper()",
        "           ~~~~~~~~",
        '  File "v", line 5, in helper',
        "    return getprop(3, 'x')",
        "           ~~~~~~~~~~~~~~~",
        "TypeError: getprop() needs an object, not int",
    ]
    kind, text = host.run("top")
    assert kind == "error" and 'File "top", line 1, in <module>' in text and "<prelude>" not in text
    # Wrong argument count at verb entry points at the synthetic ENTRY call, which is trimmed out;
    # wrong argument count on an internal call points at the call site inside the verb.
    task = host.task("two", 5)
    kind, text = runtime.run(task, host)
    assert kind == "error" and task.error_line is None
    assert text == "TypeError: two() takes 0 positional arguments but 1 was given"
    inner_bad = FakeHost(
        runtime, {"call": "def call():\n    return helper(5)\n\ndef helper():\n    return 1\n"}
    )
    inner_task = inner_bad.task("call")
    kind, text = runtime.run(inner_task, inner_bad)
    assert kind == "error" and inner_task.error_line == 2
    assert '  File "call", line 2, in call\n    return helper(5)' in text
    assert _trim("Traceback (most recent call last):\nTypeError: x") == "TypeError: x"  # No frames left.


@pytest.mark.parametrize("rewriter", [rewrite_with_map, no_rewrite])
def test_a_frame_may_number_its_source_from_another_first_line(pool, rewriter):
    # Used for console snippets wrapped in a synthetic def header so user code starts at line 1.
    rt = Runtime(pool, rewrite=rewriter)
    host = FakeHost(rt, {"v": "def v():\n    x = 1\n    return x / 0\n"})
    task = Task(player=2)
    frame = rt.start_frame(task, host, this=1, verb="v", source=host.verbs["v"], caller=2, first_line=0)
    task.frames.append(frame)
    kind, text = rt.run(task, host)
    assert kind == "error" and task.error_line == 2
    assert 'File "v", line 2, in v' in text and "in <module>" not in text
    # Rewriter errors respect the custom first_line offset too.
    if rewriter is rewrite_with_map:
        source = "def w():\n    for this.x in [1]:\n        pass\n"
        frame = rt.start_frame(Task(player=2), host, this=1, verb="w", source=source, caller=2, first_line=0)
        assert frame.fault.line == 1


def test_source_the_rewriter_cannot_handle_is_an_error_outcome(runtime):
    host = FakeHost(
        runtime,
        {
            "loop": "def loop():\n    for this.x in [1]:\n        pass\n",
            "deep": "def deep():\n    return this" + ".a" * 5000 + "\n",
        },
    )
    assert host.run("loop") == (
        "error",
        "NotImplementedError: loop, line 2: cannot rewrite assignment to 'this.x' in this position; "
        "assign to a plain name and then to the attribute",
    )
    assert host.run("deep") == ("error", "RecursionError: deep is nested too deeply to run")


def test_missing_entry_function_is_a_name_error(runtime):
    host = FakeHost(runtime, {"v": "def other():\n    return 1\n"})
    kind, text = host.run("v")
    assert kind == "error"
    assert "NameError: name 'v' is not defined" in text


def test_a_callee_that_dies_before_its_first_pause_raises_in_the_caller(runtime):
    host = FakeHost(
        runtime,
        {
            "caller_verb": """
            def caller_verb():
                try:
                    this.broken()
                except SyntaxError:
                    return 'caught a syntax error'
            """,
            "broken": "def broken():\n    return (\n",
        },
    )
    assert host.run("caller_verb") == ("done", "caught a syntax error")


def test_host_error_is_raised_in_the_verb_and_unknown_types_become_runtime_error(runtime):
    host = FakeHost(
        runtime,
        {
            "v": """
            def v():
                out = []
                for attempt in [lambda: this.nope_verb(), lambda: this.odd]:
                    try:
                        attempt()
                    except Exception as e:
                        out.append(type(e).__name__ + ': ' + str(e))
                return out
            """
        },
    )
    assert host.run("v") == (
        "done",
        ["AttributeError: no verb 'nope_verb'", "RuntimeError: made-up exception type"],
    )


def test_values_that_are_not_json_cannot_leave_the_sandbox(runtime):
    host = FakeHost(
        runtime,
        {
            "v": """
            def v():
                try:
                    this.label = {1, 2}
                except TypeError as e:
                    return str(e)
            """,
            "returns_set": "def returns_set():\n    return {1, 2}\n",
        },
    )
    assert host.run("v") == ("done", "a set cannot leave the sandbox")
    kind, text = host.run("returns_set")
    assert kind == "error"
    assert "TypeError: returns_set returned a value that cannot leave the sandbox" in text


def test_obj_instances_cross_as_references_and_come_back_as_obj(runtime):
    host = FakeHost(
        runtime,
        {
            "v": """
            def v():
                back = this.ref
                return [back == Obj(7), back, (this, {'k': player})]
            """
        },
        props={"ref": objref(7)},
    )
    assert host.run("v") == ("done", [True, objref(7), [objref(1), {"k": objref(2)}]])


def test_verbs_get_no_operating_system_access(runtime):
    # Monty blocks OS access before reaching the host: filesystem ops raise PermissionError,
    # while env access and time.sleep raise RuntimeError (blocking sleep would stall the world).
    host = FakeHost(
        runtime,
        {
            "v": """
            import os
            import pathlib
            import time

            def v():
                out = []
                for name, attempt in [
                    ('open', lambda: open('/etc/passwd').read()),
                    ('pathlib', lambda: pathlib.Path('/etc/passwd').read_text()),
                    ('listdir', lambda: os.listdir('/')),
                    ('environ', lambda: dict(os.environ)),
                    ('getenv', lambda: os.getenv('HOME')),
                    ('sleep', lambda: time.sleep(5)),
                ]:
                    try:
                        attempt()
                        out.append(name + ': allowed')
                    except (PermissionError, RuntimeError) as e:
                        out.append(name + ': ' + type(e).__name__)
                return out
            """
        },
    )
    start = time.perf_counter()
    assert host.run("v") == (
        "done",
        [
            "open: PermissionError",
            "pathlib: PermissionError",
            "listdir: PermissionError",
            "environ: RuntimeError",
            "getenv: RuntimeError",
            "sleep: RuntimeError",
        ],
    )
    assert time.perf_counter() - start < 2  # Did not sleep.
    assert host.calls == []  # OS calls never reach the host.


DRAWS = """
import random

def draws(seed=None):
    if seed is not None:
        random.seed(seed)
    return [random.randint(1, 10 ** 9) for _ in range(3)]
"""


def test_a_seed_reaches_no_other_task_on_the_same_worker():
    # Each session initializes a fresh RNG seed, so random.seed() is isolated to the current frame
    # and does not leak to callees or subsequent tasks on the same worker.
    with make_pool(max_processes=1) as lone:
        rt = Runtime(lone, warm_sessions=0)
        verbs = {"draws": DRAWS, "calls": "def calls():\n    return this.draws()\n"}
        verbs["seeds"] = "import random\n\ndef seeds():\n    random.seed(1)\n    return this.draws()\n"
        host = FakeHost(rt, verbs)
        seeded = host.run("draws", 1)
        assert seeded.kind == "done" and host.run("draws", 1) == seeded  # Deterministic within one frame.
        after = [host.run("draws").detail for _ in range(5)]
        assert seeded.detail not in after and len({tuple(d) for d in after}) == 5
        assert host.run("seeds").detail != seeded.detail  # Callee gets an independent seed.
        assert host.run("calls").detail != seeded.detail


def test_a_verb_draws_on_after_it_suspends_and_resumes(runtime):
    # RNG state is captured in frame snapshots so suspended tasks resume their sequence seamlessly.
    source = """
    import random

    def v():
        random.seed(5)
        expected = [random.random() for _ in range(4)]
        random.seed(5)
        drawn = [random.random(), random.random()]
        suspend(0)
        drawn += [random.random(), random.random()]
        unseeded = random.randint(1, 6)
        suspend(0)
        return [drawn == expected, 1 <= unseeded <= 6, 1 <= random.randint(1, 6) <= 6]
    """
    host = FakeHost(runtime, {"v": source})
    task = host.task("v")
    assert runtime.run(task, host) == ("suspended", 0)
    task = Task.from_json(json.loads(json.dumps(task.to_json())))
    assert runtime.run(task, host) == ("suspended", 0)
    task = Task.from_json(json.loads(json.dumps(task.to_json())))
    assert runtime.run(task, host) == ("done", [True, True, True])


def test_host_functions_take_no_keyword_arguments(runtime):
    host = FakeHost(
        runtime,
        {
            "v": """
            def v():
                try:
                    _getprop(1, name='ref')
                except TypeError as e:
                    return str(e)
            """
        },
    )
    assert host.run("v") == ("done", "_getprop() takes no keyword arguments")


def test_print_goes_to_the_host(runtime):
    host = FakeHost(runtime, {"v": "def v():\n    print('hi', 1)\n    this.x\n    print('bye')\n"})
    host.props["x"] = None
    assert host.run("v") == ("done", None)
    assert host.printed == [("v", "hi 1\n"), ("v", "bye\n")]


def test_an_unexpected_host_exception_propagates_and_releases_every_session(runtime):
    host = FakeHost(
        runtime,
        {
            "outer": "def outer():\n    return this.inner()\n",
            "inner": "def inner():\n    return this.boom\n",
        },
    )
    task = host.task("outer")
    with pytest.raises(KeyError):
        runtime.run(task, host)
    assert len(task.frames) == 2
    assert sessions(task) == [None, None]
    # Pool remains usable after the host exception.
    assert FakeHost(runtime, {"v": "def v():\n    return 1\n"}).run("v") == ("done", 1)


def test_fail_from_a_nested_frame_ends_the_task(runtime):
    host = FakeHost(
        runtime,
        {
            "outer": """
            def outer():
                try:
                    this.inner()
                except BaseException:
                    return 'caught'
            """,
            "inner": "def inner():\n    fail('stop right there')\n",
        },
    )
    task = host.task("outer")
    assert runtime.run(task, host) == ("failed", "stop right there")
    assert task.frames == []


def test_a_failure_keeps_the_stack_it_was_raised_from_for_the_host_to_read(runtime):
    # Direct ``raise Failure`` makes no host call, so the runtime records the originating call stack in
    # Task.raised so the server can attribute the error message.
    host = FakeHost(
        runtime,
        {
            "outer": """
            def outer(how):
                if how == 'through':
                    return this.middle()
                try:
                    this.middle()
                except Failure as e:
                    if how == 'again':
                        raise Failure(str(e))
                    raise Failure('outer says no')
            """,
            "middle": "def middle():\n    return this.inner()\n",
            "inner": "def inner():\n    raise Failure('inner says no')\n",
        },
    )

    def raised(how):
        task = host.task("outer", how)
        outcome = runtime.run(task, host)
        return outcome, [(message, [frame.verb for frame in stack]) for message, stack in task.raised]

    inner = ("inner says no", ["outer", "middle", "inner"])
    # Uncaught propagation records inner's stack once.
    assert raised("through") == (("failed", "inner says no"), [inner])
    # Catching and re-raising the same message keeps inner's original stack.
    assert raised("again") == (("failed", "inner says no"), [inner])
    # Raising a new message records outer's stack after inner's.
    assert raised("other") == (("failed", "outer says no"), [inner, ("outer says no", ["outer"])])
    assert Task(player=2).raised == []  # Empty until an exception ends a frame.


def test_every_exception_that_ends_a_frame_is_kept_with_its_stack_but_a_limits(runtime):
    # Normal catchable exceptions (e.g. ValueError, Failure) are recorded in Task.raised so callers
    # echoing str(e) keep attribution; resource-limit aborts cannot be caught and are not recorded.
    host = FakeHost(
        runtime,
        {
            "outer": """
            def outer(how):
                for word in ('first', 'second'):
                    try:
                        this.inner(word)
                    except ValueError:
                        pass
                    except Failure:
                        pass
                if how == 'spin':
                    this.spin()
                return 'done'
            """,
            "inner": """
            def inner(word):
                if word == 'first':
                    raise ValueError('a value of ' + word)
                raise Failure('no ' + word)
            """,
            "spin": "def spin():\n    while True:\n        pass\n",
        },
    )
    task = host.task("outer", "")
    assert runtime.run(task, host) == ("done", "done")
    kept = [(message, [frame.verb for frame in stack]) for message, stack in task.raised]
    assert kept == [("a value of first", ["outer", "inner"]), ("no second", ["outer", "inner"])]
    runtime.limits = {**runtime.limits, "max_turn_duration_secs": 0.2}
    task = host.task("outer", "spin")
    assert runtime.run(task, host).kind == "error"
    assert [message for message, _stack in task.raised] == ["a value of first", "no second"]


def test_what_a_task_keeps_of_its_exceptions_is_bounded_and_what_it_folds_counts_for_every_line(
    runtime, monkeypatch
):
    # Task.raised holds at most RAISED_MOST messages (<= RAISED_LENGTH chars). Overflowing or oversized
    # exceptions fold their frames into Task.folded (capped at FOLDED_MOST distinct (oid, verb) pairs).
    from moot.runtime import models as runtime_models

    monkeypatch.setattr(runtime_models, "RAISED_MOST", 3)
    monkeypatch.setattr(runtime_models, "RAISED_LENGTH", 20)
    monkeypatch.setattr(runtime_models, "FOLDED_MOST", 4)
    host = FakeHost(
        runtime,
        {
            "outer": """
            def outer(n, words):
                for i in range(n):
                    try:
                        this.inner(words + str(i))
                    except Failure:
                        pass
                return 'done'
            """,
            "inner": "def inner(words):\n    raise Failure(words)\n",
        },
    )
    task = host.task("outer", 5, "no ")
    assert runtime.run(task, host) == ("done", "done")
    assert [message for message, _stack in task.raised] == ["no 2", "no 3", "no 4"]
    assert sorted(task.folded) == [(1, "inner"), (1, "outer")]  # Evicted "no 0" and "no 1" frames.
    assert all(frame.session is None and frame.blob is None for frame in task.folded.values())
    task = host.task("outer", 1, "a message longer than twenty characters ")
    assert runtime.run(task, host) == ("done", "done")
    assert task.raised == [] and sorted(task.folded) == [(1, "inner"), (1, "outer")]
    # Calling inner on distinct objects creates distinct (oid, verb) entries until FOLDED_MOST aborts.
    host.start_verb = lambda task, frame, oid, verb, args, kwargs: host.start(
        task, oid, verb, args, kwargs, caller=frame.this, meta={"depth": frame.meta["depth"] + 1}
    )
    host.verbs["outer"] = textwrap.dedent(
        """
        def outer():
            for i in range(10):
                try:
                    Obj(10 + i).inner('no ' + str(i))
                except Failure:
                    pass
        """
    )
    outcome = runtime.run(host.task("outer"), host)
    assert outcome.kind == "error" and "task limit of 4 verbs that exceptions came through" in outcome.detail


def test_a_task_that_suspends_folds_what_it_keeps_and_saves_it(runtime):
    # On suspend, Task.raised is folded into Task.folded and serialized so attribution survives reload.
    host = FakeHost(
        runtime,
        {
            "outer": """
            def outer():
                try:
                    this.inner()
                except Failure:
                    pass
                suspend(0)
                return 'done'
            """,
            "inner": "def inner():\n    raise Failure('no')\n",
        },
    )
    task = host.task("outer")
    assert runtime.run(task, host) == ("suspended", 0)
    assert task.raised == [] and sorted(task.folded) == [(1, "inner"), (1, "outer")]
    saved = json.loads(json.dumps(task.to_json()))
    assert [(f["this"], f["label"]) for f in saved["folded"]] == [(1, "outer"), (1, "inner")]
    again = Task.from_json(saved)
    assert sorted(again.folded) == [(1, "inner"), (1, "outer")]
    assert again.folded[(1, "inner")].meta == {"depth": 1}
    assert runtime.run(again, host) == ("done", "done")
    assert "folded" not in Task(player=2).to_json()  # Omitted when empty.


def test_inherited_is_handed_to_the_host(runtime):
    host = FakeHost(
        runtime,
        {
            "v": "def v(n):\n    return inherited(n + 1, k='w') + '!'\n",
            "v_parent": "def v_parent(n, k):\n    return k + str(n)\n",
        },
    )
    assert host.run("v", 1) == ("done", "w2!")


def test_suspend_dumps_every_frame_and_resumes_with_meta_intact(runtime):
    host = FakeHost(
        runtime,
        {
            "outer": "def outer():\n    return ['outer', this.inner(5)]\n",
            "inner": """
            def inner(n):
                got = suspend(1.5)
                return [n, got, this.x]
            """,
        },
        props={"x": "after"},
    )
    task = host.task("outer")
    assert runtime.run(task, host) == ("suspended", 1.5)
    assert sessions(task) == [None, None]
    assert all(f.blob for f in task.frames)

    restored = Task.from_json(json.loads(json.dumps(task.to_json())))
    assert [f.meta for f in restored.frames] == [{"depth": 0}, {"depth": 1}]
    assert runtime.run(restored, host) == ("done", ["outer", [5, None, "after"]])
    assert host.calls[-1] == ("_getprop", [1, "x"], {"depth": 1})


def test_a_live_task_cannot_be_serialised(runtime):
    host = FakeHost(runtime, {"v": "def v():\n    return 1\n"})
    task = host.task("v")
    with pytest.raises(ValueError):
        task.to_json()
    runtime.run(task, host)


def test_start_frame_rejects_a_verb_name_that_is_not_an_identifier(runtime):
    host = FakeHost(runtime, {"not a name": "x = 1"})
    with pytest.raises(ValueError):
        host.task("not a name")


DIVE = """
def dive(n):
    return 0 if n == 0 else 1 + this.dive(n - 1)
"""


def test_a_task_holds_two_workers_at_most_however_deep_its_stack():
    # A 10-deep call stack on a 2-worker pool succeeds because each caller holds its worker while its
    # direct callee runs, and parks (dumps) that worker as soon as the callee invokes a deeper verb.
    with make_pool(max_processes=2, checkout_timeout=10) as small_pool:
        recording = RecordingPool(small_pool)
        rt = Runtime(recording)
        host = FakeHost(rt, {"dive": DIVE})
        assert host.run("dive", 10) == ("done", 10)
        assert recording.most_open == 2
        # dive(1) stayed held under dive(0); the 9 deeper callers were parked and reloaded.
        assert rt.stats["held_resumes"] == 1
        assert recording.made("load_snapshot") == ["load_snapshot"] * 9
        assert not any(s.open for s in recording.sessions)


def test_calls_nested_past_max_depth_raise_recursion_error(pool):
    host = FakeHost(Runtime(pool, max_depth=5), {"dive": DIVE})
    kind, text = host.run("dive", 10)
    assert kind == "error"
    assert text.endswith("RecursionError: verb calls nested more than 5 deep")
    assert "[5 nested verb frames, each with this traceback:]" in text
    assert host.run("dive", 4) == ("done", 4)


# -- Generator-backed host calls that run verbs ---------------------------------
# FakeHost has no real world, so these tests attach generator handlers to _move.


def test_a_host_call_can_run_verbs_through_a_generator(runtime):
    held = []

    def run_each(frame, args):
        results = []
        for name in args[0]:
            results.append((yield ("call", 7, name, [len(results)], {"k": "v"})))
            held.append((frame.held, frame.session is not None, frame.blob))
        return results

    host = FakeHost(
        runtime,
        {
            "relay": "def relay(*names):\n    return [_move(list(names)), this.x]\n",
            "first": "def first(n, k):\n    return [this, caller, n, k]\n",
            "second": "def second(n, k):\n    return n * 10\n",
        },
        props={"x": "after"},
        gens={"_move": run_each},
    )
    assert host.run("relay", "first", "second") == (
        "done",
        [[[objref(7), objref(1), 0, "v"], 10], "after"],
    )
    assert [(f.verb, f.meta) for f in host.started] == [
        ("relay", {"depth": 0}),
        ("first", {"depth": 1}),
        ("second", {"depth": 1}),
    ]
    # Caller stayed held in its session without being dumped and resumed directly once.
    assert held == [(True, True, None), (True, True, None)]
    assert runtime.stats["held_resumes"] == 1
    assert all(f.session is None for f in host.started)


def test_a_generator_that_runs_no_verbs_answers_without_parking_the_caller(runtime):
    live = []

    def answer_at_once(frame, args):
        live.append(frame.session is not None and frame.blob is None)
        return args[0] + 1
        yield  # Makes this function a generator without ever yielding.

    host = FakeHost(runtime, {"v": "def v():\n    return _move(41)\n"}, gens={"_move": answer_at_once})
    assert host.run("v") == ("done", 42)
    assert live == [True]


def test_an_error_in_a_verb_a_generator_runs_is_thrown_into_it(runtime):
    errors = []

    def guarded(frame, args):
        out = []
        for name in ["boom", "broken", "missing", "fine"]:
            try:
                out.append((yield ("call", 1, name, [], {})))
            except VerbError as e:
                errors.append(e)
                out.append("raised " + e.exc_type)
            except HostError as e:
                out.append(f"refused: {e.exc_type}: {e.message}")
        return out

    host = FakeHost(
        runtime,
        {
            "v": "def v():\n    return _move()\n",
            "boom": "def boom():\n    return 1 // 0\n",
            "broken": "def broken():\n    return (\n",
            "fine": "def fine():\n    return 'fine'\n",
        },
        gens={"_move": guarded},
    )
    assert host.run("v") == (
        "done",
        [
            "raised ZeroDivisionError",
            "raised SyntaxError",
            "refused: AttributeError: no verb 'missing'",
            "fine",
        ],
    )
    boom, broken = errors
    assert (boom.frame.verb, broken.frame.verb) == ("boom", "broken")  # Originating frames.
    assert (boom.exc_type, boom.message) == ("ZeroDivisionError", "division by zero")
    assert 'File "boom", line 2, in boom' in boom.traceback
    assert boom.traceback.endswith("ZeroDivisionError: division by zero")


def test_what_a_generator_raises_is_raised_in_the_caller(runtime):
    def refuse_or_run(frame, args):
        if args[0] == "refuse":
            raise HostError("ValueError", "refused")
        yield ("call", 1, "boom", [], {})  # Uncaught VerbError propagates to the caller.

    host = FakeHost(
        runtime,
        {
            "v": """
            def v(how):
                try:
                    _move(how)
                except Exception as e:
                    return type(e).__name__ + ': ' + str(e)
            """,
            "bare": "def bare():\n    _move('boom')\n",
            "boom": "def boom():\n    return 1 // 0\n",
        },
        gens={"_move": refuse_or_run},
    )
    assert host.run("v", "refuse") == ("done", "ValueError: refused")
    assert host.run("v", "boom") == ("done", "ZeroDivisionError: division by zero")
    kind, text = host.run("bare")
    assert kind == "error"
    assert 'File "bare", line 2, in bare' in text
    assert 'File "boom"' not in text  # Generator received boom's traceback; caller only sees the exception.
    assert text.endswith("ZeroDivisionError: division by zero")


def test_fail_in_a_verb_a_generator_runs_ends_the_task_and_closes_the_generator(runtime):
    closed = []

    def run_two(frame, args):
        try:
            yield ("call", 1, "veto", [], {})
            yield ("call", 1, "never", [], {})
        finally:
            closed.append(True)

    host = FakeHost(
        runtime,
        {
            "outer": """
            def outer():
                try:
                    _move()
                except BaseException:
                    return 'caught'
            """,
            "veto": "def veto():\n    fail('vetoed')\n",
            "never": "def never():\n    return 1\n",
        },
        gens={"_move": run_two},
    )
    task = host.task("outer")
    assert runtime.run(task, host) == ("failed", "vetoed")
    assert closed == [True]
    assert task.frames == []
    assert [f.verb for f in host.started] == ["outer", "veto"]
    assert all(f.session is None and f.host_call is None for f in host.started)


def test_a_verb_a_generator_runs_cannot_suspend_and_the_task_cannot_be_saved(runtime):
    refused = []

    def run_one(frame, args):
        result = yield ("call", 1, args[0], [], {})
        try:
            task.to_json()
        except ValueError as e:
            refused.append(str(e))
        return result

    host = FakeHost(
        runtime,
        {
            "v": "def v(name):\n    return _move(name)\n",
            "napper": """
            def napper():
                try:
                    suspend(0)
                except RuntimeError as e:
                    return str(e)
            """,
            "deep": "def deep():\n    return this.napper()\n",
        },
        gens={"_move": run_one},
    )
    message = "cannot suspend while v waits on _move(), which is running verbs and cannot be saved"
    for name in ["napper", "deep"]:  # Directly inside the generator's callee or nested beneath it.
        task = host.task("v", name)
        assert runtime.run(task, host) == ("done", message)
    assert refused == ["frame v waits on _move(), which is running verbs"] * 2
    assert [fn for fn, _args, _meta in host.calls] == ["_move", "_suspend"] * 2


def test_a_task_suspends_and_restores_as_usual_once_the_generator_has_answered(runtime):
    def run_one(frame, args):
        return (yield ("call", 1, "inner", [], {}))

    host = FakeHost(
        runtime,
        {
            "outer": "def outer():\n    return ['outer', this.middle()]\n",
            "middle": """
            def middle():
                got = _move()
                suspend(0)
                return [got, _move()]
            """,
            "inner": "def inner():\n    return this.x\n",
        },
        props={"x": "inner"},
        gens={"_move": run_one},
    )
    task = host.task("outer")
    assert runtime.run(task, host) == ("suspended", 0)
    restored = Task.from_json(json.loads(json.dumps(task.to_json())))
    assert [f.verb for f in restored.frames] == ["outer", "middle"]
    assert runtime.run(restored, host) == ("done", ["outer", ["inner", "inner"]])


def test_a_resource_limit_in_a_verb_a_generator_runs_aborts_the_task(pool):
    closed = []

    def guarded(frame, args):
        try:
            yield ("call", 1, "inner", [], {})
        except HostError:
            return "caught"  # Unreachable: resource limits abort the task rather than raising.
        finally:
            closed.append(True)

    host = FakeHost(
        Runtime(pool, limits={"max_turn_duration_secs": 0.3}),
        {"outer": "def outer():\n    return _move()\n", "inner": SPIN},
        gens={"_move": guarded},
    )
    task = host.task("outer")
    kind, text = host.runtime.run(task, host)
    assert kind == "error"
    assert text.startswith("Task aborted in inner (called from outer):\n\n")
    assert "TimeoutError: turn time limit exceeded" in text
    assert closed == [True]
    assert task.frames == []
    assert all(f.session is None for f in host.started)


def test_verbs_a_generator_runs_count_toward_max_depth(pool):
    def run_dive(frame, args):
        try:
            return (yield ("call", 1, "dive", [args[0]], {}))
        except HostError as e:
            return f"{e.exc_type}: {e.message}"

    dive = "def dive(n):\n    return 'bottom' if n == 0 else _move(n - 1)\n"
    host = FakeHost(Runtime(pool, max_depth=3), {"dive": dive}, gens={"_move": run_dive})
    assert host.run("dive", 1) == ("done", "bottom")
    assert host.run("dive", 5) == ("done", "RecursionError: verb calls nested more than 3 deep")


def test_a_generator_that_yields_anything_else_is_a_host_bug(runtime):
    def confused(frame, args):
        yield "run inner, please"

    host = FakeHost(runtime, {"v": "def v():\n    return _move()\n"}, gens={"_move": confused})
    task = host.task("v")
    with pytest.raises(TypeError, match="yielded 'run inner, please'"):
        runtime.run(task, host)
    assert sessions(task) == [None]
    assert task.frames[0].host_call is None
