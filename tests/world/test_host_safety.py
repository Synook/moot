"""Host-function safety checks: argument validation, limits, events, permissions, and stdlib modules."""

import dataclasses
import time

import pytest
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD, add_verb
from world_helpers import attempts, place

from moot.core import build_world, make_player
from moot.gateway import api
from moot.runtime import Runtime, objref
from moot.runtime.prelude import BUILTIN_STUBS, HOST_FUNCTIONS, PRELUDE
from moot.world import DB, Server

# -- wrong types and huge values ------------------------------------------------------


def test_raw_host_calls_with_huge_or_deep_arguments_raise_in_the_verb(server, db):
    # Verify deeply nested values, huge ints, and oversized strings fail safely without crashing the host.
    db.add_prop(CLOCK, "mood", None, owner=ALICE)
    attempts(
        db,
        CLOCK,
        """
        lambda: _getprop(10 ** 5000, 'name'),
        lambda: _notify(10 ** 5000, 'x'),
        lambda: _setprop(this.id, 'mood', Obj(10 ** 5000)),
        lambda: _setprop(this.id, 'mood', _deep(2000)),
        lambda: _emit('purr', {'x': _deep(2000)}),
        lambda: _suspend(10 ** 400),
        lambda: _fork(10 ** 400, this.id, 'attempt', [], {}),
        lambda: _schedule(this.id, 'attempt', 10 ** 400, None),
        lambda: _schedule(this.id, 'attempt', None, '9' * 5000 + ' * * * *'),
        lambda: _getprop(this.id, 'x' * 1000000),
        lambda: _kill_task('x' * 1000000),
        lambda: this('x' * 1000000),
        lambda: _emit('x' * 1000000, {}),
        """,
    )
    db.objects[CLOCK]["verbs"]["attempt"]["code"] += (
        "\ndef _deep(n):\n    v = []\n    for i in range(n):\n        v = [v]\n    return v\n"
    )
    kind, out = server.command(ALICE, CLOCK, "attempt")
    assert kind == "done"
    assert out == [
        "ValueError: an object id fits in 64 bits",
        "ValueError: an object id fits in 64 bits",
        "TypeError: an object id must fit in 64 bits",
        "TypeError: a value nested more than 100 deep cannot leave the sandbox",
        "TypeError: a value nested more than 100 deep cannot leave the sandbox",
        "ValueError: suspend()'s time is too many seconds",
        "ValueError: fork()'s delay is too many seconds",
        "ValueError: a schedule's interval is too many seconds",
        "ValueError: a cron expression is 5008 characters long, and may be 100 at most",
        "ValueError: name is 1000000 characters long, and may be 100 at most",
        "ValueError: task id is 1000000 characters long, and may be 100 at most",
        "ValueError: verb name is 1000000 characters long, and may be 100 at most",
        "ValueError: an event name is 1000000 characters long, and may be 100 at most",
    ]


@pytest.mark.parametrize(
    "value, error",
    [
        ("float('nan')", "ValueError: nan is not a value a property can hold"),
        ("float('inf')", "ValueError: inf is not a value a property can hold"),
        ("2 ** 63", "ValueError: an int a property can hold fits in 64 bits"),
        ("-(2 ** 63) - 1", "ValueError: an int a property can hold fits in 64 bits"),
        ("{'a': [1, float('-inf')]}", "ValueError: -inf is not a value a property can hold"),
        ("'x' * 70000", "ValueError: that value is too large for #5.mood, which holds 65536 characters at"),
        (
            "['x' * 1000] * 70",
            "ValueError: that value is too large for #5.mood, which holds 65536 characters at",
        ),
        ("_deep(150)", "TypeError: a value nested more than 100 deep cannot leave the sandbox"),
    ],
)
def test_a_property_holds_only_a_moo_value_of_bounded_size(server, db, value, error):
    # Reject NaN/Infinity floats and huge integers that would break JSON serialization.
    db.add_prop(CLOCK, "mood", "calm", owner=ALICE)
    source = (
        f"def spoil():\n    this.mood = {value}\n"
        "def _deep(n):\n    v = []\n    for i in range(n):\n        v = [v]\n    return v\n"
    )
    db.add_verb(CLOCK, "spoil", source, owner=ALICE)
    kind, text = server.command(ALICE, CLOCK, "spoil")
    assert kind == "error"
    assert text.split("\n")[-1].startswith(error)
    assert db.get_value(CLOCK, "mood") == "calm"


