"""Tests for world verb calls, inheritance, permissions, errors, ``fail()``, ``create()``, and ``move()``."""

import pytest
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD, add_verb
from world_helpers import lines_for

from moot.runtime import Runtime, no_rewrite, objref
from moot.world import Server, Store, permissions
from moot.world.errors import InvalidValue
from moot.world.server import Quotas

# -- verb calls and inheritance -----------------------------------------------


def test_look_calls_inherited_verbs_through_the_parent_chain(server):
    outcome = server.command(ALICE, ROOM, "look")
    assert outcome == ("done", None)
    assert server.drain() == [
        (ALICE, "The Lab. A workbench, a chalkboard, and the smell of ozone."),
        (ALICE, "You see Wizard here."),
        (ALICE, "You see a grey rock here."),
        (ALICE, "You see a brass clock here."),
    ]


def test_inherited_calls_the_parent_verb_of_the_same_name(server, db):
    fancy = db.create(ROCK, owner=ALICE)
    db.add_prop(fancy, "name", "a fancy rock", owner=ALICE)
    add_verb(
        db,
        fancy,
        """
        def describe():
            return inherited() + ' It glitters.'
        """,
    )
    # Intermediate rock overrides describe and delegates to root.
    add_verb(
        db,
        ROCK,
        """
        def describe():
            return inherited().upper()
        """,
        owner=WIZARD,
    )
    assert server.command(ALICE, fancy, "describe") == (
        "done",
        "A FANCY ROCK. SMOOTH AND UNREMARKABLE. It glitters.",
    )


def test_inherited_passes_arguments_and_keeps_this(server, db):
    add_verb(
        db,
        ROOT,
        """
        def greet(greeting, punct='.'):
            return [this, caller, greeting + punct]
        """,
        owner=WIZARD,
    )
    add_verb(
        db,
        CLOCK,
        """
        def greet(greeting, punct='.'):
            return inherited(greeting.upper(), punct=punct)
        """,
    )
    # Caller remains Alice, who invoked the command.
    assert server.command(ALICE, CLOCK, "greet", ["hi"], kwargs={"punct": "!"}) == (
        "done",
        [objref(CLOCK), objref(ALICE), "HI!"],
    )


def test_inherited_keeps_the_overriding_frames_caller(server, db):
    # inherited() preserves caller across override chains so command guards (caller == player) still pass
    # for user commands and reject programmatic calls; caller_perms() stays the override's permissions.
    add_verb(
        db,
        ROOT,
        """
        def ask():
            return [caller, caller_perms()]
        """,
        owner=WIZARD,
    )
    add_verb(db, ROCK, "def ask():\n    return inherited()\n", owner=WIZARD)  # intermediate override
    fancy = db.create(ROCK, owner=ALICE)
    add_verb(db, fancy, "def ask():\n    return inherited()\n", owner=BOB, perms="rx")
    add_verb(db, CLOCK, "def via(what):\n    return what.ask()\n")
    # Invoked as a command: caller stays ALICE throughout; caller_perms is rock's (WIZARD).
    assert server.command(ALICE, fancy, "ask") == ("done", [objref(ALICE), objref(WIZARD)])
    # Invoked from clock's verb: caller stays CLOCK throughout.
    assert server.command(ALICE, CLOCK, "via", [objref(fancy)]) == ("done", [objref(CLOCK), objref(WIZARD)])
    # As the entry frame, Bob's override passes its own perms (BOB) via inherited().
    db.remove_verb(ROCK, "ask")
    assert server.command(ALICE, fancy, "ask") == ("done", [objref(ALICE), objref(BOB)])


def test_request_perms_are_whoever_called_the_first_override_of_a_chain(server, db):
    # request_perms() propagates the caller of the outermost override through inherited() chains (unlike
    # caller_perms(), which is the immediate override's perms), allowing root setters to check the requester.
    add_verb(
        db,
        ROOT,
        """
        def ask():
            return [caller_perms(), request_perms()]
        """,
        owner=WIZARD,
    )
    add_verb(db, ROCK, "def ask():\n    return inherited()\n", owner=WIZARD)  # intermediate override
    fancy = db.create(ROCK, owner=ALICE)
    add_verb(db, fancy, "def ask():\n    return inherited()\n", owner=BOB, perms="rx")
    add_verb(db, CLOCK, "def via(what):\n    return what.ask()\n")  # Alice-owned caller verb
    # Called from Alice's verb: request_perms() stays ALICE through both overrides.
    assert server.command(ALICE, CLOCK, "via", [objref(fancy)]) == ("done", [objref(WIZARD), objref(ALICE)])
    # Invoked as a command: request_perms() is ALICE; removing rock's override leaves caller_perms BOB.
    assert server.command(ALICE, fancy, "ask") == ("done", [objref(WIZARD), objref(ALICE)])
    db.remove_verb(ROCK, "ask")
    assert server.command(ALICE, fancy, "ask") == ("done", [objref(BOB), objref(ALICE)])
    # Outside inherited(), request_perms() equals caller_perms().
    assert server.command(ALICE, CLOCK, "via", [objref(ROCK)]) == ("done", [objref(ALICE), objref(ALICE)])
    # request_perms() grants no privilege: Bob's verb cannot elevate to Alice's perms.
    add_verb(db, fancy, "def take():\n    set_task_perms(request_perms())\n", owner=BOB, perms="rx")
    kind, detail = server.command(ALICE, fancy, "take")
    assert kind == "error" and detail.endswith(
        f"PermissionError: #{BOB} may not take the permissions of #{ALICE}"
    )


def test_inherited_with_nothing_to_inherit_raises_attribute_error(server, db):
    add_verb(
        db,
        ROOT,
        """
        def lonely():
            try:
                inherited()
            except AttributeError as e:
                return 'caught: ' + str(e)
        """,
        owner=WIZARD,
    )
    assert server.command(ALICE, CLOCK, "lonely") == ("done", "caught: #0.lonely overrides nothing")


