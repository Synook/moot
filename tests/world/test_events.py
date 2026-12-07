"""End-to-end event bus tests via ``Server.command``: delivery, vetoes, errors, subscriptions, and nesting."""

import dataclasses
import json

import pytest
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD, add_verb

from moot.runtime import Runtime, Task, objref
from moot.world import DB, Server


def lines_for(server, who):
    return [line for p, line in server.drain() if p == who]


def thing(db, name, owner, where=None, before=None):
    """Create a root child owned by ``owner``, placed in ``where`` (optionally before ``before``)."""
    oid = db.create(ROOT, owner=owner)
    db.add_prop(oid, "name", name, owner=owner)
    if where is not None:
        db.objects[oid]["props"]["location"] = {"value": objref(where), "owner": WIZARD, "perms": "r"}
        contents = list(db.get_value(where, "contents"))
        contents.insert(len(contents) if before is None else contents.index(objref(before)), objref(oid))
        db.set_value(where, "contents", contents)
    return oid


@pytest.fixture
def hall(db):
    return thing(db, "The Hall", WIZARD)


PURR = """
def purr():
    emit('purr', cat=this)
    player.tell('purred')
"""

HEARD = """
def on_purr(event):
    player.tell(this.name + ' heard ' + event.name)
"""

WANDER = """
def wander(where):
    move(this, where)
    player.tell('moved')
"""


# -- delivery -------------------------------------------------------------------


def test_the_subject_hears_first_then_its_location_then_the_others_there(server, db):
    add_verb(db, CLOCK, PURR)
    for oid in (ROCK, ALICE, ROOM, CLOCK):  # add handlers out of room order
        add_verb(db, oid, HEARD, owner=WIZARD)
    # An object both in the room and subscribed receives the event only once, in room order.
    db.add_prop(ROCK, "subscriptions", ["purr"], owner=WIZARD)
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    assert lines_for(server, ALICE) == [
        "a brass clock heard purr",
        "The Lab heard purr",
        "Alice heard purr",  # room contents order: Alice, Wizard (no handler), ROCK
        "a grey rock heard purr",
        "purred",
    ]


def test_a_verbs_event_reaches_a_sibling_with_its_objects_as_obj(server, db):
    add_verb(db, CLOCK, PURR)
    add_verb(
        db,
        ROCK,
        """
        def on_purr(event):
            player.tell(repr([isinstance(event.cat, Obj), event.cat.name, event.cat == event.actor,
                              event.subject, caller, player, event.data, event]))
        """,
        owner=WIZARD,
    )
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    assert lines_for(server, ALICE) == [
        "[True, 'a brass clock', True, #5, #5, #3, {'cat': #5}, <purr event from #5 about #5>]",
        "purred",
    ]


def test_an_event_can_be_passed_to_another_verb_and_stored(server, db):
    db.add_prop(ROCK, "last", None, owner=WIZARD)
    add_verb(db, CLOCK, PURR)
    add_verb(
        db,
        ROCK,
        """
        def on_purr(event):
            this.last = event
            this.recount(event)
        """,
        owner=WIZARD,
    )
    add_verb(
        db,
        ROCK,
        """
        def recount(event):
            kept = this.last
            player.tell(repr([isinstance(event, Event), event.cat, isinstance(kept, Event), kept.name]))
        """,
        owner=WIZARD,
    )
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    assert lines_for(server, ALICE) == ["[True, #5, True, 'purr']", "purred"]
    assert db.get_value(ROCK, "last") == {
        "__event__": {
            "name": "purr",
            "actor": objref(CLOCK),
            "subject": objref(CLOCK),
            "data": {"cat": objref(CLOCK)},
        }
    }


def test_the_subject_can_be_named_in_the_data(server, db, hall):
    add_verb(db, hall, HEARD, owner=WIZARD)
    add_verb(db, ROOM, HEARD, owner=WIZARD)
    alice_in_hall = thing(db, "a hat", ALICE, where=hall)
    add_verb(db, CLOCK, "def throw(hat):\n    emit('purr', subject=hat)\n")
    assert server.command(ALICE, CLOCK, "throw", [objref(alice_in_hall)]) == ("done", None)
    assert lines_for(server, ALICE) == ["The Hall heard purr"]  # delivered to subject's room (hall)


