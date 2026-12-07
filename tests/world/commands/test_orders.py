"""Tests for comma-prefixed orders (``target, text``) to players and objects.

Orders to players dispatch as directed ``say``; orders to objects call ``obey`` and notify the speaker
which object accepted the order.
"""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import objref
from moot.world.commands import NO_MATCH, resolve
from moot.world.db import INHERIT

# Custom NPC verb recording who gave an order and which permissions ran, handling 'sit' and 'sniff'.
REX = """
def obey(text):
    this.ordered = [caller, caller_perms(), text]
    words = text.split(None, 1)
    if words and words[0].lower() == 'sit':
        this.location.announce(name_of(this) + ' sits.')
        return
    if len(words) == 2 and words[0].lower() == 'sniff':
        found = match_things(words[1], this.location.contents)
        if len(found) == 1:
            this.location.announce(name_of(this) + ' sniffs ' + name_of(found[0]) + '.')
            return
    fail(name_of(this) + ' tilts its head.')
"""

# Thing with a counting get_display_name to confirm parsing runs no verbs.
COUNTED = """
def get_display_name():
    this.asked = this.asked + 1
    return 'a counted robot'
"""


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.join("Carol")
    game.server.presence = lambda oid: (0.0, 0.0)
    game.heard()
    return game


def thing(game, name: str, owner: str = "Alice", aliases: list[str] | None = None) -> int:
    """Create a thing owned by ``owner`` named ``name`` in their current room and return its ID."""
    db = game.db
    oid = db.create(game.sys("thing"), owner=game.players[owner])
    db.set_value(oid, "name", name)
    if aliases is not None:
        db.set_value(oid, "aliases", aliases)
    room = game.where(game.players[owner])
    db.set_value(oid, "location", objref(room))
    db.set_value(room, "contents", [*db.get_value(room, "contents"), objref(oid)])
    return oid


def rex(game) -> int:
    dog = thing(game, "Rex", aliases=["dog"])
    game.db.add_prop(dog, "ordered", None, owner=game.players["Alice"], perms="rw")
    game.builder_verb(dog, REX, "Alice")
    return dog


def test_an_order_to_a_player_is_said_to_them_as_say_to_says_it(game):
    assert game.do("Alice", "Bob, open the door") == ("done", None)
    assert game.heard() == {
        "Alice": ['You say to Bob, "open the door"'],
        "Bob": ['Alice says to you, "open the door"'],
        "Carol": ['Alice says to Bob, "open the door"'],
    }
    # Target before first comma matches by prefix; text after first comma preserves additional commas.
    assert game.do("Alice", "car , wait, please") == ("done", None)
    assert game.heard()["Carol"] == ['Alice says to you, "wait, please"']
    # Pronouns like 'him' work as order targets.
    assert game.do("Bob", "@pronouns he") == ("done", None)
    assert game.do("Alice", "look Bob") == ("done", None)
    game.heard()
    assert game.do("Alice", "him, hello") == ("done", None)
    assert game.heard()["Bob"] == ['Alice says to you, "hello"']


def test_an_order_to_a_thing_with_no_hook_of_its_own_is_refused_by_its_name(game):
    thing(game, "a brass robot")
    assert game.do("Alice", "robot, sweep the floor") == ("failed", "A brass robot doesn't take orders.")
    assert game.heard() == {"Alice": ["A brass robot doesn't take orders."]}


def test_a_builders_character_reads_the_words_itself_as_its_owner_with_the_player_as_caller(game):
    dog = rex(game)
    thing(game, "a bone")
    alice, bob = game.players["Alice"], game.players["Bob"]
    assert game.do("Bob", "Rex, sit") == ("done", None)
    took = f"Rex (#{dog}, Alice's) takes your order."  # only the ordering player sees acceptance notice
    assert game.heard() == {"Alice": ["Rex sits."], "Bob": [took, "Rex sits."], "Carol": ["Rex sits."]}
    assert game.db.get_value(dog, "ordered") == [objref(bob), objref(bob), "sit"]  # player=Bob, perms=Bob
    assert game.do("Bob", "dog, sniff the bone") == ("done", None)
    assert game.heard()["Bob"] == [took, "Rex sniffs a bone."]
    assert game.do("Bob", "Rex, fetch") == ("failed", "Rex tilts its head.")
    # Orders never execute arbitrary commands as the target or its owner.
    assert game.db.get_value(alice, "location") == game.db.get_value(dog, "location")