def test_a_property_holds_a_value_up_to_its_size(server, db):
    db.add_prop(CLOCK, "mood", None, owner=ALICE)
    add_verb(
        db,
        CLOCK,
        """
        def fill():
            deep = []
            for i in range(97):  # in the list below, and that in the call's arguments: 100 deep
                deep = [deep]
            this.mood = ['x' * 60000, 2 ** 63 - 1, -(2 ** 63), 1.5, deep]
        """,
    )
    assert server.command(ALICE, CLOCK, "fill") == ("done", None)
    assert db.get_value(CLOCK, "mood")[1:4] == [2**63 - 1, -(2**63), 1.5]
    server.sizes = dataclasses.replace(server.sizes, max_value=1000)  # override limit via Sizes
    assert server.command(ALICE, CLOCK, "fill")[0] == "error"


def test_what_fork_stores_and_emit_sends_is_bounded(server, db):
    attempts(
        db,
        CLOCK,
        """
        lambda: fork(0, this, 'attempt', 'x' * 70000),
        lambda: fork(0, this, 'attempt', float('nan')),
        lambda: emit('purr', text='x' * 20000),
        lambda: emit('purr', loud=float('nan')),
        lambda: emit('purr', text='x' * 10000),
        """,
    )
    assert server.command(ALICE, CLOCK, "attempt") == (
        "done",
        [
            "ValueError: that value is too large for a fork()'s arguments, which holds 65536 characters "
            "at most",
            "ValueError: nan is not a value a property can hold",
            "ValueError: that value is too large for an event's data, which holds 16384 characters at most",
            "ValueError: nan is not a value a property can hold",
            "ok",
        ],
    )
    assert db.tasks == []


def test_notify_and_fail_texts_are_bounded_and_print_is_cut(server, db):
    attempts(
        db,
        CLOCK,
        """
        lambda: notify(player, 'x' * 4097),
        lambda: fail('x' * 4097),
        lambda: notify(player, 'y' * 4096),
        lambda: print('z' * 5000),
        """,
    )
    assert server.command(ALICE, CLOCK, "attempt") == (
        "done",
        [
            "ValueError: notify() sends at most 4096 characters at once, not 4097",
            "ValueError: fail()'s message is 4097 characters long, and may be 4096 at most",
            "ok",
            "ok",
        ],
    )
    assert server.drain() == [(ALICE, "y" * 4096), (ALICE, "z" * 4096 + " [cut]")]


def test_a_players_output_between_drains_is_capped(server, db):
    # Cap per-task output volume so a noisy verb cannot exhaust host memory.
    server.sizes = dataclasses.replace(server.sizes, max_output=100)
    add_verb(
        db,
        CLOCK,
        "def chatter():\n    for i in range(10):\n        notify(player, str(i) * 30)\n",
    )
    assert server.command(ALICE, CLOCK, "chatter") == ("done", None)
    events = server.drain_events()
    assert [e["text"] for _p, e in events[:3]] == ["0" * 30, "1" * 30, "2" * 30]
    assert [(p, e["type"]) for p, e in events[3:]] == [(ALICE, "system")]
    assert "the rest of it was dropped" in events[3][1]["text"]
    assert server.command(ALICE, CLOCK, "chatter") == ("done", None)  # new task gets fresh budget
    assert len(server.drain()) == 4


def test_an_error_report_too_long_is_cut_in_the_middle(server, db):
    add_verb(db, CLOCK, "def shout():\n    raise ValueError('x' * 100000 + '!')\n")
    kind, text = server.command(ALICE, CLOCK, "shout")
    assert kind == "error" and len(text) > 100000  # full outcome kept; error event capped
    [(_player, event)] = server.drain_events()
    assert len(event["text"]) < server.sizes.max_report + 100
    assert event["text"].startswith("Traceback (most recent call last):")
    assert "characters cut ..." in event["text"]
    assert event["text"].endswith("xx!")


