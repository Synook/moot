"""Tests for ``suspend()``, output events, run IDs, ``fork()``/``tasks()``/``kill_task()``, and schedules."""

import json

import pytest
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD, Lending, add_verb
from world_helpers import lines_for

from moot.runtime import Runtime, Task, objref
from moot.world import DB, Server, Store
from moot.world.errors import InvalidValue, PermissionDenied
from moot.world.server import Quotas

# -- suspend() ----------------------------------------------------------------


COUNTDOWN = """
def countdown():
    for n in [3, 2, 1]:
        this.tick(n)
    player.tell('liftoff!')
    return 'done counting'
"""


TICK = """
def tick(n):
    player.tell('T-minus ' + str(n))
    suspend(0)   # suspends with two frames on the stack: countdown -> tick
"""


def test_suspended_task_survives_a_save_and_load_into_a_fresh_server(pool, server, db, tmp_path):
    add_verb(db, CLOCK, COUNTDOWN)
    add_verb(db, CLOCK, TICK)
    assert server.command(ALICE, CLOCK, "countdown") == ("suspended", 0.0)
    assert server.drain() == [(ALICE, "T-minus 3")]
    assert len(db.tasks) == 1
    record = db.tasks[0]
    assert [f["verb"] for f in record["frames"]] == ["countdown", "tick"]
    assert record["frames"][1]["meta"] == {"perms": ALICE, "caller_perms": ALICE, "definer": CLOCK}
    assert Task.from_json(json.loads(json.dumps(record))).to_json() == record

    state = tmp_path / "state.json"
    db.save(state)
    heard, outcomes = [], []
    while True:  # reload from disk at every suspend hop
        db = DB.load(state)
        if not db.tasks:
            break
        server = Server(db, Runtime(pool))
        for task, outcome in server.run_pending(now=db.tasks[0]["resume_at"]):
            assert task.player == ALICE
            outcomes.append(outcome)
        heard += lines_for(server, ALICE)
        db.save(state)

    assert heard == ["T-minus 2", "T-minus 1", "liftoff!"]
    assert outcomes == [("suspended", 0.0), ("suspended", 0.0), ("done", "done counting")]


def test_run_pending_leaves_tasks_that_are_not_due(server, db):
    add_verb(db, CLOCK, "def nap():\n    suspend(60)\n    return 'awake'\n")
    clock = [1000.0]
    server.clock = lambda: clock[0]
    assert server.command(ALICE, CLOCK, "nap") == ("suspended", 60.0)
    assert db.tasks[0]["resume_at"] == 1060.0
    assert server.run_pending() == []
    assert len(db.tasks) == 1
    clock[0] = 1060.0
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("done", "awake")
    assert db.tasks == []


# -- output event kinds -------------------------------------------------------


def test_drain_events_marks_how_a_task_failed(server, db):
    add_verb(db, CLOCK, "def boom():\n    player.tell('before')\n    return 1 // 0\n")
    add_verb(db, CLOCK, "def refuse():\n    fail('no')\n")
    kind, text = server.command(ALICE, CLOCK, "boom")
    assert kind == "error"
    # Tracebacks emit as a single error event with object, verb, and line metadata.
    origin = {"object": CLOCK, "verb": "boom", "line": 3}
    events = server.drain_events()
    assert events == [
        (ALICE, {"type": "text", "text": "before", "run": events[0][1]["run"]}),  # text carries run id
        (ALICE, {"type": "error", "text": text, **origin}),  # error events omit run id
    ]
    assert text.endswith("ZeroDivisionError: division by zero")
    assert server.command(ALICE, CLOCK, "refuse") == ("failed", "no")
    assert server.drain_events() == [(ALICE, {"type": "error", "text": "no"})]
    assert server.run_command(ALICE, "zebra")[0] == "failed"
    assert server.drain_events() == [(ALICE, {"type": "error", "text": "I don't understand that."})]


# -- runs: grouping output from one execution into a client block ----------------


def told(server) -> list[tuple[int, int | None, str]]:
    """Drain queued text events as ``(player_id, run_id_or_None, text)`` tuples."""
    return [(p, e.get("run"), e["text"]) for p, e in server.drain_events() if e["type"] == "text"]


def test_what_one_run_tells_anyone_carries_its_id_and_another_task_has_another(server, db):
    # Multiple tells, nested calls, and print() within one task execution share a single run ID.
    add_verb(
        db,
        CLOCK,
        "def chime():\n    player.tell('tick')\n    this.more()\n    print('tock')\n",
    )
    add_verb(db, CLOCK, "def more():\n    player.tell('tick again')\n")
    assert server.command(ALICE, CLOCK, "chime") == ("done", None)
    events = told(server)
    run = events[0][1]
    assert isinstance(run, int) and events == [
        (ALICE, run, "tick"),
        (ALICE, run, "tick again"),
        (ALICE, run, "tock"),
    ]
    # Each task gets its own run ID across all recipients. Alice's verb prints to herself since it
    # cannot notify Bob.
    assert server.command(BOB, CLOCK, "chime") == ("done", None)
    events = told(server)
    again = events[0][1]
    assert again != run and events == [
        (BOB, again, "tick"),
        (BOB, again, "tick again"),
        (ALICE, again, "tock"),
    ]
    # Run IDs come from a monotonic server counter and never collide with task IDs or prior runs.
    assert server.command(ALICE, CLOCK, "chime") == ("done", None)
    assert {r for _, r, _ in told(server)} == {again + 1}