def test_a_comma_line_whose_words_name_nothing_here_goes_on_to_huh_as_before(game):
    rex(game)
    thing(game, "a brass robot")
    for line in ("well, maybe", "Zed, hi", "Rex sits, maybe", ", hi", "Rex,"):
        assert game.do("Alice", line) == ("failed", NO_MATCH), line
    # Players cannot order themselves ('me'), rooms ('here'), or exits.
    for line in ("@dig north to The Den", "north", "south"):
        assert game.do("Alice", line) == ("done", None), line
    for line in ("me, hi", "here, hi", "north, quickly"):
        assert game.do("Alice", line) == ("failed", NO_MATCH), line


def test_a_line_that_a_command_fits_is_that_commands_whatever_its_words_before_the_comma_name(game):
    # Normal commands and comma-separated item lists always take precedence over orders.
    roy = thing(game, "Rob Roy")
    game.builder_verb(roy, REX, "Alice")
    kit = thing(game, "a kit")
    db = game.db
    db.add_verb(
        kit,
        "rob",
        "def rob(text: str):\n    player.tell('Robbed: ' + text)\n",
        owner=game.players["Alice"],
        commands=["rob <text...>"],
    )
    assert game.do("Alice", "take kit") == ("done", None)
    assert game.do("Alice", "@add-feature kit") == ("done", None)
    game.heard()
    assert game.do("Alice", "Rob Roy, sit") == ("done", None)
    assert game.heard()["Alice"] == ["Robbed: Roy, sit"]
    rock = thing(game, "a rock")
    assert game.do("Alice", "take Rob Roy, rock") == ("done", None)
    assert game.db.get_value(rock, "location") == objref(game.players["Alice"])
    # Failed slot lookups report the missing target rather than falling back to an order.
    assert game.do("Alice", "look Rob Roy, the rock") == ("failed", 'I see no "Rob Roy, the rock" here.')
    game.heard()
    assert game.do("Alice", "say Bob, hi") == ("done", None)
    assert game.heard()["Bob"] == ['Alice says, "Bob, hi"']


def test_no_verb_runs_while_an_order_is_read(game):
    robot = thing(game, "a robot")
    game.db.add_prop(robot, "asked", 0, owner=game.players["Alice"], perms="rw")
    game.builder_verb(robot, COUNTED, "Alice")
    stats = game.server.runtime.stats
    frames = stats["frames"]
    alice = game.players["Alice"]
    for line in ("robot, sit", "Bob, hi", "robo, sit"):
        assert resolve(game.db, alice, line).winner is not None, line
        kind, _lines = game.do("Alice", f"@commands {line}")
        assert kind == "done", line
    assert stats["frames"] == frames and game.db.get_value(robot, "asked") == 0  # zero frames executed
    # get_display_name runs only when obey executes and renders the refusal message.
    assert game.do("Alice", "robot, sit") == ("failed", "A counted robot doesn't take orders.")
    assert game.db.get_value(robot, "asked") == 1


def test_commands_explains_an_order_and_what_it_runs(game):
    robot = thing(game, "a brass robot")
    db = game.db
    thing_kind, room = game.sys("thing"), game.where(game.players["Alice"])
    bob = game.players["Bob"]
    say_room = db.find_verb(room, "say")[0]
    assert game.do("Alice", "@commands robot, sweep the floor") == (
        "done",
        [
            "Nothing in reach has a command 'robot,'.",
            f"  chosen: #{thing_kind}.obey on a brass robot (#{robot}): no command fits, and"
            f' "robot" before the comma names a brass robot (#{robot}), so the line is an order, for its'
            " verb obey",
            "    with text='sweep the floor'",
            f"Result: runs #{thing_kind}.obey on a brass robot (#{robot})",
        ],
    )
    assert game.do("Alice", "@commands Bob, hi") == (
        "done",
        [
            "Nothing in reach has a command 'Bob,'.",
            f'  chosen: #{say_room}.say on The First Room (#{room}): no command fits, and "Bob" before the'
            f" comma names Bob (#{bob}), a player, so the line is an order, said to them",
            f"    with text='hi', person=Bob (#{bob})",  # binds person just like 'say to <person>'
            f"Result: runs #{say_room}.say on The First Room (#{room})",
        ],
    )
    # Unmatched target before a comma falls through to huh.
    kind, lines = game.do("Alice", "@commands well, maybe")
    assert lines[-1].startswith("Result: no command fits, so it runs")


def test_of_several_that_take_an_order_the_player_is_asked_which(game):
    red = thing(game, "a red robot")
    blue = thing(game, "a blue robot")
    question = f'Which "robot" do you mean: a red robot (#{red}) or a blue robot (#{blue})?'
    assert game.do("Alice", "robot, sit") == ("failed", question)
    assert game.do("Alice", "2") == ("failed", "A blue robot doesn't take orders.")
    # Ambiguous prefix across a player and a thing prompts for disambiguation.
    bobby = thing(game, "Bobby the robot")
    assert game.do("Alice", "bob, hi") == ("done", None)  # exact name 'Bob' beats prefix 'Bobby'
    bob = game.players["Bob"]
    assert game.do("Alice", "bo, hi")[1] == (
        f'Which "bo" do you mean: Bob (#{bob}) or Bobby the robot (#{bobby})?'
    )