def test_verb_receives_positional_and_keyword_arguments(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def greet(greeting, *rest, punct='!', **extra):
            return {'greeting': greeting, 'rest': list(rest), 'punct': punct, 'extra': extra,
                    'this': this, 'player': player, 'caller': caller, 'argstr': argstr, 'verb': verb}
        """,
    )
    outcome = server.command(
        ALICE, CLOCK, "greet", ["hi", 1, 2], kwargs={"punct": "?", "x": 3}, argstr="hi 1 2"
    )
    assert outcome == (
        "done",
        {
            "greeting": "hi",
            "rest": [1, 2],
            "punct": "?",
            "extra": {"x": 3},
            "this": objref(CLOCK),
            "player": objref(ALICE),
            "caller": objref(ALICE),
            "argstr": "hi 1 2",
            "verb": "greet",
        },
    )


def test_verb_call_passes_keyword_arguments_and_sets_caller(server, db):
    add_verb(
        db,
        ROCK,
        """
        def weigh(unit='kg', *, precise=False):
            return [caller, unit, precise, verb]
        """,
        owner=WIZARD,
    )
    add_verb(
        db,
        CLOCK,
        """
        def ask(rock):
            return rock.weigh(precise=True) + rock('weigh', 'lb')
        """,
    )
    assert server.command(ALICE, CLOCK, "ask", [objref(ROCK)]) == (
        "done",
        [objref(CLOCK), "kg", True, "weigh", objref(CLOCK), "lb", False, "weigh"],
    )


def test_a_verb_may_define_helper_functions(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def _double(n):
            return n * 2

        def twice(n):
            return _double(n)
        """,
        name="twice",
    )
    assert server.command(ALICE, CLOCK, "twice", [21]) == ("done", 42)


def test_sys_is_object_zero(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def which():
            return [sys, sys == Obj(0), sys != Obj(0), sys != this, sys.name, valid(sys)]
        """,
    )
    assert server.command(ALICE, CLOCK, "which") == ("done", [objref(ROOT), True, False, True, "root", True])


def test_id_is_the_object_number_whatever_is_stored(server, db):
    # Legacy DB entry where a property shadows the reserved 'id' attribute.
    db.objects[ROCK]["props"]["id"] = {"value": "not a number", "owner": WIZARD, "perms": "r"}
    add_verb(
        db,
        CLOCK,
        """
        def ids(rock):
            try:
                Obj(99).id
            except ValueError as e:
                missing = str(e)
            return [this.id, sys.id, rock.id, rock.id == 4, sys.id == 0, this.id == rock.id,
                    [thing.id for thing in this.location.contents], missing]
        """,
    )
    assert server.command(ALICE, CLOCK, "ids", [objref(ROCK)]) == (
        "done",
        [CLOCK, ROOT, ROCK, True, True, False, [ALICE, WIZARD, ROCK, CLOCK], "#99 is not a valid object"],
    )


def test_id_cannot_be_set_even_by_a_wizard(server, db):
    add_verb(
        db,
        ROCK,
        """
        def renumber():
            try:
                this.id = 5
            except AttributeError as e:
                return [str(e), this.id]
        """,
        owner=WIZARD,
    )
    assert server.command(ALICE, ROCK, "renumber") == (
        "done",
        ["#4.id is the object's number and cannot be set", ROCK],
    )
    assert "id" not in db.objects[ROCK]["props"]


def test_no_property_may_be_called_id(db):
    with pytest.raises(ValueError, match="obj.id is the object's number"):
        db.add_prop(ROCK, "id", 5, owner=WIZARD)
    with pytest.raises(ValueError, match="obj.id is the object's number"):
        db.set_value(ROCK, "id", 5, default_owner=WIZARD)
    assert "id" not in db.objects[ROCK]["props"]


def test_getprop_and_setprop_take_a_computed_property_name(server, db):
    db.add_prop(CLOCK, "mood", "calm", owner=ALICE)
    add_verb(
        db,
        CLOCK,
        """
        def fiddle():
            name = 'mo' + 'od'
            before = getprop(this, name)
            setprop(this, name, 'cheerful')
            try:
                setprop('the clock', name, 'cross')
            except TypeError as e:
                wrong = str(e)
            return [getprop(this, 'na' + 'me'), before, this.mood, getprop(this, 'id'), wrong]
        """,
    )
    assert server.command(ALICE, CLOCK, "fiddle") == (
        "done",
        ["a brass clock", "calm", "cheerful", CLOCK, "setprop() needs an object, not str"],
    )
    assert db.objects[CLOCK]["props"]["mood"]["value"] == "cheerful"


# -- permissions --------------------------------------------------------------


def test_player_verb_cannot_write_a_wizard_property_but_a_wizard_verb_can(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def vandalize(rock):
            try:
                rock.description = 'covered in graffiti'
                player.tell('vandalized!')
            except PermissionError as e:
                player.tell('denied: ' + str(e))
            player.tell('the rock still reads: ' + rock.description)
        """,
    )
    add_verb(
        db,
        CLOCK,
        """
        def use_relabel(rock):
            player.tell('via wizard verb: ' + rock.relabel('polished by a wizard-owned verb'))
        """,
    )

    assert server.command(ALICE, CLOCK, "vandalize", [objref(ROCK)]) == ("done", None)
    assert server.drain() == [
        (ALICE, "denied: #4.description is not writable by #3"),
        (ALICE, "the rock still reads: Smooth and unremarkable."),
    ]

    assert server.command(ALICE, CLOCK, "use_relabel", [objref(ROCK)]) == ("done", None)
    assert server.drain() == [(ALICE, "via wizard verb: polished by a wizard-owned verb")]
    assert db.objects[ROCK]["props"]["description"]["value"] == "polished by a wizard-owned verb"