def test_an_event_is_about_this_or_what_the_verbs_owner_controls(server, db, hall):
    # Non-wizards cannot emit events with an unowned subject (prevents spoofing events in other rooms).
    add_verb(db, hall, HEARD, owner=WIZARD)
    bobs_hat = thing(db, "a hat", BOB, where=hall)
    add_verb(db, CLOCK, "def throw(hat):\n    emit('purr', subject=hat)\n")
    kind, text = server.command(ALICE, CLOCK, "throw", [objref(bobs_hat)])
    assert (kind, text.split("\n")[-1]) == (
        "error",
        f"PermissionError: #{ALICE} may not emit an event about #{bobs_hat}, which is not theirs",
    )
    assert lines_for(server, ALICE)[-1].endswith("which is not theirs")
    # Wizard verbs may specify any subject, and any verb may emit about its own ``this`` object.
    add_verb(db, ROOM, "def throw(hat):\n    emit('purr', subject=hat)\n", owner=WIZARD)
    assert server.command(ALICE, ROOM, "throw", [objref(bobs_hat)]) == ("done", None)
    assert lines_for(server, ALICE) == ["The Hall heard purr"]
    add_verb(db, bobs_hat, "def toss():\n    emit('purr')\n", owner=ALICE)  # prototype verb on Bob's hat
    assert server.command(ALICE, bobs_hat, "toss") == ("done", None)
    assert lines_for(server, ALICE) == ["The Hall heard purr"]


# -- before_ handlers -----------------------------------------------------------


@pytest.mark.parametrize(
    "who", ["subject", "source", "source bystander", "destination", "destination bystander"]
)
def test_any_object_a_move_reaches_can_veto_it_with_fail(server, db, hall, who):
    vetoer = {
        "subject": CLOCK,
        "source": ROOM,
        "source bystander": ROCK,
        "destination": hall,
        "destination bystander": thing(db, "a guard", WIZARD, where=hall),
    }[who]
    add_verb(
        db,
        vetoer,
        """
        def before_move(event):
            fail(this.name + ' says no to moving ' + event.subject.name + '.')
        """,
        owner=WIZARD,
    )
    add_verb(db, CLOCK, WANDER)
    message = f"{db.name(vetoer)} says no to moving a brass clock."
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == ("failed", message)
    assert server.drain() == [(ALICE, message)]  # code after vetoed move did not run
    assert db.get_value(CLOCK, "location") == objref(ROOM)
    assert objref(CLOCK) in db.get_value(ROOM, "contents")
    assert objref(CLOCK) not in db.get_value(hall, "contents")


CAREFUL = """
def careful(where):
    try:
        move(this, where)
    except Failure as e:
        player.tell('refused: ' + str(e))
    player.tell('carried on')
    return this.location
"""


def test_a_verb_that_catches_the_veto_of_its_own_move_finds_the_thing_unmoved(server, db, hall):
    add_verb(
        db,
        hall,
        """
        def before_move(event):
            if event.destination == this:
                fail('The hall is full.')
        """,
        owner=WIZARD,
    )
    add_verb(db, CLOCK, CAREFUL)
    # Catching Failure after a vetoed move lets the caller continue while leaving locations untouched.
    assert server.command(ALICE, CLOCK, "careful", [objref(hall)]) == ("done", objref(ROOM))
    assert server.drain() == [(ALICE, "refused: The hall is full."), (ALICE, "carried on")]
    assert db.get_value(CLOCK, "location") == objref(ROOM)
    assert objref(CLOCK) in db.get_value(ROOM, "contents")
    assert objref(CLOCK) not in db.get_value(hall, "contents")
    # Uncaught veto Failure terminates the task with the veto message.
    add_verb(db, CLOCK, WANDER)
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == ("failed", "The hall is full.")


@pytest.mark.parametrize(
    "refuses",
    [
        # Even if before_move catches its own fail(), the veto already fired and stands.
        "try:\n        fail('No entry.')\n    except Failure:\n        pass",
        # Raising Failure directly also vetoes the move.
        "raise Failure('No entry.')",
        # Uncaught Failure from a helper verb also vetoes the move.
        "this.refuse()",
    ],
)
def test_a_veto_stands_whoever_catches_the_failure(server, db, hall, refuses):
    add_verb(db, hall, "def refuse():\n    fail('No entry.')\n", owner=WIZARD)
    add_verb(db, hall, f"def before_move(event):\n    {refuses}\n", owner=WIZARD)
    add_verb(db, CLOCK, CAREFUL)
    assert server.command(ALICE, CLOCK, "careful", [objref(hall)]) == ("done", objref(ROOM))
    assert server.drain() == [(ALICE, "refused: No entry."), (ALICE, "carried on")]
    assert db.get_value(CLOCK, "location") == objref(ROOM)