def test_a_command_line_over_the_cap_is_refused(server):
    line = "say " + "x" * 997
    assert server.run_command(ALICE, line) == (
        "failed",
        "That line is too long. The most is 1000 characters.",
    )
    assert server.drain() == [(ALICE, "That line is too long. The most is 1000 characters.")]


# -- invalid, unowned, or non-container targets -------------------------------------------


@pytest.fixture
def core(runtime):
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    return db, Server(db, runtime), alice


def test_nothing_is_moved_into_what_cannot_hold_it(core):
    # Reject moving into objects without a contents list (like SYS) and survive corrupted non-list contents.
    db, server, alice = core
    db.add_verb(
        alice,
        "stash",
        "def stash():\n    thing = create(sys.thing)\n    move(thing, sys)\n",
        owner=alice,
    )
    kind, text = server.command(alice, alice, "stash")
    assert kind == "error"
    assert text.endswith("ValueError: #0 has no contents, so nothing can be moved into it")
    assert "contents" not in db.objects[0]["props"]


def test_a_move_out_of_a_place_whose_contents_are_not_a_list_still_moves(core):
    db, server, alice = core
    room = db.get_value(alice, "location")["__obj__"]
    db.set_value(room, "contents", 5)  # simulate corrupted non-list contents
    db.add_verb(alice, "go", "def go():\n    move(this, this.home)\n", owner=alice)
    assert server.command(alice, alice, "go") == ("done", None)
    assert db.get_value(room, "contents") == []
    assert db.get_value(alice, "location") == db.get_value(alice, "home")


# -- host-call wall-time accounting -----------------------------------------------------


def test_the_time_host_calls_take_counts_toward_the_task_budget(pool, db):
    # Host-call duration must count toward the task wall-time budget so slow host scans cannot starve the
    # world thread. Sleep in children() to make the timing deterministic.
    server = Server(db, Runtime(pool, task_budget_secs=0.25))
    scan = server._calls["_children"]

    def slow_scan(frame, oid):
        time.sleep(0.002)
        return scan(frame, oid)

    server._calls["_children"] = slow_scan
    add_verb(db, CLOCK, "def census():\n    for i in range(500):\n        children(this)\n")
    add_verb(db, CLOCK, "def roll():\n    for i in range(500):\n        valid(this)\n")
    assert server.command(ALICE, CLOCK, "roll") == ("done", None)
    kind, text = server.command(ALICE, CLOCK, "census")
    assert kind == "error"
    assert "TimeoutError: task time budget of 0.25s exceeded" in text


HEARD_MOVE = """
def on_move(event):
    player.tell(this.name + ' heard a move of ' + repr(event.subject))
"""


def test_a_verb_cannot_hand_a_handler_a_move_event_it_made_up(server, db, clock=None):
    # Non-wizard verbs cannot call on_move/before_move directly with forged Event objects.
    add_verb(db, ROOM, HEARD_MOVE, owner=WIZARD)
    add_verb(db, ROOM, "def on_purr(event):\n    player.tell('purr heard')\n", owner=WIZARD)
    add_verb(db, ROOM, "def note(event):\n    player.tell('noted ' + event.name)\n", owner=WIZARD)
    attempts(
        db,
        CLOCK,
        """
        lambda: args[0].on_move(_made_up(args[0])),
        lambda: args[0].on_move(event=_made_up(args[0])),
        lambda: args[0].before_move(_made_up(args[0])),
        lambda: fork(0, args[0], 'on_move', _made_up(args[0])),
        lambda: args[0].on_purr(Event('purr', this, this, {})),
        lambda: args[0].note(_made_up(args[0])),
        """,
    )
    db.objects[CLOCK]["verbs"]["attempt"]["code"] += (
        "\ndef _made_up(room):\n"
        "    return Event('move', Obj(6), Obj(6), {'source': None, 'destination': room})\n"
    )
    refused = "PermissionError: only the server delivers 'move' events to a handler such as on_move"
    assert server.command(ALICE, CLOCK, "attempt", [objref(ROOM)]) == (
        "done",
        [
            refused,
            refused,
            refused.replace("on_move", "before_move"),
            "PermissionError: only the server delivers 'move' events",
            "ok",  # custom events can be passed freely
            "ok",  # non-handler verbs can receive any Event
        ],
    )
    assert server.drain() == [(ALICE, "purr heard"), (ALICE, "noted move")]
    assert db.tasks == []
    # Wizard verbs are allowed to invoke on_move directly.
    add_verb(db, ROOM, "def replay():\n    this.on_move(Event('move', this, this, {}))\n", owner=WIZARD)
    assert server.command(ALICE, ROOM, "replay") == ("done", None)
    assert server.drain() == [(ALICE, "The Lab heard a move of #2")]