def test_notify_to_another_player_is_denied_for_a_non_wizard(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def whisper(who):
            try:
                notify(who, 'psst')
            except PermissionError as e:
                player.tell('denied: ' + str(e))
            notify(player, 'to myself')
        """,
    )
    assert server.command(ALICE, CLOCK, "whisper", [objref(WIZARD)]) == ("done", None)
    assert server.drain() == [(ALICE, "denied: #3 may not notify #1"), (ALICE, "to myself")]


def test_private_property_is_readable_by_its_owner_only(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def jot(note):
            mine = player.notes
            mine.append(note)
            player.notes = mine
            player.tell('notes: ' + repr(player.notes))
        """,
    )
    bobs_thing = db.create(ROOT, owner=BOB)
    add_verb(
        db,
        bobs_thing,
        """
        def peek(whom):
            try:
                return whom.notes
            except PermissionError as e:
                return 'denied: ' + str(e)
        """,
        owner=BOB,
    )

    assert server.command(ALICE, CLOCK, "jot", ["buy more ozone"]) == ("done", None)
    assert server.drain() == [(ALICE, "notes: ['buy more ozone']")]
    assert server.command(BOB, bobs_thing, "peek", [objref(ALICE)]) == (
        "done",
        "denied: #3.notes is not readable by #6",
    )
    # Even when invoked by Alice, the verb runs with owner Bob's permissions.
    assert server.command(ALICE, bobs_thing, "peek", [objref(ALICE)]) == (
        "done",
        "denied: #3.notes is not readable by #6",
    )


def test_getprop_and_setprop_are_checked_as_attribute_syntax_is(server, db):
    db.add_prop(BOB, "diary", [], owner=BOB, perms="")
    add_verb(
        db,
        CLOCK,
        """
        def snoop(rock, bob):
            out = []
            for attempt in [lambda: setprop(rock, 'desc' + 'ription', 'covered in graffiti'),
                            lambda: getprop(bob, 'dia' + 'ry')]:
                try:
                    attempt()
                except PermissionError as e:
                    out.append(str(e))
            return out
        """,
    )
    assert server.command(ALICE, CLOCK, "snoop", [objref(ROCK), objref(BOB)]) == (
        "done",
        ["#4.description is not writable by #3", "#6.diary is not readable by #3"],
    )
    assert db.objects[ROCK]["props"]["description"]["value"] == "Smooth and unremarkable."


def test_writing_an_inherited_property_makes_a_local_value_with_the_definitions_owner(server, db):
    add_verb(
        db,
        ROOT,
        """
        def rename(text):
            this.description = text
        """,
        owner=WIZARD,
    )
    assert "description" not in db.objects[CLOCK]["props"]
    assert server.command(ALICE, CLOCK, "rename", ["ticking"]) == ("done", None)
    assert db.objects[CLOCK]["props"]["description"] == {"value": "ticking", "owner": WIZARD, "perms": "r"}
    assert db.objects[ROOT]["props"]["description"]["value"] == "You see nothing special."


def test_a_verb_without_x_can_be_run_only_by_its_owner(server, db):
    add_verb(db, CLOCK, "def secret():\n    return 'ok'\n", perms="")
    add_verb(db, CLOCK, "def call_secret():\n    return this.secret()\n")
    assert server.command(ALICE, CLOCK, "call_secret") == ("done", "ok")
    outcome = server.command(BOB, CLOCK, "secret")
    assert outcome == ("error", "PermissionError: #5.secret is not executable by #6")


def test_print_reaches_the_player_only_when_the_verb_could_notify_them(server, db):
    add_verb(db, CLOCK, "def chatter():\n    print('hello', player)\n    print('a\\nb')\n")
    assert server.command(ALICE, CLOCK, "chatter") == ("done", None)
    assert server.drain() == [(ALICE, "hello #3"), (ALICE, "a"), (ALICE, "b")]
    # When Bob runs Alice's verb, it runs with Alice's perms and cannot notify Bob, so print() goes to
    # Alice instead of spoofing output to Bob.
    assert server.command(BOB, CLOCK, "chatter") == ("done", None)
    assert server.drain() == [(ALICE, "hello #6"), (ALICE, "a"), (ALICE, "b")]


def test_host_functions_check_their_arguments(pool, db):
    # Disable AST rewriting to test raw host calls and Obj methods directly.
    server = Server(db, Runtime(pool, rewrite=no_rewrite))
    add_verb(
        db,
        CLOCK,
        """
        def poke():
            out = []
            for attempt in [lambda: _getprop(5), lambda: _getprop('x', 'name'), lambda: _getprop(5, ['name']),
                            lambda: _getprop(True, 'name'), lambda: Obj(99)._get('name'),
                            lambda: _callverb(5, 'look'), lambda: _getprop(5, name='name'),
                            lambda: _notify(player.id, 7),
                            lambda: suspend('soon'), lambda: suspend(-1), lambda: this._call()]:
                try:
                    attempt()
                    out.append('no error')
                except Exception as e:
                    out.append(type(e).__name__)
            return out
        """,
    )
    assert server.command(ALICE, CLOCK, "poke") == (
        "done",
        [
            "TypeError",
            "TypeError",
            "TypeError",
            "TypeError",
            "ValueError",
            "TypeError",
            "TypeError",
            "TypeError",
            "TypeError",
            "ValueError",
            "TypeError",
        ],
    )


# -- errors -------------------------------------------------------------------


def test_exception_in_a_callee_is_caught_by_the_caller(server, db):
    add_verb(db, CLOCK, "def boom():\n    return 1 // 0\n")
    add_verb(
        db,
        CLOCK,
        """
        def nested_error():
            try:
                this.boom()
            except ZeroDivisionError as e:
                player.tell('caught from a nested verb: ' + str(e))
        """,
    )
    assert server.command(ALICE, CLOCK, "nested_error") == ("done", None)
    assert server.drain() == [(ALICE, "caught from a nested verb: division by zero")]


def test_uncaught_error_is_an_error_outcome_with_the_exception_name(server, db):
    add_verb(db, CLOCK, "def typo():\n    player.tell(this.nonexistent)\n")
    kind, text = server.command(ALICE, CLOCK, "typo")
    assert kind == "error"
    assert "AttributeError: #5 has no property 'nonexistent'" in text
    assert 'File "#5.typo", line 2, in typo' in text
    # Verb owner Alice receives the full traceback.
    assert lines_for(server, ALICE) == text.split("\n")