def test_a_failure_unwinds_frame_by_frame_and_a_caller_may_catch_it(server, db):
    add_verb(db, ROCK, "def deep(n):\n    if n == 0:\n        fail('bottom')\n    this.deep(n - 1)\n")
    add_verb(
        db,
        ROCK,
        """
        def top():
            try:
                this.deep(3)
            except Failure as e:
                return 'caught ' + str(e) + ' in ' + type(e).__name__
        """,
    )
    assert server.command(ALICE, ROCK, "top") == ("done", "caught bottom in SystemExit")
    assert server.command(ALICE, ROCK, "deep", [2]) == ("failed", "bottom")


def test_a_room_refuses_entry_as_lambdamoos_accept_would(server, db, hall):
    add_verb(
        db,
        hall,
        """
        def before_move(event):
            if event.destination == this and event.subject != player:
                fail('Only people may enter ' + this.name + '.')
        """,
        owner=WIZARD,
    )
    add_verb(db, CLOCK, WANDER)
    add_verb(db, ALICE, "def go(where):\n    move(this, where)\n", owner=ALICE)
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == (
        "failed",
        "Only people may enter The Hall.",
    )
    assert server.command(ALICE, ALICE, "go", [objref(hall)]) == ("done", None)
    assert db.get_value(ALICE, "location") == objref(hall)
    # Leaving the hall succeeds when before_move only guards incoming moves.
    assert server.command(ALICE, ALICE, "go", [objref(ROOM)]) == ("done", None)
    assert db.get_value(ALICE, "location") == objref(ROOM)


ASKED = """
def before_move(event):
    player.tell(this.name + ' is asked')
"""


def test_a_roots_own_before_move_is_asked_only_where_a_move_goes(server, db, hall):
    # Fast-path optimization: root's before_move runs only on the destination, skipping other listeners.
    add_verb(db, ROOT, ASKED, owner=WIZARD)
    add_verb(db, CLOCK, WANDER)
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == ("done", None)
    assert lines_for(server, ALICE) == ["The Hall is asked", "moved"]
    # Any non-root before_move override runs normally for all relevant listeners.
    add_verb(db, ROCK, ASKED, owner=WIZARD)
    add_verb(db, hall, ASKED, owner=WIZARD)
    assert server.command(ALICE, CLOCK, "wander", [objref(ROOM)]) == ("done", None)
    assert lines_for(server, ALICE) == [
        "The Hall is asked",
        "The Lab is asked",
        "a grey rock is asked",
        "moved",
    ]


def test_a_before_handler_vetoes_a_verbs_own_event(server, db):
    add_verb(db, CLOCK, PURR)
    add_verb(db, ROOM, "def before_purr(event):\n    fail('No purring in the lab.')\n", owner=WIZARD)
    add_verb(db, ROCK, HEARD, owner=WIZARD)
    assert server.command(ALICE, CLOCK, "purr") == ("failed", "No purring in the lab.")
    assert server.drain() == [(ALICE, "No purring in the lab.")]  # veto skips on_purr and remainder of purr


def test_a_move_is_checked_again_after_its_before_handlers(server, db):
    box = thing(db, "a box", ALICE, where=ROOM)
    add_verb(
        db,
        box,
        """
        def before_move(event):
            if event.destination == this:
                move(this, event.subject)  # climb inside what is coming in
        """,
    )
    add_verb(
        db,
        CLOCK,
        """
        def pack(box):
            try:
                move(this, box)
            except ValueError as e:
                return str(e)
        """,
    )
    assert server.command(ALICE, CLOCK, "pack", [objref(box)]) == (
        "done",
        f"#{CLOCK} cannot be moved into #{box}, which is inside it",
    )
    assert db.get_value(CLOCK, "location") == objref(ROOM)
    assert db.get_value(box, "location") == objref(CLOCK)


# -- on_ handlers ---------------------------------------------------------------


def test_on_move_runs_after_the_move_and_sees_its_source_and_destination(server, db, hall):
    handler = """
    def on_move(event):
        player.tell(this.name + ': ' + repr([event.subject, event.actor, event.source, event.destination,
                                             event.subject.location]))
    """
    for oid in (ROCK, ROOM, hall, CLOCK):
        add_verb(db, oid, handler, owner=WIZARD)
    add_verb(db, CLOCK, WANDER)
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == ("done", None)
    seen = f"[#{CLOCK}, #{CLOCK}, #{ROOM}, #{hall}, #{hall}]"
    # Delivery order: subject, destination room/contents, then source room/contents.
    assert lines_for(server, ALICE) == [
        f"a brass clock: {seen}",
        f"The Hall: {seen}",
        f"The Lab: {seen}",
        f"a grey rock: {seen}",
        "moved",
    ]