def test_a_handler_may_pass_on_the_event_it_is_handling(server, db):
    # Forwarding a genuine host-delivered Event inside a handler is allowed.
    hall = place(db, "Alice's hall", ALICE)
    guard = place(db, "a guard", ALICE)
    hat = place(db, "Bob's hat", BOB, where=ROOM)
    db.add_prop(hall, "guard", objref(guard), owner=ALICE)
    add_verb(
        db,
        hall,
        """
        def before_move(event):
            if event.destination == this:
                this.guard.before_move(event)
        """,
    )
    add_verb(
        db,
        guard,
        """
        def before_move(event):
            if owner(event.subject) != owner(this):
                fail("No hats but Alice's.")
        """,
    )
    add_verb(db, hat, "def wander(where):\n    move(this, where)\n", owner=BOB)
    assert server.command(BOB, hat, "wander", [objref(hall)]) == ("failed", "No hats but Alice's.")
    assert db.get_value(hat, "location") == objref(ROOM)


# -- privilege escalation checks --------------------------------------------------------------


def test_set_task_perms_cannot_climb_back_nor_take_a_callers_permissions(server, db):
    add_verb(
        db,
        ROOM,
        """
        def humble():
            set_task_perms(player)
            try:
                set_task_perms(owner(this))
            except PermissionError as e:
                return [str(e), caller_perms()]
        """,
        owner=WIZARD,
    )
    assert server.command(ALICE, ROOM, "humble") == (
        "done",
        ["#3 may not take the permissions of #1", objref(ALICE)],
    )
    # A non-wizard verb called by a wizard cannot call set_task_perms(caller_perms()) to gain wizard perms.
    add_verb(db, CLOCK, "def climb():\n    set_task_perms(caller_perms())\n    return 'climbed'\n")
    add_verb(db, ROOM, "def ask(clock):\n    return clock.climb()\n", owner=WIZARD)
    kind, text = server.command(ALICE, ROOM, "ask", [objref(CLOCK)])
    assert kind == "error"
    assert text.endswith("PermissionError: #3 may not take the permissions of #1")


def test_inherited_cannot_reach_a_verb_the_caller_may_not_call(server, db):
    add_verb(db, ROOT, "def secret():\n    return 'the secret'\n", owner=WIZARD, perms="")
    add_verb(db, CLOCK, "def secret():\n    return inherited()\n")
    kind, text = server.command(ALICE, CLOCK, "secret")
    assert kind == "error"
    assert text.endswith("PermissionError: #0.secret is not executable by #3")
    db.objects[ROOT]["verbs"]["secret"]["perms"] = "x"
    assert server.command(ALICE, CLOCK, "secret") == ("done", "the secret")