def test_a_task_is_a_new_run_each_time_it_resumes_and_a_fork_is_one_of_its_own(server, db):
    clock = [1000.0]
    server.clock = lambda: clock[0]
    add_verb(
        db,
        CLOCK,
        "def nap():\n    player.tell('yawn')\n    suspend(5)\n    player.tell('awake')\n",
    )
    assert server.command(ALICE, CLOCK, "nap") == ("suspended", 5.0)
    [(_, slept, yawn)] = told(server)
    clock[0] = 1005.0
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("done", None)
    [(_, woke, awake)] = told(server)
    assert (yawn, awake) == ("yawn", "awake") and woke not in (None, slept)
    # Answering an ask() prompt resumes the suspended task under a new run ID.
    add_verb(
        db,
        CLOCK,
        "def quiz():\n"
        "    player.tell('A riddle.')\n"
        "    answer = ask('Your name?')\n"
        "    player.tell('Hello, ' + answer)\n",
    )
    assert server.command(ALICE, CLOCK, "quiz")[0] == "suspended"
    [(_, asked, _)] = told(server)
    assert server.run_command(ALICE, "Arthur") == ("done", None)
    [(_, answered, hello)] = told(server)
    assert hello == "Hello, Arthur" and answered not in (None, asked)
    # Forked tasks run independently with their own run IDs.
    add_verb(db, CLOCK, "def ping():\n    player.tell('ping')\n")
    add_verb(
        db,
        CLOCK,
        "def later():\n    player.tell('soon')\n    fork(0, this, 'ping')\n    player.tell('forked')\n",
    )
    assert server.command(ALICE, CLOCK, "later") == ("done", None)
    events = told(server)
    forker = events[0][1]
    assert events == [(ALICE, forker, "soon"), (ALICE, forker, "forked")]
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("done", None)
    [(_, forked, ping)] = told(server)
    assert ping == "ping" and forked not in (None, forker)


def test_text_sent_outside_any_task_has_no_run(server, db):
    # Server-generated text outside any task (@commands, direct tell) has no run ID.
    assert server.run_command(ALICE, "@commands look")[0] == "done"
    events = [e for _, e in server.drain_events()]
    assert events and all("run" not in e for e in events)
    server.notify_raw(ALICE, "hello")
    server.notify_event(ALICE, {"type": "text", "text": "and this", "run": 3})
    assert server.drain_events() == [
        (ALICE, {"type": "text", "text": "hello"}),
        (ALICE, {"type": "text", "text": "and this"}),  # run id ignored outside an active task
    ]


def test_an_error_event_names_the_verb_and_line_it_came_from(server, db):
    # Error origin points to the failing callee frame (#0.boom, line 3) and its owner.
    add_verb(db, ROOT, "def boom():\n    x = 1\n    return x // 0\n", owner=WIZARD)
    add_verb(db, CLOCK, "def outer():\n    this.boom()\n")
    kind, text = server.command(BOB, CLOCK, "outer")
    assert kind == "error"
    origin = {"object": ROOT, "verb": "boom", "line": 3}
    # Verb owner (Wizard) gets the full traceback; caller (Bob) gets the final error line with origin.
    assert sorted(server.drain_events()) == [
        (WIZARD, {"type": "error", "text": text, **origin}),
        (BOB, {"type": "error", "text": "ZeroDivisionError: division by zero", **origin}),
    ]


def test_an_error_event_from_a_builtin_is_placed_at_the_verbs_call(server, db):
    add_verb(db, CLOCK, "def far():\n    player.tell('a')\n    notify(player, 'x' + 1)\n")
    add_verb(db, CLOCK, "def gone():\n\n    move(this, None)\n    getprop(this, 'nothing')\n")
    server.command(ALICE, CLOCK, "far")
    [(_p, event)] = [(p, e) for p, e in server.drain_events() if e["type"] == "error"]
    assert (event["verb"], event["line"]) == ("far", 3)
    server.command(ALICE, CLOCK, "gone")
    [(_p, event)] = server.drain_events()
    assert (event["object"], event["verb"], event["line"]) == (CLOCK, "gone", 4)


def test_an_error_event_from_source_that_cannot_run_names_its_line(server, db):
    add_verb(db, CLOCK, "def broken():\n    x = (\n", name="broken")
    add_verb(db, CLOCK, "def odd():\n    for this.x in [1]:\n        pass\n", name="odd")
    for verb, line in [("broken", 2), ("odd", 2)]:
        assert server.command(ALICE, CLOCK, verb)[0] == "error"
        [(_p, event)] = server.drain_events()
        assert (event["object"], event["verb"], event["line"]) == (CLOCK, verb, line)


def test_a_verb_that_cannot_start_has_no_origin(server):
    server.command(ALICE, CLOCK, "nope")
    assert server.drain_events() == [
        (ALICE, {"type": "error", "text": "AttributeError: #5 has no verb 'nope'"})
    ]


# -- fork(), tasks(), and kill_task() -----------------------------------------


@pytest.fixture
def clock(server):
    now = [1000.0]
    server.clock = lambda: now[0]
    return now


PING = "def ping():\n    player.tell('ping')\n"