def test_a_room_greets_arrivals_and_sees_departures_with_on_move(server, db, hall):
    room = """
    def on_move(event):
        if event.destination == this:
            player.tell('Welcome to ' + this.name + ', ' + event.subject.name + '.')
        elif event.source == this:
            player.tell(event.subject.name + ' has left ' + this.name + '.')
    """
    add_verb(db, ROOM, room, owner=WIZARD)
    add_verb(db, hall, room, owner=WIZARD)
    add_verb(db, ALICE, "def go(where):\n    move(this, where)\n", owner=ALICE)
    assert server.command(ALICE, ALICE, "go", [objref(hall)]) == ("done", None)
    assert lines_for(server, ALICE) == ["Welcome to The Hall, Alice.", "Alice has left The Lab."]
    assert server.command(ALICE, ALICE, "go", [objref(ROOM)]) == ("done", None)
    assert lines_for(server, ALICE) == ["Welcome to The Lab, Alice.", "Alice has left The Hall."]


def test_on_create_runs_on_the_new_object_from_its_parent(server, db):
    kitten = thing(db, "generic kitten", ALICE)
    add_verb(
        db,
        kitten,
        """
        def on_create(event):
            this.name = 'kitten #' + str(this.id)
            player.tell(repr([this, event.parent, event.actor, this.location]))
        """,
    )
    add_verb(db, CLOCK, "def spawn(parent):\n    kid = create(parent)\n    return [kid, kid.name]\n")
    kid = db.next_id
    assert server.command(ALICE, CLOCK, "spawn", [objref(kitten)]) == (
        "done",
        [objref(kid), f"kitten #{kid}"],
    )
    assert lines_for(server, ALICE) == [f"[#{kid}, #{kitten}, #{CLOCK}, None]"]


def test_on_event_hears_every_event_it_has_no_handler_for(server, db):
    db.add_prop(ROCK, "subscriptions", ["create"], owner=WIZARD)
    add_verb(db, ROCK, "def on_event(event):\n    player.tell('rock: ' + event.name)\n", owner=WIZARD)
    add_verb(db, ROCK, "def on_purr(event):\n    player.tell('rock purrs back')\n", owner=WIZARD)
    add_verb(
        db,
        CLOCK,
        """
        def busy():
            emit('purr')
            emit('tick', n=1)
            move(create(sys), this.location)
        """,
    )
    assert server.command(ALICE, CLOCK, "busy") == ("done", None)
    assert lines_for(server, ALICE) == ["rock purrs back", "rock: tick", "rock: create", "rock: move"]


# -- handlers that fail -----------------------------------------------------------


def test_a_handler_that_raises_is_reported_to_its_owner_and_the_emitting_verb_carries_on(server, db):
    mouse = thing(db, "Bob's mouse", BOB, where=ROOM, before=ROCK)
    add_verb(
        db,
        mouse,
        """
        def on_purr(event):
            # Mice do not like cats.
            return 1 // 0
        """,
        owner=BOB,
    )
    add_verb(db, ROCK, HEARD, owner=WIZARD)  # still receives event after mouse fails
    add_verb(db, CLOCK, PURR)
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    out = server.drain_events()
    assert [e["text"] for p, e in out if p == ALICE] == ["a grey rock heard purr", "purred"]
    # Failing handler owner receives an error event with source location metadata.
    [report] = [e for p, e in out if p == BOB]
    assert (report["type"], report["object"], report["verb"], report["line"]) == (
        "error",
        mouse,
        "on_purr",
        4,
    )
    lines = report["text"].split("\n")
    assert lines[0] == f"#{mouse}.on_purr failed handling a 'purr' event from #{CLOCK}:"
    assert f'  File "#{mouse}.on_purr", line 4, in on_purr' in lines
    assert lines[-1] == "ZeroDivisionError: division by zero"


def test_a_before_handler_that_raises_is_reported_and_vetoes_nothing(server, db, hall):
    add_verb(
        db,
        hall,
        """
        def before_move(event):
            if not player.has_key:  # no such property: a bug, not a veto
                fail('Locked.')
        """,
        owner=WIZARD,
    )
    add_verb(db, CLOCK, WANDER)
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == ("done", None)
    out = server.drain()
    assert [line for p, line in out if p == ALICE] == ["moved"]
    assert [line for p, line in out if p == WIZARD][
        -1
    ] == f"AttributeError: #{ALICE} has no property 'has_key'"
    assert db.get_value(CLOCK, "location") == objref(hall)