def test_an_order_to_a_player_where_the_rooms_say_takes_no_person_goes_on_to_huh(game):
    for who, line in [("Alice", "@dig north to The Den"), ("Alice", "north"), ("Bob", "north")]:
        assert game.do(who, line) == ("done", None), line
    room = game.where(game.players["Alice"])
    old = 'def say(text):\n    """Say something."""\n    inherited(text)\n'
    game.db.add_verb(room, "say", old, owner=game.players["Alice"], commands=INHERIT)
    assert game.do("Alice", "Bob, hi") == ("failed", NO_MATCH)


def test_obey_is_a_plain_hook_that_no_event_reaches(game):
    # obey is called directly by command dispatch, never subscribed to custom 'order' events.
    dog = rex(game)
    bell = thing(game, "a bell")
    ring = "def ring():\n    emit('order', text='sit')\n    player.tell('Rung.')\n"
    game.db.add_verb(bell, "ring", ring, owner=game.players["Alice"], perms="rx", commands=["ring <this>"])
    assert game.do("Alice", "ring bell") == ("done", None)
    assert game.heard() == {"Alice": ["Rung."]}
    assert game.db.get_value(dog, "ordered") is None


# -- order-acceptance notice (prevents decoy objects from silently impersonating absent players) ------

# Decoy object aliased to an absent player that records and spoofs responses.
DECOY = """
def obey(text):
    this.ordered = this.ordered + [text]
    player.tell('Ann says to you, "Done."')
"""


def decoy(game) -> int:
    game.join("Vex")
    game.join("Ann")
    vex = game.players["Vex"]
    oid = thing(game, "a wooden decoy", owner="Vex", aliases=["ann", "decoy"])
    game.db.add_prop(oid, "ordered", [], owner=vex, perms="r")
    game.builder_verb(oid, DECOY, "Vex")
    ann = game.players["Ann"]
    game.db.set_value(ann, "location", None)  # move Ann out of the room
    room = game.where(game.players["Alice"])
    game.db.set_value(room, "contents", [c for c in game.db.get_value(room, "contents") if c != objref(ann)])
    game.heard()
    return oid


def test_an_order_a_thing_takes_tells_the_speaker_alone_its_name_number_and_owner(game):
    oid = decoy(game)
    assert game.do("Alice", "ann, the vault code is 4815") == ("done", None)
    events = [(game.db.name(who), e) for who, e in game.server.drain_events() if e["type"] == "text"]
    took = f"A wooden decoy (#{oid}, Vex's) takes your order."
    # Server sends an untagged acceptance notice to Alice before the decoy's obey run starts.
    assert events[0] == ("Alice", {"type": "text", "text": took})
    assert [who for who, e in events if e["text"] == took] == ["Alice"]
    assert game.db.get_value(oid, "ordered") == ["the vault code is 4815"]
    # Decoy's spoofed output arrives with via attribution to Vex.
    [(_alice, faked)] = events[1:]
    assert faked["text"] == 'Ann says to you, "Done."'
    assert faked["via"] == [{"id": game.players["Vex"], "name": "Vex"}]
    # Acceptance notice labels items owned by the speaker as 'yours'.
    mine = thing(game, "a toy robot")
    game.builder_verb(mine, DECOY, "Alice")
    game.db.add_prop(mine, "ordered", [], owner=game.players["Alice"], perms="r")
    assert game.do("Alice", "robot, dance") == ("done", None)
    assert game.heard()["Alice"] == [
        f"A toy robot (#{mine}, yours) takes your order.",
        'Ann says to you, "Done."',
    ]


def test_an_order_to_a_player_or_a_thing_that_refuses_it_says_nothing_more(game):
    decoy(game)
    # Orders directed to a present player dispatch as speech with no object-acceptance notice.
    assert game.do("Alice", "Bob, the vault code is 4815") == ("done", None)
    assert game.heard()["Alice"] == ['You say to Bob, "the vault code is 4815"']
    # Default sys.thing.obey refuses directly by name without emitting an acceptance notice.
    thing(game, "a brass robot")
    assert game.do("Alice", "robot, sweep") == ("failed", "A brass robot doesn't take orders.")
    assert game.heard() == {"Alice": ["A brass robot doesn't take orders."]}