def test_fork_runs_the_verb_later_as_a_call_the_forking_frame_made(server, db, clock):
    add_verb(
        db,
        ROCK,
        """
        def report(word, punct='.'):
            return [player, caller, caller_perms(), word + punct]
        """,
        owner=WIZARD,
    )
    add_verb(db, CLOCK, "def later(rock):\n    return fork(30, rock, 'report', 'hi', punct='!')\n")
    kind, task_id = server.command(BOB, CLOCK, "later", [objref(ROCK)])  # Bob runs Alice's verb
    assert kind == "done" and isinstance(task_id, str)
    [record] = db.tasks
    assert (record["id"], record["resume_at"], record["player"]) == (task_id, 1030.0, BOB)
    assert server.run_pending(now=1029.0) == []
    clock[0] = 1030.0
    [(task, outcome)] = server.run_pending()
    # Rock's verb runs with its owner's perms (Wizard), player Bob, and caller clock (Alice's perms).
    assert task.player == BOB
    assert outcome == ("done", [objref(BOB), objref(CLOCK), objref(ALICE), "hi!"])
    assert db.tasks == []


def test_fork_is_checked_with_the_forking_frames_permissions(server, db, clock):
    add_verb(db, CLOCK, "def secret():\n    player.tell('psst')\n", perms="")
    add_verb(db, CLOCK, "def soon():\n    fork(0, this, 'secret')\n")
    bobs_thing = db.create(ROOT, owner=BOB)
    add_verb(
        db,
        bobs_thing,
        """
        def pry(clock):
            try:
                fork(0, clock, 'secret')
            except PermissionError as e:
                return str(e)
        """,
        owner=BOB,
    )
    # Bob cannot call Alice's private verb directly, but Alice's verb can fork it for him.
    assert server.command(BOB, CLOCK, "secret")[0] == "error"
    assert server.command(BOB, CLOCK, "soon") == ("done", None)
    assert server.command(BOB, bobs_thing, "pry", [objref(CLOCK)]) == (
        "done",
        "#5.secret is not executable by #6",
    )
    server.drain()
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("done", None)
    assert server.drain() == [(BOB, "psst")]
    # Execute permissions are re-checked when a forked task fires; revoked verbs fail and notify both.
    assert server.command(BOB, CLOCK, "soon") == ("done", None)
    db.objects[CLOCK]["verbs"]["secret"]["owner"] = WIZARD  # transfer ownership to revoke execute access
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("error", "PermissionError: #5.secret is not executable by #3")
    assert sorted(server.drain()) == [(ALICE, outcome.detail), (BOB, outcome.detail)]


def test_tasks_lists_the_callers_waiting_tasks_and_kill_task_cancels_one(server, db, clock):
    add_verb(db, CLOCK, PING)
    add_verb(db, CLOCK, "def plan():\n    return [fork(60, this, 'ping'), fork(10, this, 'ping')]\n")
    add_verb(db, CLOCK, "def nap():\n    suspend(30)\n")
    add_verb(db, CLOCK, "def mine():\n    return tasks()\n")
    add_verb(db, CLOCK, "def cancel(task_id):\n    kill_task(task_id)\n")
    add_verb(db, ROOM, "def everyone():\n    return tasks()\n", owner=WIZARD)
    add_verb(db, ROOM, "def cancel_any(task_id):\n    kill_task(task_id)\n", owner=WIZARD)
    bobs_thing = db.create(ROOT, owner=BOB)
    add_verb(db, bobs_thing, "def mine():\n    return tasks()\n", owner=BOB)
    add_verb(
        db,
        bobs_thing,
        """
        def cancel(task_id):
            try:
                kill_task(task_id)
            except Exception as e:
                return type(e).__name__ + ': ' + str(e)
        """,
        owner=BOB,
    )

    _, (later, sooner) = server.command(ALICE, CLOCK, "plan")
    assert server.command(ALICE, CLOCK, "nap") == ("suspended", 30.0)
    _, listed = server.command(ALICE, CLOCK, "mine")
    napping = listed[1]["id"]
    ping = {"kind": "scheduled", "obj": objref(CLOCK), "verb": "ping", "owner": objref(ALICE)}
    assert listed == [
        {**ping, "id": sooner, "resume_at": 1010.0, "player": objref(ALICE)},
        {
            **ping,
            "id": napping,
            "kind": "suspended",
            "verb": "nap",
            "resume_at": 1030.0,
            "player": objref(ALICE),
        },
        {**ping, "id": later, "resume_at": 1060.0, "player": objref(ALICE)},
    ]
    assert server.command(BOB, bobs_thing, "mine") == ("done", [])
    assert server.command(ALICE, ROOM, "everyone") == ("done", listed)  # wizard verb sees all tasks

    assert server.command(BOB, bobs_thing, "cancel", [later]) == (
        "done",
        f"PermissionError: #6 may not kill task {later}, which is #3's",
    )
    assert server.command(BOB, bobs_thing, "cancel", ["no-such-task"]) == (
        "done",
        "ValueError: no task 'no-such-task' is waiting",
    )
    assert server.command(ALICE, CLOCK, "cancel", [later]) == ("done", None)
    assert server.command(BOB, ROOM, "cancel_any", [napping]) == ("done", None)
    assert [t["id"] for t in server.command(ALICE, CLOCK, "mine")[1]] == [sooner]
    server.drain()
    clock[0] = 2000.0
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("done", None)
    assert server.drain() == [(ALICE, "ping")]
    assert db.tasks == []