def test_fail_in_an_on_handler_ends_the_task_after_the_change(server, db, hall):
    add_verb(
        db,
        hall,
        "def on_move(event):\n    fail('A door clicks shut behind you.')\n",
        owner=WIZARD,
    )
    add_verb(db, CLOCK, WANDER)
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == (
        "failed",
        "A door clicks shut behind you.",
    )
    assert server.drain() == [(ALICE, "A door clicks shut behind you.")]
    assert db.get_value(CLOCK, "location") == objref(hall)


def test_a_subscriber_cannot_veto_and_its_owner_hears_why(server, db, hall):
    radio = thing(db, "Bob's radio", BOB)  # location None; receives moves via subscription only
    bell = thing(db, "Bob's bell", BOB, where=ROOM)
    db.add_prop(radio, "subscriptions", ["move", "purr"], owner=BOB)
    for name in ("move", "purr"):
        add_verb(db, radio, f"def before_{name}(event):\n    fail('Bob says no.')\n", owner=BOB)
    add_verb(db, ROCK, HEARD, owner=WIZARD)
    add_verb(db, bell, WANDER, owner=BOB)
    add_verb(db, bell, PURR, owner=BOB)

    # Subscriber receives events for subjects owned by the subscriber's owner.
    assert server.command(ALICE, bell, "wander", [objref(hall)]) == ("done", None)
    assert db.get_value(bell, "location") == objref(hall)
    out = server.drain()
    assert [line for p, line in out if p == ALICE] == ["moved"]
    report = [line for p, line in out if p == BOB]
    assert report[0] == f"#{radio}.before_move failed handling a 'move' event from #{bell}:"
    assert report[-1] == "PermissionError: fail() cannot veto an event heard by subscription: Bob says no."

    # Custom events emitted inside an on_move handler still deliver to local listeners.
    db.set_value(ROCK, "location", objref(hall))
    db.set_value(hall, "contents", [*db.get_value(hall, "contents"), objref(ROCK)])
    assert server.command(ALICE, bell, "purr") == ("done", None)
    out = server.drain()
    assert [line for p, line in out if p == ALICE] == ["a grey rock heard purr", "purred"]
    assert [line for p, line in out if p == BOB][-1].endswith("Bob says no.")


def test_a_subscriber_hears_only_events_about_or_by_what_its_owner_controls(server, db, hall):
    # Non-wizard subscribers receive only events about subjects their owner controls.
    radio = thing(db, "Bob's radio", BOB)
    db.add_prop(radio, "subscriptions", ["purr", "move"], owner=BOB)
    add_verb(db, radio, HEARD, owner=BOB)
    add_verb(db, radio, HEARD.replace("on_purr", "on_move"), owner=BOB)
    hat = thing(db, "Bob's hat", BOB, where=ROOM)
    add_verb(db, CLOCK, PURR)
    add_verb(db, CLOCK, WANDER)
    add_verb(db, hat, PURR, owner=ALICE)  # Alice-owned verb attached to Bob's hat
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)  # Alice's subject; Bob's radio ignores
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == ("done", None)
    assert lines_for(server, ALICE) == ["purred", "moved"]
    assert server.command(ALICE, hat, "purr") == ("done", None)  # Bob's subject; radio hears it
    assert lines_for(server, ALICE) == ["Bob's radio heard purr", "purred"]
    # Wizard-owned subscribers receive matching events regardless of subject owner.
    db.add_prop(ROCK, "subscriptions", ["purr"], owner=WIZARD)
    add_verb(db, ROCK, HEARD, owner=WIZARD)
    server.persist()  # refresh subscription index
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    assert lines_for(server, ALICE) == ["a grey rock heard purr", "purred"]


def test_a_subscriber_in_the_events_scope_can_veto(server, db, hall):
    # An object present in a participating room is not notified twice when also subscribed.
    db.add_prop(ROCK, "subscriptions", ["move"], owner=WIZARD)
    add_verb(db, ROCK, "def before_move(event):\n    fail('The rock says no.')\n", owner=WIZARD)
    add_verb(db, CLOCK, WANDER)
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == ("failed", "The rock says no.")
    assert db.get_value(CLOCK, "location") == objref(ROOM)