def test_create_and_set_fertile_check_the_object_and_its_owner(server, db):
    attempts(
        db,
        CLOCK,
        """
        lambda: create(Obj(99)),
        lambda: create(sys, owner=Obj(6)),
        lambda: set_fertile(Obj(4), True),
        lambda: set_fertile(Obj(99), True),
        lambda: set_fertile(this, 1),
        lambda: _create(None, None, None),
        """,
    )
    assert server.command(BOB, CLOCK, "attempt") == (
        "done",
        [
            "ValueError: #99 is not a valid object",
            "PermissionError: #3 may not create an object for #6",
            "PermissionError: #3 may not change whether #4 is fertile",
            "ValueError: #99 is not a valid object",
            "TypeError: set_fertile() takes True or False, not int",
            "PermissionError: #3 may not create an object with no parent: only a wizard may",
        ],
    )
    assert ROCK in db.objects and not db.is_fertile(ROCK)


STUBBORN = """
def before_move(event):
    fail('I stay where I am.')
"""


def test_create_with_a_location_makes_it_there_with_no_move(server, db):
    # Set up a prototype that vetoes moves and logs on_create, plus a room that vetoes incoming moves.
    stubborn = db.create(ROOT, owner=ALICE)
    add_verb(db, stubborn, STUBBORN)
    add_verb(
        db,
        stubborn,
        "def on_create(event):\n    player.tell('born in ' + repr(this.location))\n",
    )
    add_verb(db, ROOM, "def before_move(event):\n    fail('Nothing comes in.')\n", owner=WIZARD)
    add_verb(db, ROOM, "def on_move(event):\n    player.tell('something moved')\n", owner=WIZARD)
    add_verb(
        db,
        CLOCK,
        """
        def make(parent):
            made = [create(parent, location=player), create(parent, location=this), create(parent)]
            return [m.location for m in made]
        """,
    )
    first = db.next_id
    assert server.command(ALICE, CLOCK, "make", [objref(stubborn)]) == (
        "done",
        [objref(ALICE), objref(CLOCK), None],
    )
    hands, clock = first, first + 1
    # Creating inside an owned location places the object directly without firing before_move or on_move.
    assert server.drain() == [(ALICE, "born in None")] * 3
    assert db.get_value(ALICE, "contents")[-1] == objref(hands)
    assert db.get_value(CLOCK, "contents") == [objref(clock)]
    # Subsequent explicit move() calls still fire before_move and are refused.
    add_verb(db, CLOCK, "def shift(what):\n    move(what, player)\n")
    assert server.command(ALICE, CLOCK, "shift", [objref(clock)]) == ("failed", "I stay where I am.")