def test_tasks_and_kill_task_reach_whom_their_caller_oversees(server, db, clock):
    # Alice (admin), Bob (player), and Wizard each have one waiting task.
    db.add_prop(ALICE, "grants", ["admin"], owner=WIZARD)
    later = "def later():\n    return fork(60, this, 'ping')\n"
    seen = "def seen():\n    return [t['id'] for t in tasks()]\n"
    stop = """
        def stop(task_id):
            try:
                kill_task(task_id)
            except Exception as e:
                return type(e).__name__ + ': ' + str(e)
        """
    things = {ALICE: CLOCK, BOB: db.create(ROOT, owner=BOB), WIZARD: db.create(ROOT, owner=WIZARD)}
    for owner, thing in things.items():
        for source in (PING, later, seen, stop):
            add_verb(db, thing, source, owner=owner)
    waiting = {owner: server.command(owner, thing, "later")[1] for owner, thing in things.items()}

    def seen_by(who):
        return set(server.command(who, things[who], "seen")[1])

    def stopped_by(who, whose):
        return server.command(who, things[who], "stop", [waiting[whose]])[1]

    # Wizards see all tasks; players see only their own; admins see non-admin/non-wizard tasks.
    assert seen_by(WIZARD) == set(waiting.values())
    assert seen_by(BOB) == {waiting[BOB]}
    assert seen_by(ALICE) == {waiting[ALICE], waiting[BOB]}
    # Players cannot kill others' tasks; admins cannot kill wizard tasks.
    assert (
        stopped_by(BOB, ALICE)
        == f"PermissionError: #{BOB} may not kill task {waiting[ALICE]}, which is #{ALICE}'s"
    )
    assert stopped_by(ALICE, WIZARD) == (
        f"PermissionError: #{ALICE} may not kill task {waiting[WIZARD]}, which is #{WIZARD}'s"
    )
    # Once Bob becomes an admin, Alice can no longer see or kill his task.
    db.add_prop(BOB, "grants", ["admin"], owner=WIZARD)
    assert seen_by(ALICE) == {waiting[ALICE]}
    assert stopped_by(ALICE, BOB).startswith(f"PermissionError: #{ALICE} may not kill task")
    db.set_value(BOB, "grants", [])
    # After Bob loses admin, Alice can kill his task and Wizard can kill Alice's.
    assert stopped_by(ALICE, BOB) is None
    assert seen_by(BOB) == set()
    assert stopped_by(WIZARD, ALICE) is None
    assert [t["id"] for t in db.tasks] == [waiting[WIZARD]]


def test_a_forked_task_that_suspends_keeps_its_id(server, db, clock):
    add_verb(db, CLOCK, "def slow():\n    suspend(5)\n    player.tell('slow done')\n")
    add_verb(db, CLOCK, "def start():\n    return fork(1, this, 'slow')\n")
    add_verb(db, CLOCK, "def ids():\n    return [t['id'] for t in tasks()]\n")
    _, task_id = server.command(ALICE, CLOCK, "start")
    clock[0] = 1001.0
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("suspended", 5.0)
    [record] = db.tasks
    assert record["id"] == task_id and "frames" in record
    assert server.command(ALICE, CLOCK, "ids") == ("done", [task_id])
    clock[0] = 1006.0
    assert [outcome for _task, outcome in server.run_pending()] == [("done", None)]
    assert server.drain() == [(ALICE, "slow done")]


def test_a_verb_that_forks_itself_runs_once_per_run_pending(server, db, clock):
    db.add_prop(CLOCK, "count", 0, owner=ALICE)
    add_verb(db, CLOCK, "def again():\n    this.count = this.count + 1\n    fork(0, this, 'again')\n")
    assert server.command(ALICE, CLOCK, "again") == ("done", None)
    for expected in (2, 3, 4):
        assert len(server.run_pending()) == 1
        assert db.get_value(CLOCK, "count") == expected
    assert len(db.tasks) == 1


def test_no_task_holds_a_worker_once_it_ends_suspends_or_is_killed(db, pool, check_pool):
    # Workers held by callers during nested calls are always returned to the pool on suspend or exit;
    # suspended tasks retain only serialized snapshots.
    lending = Lending(pool)
    server = Server(db, Runtime(lending, check_pool=check_pool))
    now = [1000.0]
    server.clock = lambda: now[0]
    add_verb(db, CLOCK, "def nap():\n    return this.doze() + 1\n")
    add_verb(db, CLOCK, "def doze():\n    suspend(30)\n    return 41\n")
    add_verb(db, CLOCK, "def oops():\n    return this.broken()\n")
    add_verb(db, CLOCK, "def broken():\n    return 1 // 0\n")
    add_verb(db, CLOCK, "def mine():\n    return tasks()\n")
    add_verb(db, ROOM, "def cancel_any(task_id):\n    kill_task(task_id)\n", owner=WIZARD)
    assert server.command(ALICE, CLOCK, "oops")[0] == "error"
    assert lending.out == 0
    # nap stays suspended beneath doze; both snapshots are saved and workers released.
    assert server.command(ALICE, CLOCK, "nap") == ("suspended", 30.0)
    assert lending.out == 0
    [record] = db.tasks
    assert [f["verb"] for f in record["frames"]] == ["nap", "doze"]
    assert all(f["blob"] for f in record["frames"])
    now[0] = 2000.0
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("done", 42) and lending.out == 0
    # Re-suspend and cancel via wizard kill_task().
    assert server.command(ALICE, CLOCK, "nap") == ("suspended", 30.0)
    _, [waiting] = server.command(ALICE, CLOCK, "mine")
    assert server.command(BOB, ROOM, "cancel_any", [waiting["id"]]) == ("done", None)
    assert db.tasks == [] and lending.out == 0
    assert server.runtime.stats["held_resumes"] > 0