def test_a_veto_of_a_change_a_subscriber_makes_refuses_that_change_alone(server, db, hall):
    add_verb(
        db,
        hall,
        """
        def before_move(event):
            if event.destination == this:
                fail('The hall is locked.')
        """,
        owner=WIZARD,
    )
    radio = thing(db, "Bob's radio", BOB)
    hat = thing(db, "Bob's hat", BOB, where=ROOM)
    bell = thing(db, "Bob's bell", BOB, where=ROOM)
    db.add_prop(radio, "subscriptions", ["purr"], owner=BOB)
    db.add_prop(radio, "hat", objref(hat), owner=BOB)
    db.add_prop(radio, "hall", objref(hall), owner=BOB)
    add_verb(
        db,
        radio,
        """
        def on_purr(event):
            # Were the hall's veto to end the task, Bob could end any task that rings his bell.
            try:
                move(this.hat, this.hall)
            except PermissionError as e:
                player.tell('radio: ' + str(e))
            move(this.hat, this.hall)
        """,
        owner=BOB,
    )
    add_verb(db, bell, PURR, owner=BOB)
    assert server.command(ALICE, bell, "purr") == ("done", None)
    assert db.get_value(hat, "location") == objref(ROOM)
    out = server.drain()
    assert [line for p, line in out if p == ALICE] == ["radio: The hall is locked.", "purred"]
    report = [line for p, line in out if p == BOB]
    assert report[0] == f"#{radio}.on_purr failed handling a 'purr' event from #{bell}:"
    assert report[-1] == "PermissionError: The hall is locked."
    assert [line for p, line in out if p == WIZARD] == []  # veto is not an error for hall owner


def test_a_handler_the_emitting_verb_may_not_call_is_reported_to_its_owner(server, db):
    mouse = thing(db, "Bob's mouse", BOB, where=ROOM)
    add_verb(db, mouse, HEARD, owner=BOB, perms="")
    add_verb(db, CLOCK, PURR)
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    events = server.drain_events()
    assert [(p, e["text"]) for p, e in events] == [
        (
            BOB,
            f"#{mouse}.on_purr failed handling a 'purr' event from #{CLOCK}:\n"
            f"PermissionError: #{mouse}.on_purr is not executable by #{ALICE}",
        ),
        (ALICE, "purred"),
    ]
    # Syntax-error handler reports object/verb with line=None.
    assert {k: events[0][1][k] for k in ("object", "verb", "line")} == {
        "object": mouse,
        "verb": "on_purr",
        "line": None,
    }


def test_a_handlers_error_shows_its_author_only_the_verbs_they_may_read(server, db):
    # When Bob's handler crashes in Alice's verb, Alice gets the report without leaking Bob's source.
    mouse = thing(db, "Bob's mouse", BOB, where=ROOM)
    add_verb(db, CLOCK, "def nibble(what):\n    return what // 0\n")
    add_verb(db, mouse, "def on_purr(event):\n    event.cat.nibble(4321)\n", owner=BOB)
    add_verb(db, CLOCK, PURR)
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    [(who, event)] = [(p, e) for p, e in server.drain_events() if e["type"] == "error"]
    assert who == ALICE
    assert event["text"].startswith(f"#{mouse}.on_purr failed handling a 'purr' event from #{CLOCK}:")
    assert 'File "#5.nibble", line 2, in nibble' in event["text"]
    assert "4321" not in event["text"]
    assert event["text"].endswith(f"#{mouse}.on_purr, whose source you may not read")


def test_a_handler_that_emits_its_own_event_stops_at_the_depth_cap(server, db):
    db.add_prop(CLOCK, "echoes", 0, owner=ALICE)
    add_verb(db, CLOCK, PURR)
    add_verb(
        db,
        CLOCK,
        """
        def on_purr(event):
            this.echoes += 1
            emit('purr')
        """,
    )
    # Depth-limit error in a recursive handler is reported to the handler's owner (Alice).
    assert server.command(BOB, CLOCK, "purr") == ("done", None)
    assert db.get_value(CLOCK, "echoes") == 8
    out = server.drain()
    assert [line for p, line in out if p == BOB] == ["purred"]
    report = [line for p, line in out if p == ALICE]
    assert report[0] == f"#{CLOCK}.on_purr failed handling a 'purr' event from #{CLOCK}:"
    assert report[-1] == "RecursionError: events nested more than 8 deep"
    assert report.count(report[0]) == 1  # single error report from innermost handler


def test_changes_a_handler_makes_count_toward_the_depth_cap(server, db, hall):
    # Handler that bounces the clock back and forth until hitting event nesting limit.
    add_verb(
        db,
        CLOCK,
        """
        def on_move(event):
            this.bounces += 1
            move(this, event.source)
        """,
    )
    db.add_prop(CLOCK, "bounces", 0, owner=ALICE)
    add_verb(db, CLOCK, WANDER)
    assert server.command(ALICE, CLOCK, "wander", [objref(hall)]) == ("done", None)
    assert db.get_value(CLOCK, "bounces") == 8
    assert lines_for(server, ALICE)[-2:] == ["RecursionError: events nested more than 8 deep", "moved"]
    # Event nesting limit stops infinite move ping-pong after 8 levels.
    assert db.get_value(CLOCK, "location") == objref(ROOM)