def test_error_crossing_frames_reports_both_tracebacks(server, db):
    add_verb(db, ROOT, "def boom():\n    return 1 // 0\n", owner=WIZARD)
    add_verb(db, CLOCK, "def outer():\n    return this.boom()\n")
    kind, text = server.command(ALICE, CLOCK, "outer")
    assert kind == "error"
    assert text.index('File "#0.boom", line 2') < text.index('File "#5.outer", line 2')
    assert text.endswith("ZeroDivisionError: division by zero")


def test_a_player_running_someone_elses_failing_verb_sees_only_the_exception(server, db):
    add_verb(db, CLOCK, "def boom():\n    return 1 // 0\n")
    kind, text = server.command(BOB, CLOCK, "boom")
    assert kind == "error"
    out = server.drain()
    assert [line for p, line in out if p == BOB] == ["ZeroDivisionError: division by zero"]
    assert [line for p, line in out if p == ALICE] == text.split("\n")


def test_a_traceback_shows_its_author_only_the_verbs_they_may_read(server, db):
    # When Bob's verb fails inside Alice's unreadable verb, Bob's traceback must redact Alice's source
    # line so private code is not leaked.
    bobs = db.create(ROOT, owner=BOB)
    add_verb(db, bobs, "def boom(text):\n    return 1 // 0\n", owner=BOB)
    add_verb(db, CLOCK, "def outer(bobs):\n    return bobs.boom('the code is 1234')\n")

    def reports(player):
        kind, text = server.command(player, CLOCK, "outer", [objref(bobs)])
        assert kind == "error" and "1234" in text  # internal outcome keeps full traceback
        out = server.drain_events()
        return {p: e["text"] for p, e in out}

    sent = reports(ALICE)
    assert sent[ALICE] == "ZeroDivisionError: division by zero"  # player sees only the final error line
    assert f'File "#{bobs}.boom", line 2, in boom' in sent[BOB]
    assert "1234" not in sent[BOB] and "#5.outer" in sent[BOB]
    assert sent[BOB].endswith(
        "The above exception propagated to the calling verb:\n\n#5.outer, whose source you may not read"
    )
    # Even when Bob is also the player, Alice's unreadable frame remains redacted.
    assert reports(BOB)[BOB] == sent[BOB]
    # Making Alice's verb readable ('r') exposes her frame to Bob; wizards always see full tracebacks.
    db.objects[CLOCK]["verbs"]["outer"]["perms"] = "rx"
    assert "bobs.boom('the code is 1234')" in reports(ALICE)[BOB]
    db.objects[CLOCK]["verbs"]["outer"]["perms"] = "x"
    db.objects[bobs]["verbs"]["boom"]["owner"] = WIZARD
    assert "bobs.boom('the code is 1234')" in reports(ALICE)[WIZARD]


def test_infinite_loop_is_stopped_with_timeout_error(pool, db):
    server = Server(db, Runtime(pool, limits={"max_feed_duration_secs": 0.5}))
    add_verb(db, CLOCK, "def runaway():\n    n = 0\n    while True:\n        n += 1\n")
    kind, text = server.command(ALICE, CLOCK, "runaway")
    assert kind == "error"
    assert "TimeoutError" in text
    # Server remains healthy after an error.
    assert server.command(ALICE, ROOM, "look")[0] == "done"


def test_a_caller_cannot_catch_its_callees_timeout(pool, db):
    server = Server(db, Runtime(pool, limits={"max_feed_duration_secs": 0.3}))
    add_verb(db, CLOCK, "def runaway():\n    while True:\n        pass\n")
    add_verb(
        db,
        CLOCK,
        """
        def guarded():
            try:
                this.runaway()
            except TimeoutError:
                player.tell('caught it')
            player.tell('carried on')
        """,
    )
    kind, text = server.command(ALICE, CLOCK, "guarded")
    assert kind == "error"
    assert text.startswith("Task aborted in #5.runaway (called from #5.guarded):\n\n")
    assert "TimeoutError: feed time limit exceeded" in text
    # Alice receives the resource-limit error; the except block never runs.
    assert lines_for(server, ALICE) == text.split("\n")
    assert db.tasks == []
    assert server.command(ALICE, ROOM, "look")[0] == "done"


def test_unbounded_allocation_is_stopped_with_memory_error(server, db):
    add_verb(db, CLOCK, "def hog():\n    x = []\n    while True:\n        x.append('a' * 10000)\n")
    kind, text = server.command(ALICE, CLOCK, "hog")
    assert kind == "error"
    assert "MemoryError" in text
    assert server.command(ALICE, ROOM, "look")[0] == "done"


def test_command_for_a_missing_verb_is_an_error(server):
    assert server.command(ALICE, CLOCK, "nope") == ("error", "AttributeError: #5 has no verb 'nope'")
    assert server.drain() == [(ALICE, "AttributeError: #5 has no verb 'nope'")]


# -- fail() -------------------------------------------------------------------


def test_fail_ends_the_task_with_only_the_message(server, db):
    add_verb(db, CLOCK, "def refuse():\n    fail('no')\n")
    assert server.command(ALICE, CLOCK, "refuse") == ("failed", "no")
    assert server.drain() == [(ALICE, "no")]


def test_fail_is_a_failure_that_except_failure_catches_and_uncaught_no_owner_gets_a_traceback(server, db):
    add_verb(
        db,
        ROOT,
        """
        def guard():
            fail("You can't do that.")
        """,
        owner=WIZARD,
    )
    add_verb(
        db,
        CLOCK,
        """
        def attempt(how):
            if how == 'failure':
                try:
                    this.guard()
                except Failure as e:
                    player.tell('caught it: ' + str(e))
            elif how == 'exception':
                try:
                    this.guard()
                except Exception:  # a Failure is no Exception, as SystemExit is not
                    player.tell('caught it anyway')
            else:
                this.guard()
            player.tell('carried on')
        """,
    )
    # 'except Failure' catches fail() across verb frames.
    assert server.command(BOB, CLOCK, "attempt", ["failure"]) == ("done", None)
    assert server.drain() == [(BOB, "caught it: You can't do that."), (BOB, "carried on")]
    # 'except Exception' does not catch fail(): the task stops, player sees the message, no traceback.
    for how in ("exception", "nothing"):
        assert server.command(BOB, CLOCK, "attempt", [how]) == ("failed", "You can't do that."), how
        assert server.drain() == [(BOB, "You can't do that.")], how
    assert server.command(ALICE, ROOM, "look")[0] == "done"
    # fail('') vetoes silently without sending text to the player.
    server.drain()
    add_verb(db, CLOCK, "def hush():\n    fail('')\n    player.tell('carried on')\n")
    assert server.command(BOB, CLOCK, "hush") == ("failed", "")
    assert server.drain_events() == []