def test_create_in_a_place_not_the_makers_asks_it_first_and_makes_nothing_it_refuses(server, db):
    # Creating an object inside an unowned room asks the room's and contents' before_move first; if refused,
    # on_create never runs and no object is allocated.
    stubborn = db.create(ROOT, owner=ALICE)
    add_verb(db, stubborn, STUBBORN)
    add_verb(
        db,
        stubborn,
        "def on_create(event):\n    player.tell('born in ' + repr(this.location))\n",
    )
    refuse = "def before_move(event):\n    fail('Nothing of yours comes in here.')\n"
    add_verb(db, ROOM, refuse, owner=WIZARD)
    add_verb(db, ROOM, "def on_move(event):\n    player.tell('moved')\n", owner=WIZARD)
    here = "def here(parent):\n    return create(parent, location=player.location)\n"
    add_verb(db, CLOCK, here)
    contents, first, owned = (
        db.get_value(ROOM, "contents"),
        db.next_id,
        server.quota(ALICE)["objects"]["used"],
    )
    refused = ("failed", "Nothing of yours comes in here.")
    assert server.command(ALICE, CLOCK, "here", [objref(stubborn)]) == refused
    # Vetoed creation emits no create event, leaves room contents intact, and leaves next_id unchanged.
    assert server.drain() == [(ALICE, "Nothing of yours comes in here.")]
    assert not db.valid(first) and db.get_value(ROOM, "contents") == contents
    assert server.quota(ALICE)["objects"]["used"] == owned
    # Catching Failure in the calling verb does not bypass the room's creation veto.
    catch = "def caught(parent):\n    try:\n        create(parent, location=player.location)\n"
    catch += "    except Failure as e:\n        return str(e)\n"
    add_verb(db, CLOCK, catch)
    assert server.command(ALICE, CLOCK, "caught", [objref(stubborn)]) == ("done", refused[1])
    assert not db.valid(first + 1) and db.get_value(ROOM, "contents") == contents
    # Objects inside the destination room can also veto creation via before_move.
    add_verb(db, ROOM, "def before_move(event):\n    pass\n", owner=WIZARD)
    guard = "def before_move(event):\n    fail('The rock forbids it.')\n"
    add_verb(db, ROCK, guard, owner=WIZARD)
    assert server.command(ALICE, CLOCK, "here", [objref(stubborn)]) == ("failed", "The rock forbids it.")
    assert server.drain() == [(ALICE, "The rock forbids it.")]
    assert not db.valid(first + 2)
    # Once allowed by the room, creation succeeds without firing move hooks on the new object's prototype.
    db.remove_verb(ROCK, "before_move")
    asked = "def before_move(event):\n    player.tell('asked of ' + repr(event.subject)"
    asked += " + ' from ' + repr(event.source) + ' to ' + repr(event.destination))\n"
    add_verb(db, ROOM, asked, owner=WIZARD)
    made = first + 3
    assert server.command(ALICE, CLOCK, "here", [objref(stubborn)]) == ("done", objref(made))
    assert server.drain() == [(ALICE, f"asked of #{made} from None to #{ROOM}"), (ALICE, "born in None")]
    assert db.get_value(ROOM, "contents") == [*contents, objref(made)]
    assert db.get_value(made, "location") == objref(ROOM) and db.owner(made) == ALICE
    # Creating in an owned location or from a wizard verb skips before_move checks.
    add_verb(db, ROOM, refuse, owner=WIZARD)
    attempts(db, CLOCK, f"lambda: create(Obj({stubborn}), location=player.location),", WIZARD)
    assert server.command(ALICE, CLOCK, "attempt") == ("done", ["ok"])
    assert server.drain() == [(ALICE, "born in None")]


def test_create_with_a_location_is_checked(server, db):
    # Non-wizards may create objects only in their current room, themselves, or objects they own.
    attempts(
        db,
        CLOCK,
        """
        lambda: create(sys, location=Obj(99)),
        lambda: create(sys, location=Obj(6)),
        lambda: create(sys, location=Obj(4)),
        lambda: create(sys, location=7),
        lambda: _create(0, None, 3, 4),
        lambda: create(sys, location=this),
        lambda: _create(0, None),
        lambda: _create(0, None, None),
        """,
    )
    first = db.next_id
    assert server.command(ALICE, CLOCK, "attempt") == (
        "done",
        [
            "ValueError: #99 is not a valid object",
            "PermissionError: #3 may not make an object in #6",  # unowned remote player
            "PermissionError: #3 may not make an object in #4",  # unowned rock in room
            "AttributeError: 'int' object has no attribute 'id'",
            "TypeError: _create() takes 3 arguments (4 given)",
            "ok",
            "TypeError: _create() takes 3 arguments (2 given)",  # raw _create requires 3 args
            "ok",
        ],
    )
    assert db.next_id == first + 2  # failed calls allocated no IDs
    assert db.get_value(CLOCK, "contents") == [objref(first)] and db.get_value(first + 1, "location") is None
    # Wizard verbs can create in any container, except rootless (parent=None) objects with a location.
    attempts(
        db, CLOCK, "lambda: create(sys, location=Obj(6)),\nlambda: create(None, location=Obj(6)),", WIZARD
    )
    assert server.command(ALICE, CLOCK, "attempt") == (
        "done",
        ["ok", "ValueError: an object with no parent has no location: make it with none"],
    )
    assert db.get_value(BOB, "contents") == [objref(first + 2)] and db.next_id == first + 3


# -- sandboxed Python stdlib modules (random, time, datetime, re) ------------------------------------


GONE = ("random", "choice", "shuffle", "now", "ctime", "re_search", "re_match", "re_fullmatch")


GONE += ("re_findall", "re_sub", "re_split", "re_escape")