# -- suspend() ------------------------------------------------------------------


def test_a_handler_cannot_suspend(server, db):
    add_verb(db, CLOCK, PURR)
    add_verb(
        db,
        ROCK,
        """
        def on_purr(event):
            try:
                suspend(0)
            except RuntimeError as e:
                player.tell('the rock: ' + str(e))
            this.nap()
        """,
        owner=WIZARD,
    )
    add_verb(db, ROCK, "def nap():\n    suspend(5)\n", owner=WIZARD)
    message = (
        f"cannot suspend while #{CLOCK}.purr waits on _emit(), which is running verbs and cannot be saved"
    )
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    out = server.drain()
    assert [line for p, line in out if p == ALICE] == ["the rock: " + message, "purred"]
    # Uncaught suspend() error inside a handler helper aborts the handler and notifies its owner.
    assert [line for p, line in out if p == WIZARD][-1] == "RuntimeError: " + message
    assert db.tasks == []


def test_a_verb_that_emits_suspends_and_restores_as_before(pool, server, db, tmp_path):
    add_verb(db, ROCK, "def on_chime(event):\n    player.tell('the rock hears ' + str(event.n))\n")
    add_verb(
        db,
        CLOCK,
        """
        def chime():
            for n in [1, 2]:
                this.ring(n)
            return 'chimed'
        """,
    )
    add_verb(
        db,
        CLOCK,
        """
        def ring(n):
            emit('chime', n=n)
            suspend(0)  # with two frames on the stack, chime -> ring, once the event is delivered
        """,
    )
    assert server.command(ALICE, CLOCK, "chime") == ("suspended", 0.0)
    assert lines_for(server, ALICE) == ["the rock hears 1"]
    record = db.tasks[0]
    assert [f["verb"] for f in record["frames"]] == ["chime", "ring"]
    assert record["frames"][1]["meta"] == {"perms": ALICE, "caller_perms": ALICE, "definer": CLOCK}
    assert Task.from_json(json.loads(json.dumps(record))).to_json() == record

    state = tmp_path / "state.json"
    db.save(state)
    heard, outcomes = [], []
    while True:
        db = DB.load(state)
        if not db.tasks:
            break
        server = Server(db, Runtime(pool))
        outcomes += [outcome for _task, outcome in server.run_pending(now=db.tasks[0]["resume_at"])]
        heard += lines_for(server, ALICE)
        db.save(state)
    assert heard == ["the rock hears 2"]
    assert outcomes == [("suspended", 0.0), ("done", "chimed")]


# -- subscriptions ------------------------------------------------------------------


def test_subscribe_delivers_events_to_an_object_outside_the_room(server, db):
    radio = thing(db, "Bob's radio", BOB)  # location None
    cat = thing(db, "Bob's cat", BOB, where=ROOM)
    add_verb(db, radio, "def tune_in():\n    subscribe('purr')\n", owner=BOB)
    add_verb(db, radio, "def tune_out():\n    unsubscribe('purr')\n", owner=BOB)
    add_verb(db, radio, HEARD, owner=BOB)
    add_verb(db, cat, PURR, owner=BOB)

    assert server.command(ALICE, cat, "purr") == ("done", None)
    assert lines_for(server, ALICE) == ["purred"]

    assert server.command(BOB, radio, "tune_in") == ("done", None)
    assert server.command(BOB, radio, "tune_in") == ("done", None)  # duplicate subscribe is idempotent
    assert db.objects[radio]["props"]["subscriptions"] == {"value": ["purr"], "owner": BOB, "perms": "r"}
    assert server.command(ALICE, cat, "purr") == ("done", None)
    assert lines_for(server, ALICE) == ["Bob's radio heard purr", "purred"]

    assert server.command(BOB, radio, "tune_out") == ("done", None)
    assert db.get_value(radio, "subscriptions") == []
    assert server.command(ALICE, cat, "purr") == ("done", None)
    assert lines_for(server, ALICE) == ["purred"]


def test_subscribe_checks_its_name_and_how_many_an_object_has(server, db):
    radio = thing(db, "Bob's radio", BOB)
    add_verb(
        db,
        radio,
        """
        def tune(names):
            out = []
            for name in names:
                try:
                    subscribe(name)
                    out.append('ok')
                except Exception as e:
                    out.append(type(e).__name__ + ': ' + str(e))
            return out
        """,
        owner=BOB,
    )
    server.sizes = dataclasses.replace(server.sizes, max_subscriptions=2)
    assert server.command(BOB, radio, "tune", [["a", "b", "a", "c", "x" * 101]]) == (
        "done",
        [
            "ok",
            "ok",
            "ok",
            f"ValueError: #{radio} subscribes to 2 events already, the most allowed",
            "ValueError: an event name is 101 characters long, and may be 100 at most",
        ],
    )
    assert db.get_value(radio, "subscriptions") == ["a", "b"]