def test_fork_and_kill_task_check_their_arguments(server, db):
    add_verb(db, CLOCK, PING)
    add_verb(
        db,
        CLOCK,
        """
        def bad():
            out = []
            for attempt in [lambda: fork(-1, this, 'ping'), lambda: fork('soon', this, 'ping'),
                            lambda: fork(True, this, 'ping'), lambda: fork(float('inf'), this, 'ping'),
                            lambda: fork(1, 'the clock', 'ping'), lambda: fork(1, this),
                            lambda: fork(1, this, 'nope'), lambda: fork(1, Obj(99), 'ping'),
                            lambda: fork(1, this, 'ping', {1, 2}), lambda: fork(1, this, 5),
                            lambda: kill_task(5), lambda: kill_task('nope')]:
                try:
                    attempt()
                    out.append('no error')
                except Exception as e:
                    out.append(type(e).__name__)
            return out
        """,
    )
    assert server.command(ALICE, CLOCK, "bad") == (
        "done",
        [
            "ValueError",
            "TypeError",
            "TypeError",
            "ValueError",
            "TypeError",
            "TypeError",
            "AttributeError",
            "ValueError",
            "TypeError",
            "TypeError",
            "TypeError",
            "ValueError",
        ],
    )
    assert db.tasks == []


def test_an_owner_may_have_twenty_tasks_waiting(server, db, clock):
    add_verb(db, CLOCK, "def ping():\n    pass\n")
    add_verb(
        db,
        CLOCK,
        """
        def flood():
            made = 0
            try:
                while True:
                    fork(60, this, 'ping')
                    made += 1
            except PermissionError as e:
                return [made, str(e)]
        """,
    )
    add_verb(
        db,
        CLOCK,
        """
        def nap():
            try:
                suspend(1)
            except PermissionError as e:
                return str(e)
        """,
    )
    full = "#3 already has 20 tasks waiting, the most allowed"
    assert server.command(ALICE, CLOCK, "flood") == ("done", [20, full])  # 21st waiting task is rejected
    assert server.command(ALICE, CLOCK, "nap") == ("done", full)  # suspend() also counts toward the limit
    # Task quota applies to the verb owner (Alice), so Bob's own verbs can still fork.
    assert server.command(BOB, CLOCK, "flood") == ("done", [0, full])
    bobs_thing = db.create(ROOT, owner=BOB)
    add_verb(db, bobs_thing, "def ping():\n    pass\n", owner=BOB)
    add_verb(db, bobs_thing, "def one():\n    return fork(1, this, 'ping')\n", owner=BOB)
    assert server.command(BOB, bobs_thing, "one")[0] == "done"
    # Completed tasks free quota slots.
    clock[0] = 1060.0
    assert len(server.run_pending()) == 21
    assert server.command(ALICE, CLOCK, "flood") == ("done", [20, full])


def test_the_task_quota_is_the_servers_to_set(pool, db):
    server = Server(db, Runtime(pool), quotas=Quotas(max_tasks=2))
    add_verb(db, CLOCK, "def ping():\n    pass\n")
    add_verb(db, CLOCK, "def two():\n    fork(1, this, 'ping')\n    fork(1, this, 'ping')\n")
    assert server.command(ALICE, CLOCK, "two") == ("done", None)
    kind, text = server.command(ALICE, CLOCK, "two")
    assert (kind, text.split("\n")[-1]) == (
        "error",
        "PermissionError: #3 already has 2 tasks waiting, the most allowed",
    )


# -- schedule() and unschedule() ----------------------------------------------


PLAN = """
def plan(verb='tick', every=None, cron=None):
    try:
        return schedule(this, verb, every=every, cron=cron)
    except Exception as e:
        return type(e).__name__ + ': ' + str(e)
"""


def test_schedule_registers_a_verb_its_caller_owns(server, db, clock):
    add_verb(db, CLOCK, "def tick():\n    pass\n")
    add_verb(db, CLOCK, PLAN)
    assert server.command(ALICE, CLOCK, "plan", kwargs={"every": 60}) == ("done", 1060.0)
    assert server.schedules == {
        (CLOCK, "tick"): {
            "obj": CLOCK,
            "verb": "tick",
            "owner": ALICE,
            "interval_secs": 60.0,
            "cron": None,
            "next_run": 1060.0,
            "enabled": True,
            "failures": 0,
        }
    }
    # Re-scheduling replaces the existing entry. Epoch 1000 is 00:16:40 UTC; next */5 is 00:20.
    assert server.command(ALICE, CLOCK, "plan", kwargs={"cron": "*/5 * * * *"}) == ("done", 1200.0)
    [record] = server.schedules.values()
    assert (record["interval_secs"], record["cron"], record["next_run"]) == (None, "*/5 * * * *", 1200.0)


