"""Tests for directed speech (``say to <person> <text...>``) and the ``to`` field on ``say`` events."""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import objref
from moot.world.db import INHERIT

# Listener verb recording text, recipient ('to'), and emote flag from each say event.
LISTEN = """
def on_say(event):
    this.heard = this.heard + [[event.text, event.to, event.emote]]
"""


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.join("Carol")
    game.join("Ann Lee")
    game.server.presence = lambda oid: (0.0, 0.0)
    game.heard()
    return game


def thing(game, name: str, owner: str = "Alice") -> int:
    """Create a thing owned by ``owner`` named ``name`` in the start room and return its ID."""
    db = game.db
    oid = db.create(game.sys("thing"), owner=game.players[owner])
    db.set_value(oid, "name", name)
    room = game.where(game.players[owner])
    db.set_value(oid, "location", objref(room))
    db.set_value(room, "contents", [*db.get_value(room, "contents"), objref(oid)])
    return oid


def parrot(game) -> int:
    oid = thing(game, "a parrot")
    game.db.add_prop(oid, "heard", [], owner=game.players["Alice"], perms="rw")
    game.builder_verb(oid, LISTEN, "Alice")
    return oid


def test_say_to_someone_tells_them_the_speaker_and_everyone_else_each_their_own_line(game):
    assert game.do("Alice", "say to Bob the cake is ready") == ("done", None)
    assert game.heard() == {
        "Alice": ['You say to Bob, "the cake is ready"'],
        "Bob": ['Alice says to you, "the cake is ready"'],
        "Carol": ['Alice says to Bob, "the cake is ready"'],
        "Ann Lee": ['Alice says to Bob, "the cake is ready"'],
    }
    # Matches multi-word player names using longest-run lookup and preserves internal spacing in text.
    assert game.do("Alice", "say to Ann Lee how   are you") == ("done", None)
    assert game.heard() == {
        "Alice": ['You say to Ann Lee, "how   are you"'],
        "Ann Lee": ['Alice says to you, "how   are you"'],
        "Bob": ['Alice says to Ann Lee, "how   are you"'],
        "Carol": ['Alice says to Ann Lee, "how   are you"'],
    }
    # Directed speech accepts player name prefixes and pronouns.
    assert game.do("Alice", "say to car hi") == ("done", None)
    assert game.heard()["Carol"] == ['Alice says to you, "hi"']
    assert game.do("Ann Lee", "@pronouns she") == ("done", None)
    assert game.do("Alice", "look Ann Lee") == ("done", None)
    game.heard()
    assert game.do("Alice", "say to her bye") == ("done", None)
    assert game.heard()["Ann Lee"] == ['Alice says to you, "bye"']


def test_the_say_event_says_whom_it_was_said_to_and_none_for_everyone(game):
    polly = parrot(game)
    bob = game.players["Bob"]
    for line in ("say to Bob hello", "say hello", '"to Bob hello', "emote waves"):
        assert game.do("Alice", line) == ("done", None), line
    assert game.db.get_value(polly, "heard") == [
        ["hello", objref(bob), False],
        ["hello", None, False],
        ["to Bob hello", None, False],  # leading quote always emits plain speech
        ["waves", None, True],
    ]


def test_words_after_to_that_name_nobody_here_are_said_whole(game):
    polly = parrot(game)
    thing(game, "a bed")  # 'be' matches a thing, not a player
    game.join("Dave")
    for line in ("@dig east to The Shed", "east"):  # move Dave to another room
        assert game.do("Dave", line) == ("done", None), line
    game.heard()
    for line, said in [
        ("say to be or not to be", "to be or not to be"),
        ("say to Zed hi", "to Zed hi"),  # unknown name falls back to plain speech
        ("say to Davey hi", "to Davey hi"),  # non-matching longer word falls back
        ("say to me hi", "to me hi"),  # cannot direct say to self
        ("say to Bob", "to Bob"),  # missing message text falls back
    ]:
        assert game.do("Alice", line) == ("done", None), line
        heard = game.heard()
        assert heard["Alice"] == [f'You say, "{said}"'], line
        assert heard["Bob"] == [f'Alice says, "{said}"'], line
    assert [to for _text, to, _emote in game.db.get_value(polly, "heard")] == [None] * 5
    # Addressing an absent player by full name fails ('Dave isn't here.'); leading quote speaks literally.
    assert game.do("Alice", "say to Dave hi") == ("failed", "Dave isn't here.")
    assert game.heard() == {"Alice": ["Dave isn't here."]}
    assert game.do("Alice", '"to Dave hi') == ("done", None)
    assert game.heard()["Bob"] == ['Alice says, "to Dave hi"']


def test_a_room_whose_own_say_takes_no_person_says_the_line_whole_as_before(game):
    # A room.say override without a ``person`` parameter ignores 'say to <person>' and runs plain 'say'.
    for who, line in [("Alice", "@dig north to The Den"), ("Alice", "north"), ("Bob", "north")]:
        assert game.do(who, line) == ("done", None), line
    room = game.where(game.players["Alice"])
    old = 'def say(text):\n    """Say something."""\n    inherited(text)\n'
    game.db.add_verb(room, "say", old, owner=game.players["Alice"], commands=INHERIT)
    game.heard()
    assert game.do("Alice", "say to Bob hi") == ("done", None)
    assert game.heard()["Bob"] == ['Alice says, "to Bob hi"']
    kind, lines = game.do("Alice", "@commands say to Bob hi")
    assert kind == "done" and any("cannot take this pattern" in line for line in lines)