def test_subscribe_makes_no_subscriptions_where_that_is_a_verb_already(server, db):
    radio = thing(db, "Bob's radio", BOB)
    add_verb(db, radio, "def subscriptions():\n    return []\n", owner=BOB)
    add_verb(db, radio, "def tune_in():\n    subscribe('purr')\n", owner=BOB)
    kind, text = server.command(BOB, radio, "tune_in")
    assert kind == "error"
    refused = "subscriptions is a verb of this object already, and a name is a property or a verb, not both"
    assert text.endswith(f"ValueError: {refused}")
    assert "subscriptions" not in db.objects[radio]["props"]


def test_subscriptions_is_an_ordinary_inherited_property(server, db):
    generic = thing(db, "generic radio", BOB)
    radio = db.create(generic, owner=BOB)
    db.add_prop(radio, "name", "Bob's radio", owner=BOB)
    db.add_prop(generic, "subscriptions", [], owner=BOB)
    add_verb(db, generic, HEARD, owner=BOB)
    add_verb(db, generic, "def tune(names):\n    this.subscriptions = names\n", owner=BOB)
    bell = thing(db, "Bob's bell", BOB, where=ROOM)
    add_verb(db, bell, PURR, owner=BOB)

    assert server.command(ALICE, bell, "purr") == ("done", None)
    assert lines_for(server, ALICE) == ["purred"]  # warm empty subscription index
    # Writing subscriptions directly on a prototype invalidates the index and applies to children.
    assert server.command(BOB, generic, "tune", [["purr"]]) == ("done", None)
    assert server.command(ALICE, bell, "purr") == ("done", None)
    assert lines_for(server, ALICE) == ["generic radio heard purr", "Bob's radio heard purr", "purred"]

    # subscribe() requires the calling verb's owner to control ``this``.
    add_verb(db, radio, "def hijack():\n    subscribe('tick')\n", owner=ALICE)
    kind, text = server.command(ALICE, radio, "hijack")
    assert kind == "error"
    assert text.endswith(f"PermissionError: #{ALICE} may not change the subscriptions of #{radio}")
    assert db.get_value(radio, "subscriptions") == ["purr"]


# -- emit() ---------------------------------------------------------------------


def test_emit_checks_its_arguments(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def bad():
            out = []
            for attempt in [lambda: emit('not a name'), lambda: emit(5), lambda: emit('class'),
                            lambda: emit('purr', _secret=1), lambda: emit('purr', actor=player),
                            lambda: emit('purr', data={}), lambda: emit('purr', name='x'),
                            lambda: emit('purr', subject='me'), lambda: emit('purr', subject=Obj(99)),
                            lambda: emit('purr', loud={1}), lambda: emit('move', subject=this),
                            lambda: emit(), lambda: emit('purr', 'loudly'), lambda: subscribe('a b')]:
                try:
                    attempt()
                    out.append('emitted')
                except Exception as e:
                    out.append(type(e).__name__ + ': ' + str(e))
            return out
        """,
    )
    usage = "TypeError: emit() takes the name of an event, then its data as keyword arguments"
    assert server.command(ALICE, CLOCK, "bad") == (
        "done",
        [
            "ValueError: 'not a name' cannot name an event: it must be a Python identifier",
            "TypeError: an event name must be a str, not int",
            "ValueError: 'class' cannot name an event: it must be a Python identifier",
            "ValueError: '_secret' cannot name event data: it must be an identifier not starting with '_'",
            "ValueError: 'actor' cannot name event data: every event has an attribute 'actor'",
            "ValueError: 'data' cannot name event data: every event has an attribute 'data'",
            "ValueError: 'name' cannot name event data: every event has an attribute 'name'",
            "TypeError: an event's subject must be an object",
            "ValueError: #99 is not a valid object",
            "TypeError: a set cannot leave the sandbox",
            "PermissionError: only the server emits 'move' events",
            usage,
            usage,
            "ValueError: 'a b' cannot name an event: it must be a Python identifier",
        ],
    )


def test_an_event_with_no_handlers_changes_nothing(server, db):
    add_verb(db, CLOCK, PURR)
    before = json.dumps(db.to_json(), sort_keys=True)
    assert server.command(ALICE, CLOCK, "purr") == ("done", None)
    assert server.drain() == [(ALICE, "purred")]
    assert json.dumps(db.to_json(), sort_keys=True) == before