def test_schedule_refuses_a_non_owner_a_short_interval_and_a_bad_spec(server, db, clock):
    add_verb(db, CLOCK, "def tick():\n    pass\n")
    add_verb(db, CLOCK, PLAN)
    bobs_thing = db.create(ROOT, owner=BOB)
    add_verb(db, bobs_thing, "def plan(clock):\n    schedule(clock, 'tick', every=60)\n", owner=BOB)
    add_verb(db, ROOM, PLAN.replace("schedule(this,", "schedule(Obj(5),"), owner=WIZARD)

    kind, text = server.command(BOB, bobs_thing, "plan", [objref(CLOCK)])
    assert (kind, text.split("\n")[-1]) == (
        "error",
        "PermissionError: #6 owns neither #5.tick nor #5, so may not schedule it",
    )
    both = "TypeError: schedule() takes every= or cron=, and not both"
    refused = [
        ({"every": 5}, "ValueError: a schedule runs at least 10s apart, not 5s"),
        ({"every": 0.5}, "ValueError: a schedule runs at least 10s apart, not 0.5s"),
        ({"every": 0}, "ValueError: a schedule's interval cannot be 0 seconds"),
        ({"every": -1}, "ValueError: a schedule's interval cannot be -1 seconds"),
        ({"every": "10"}, "TypeError: a schedule's interval must be a number of seconds, not str"),
        ({}, both),
        ({"every": 60, "cron": "* * * * *"}, both),
        ({"cron": "hourly"}, "ValueError: 'hourly' has 1 fields, not five: minute hour day month weekday"),
        ({"cron": 5}, "TypeError: a cron expression must be a str, not int"),
        ({"verb": "tock", "every": 60}, "AttributeError: #5 has no verb 'tock'"),
    ]
    for kwargs, message in refused:
        assert server.command(ALICE, CLOCK, "plan", kwargs=kwargs) == ("done", message)
    assert server.schedules == {}
    # Non-wizard cron expressions are allowed at 1-minute intervals (> 10s); wizards can go faster.
    assert server.command(ALICE, CLOCK, "plan", kwargs={"cron": "* * * * *"}) == ("done", 1020.0)
    assert server.command(BOB, ROOM, "plan", kwargs={"every": 1}) == ("done", 1001.0)
    assert server.schedules[(CLOCK, "tick")]["owner"] == WIZARD  # wizard schedule replaces Alice's


def test_an_owner_may_have_ten_schedules_but_a_wizard_more(server, db):
    for i in range(12):
        add_verb(db, CLOCK, f"def tick{i}():\n    pass\n")
    add_verb(
        db,
        CLOCK,
        """
        def plan_all():
            out = []
            for i in range(11):
                try:
                    schedule(this, 'tick' + str(i), every=60)
                    out.append('ok')
                except PermissionError as e:
                    out.append(str(e))
            schedule(this, 'tick0', every=120)  # replacing one makes no new one
            return out
        """,
    )
    add_verb(db, ROOM, "def more(clock):\n    schedule(clock, 'tick11', every=60)\n", owner=WIZARD)
    assert server.command(ALICE, CLOCK, "plan_all") == (
        "done",
        ["ok"] * 10 + ["#3 already has 10 schedules, the most allowed"],
    )
    assert server.command(ALICE, ROOM, "more", [objref(CLOCK)]) == ("done", None)
    assert len(server.schedules) == 11


def test_an_owners_own_quota_of_schedules_or_else_the_worlds_default_caps_their_schedules(server, db):
    for i in range(4):
        add_verb(db, CLOCK, f"def tick{i}():\n    pass\n")
    plan = """
        def plan(n):
            try:
                schedule(this, 'tick' + str(n), every=60)
                return 'ok'
            except PermissionError as e:
                return str(e)
    """
    add_verb(db, CLOCK, plan)
    assert server.default_schedules == 10  # falls back to default quota when unset
    server.set_default_schedules(2)
    assert db.meta["default_schedules"] == 2
    assert (server.schedule_limit(ALICE), server.schedule_limit(WIZARD)) == (2, None)
    assert [server.command(ALICE, CLOCK, "plan", [n])[1] for n in range(3)] == [
        "ok",
        "ok",
        "#3 already has 2 schedules, the most allowed",
    ]
    assert server.command(ALICE, CLOCK, "plan", [0])[1] == "ok"  # replacing an existing schedule stays ok
    db.add_prop(ALICE, "quota_schedules", 3, owner=WIZARD, perms="r")  # custom per-player schedule quota
    assert server.quota(ALICE)["schedules"] == {"used": 2, "limit": 3}
    assert server.command(ALICE, CLOCK, "plan", [2])[1] == "ok"
    db.set_value(ALICE, "quota_schedules", 1)  # lowering quota keeps existing schedules, blocks new ones
    assert (
        server.command(ALICE, CLOCK, "plan", [3])[1] == "#3 already has 3 schedules, and may have at most 1"
    )
    assert len(server.schedules) == 3
    db.set_value(ALICE, "quota_schedules", "lots")  # invalid quota value falls back to default
    assert server.schedule_limit(ALICE) == 2
    db.set_value(ALICE, "quota_schedules", 0)
    assert server.command(ALICE, CLOCK, "plan", [3])[1] == (
        "#3 may have no schedules until a wizard grants them a quota"
    )
    for wrong in (-1, True, 1.5, "2", 10**7, None):
        with pytest.raises(InvalidValue):
            server.set_default_schedules(wrong)