# -- create() and move() ------------------------------------------------------


def test_create_and_move_update_location_contents_and_ownership(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def make_thing():
            thing = create(parent(this))
            move(thing, player.location)
            player.tell('created ' + repr(thing) + ' owned by ' + repr(caller_perms()))
            return thing
        """,
    )
    kind, ref = server.command(ALICE, CLOCK, "make_thing")
    assert kind == "done"
    thing = ref["__obj__"]
    assert server.drain() == [(ALICE, f"created #{thing} owned by #3")]
    assert db.objects[thing]["owner"] == ALICE  # owned by the verb's owner
    assert db.objects[thing]["parent"] == ROOT
    assert db.get_value(thing, "location") == objref(ROOM)
    assert db.get_value(ROOM, "contents")[-1] == objref(thing)
    # move() preserves property-definition owners so Alice cannot directly overwrite location.
    assert db.objects[thing]["props"]["location"]["owner"] == WIZARD
    assert db.objects[ROOM]["props"]["contents"]["owner"] == WIZARD


def test_parent_and_children_are_builtins(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def family():
            try:
                children(Obj(99))
            except ValueError as e:
                missing = str(e)
            return [parent(this), parent(sys), children(sys), children(this), missing]
        """,
    )
    kid = db.create(CLOCK, owner=ALICE)
    assert server.command(ALICE, CLOCK, "family") == (
        "done",
        [
            objref(ROOT),
            None,
            [objref(o) for o in (WIZARD, ROOM, ALICE, ROCK, CLOCK, BOB)],
            [objref(kid)],
            "#99 is not a valid object",
        ],
    )


def test_is_wizard_answers_from_the_flag(server, db):
    db.add_prop(ALICE, "wizard", True, owner=ALICE)  # plain property does not confer wizard flag
    add_verb(
        db,
        CLOCK,
        """
        def wizards(things):
            try:
                is_wizard(Obj(99))
            except ValueError as e:
                missing = str(e)
            return [is_wizard(thing) for thing in things] + [missing]
        """,
    )
    things = [objref(o) for o in (WIZARD, ALICE, CLOCK)]
    assert server.command(BOB, CLOCK, "wizards", [things]) == (
        "done",
        [True, False, False, "#99 is not a valid object"],
    )


def test_grants_are_the_flag_and_a_list_only_a_wizard_owns(server, db):
    db.add_prop(ALICE, "grants", ["programmer", "admin", "bogus", "wizard"], owner=WIZARD)
    db.add_prop(BOB, "grants", ["admin"], owner=WIZARD, perms="rw")  # world-writable grants are ignored
    db.add_prop(CLOCK, "grants", ["admin"], owner=ALICE)  # non-wizard-owned grants are ignored
    add_verb(
        db,
        CLOCK,
        """
        def held(things):
            try:
                grants(Obj(99))
            except ValueError as e:
                missing = str(e)
            asked = [has_grant(t, 'admin') for t in things] + [has_grant(t, 'wizard') for t in things]
            return [grants(t) for t in things] + [asked, missing]
        """,
    )
    things = [objref(o) for o in (WIZARD, ALICE, BOB, CLOCK, ROCK)]
    assert server.command(BOB, CLOCK, "held", [things]) == (
        "done",
        [
            ["wizard"],  # wizard flag implies all grants
            ["admin", "programmer"],  # preserves order; 'wizard' in grants list is ignored
            [],
            [],
            [],
            [True, True, False, False, False, True, False, False, False, False],
            "#99 is not a valid object",
        ],
    )
    assert permissions.grants(db, ALICE) == ["admin", "programmer"]
    assert permissions.has_grant(db, WIZARD, "programmer") and not permissions.has_grant(db, ALICE, "wizard")


def test_set_wizard_is_a_wizards_verbs_alone_and_the_world_keeps_a_wizard(server, db):
    promote = """
        def promote(who, flag, perms=None):
            if perms is not None:
                set_task_perms(perms)
            try:
                set_wizard(who, flag)
            except Exception as e:
                return type(e).__name__ + ': ' + str(e)
            return is_wizard(who)
        """
    add_verb(db, CLOCK, promote)
    add_verb(db, ROCK, promote, owner=WIZARD)
    assert server.command(ALICE, CLOCK, "promote", [objref(ALICE), True]) == (
        "done",
        f"PermissionError: #{ALICE} may not make or unmake a wizard: only a wizard's verb may",
    )
    assert server.command(ALICE, ROCK, "promote", [objref(ALICE), True]) == ("done", True)
    assert server.command(BOB, ROCK, "promote", [objref(BOB), True, objref(ALICE)]) == ("done", True)
    assert server.command(BOB, ROCK, "promote", [objref(BOB), False, objref(BOB)]) == ("done", False)
    assert server.command(BOB, ROCK, "promote", [objref(ALICE), "yes"])[1] == (
        "TypeError: set_wizard() takes True or False, not str"
    )
    assert server.command(BOB, ROCK, "promote", [objref(WIZARD), False]) == (
        "done",
        f"ValueError: #{WIZARD} owns sys, so it stays a wizard",
    )
    # A wizard verb that dropped permissions cannot promote players.
    assert server.command(BOB, ROCK, "promote", [objref(BOB), True, objref(BOB)])[1].startswith(
        "PermissionError"
    )
    assert server.command(BOB, ROCK, "promote", [objref(ALICE), False]) == ("done", False)
    db.set_owner(ROOT, ROCK)  # sys not wizard-owned; WIZARD is the sole wizard
    assert server.command(BOB, ROCK, "promote", [objref(WIZARD), False]) == (
        "done",
        f"ValueError: #{WIZARD} is the last wizard, and the world needs one",
    )
    assert [oid for oid in db.objects if db.is_wizard(oid)] == [WIZARD]