def test_the_builtins_that_copied_pythons_modules_are_gone_and_calling_one_is_a_name_error(db, runtime):
    # Legacy random/time/regex builtins are removed; calling them without importing stdlib modules raises
    # NameError, and they do not appear in stubs or completions.
    server = Server(db, runtime)
    calls = [f"lambda: {name}(6)" for name in GONE] + ["lambda: _random(6)", "lambda: _time()"]
    calls += ["lambda: _re_match('a', 'a', 'match', False)"]
    attempts(db, CLOCK, ",\n".join(calls) + ",")
    names = [*GONE, "_random", "_time", "_re_match"]
    assert server.command(ALICE, CLOCK, "attempt") == (
        "done",
        [f"NameError: name '{name}' is not defined" for name in names],
    )
    add_verb(db, CLOCK, "def roll():\n    return random(6)\n")
    kind, report = server.command(ALICE, CLOCK, "roll")
    assert kind == "error" and report.endswith("NameError: name 'random' is not defined")
    defined = {line.split("(")[0][4:] for line in PRELUDE.split("\n") if line.startswith("def ")}
    stubbed = {line.split("(")[0][4:] for line in BUILTIN_STUBS.split("\n") if line.startswith("def ")}
    assert not (defined | stubbed | {b["name"] for b in api.builtins()}) & set(GONE)
    assert not {"_random", "_time", "_re_match", "_re_findall", "_re_sub", "_re_split"} & set(HOST_FUNCTIONS)
    assert not hasattr(server, "rng")


MODULES = """
import random
import re
import time
import datetime

def use():
    import json
    out = [1 <= random.randint(1, 6) <= 6, 0 <= random.random() < 1, random.choice('xyz') in 'xyz']
    items = ['a', 'b', 'c', 'd']
    shuffled = random.sample(items, len(items))
    out += [sorted(shuffled) == items, random.shuffle(items) is None, sorted(items) == ['a', 'b', 'c', 'd']]
    out += [abs(time.time() - this.now) < 60, time.ctime(0), time.strftime('%Y', time.gmtime(0))]
    out.append(datetime.datetime.now(datetime.timezone.utc).year >= 2026)
    m = re.search(r'(?P<count>\\d*)d(?P<sides>\\d+)', 'I roll 3d6.')
    out += [m.group(0), m.groups(), m.start(), m.end(), m.groupdict()]
    out += [re.findall(r'(\\w)=(\\d)', 'a=1 b=2'), re.sub(r'(\\w+) (\\w+)', r'\\2 \\1', 'hello world')]
    out += [re.split(r'\\s*,\\s*', 'a , b,c'), re.escape('a.b'), re.fullmatch(r'(a)\\1', 'aa') is not None]
    out += [re.search(r'foo(?=bar)', 'foobar') is not None, json.dumps({'a': 1})]
    try:
        re.search(r'(a|aa)+\\1b', 'a' * 30)
        out.append('it ran on')
    except re.error:
        out.append('re.error')
    return out
"""


def test_pythons_modules_work_in_a_verb_and_a_search_that_backtracks_too_long_stops(db, runtime):
    # Importing random, time, datetime, and re runs inside Monty without host calls; Monty's re supports
    # backreferences/lookahead and stops catastrophic backtracking with re.error.
    server = Server(db, runtime)
    db.add_prop(CLOCK, "now", time.time(), owner=ALICE)
    add_verb(db, CLOCK, MODULES)
    start = time.perf_counter()
    assert server.command(ALICE, CLOCK, "use") == (
        "done",
        [
            *(True,) * 6,
            True,
            "Thu Jan  1 00:00:00 1970",
            "1970",
            True,
            "3d6",
            ["3", "6"],
            7,
            10,
            {"count": "3", "sides": "6"},
            [["a", "1"], ["b", "2"]],
            "world hello",
            ["a", "b", "c"],
            "a\\.b",
            True,
            True,
            '{"a": 1}',
            "re.error",
        ],
    )
    assert time.perf_counter() - start < 1.0  # backtracking aborts quickly (~40 ms)