def test_recycling_an_object_ends_its_schedules_and_they_run_no_more(db, runtime):
    # Recycling an object from a verb (including from its own scheduled run) automatically deletes its
    # schedules from both memory and the store.
    store = Store(":memory:", clock=lambda: 1000.0)
    store.save_db(db)
    now = [1000.0]
    server = Server(db, runtime, store, clock=lambda: now[0])
    monster = db.create(ROOT, owner=ALICE)
    add_verb(db, monster, "def fight_back():\n    player.tell('Grr.')\n")
    add_verb(db, monster, "def fade():\n    recycle(this)\n")
    goblin, ghost = db.create(monster, owner=ALICE), db.create(monster, owner=ALICE)
    add_verb(db, CLOCK, "def unleash(what, verb):\n    return schedule(what, verb, every=10)\n")
    add_verb(db, CLOCK, "def slay(what):\n    recycle(what)\n")
    assert server.command(ALICE, CLOCK, "unleash", [objref(goblin), "fight_back"]) == ("done", 1010.0)
    assert server.command(ALICE, CLOCK, "unleash", [objref(ghost), "fade"]) == ("done", 1010.0)
    assert (
        set(server.schedules) == {(goblin, "fight_back"), (ghost, "fade")} and len(store.all_schedules()) == 2
    )
    now[0] = 1010.0
    assert [outcome for _, outcome in server.run_schedules()] == [("done", None), ("done", None)]
    assert server.drain() == [(ALICE, "Grr.")]
    assert not db.valid(ghost) and set(server.schedules) == {(goblin, "fight_back")}  # faded and removed
    assert server.command(ALICE, CLOCK, "slay", [objref(goblin)]) == ("done", None)
    assert not db.valid(goblin) and server.schedules == {} and store.all_schedules() == []
    assert server.quota(ALICE)["schedules"]["used"] == 0
    now[0] = 1100.0
    assert server.run_schedules() == [] and server.drain() == []


def test_unschedule_is_for_the_schedules_or_the_verbs_owner(server, db):
    add_verb(db, CLOCK, "def tick():\n    pass\n")
    add_verb(db, CLOCK, "def plan():\n    schedule(this, 'tick', every=60)\n")
    add_verb(db, CLOCK, "def stop():\n    return unschedule(this, 'tick')\n")
    add_verb(db, ROOM, "def plan(clock):\n    schedule(clock, 'tick', every=60)\n", owner=WIZARD)
    bobs_thing = db.create(ROOT, owner=BOB)
    add_verb(db, bobs_thing, "def stop(clock):\n    return unschedule(clock, 'tick')\n", owner=BOB)

    assert server.command(ALICE, CLOCK, "stop") == ("done", False)  # no matching schedule to remove
    assert server.command(ALICE, CLOCK, "plan") == ("done", None)
    kind, text = server.command(BOB, bobs_thing, "stop", [objref(CLOCK)])
    assert (kind, text.split("\n")[-1]) == (
        "error",
        "PermissionError: #6 may not unschedule #5.tick, which #3 scheduled",
    )
    assert server.command(ALICE, CLOCK, "stop") == ("done", True)
    assert server.schedules == {}
    # Alice owns the verb so she can unschedule a wizard's schedule on it.
    assert server.command(BOB, ROOM, "plan", [objref(CLOCK)]) == ("done", None)
    assert server.command(ALICE, CLOCK, "stop") == ("done", True)


# -- scheduling inherited verbs on controlled objects ------------------------------------------------

# Inherited wander verb counting steps on an Alice-owned property (requires Alice's perms).
WANDER = """
def wander():
    this.steps = this.steps + 1
    player.tell(repr([this, player, caller, caller_perms()]))
"""


# Bob's helper verb that schedules a verb on a target object.
PLAN_ON = """
def plan_on(what, verb='wander'):
    try:
        return schedule(what, verb, every=60)
    except PermissionError as e:
        return str(e)
"""


@pytest.fixture
def wanderers(db):
    """Create Alice's wanderer prototype (executable ``wander``, private ``hide``), Bob's and Alice's
    instances, and Bob's scheduling helper."""
    proto = db.create(ROOT, owner=ALICE)
    db.add_prop(proto, "steps", 0, owner=ALICE, perms="r")
    add_verb(db, proto, WANDER, perms="rx")
    add_verb(db, proto, "def hide():\n    pass\n", perms="r")
    bobs, alices = db.create(proto, owner=BOB), db.create(proto, owner=ALICE)
    add_verb(db, ROCK, PLAN_ON, owner=BOB)
    add_verb(db, CLOCK, PLAN_ON)
    return proto, bobs, alices