def test_invite_is_for_an_admins_verb_and_makes_an_invite_in_the_store(db, runtime):
    store = Store(":memory:", clock=lambda: 1000.0)
    store.save_db(db)
    server = Server(db, runtime, store)
    make = """
        def make(uses, days, note, perms=None):
            if perms is not None:
                set_task_perms(perms)
            try:
                return invite(uses, days, note)
            except Exception as e:
                return type(e).__name__ + ': ' + str(e)
        """
    add_verb(db, ROCK, make, owner=WIZARD)
    add_verb(db, CLOCK, make)
    kind, made = server.command(BOB, ROCK, "make", [None, 30, "for the group"])
    assert kind == "done" and set(made) == {"id", "code", "path", "url", "uses_left", "expires_at", "note"}
    assert (made["uses_left"], made["expires_at"], made["note"]) == (
        None,
        1000.0 + 30 * 86400,
        "for the group",
    )
    assert made["path"] == f"/?invite={made['code']}" and made["url"] is None
    [stored] = store.all_invites()
    assert (stored["code"], stored["created_by"]) == (made["code"], WIZARD)
    refused = f"PermissionError: #{ALICE} may not make invites: only a wizard or an admin may"
    assert server.command(ALICE, CLOCK, "make", [1, None, ""]) == ("done", refused)
    assert server.command(ALICE, ROCK, "make", [1, None, "", objref(ALICE)]) == ("done", refused)
    db.add_prop(ALICE, "grants", ["admin"], owner=WIZARD)  # admins can also perform this action
    db.set_meta("public_url", "https://moot.example")
    kind, made = server.command(ALICE, CLOCK, "make", [2, None, ""])
    assert (made["uses_left"], made["expires_at"]) == (2, None)
    assert made["url"] == f"https://moot.example/?invite={made['code']}"
    assert store.all_invites()[0]["created_by"] == ALICE
    for args in ([0, None, ""], [1, 0, ""], [1, None, "x" * 201], ["1", None, ""], [1, "a week", ""]):
        assert server.command(ALICE, CLOCK, "make", args)[1].startswith(("ValueError", "TypeError")), args
    assert len(store.all_invites()) == 2
    keeps_none = Server(db, runtime)  # server without a store has no accounts
    assert keeps_none.command(BOB, ROCK, "make", [1, None, ""]) == (
        "done",
        "ValueError: this world keeps no accounts, so it has no invites to make",
    )
    store.close()