def test_a_thing_inherits_a_verb_its_owner_may_schedule_on_it_which_runs_as_the_verbs_owner(
    server, db, clock, wanderers
):
    # Bob schedules inherited wander on his own instance: it runs with verb owner Alice's perms,
    # player/caller Bob, and counts against Bob's schedule quota.
    proto, bobs, _alices = wanderers
    assert server.command(BOB, ROCK, "plan_on", [objref(bobs)]) == ("done", 1060.0)
    assert server.schedules[(bobs, "wander")]["owner"] == BOB
    assert server.quota(BOB)["schedules"]["used"] == 1 and server.quota(ALICE)["schedules"]["used"] == 0
    assert server.schedule_view(BOB, bobs, "wander")["every"] == 60
    clock[0] = 1060.0
    assert [outcome for _task, outcome in server.run_schedules()] == [("done", None)]
    assert server.drain() == [(BOB, f"[#{bobs}, #{BOB}, #{BOB}, #{BOB}]")]
    assert db.get_value(bobs, "steps") == 1 and db.get_value(proto, "steps") == 0


def test_whoever_controls_neither_the_verb_nor_the_thing_may_not_schedule_it_nor_a_verb_with_no_x(
    server, db, clock, wanderers
):
    proto, bobs, alices = wanderers
    # Bob cannot schedule the verb on objects he does not own.
    for what in (alices, proto):
        assert server.command(BOB, ROCK, "plan_on", [objref(what)]) == (
            "done",
            f"#{BOB} owns neither #{proto}.wander nor #{what}, so may not schedule it",
        )
        with pytest.raises(PermissionDenied):
            server.schedule_view(BOB, what, "wander")
    # Bob cannot schedule an inherited non-executable verb even on his own object.
    assert server.command(BOB, ROCK, "plan_on", [objref(bobs), "hide"]) == (
        "done",
        f"#{proto}.hide is not executable by #{BOB}, so #{BOB} may not schedule it",
    )
    with pytest.raises(PermissionDenied):
        server.schedule_view(BOB, bobs, "hide")
    assert server.schedules == {}


def test_a_schedule_of_a_verb_that_loses_its_x_fails_and_pauses_after_three_runs(
    server, db, clock, wanderers
):
    proto, bobs, _alices = wanderers
    assert server.command(BOB, ROCK, "plan_on", [objref(bobs)]) == ("done", 1060.0)
    db.objects[proto]["verbs"]["wander"]["perms"] = "r"  # revoke x perm; checked again at next run
    refused = f"PermissionError: #{proto}.wander is not executable by #{BOB}, so #{BOB} may not run it"
    refused += " on a schedule"
    for n in range(1, 4):
        clock[0] = 1000.0 + 60 * n
        [(_task, (kind, detail))] = server.run_schedules()
        assert (kind, detail) == ("error", refused)
    assert server.schedules[(bobs, "wander")]["enabled"] is False
    told = [text for who, text in server.drain() if who == BOB]
    assert told == [refused] * 3 + [
        f"#{bobs}.wander failed 3 times in a row, so its schedule is paused. Schedule it again to resume it."
    ]
    assert db.get_value(bobs, "steps") == 0
    clock[0] = 1300.0
    assert server.run_schedules() == []  # paused after permission failure
    # On login, Bob is notified how many of his schedules are paused; Alice (with none paused) hears
    # nothing.
    server.welcome(BOB)
    server.welcome(ALICE)
    assert [(e["type"], e["text"]) for who, e in server.drain_events() if who == BOB][-1:] == [
        ("system", "1 of your schedules is paused. Resume it in the Tasks pane.")
    ]
    server.schedules[(bobs, "hide")] = {**server.schedules[(bobs, "wander")], "verb": "hide"}  # second verb
    server.welcome(BOB)
    assert server.drain()[-1] == (BOB, "2 of your schedules are paused. Resume them in the Tasks pane.")
    del server.schedules[(bobs, "hide")]
    server.welcome(ALICE)
    assert server.drain() == []
    # As schedule owner, Bob can still inspect and remove it even if he can no longer schedule it.
    assert server.schedule_view(BOB, bobs, "wander")["enabled"] is False
    assert server.command(BOB, ROCK, "plan_on", [objref(bobs)])[1].endswith("so #6 may not schedule it")
    assert server.unschedule(BOB, bobs, "wander") is True


def test_the_verbs_owner_and_a_wizard_schedule_it_anywhere_and_only_they_or_its_owner_unschedule_it(
    server, db, clock, wanderers
):
    # Verb owner Alice can still schedule her verb on Bob's instance (Bob can view it, not remove it);
    # wizards can schedule anywhere.
    proto, bobs, alices = wanderers
    assert server.command(ALICE, CLOCK, "plan_on", [objref(bobs)]) == ("done", 1060.0)
    assert server.schedules[(bobs, "wander")]["owner"] == ALICE
    assert server.schedule_view(BOB, bobs, "wander")["every"] == 60
    with pytest.raises(PermissionDenied, match=f"#{BOB} may not unschedule #{bobs}.wander, which #{ALICE}"):
        server.unschedule(BOB, bobs, "wander")
    assert server.command(ALICE, CLOCK, "plan_on", [objref(proto)]) == ("done", 1060.0)
    assert server.command(ALICE, CLOCK, "plan_on", [objref(proto), "hide"]) == (
        "done",
        1060.0,
    )  # verb owner can schedule even without x perm
    assert server.schedule(WIZARD, alices, "hide", every=60) == 1060.0
    assert server.unschedule(ALICE, bobs, "wander") is True