def test_owner_is_a_builtin_anyone_may_ask(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def whose(things):
            try:
                owner(Obj(99))
            except ValueError as e:
                missing = str(e)
            return [owner(thing) for thing in things] + [missing]
        """,
    )
    things = [objref(o) for o in (CLOCK, ROCK, ALICE, ROOT)]
    assert server.command(BOB, CLOCK, "whose", [things]) == (
        "done",
        [objref(ALICE), objref(WIZARD), objref(ALICE), objref(WIZARD), "#99 is not a valid object"],
    )


def test_set_task_perms_runs_the_rest_of_a_verb_with_someone_elses_permissions(server, db):
    add_verb(db, ROOM, "def whose():\n    return caller_perms()\n", owner=WIZARD)
    add_verb(
        db,
        ROOM,
        """
        def humbled(rock):
            set_task_perms(player)
            try:
                rock.description = 'scratched'
            except PermissionError as e:
                return [str(e), this.whose()]
        """,
        owner=WIZARD,
    )
    add_verb(
        db,
        ROOM,
        """
        def outer(rock):
            seen = this.humbled(rock)
            rock.description = 'polished'  # the caller still runs as the wizard
            return seen + [this.whose()]
        """,
        owner=WIZARD,
    )
    # After set_task_perms(ALICE), the wizard verb cannot write ROCK and callees see ALICE.
    assert server.command(ALICE, ROOM, "outer", [objref(ROCK)]) == (
        "done",
        ["#4.description is not writable by #3", objref(ALICE), objref(WIZARD)],
    )
    assert db.get_value(ROCK, "description") == "polished"
    # Non-wizard verbs can only set_task_perms to their own owner.
    add_verb(
        db,
        CLOCK,
        """
        def usurp(who):
            try:
                set_task_perms(who)
            except PermissionError as e:
                return str(e)
            return 'now ' + repr(caller_perms()) + ' calls as ' + repr(who)
        """,
    )
    assert server.command(ALICE, CLOCK, "usurp", [objref(WIZARD)]) == (
        "done",
        "#3 may not take the permissions of #1",
    )
    assert server.command(BOB, CLOCK, "usurp", [objref(BOB)]) == (
        "done",
        "#3 may not take the permissions of #6",
    )
    assert server.command(BOB, CLOCK, "usurp", [objref(ALICE)]) == ("done", "now #6 calls as #3")


def test_a_verb_that_took_a_players_permissions_reports_its_errors_to_its_owner(server, db):
    add_verb(db, ROOM, "def humble():\n    set_task_perms(player)\n    return 1 // 0\n", owner=WIZARD)
    kind, text = server.command(ALICE, ROOM, "humble")
    assert kind == "error"
    lines = text.split("\n")
    assert server.drain() == [
        *((WIZARD, line) for line in lines),
        (ALICE, "ZeroDivisionError: division by zero"),
    ]


def test_created_objects_belong_to_the_creating_verbs_owner(server, db):
    add_verb(db, ROOM, "def conjure():\n    return create(sys)\n", owner=WIZARD)
    kind, ref = server.command(ALICE, ROOM, "conjure")
    assert kind == "done"
    assert db.objects[ref["__obj__"]]["owner"] == WIZARD


MAKE = """
def make(kind, who=None):
    try:
        thing = create(kind, owner=who)
    except Exception as e:
        return type(e).__name__ + ': ' + str(e)
    return [thing, parent(thing), owner(thing)]
"""


def test_create_needs_a_fertile_parent_or_ones_own_or_a_wizard(server, db):
    add_verb(db, CLOCK, MAKE)  # Alice-owned verb
    add_verb(db, ROOM, MAKE, owner=WIZARD)

    def make(player, verb_on, parent, **kwargs):
        kind, result = server.command(
            player, verb_on, "make", [None if parent is None else objref(parent)], kwargs=kwargs
        )
        assert kind == "done"
        if isinstance(result, str):
            return result
        thing, made_from, owned_by = result
        assert made_from == (None if parent is None else objref(parent))
        return owned_by["__obj__"]

    # Fertile root allows any verb to create children owned by the verb's owner.
    assert make(BOB, CLOCK, ROOT) == ALICE
    # Non-fertile clock allows only its owner (Alice) and wizards to create children.
    assert make(BOB, CLOCK, CLOCK) == ALICE
    assert make(ALICE, ROOM, CLOCK) == WIZARD
    # Non-fertile wizard rock blocks Alice's verb while allowing wizard verbs.
    assert (
        make(ALICE, CLOCK, ROCK) == "PermissionError: #3 may not create children of #4, which is not fertile"
    )
    assert make(ALICE, ROOM, ROCK) == WIZARD
    # Only wizard verbs can create parentless root objects (parent=None).
    assert make(ALICE, ROOM, None) == WIZARD
    assert (
        make(ALICE, CLOCK, None)
        == "PermissionError: #3 may not create an object with no parent: only a wizard may"
    )
    assert make(ALICE, CLOCK, 99) == "ValueError: #99 is not a valid object"


def test_create_names_another_owner_only_for_a_wizard(server, db):
    add_verb(db, CLOCK, MAKE)
    add_verb(db, ROOM, MAKE, owner=WIZARD)

    def owner_of(player, verb_on, parent, owner):
        kind, result = server.command(
            player, verb_on, "make", [objref(parent)], kwargs={"who": objref(owner)}
        )
        return result if isinstance(result, str) else result[2]

    assert owner_of(ALICE, CLOCK, ROOT, ALICE) == objref(ALICE)  # Alice creating for herself
    assert owner_of(ALICE, CLOCK, ROOT, BOB) == "PermissionError: #3 may not create an object for #6"
    assert owner_of(BOB, ROOM, ROOT, BOB) == objref(BOB)
    # Fertility is checked against the creator: Wizard can instantiate rock for Alice.
    assert owner_of(BOB, ROOM, ROCK, ALICE) == objref(ALICE)
    assert owner_of(BOB, ROOM, ROOT, 99) == "ValueError: #99 is not a valid object"
    rock_children = db.children(ROCK)
    assert len(rock_children) == 1 and db.owner(rock_children[0]) == ALICE


def test_create_refuses_an_owner_who_owns_as_many_objects_as_the_quota_allows(pool, db):
    server = Server(db, Runtime(pool), quotas=Quotas(max_objects=3))
    add_verb(db, CLOCK, MAKE)  # Alice-owned verb
    add_verb(db, ROOM, MAKE, owner=WIZARD)

    def make(player, verb_on, **kwargs):
        kind, result = server.command(player, verb_on, "make", [objref(ROOT)], kwargs=kwargs)
        assert kind == "done"
        return result if isinstance(result, str) else result[2]["__obj__"]

    # Alice owns clock (her own player object doesn't count), leaving room for 2 more objects.
    assert make(ALICE, CLOCK) == ALICE
    assert make(BOB, ROOM, who=objref(ALICE)) == ALICE
    refused = "PermissionError: #3 already owns 3 objects, and may own at most 3"
    assert make(ALICE, CLOCK) == make(BOB, ROOM, who=objref(ALICE)) == refused
    assert server.quota(ALICE)["objects"] == {"used": 3, "limit": 3}
    # Object quotas apply per owner; wizards have no quota limit.
    assert make(BOB, ROOM, who=objref(BOB)) == BOB
    for _ in range(4):
        assert make(ALICE, ROOM) == WIZARD
    assert server.quota(WIZARD)["objects"] == {"used": 7, "limit": None}  # wizard objects, no quota limit
    # Transferring ownership frees a quota slot.
    mine = [oid for oid in db.objects if db.owner(oid) == ALICE and oid != ALICE]
    db.set_owner(mine[-1], BOB)
    assert make(ALICE, CLOCK) == ALICE


def test_an_owners_own_quota_or_else_the_worlds_default_caps_what_they_own(pool, db):
    server = Server(db, Runtime(pool), quotas=Quotas(max_objects=3))
    assert server.default_quota == 3  # falls back to default quota when unset
    server.set_default_quota(1)
    assert db.meta["default_quota"] == 1 and server.object_limit(ALICE) == 1
    db.add_prop(ALICE, "quota_objects", 4, owner=WIZARD, perms="r")
    assert server.object_limit(ALICE) == 4 and server.object_limit(BOB) == 1
    assert server.quota(ALICE)["objects"] == {"used": 1, "limit": 4}
    db.set_value(ALICE, "quota_objects", None)  # None or invalid quota falls back to default
    assert server.object_limit(ALICE) == 1
    db.set_value(ALICE, "quota_objects", "lots")
    assert server.object_limit(ALICE) == 1 and server.object_limit(WIZARD) is None
    server.set_default_quota(0)
    add_verb(db, CLOCK, MAKE)
    assert server.command(ALICE, CLOCK, "make", [objref(ROOT)]) == (
        "done",
        "PermissionError: #3 may own no objects until a wizard grants them a quota",
    )
    for wrong in (-1, True, 1.5, "2", 10**7):
        with pytest.raises(InvalidValue):
            server.set_default_quota(wrong)


def test_quota_says_how_much_of_each_quota_an_object_has(pool, db):
    server = Server(db, Runtime(pool), quotas=Quotas(max_objects=5, max_tasks=4, max_schedules=2))
    add_verb(db, CLOCK, "def ping():\n    pass\n")
    add_verb(
        db,
        CLOCK,
        """
        def busy():
            fork(10, this, 'ping')
            schedule(this, 'ping', every=60)
        """,
    )
    add_verb(db, CLOCK, "def ask(who):\n    return quota(who)\n")
    assert server.command(ALICE, CLOCK, "busy") == ("done", None)
    assert server.command(BOB, CLOCK, "ask", [objref(ALICE)]) == (
        "done",
        {
            "objects": {"used": 1, "limit": 5},
            "tasks": {"used": 1, "limit": 4},
            "schedules": {"used": 1, "limit": 2},
        },
    )
    wizard = server.command(ALICE, CLOCK, "ask", [objref(WIZARD)])[1]
    assert (wizard["objects"]["limit"], wizard["tasks"]["limit"], wizard["schedules"]["limit"]) == (
        None,
        4,  # wizard tasks are still counted in usage
        None,
    )
    kind, text = server.command(ALICE, CLOCK, "ask", [objref(99)])
    assert (kind, text.split("\n")[-1]) == ("error", "ValueError: #99 is not a valid object")
    # quotas_of() computes the same per-player stats in a single pass for the admin API.
    assert server.quotas_of([ALICE, BOB, WIZARD]) == {o: server.quota(o) for o in (ALICE, BOB, WIZARD)}


def test_commands_lists_the_command_verbs_of_an_object_and_the_docstrings_its_caller_may_read(server, db):
    kick = 'def kick():\n    """Kick it.\n\n    Hard."""\n    pass\n'
    db.add_verb(ROOT, "kick", kick, owner=WIZARD, perms="rx", commands=["kick <this>"])
    secret = 'def kick():\n    """Bob kicks it his way."""\n    pass\n'
    db.add_verb(ROCK, "kick", secret, owner=BOB, perms="x", commands=["kick <this>", "boot <this>"])
    polish = 'def polish():\n    """Polish it."""\n    pass\n'
    db.add_verb(ROCK, "polish", polish, owner=ALICE, perms="x", commands=["polish <this>"])
    add_verb(db, CLOCK, "def ask(what):\n    return commands(what)\n", perms="rx")
    add_verb(db, ROOM, "def ask(what):\n    return commands(what)\n", owner=WIZARD)
    # verbs() returns nearest definitions and patterns, including docstrings only for readable verbs.
    assert server.command(BOB, CLOCK, "ask", [objref(ROCK)]) == (
        "done",
        [
            {"verb": "kick", "definer": objref(ROCK), "patterns": ["kick <this>", "boot <this>"], "doc": ""},
            {"verb": "polish", "definer": objref(ROCK), "patterns": ["polish <this>"], "doc": "Polish it."},
        ],
    )
    assert server.command(ALICE, CLOCK, "ask", [objref(ROOM)]) == (
        "done",
        [{"verb": "kick", "definer": objref(ROOT), "patterns": ["kick <this>"], "doc": "Kick it.\n\nHard."}],
    )
    # Wizard verbs can read all docstrings.
    rock = server.command(ALICE, ROOM, "ask", [objref(ROCK)])[1]
    assert [c["doc"] for c in rock] == ["Bob kicks it his way.", "Polish it."]
    kind, text = server.command(ALICE, CLOCK, "ask", [5])
    assert (kind, text.split("\n")[-1]) == ("error", "TypeError: commands() needs an object, not int")
    add_verb(db, CLOCK, "def odd():\n    return quota(3)\n")
    kind, text = server.command(ALICE, CLOCK, "odd")
    assert text.split("\n")[-1] == "TypeError: quota() needs an object, not int"


def test_fertile_is_anyones_to_read_and_its_owners_to_set(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def breed(thing, flag):
            try:
                set_fertile(thing, flag)
            except Exception as e:
                return type(e).__name__ + ': ' + str(e)
            return fertile(thing)
        """,
    )
    add_verb(db, CLOCK, MAKE)
    bobs_thing = db.create(ROOT, owner=BOB)
    add_verb(db, bobs_thing, MAKE, owner=BOB)
    add_verb(
        db,
        bobs_thing,
        "def fertility(things):\n    return [fertile(t) for t in things]\n",
        owner=BOB,
    )
    things = [objref(o) for o in (ROOT, CLOCK, ROCK)]
    assert server.command(BOB, bobs_thing, "fertility", [things]) == ("done", [True, False, False])
    assert server.command(BOB, bobs_thing, "make", [objref(CLOCK)])[1].startswith("PermissionError")
    assert server.command(ALICE, CLOCK, "breed", [objref(CLOCK), True]) == ("done", True)
    assert server.command(BOB, bobs_thing, "make", [objref(CLOCK)])[1][2] == objref(BOB)  # now Bob succeeds
    assert server.command(ALICE, CLOCK, "breed", [objref(ROCK), True]) == (
        "done",
        "PermissionError: #3 may not change whether #4 is fertile",
    )
    assert server.command(ALICE, CLOCK, "breed", [objref(CLOCK), 1]) == (
        "done",
        "TypeError: set_fertile() takes True or False, not int",
    )
    assert server.command(ALICE, CLOCK, "breed", [objref(CLOCK), False]) == ("done", False)
    assert not db.is_fertile(CLOCK)


def test_move_out_of_one_place_into_another(server, db):
    box = db.create(ROOT, owner=ALICE)
    add_verb(db, CLOCK, "def pack(box):\n    move(this, box)\n    return box.contents\n")
    assert server.command(ALICE, CLOCK, "pack", [objref(box)]) == ("done", [objref(CLOCK)])
    assert objref(CLOCK) not in db.get_value(ROOM, "contents")
    assert db.get_value(CLOCK, "location") == objref(box)


def test_move_is_checked(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def shove(what, where):
            try:
                move(what, where)
                return 'moved'
            except Exception as e:
                return type(e).__name__ + ': ' + str(e)
        """,
    )
    assert server.command(ALICE, CLOCK, "shove", [objref(ROCK), objref(CLOCK)]) == (
        "done",
        "PermissionError: #3 may not move #4",
    )
    box = db.create(ROOT, owner=ALICE)
    assert server.command(ALICE, CLOCK, "shove", [objref(box), objref(CLOCK)]) == ("done", "moved")
    assert server.command(ALICE, CLOCK, "shove", [objref(CLOCK), objref(box)]) == (
        "done",
        f"ValueError: #5 cannot be moved into #{box}, which is inside it",
    )
