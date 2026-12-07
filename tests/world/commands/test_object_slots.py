"""Tests for ``Obj | str`` object slots in ``@examine``, ``@move``, and ``@create from``."""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import objref

SYS = 0


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    db, alice = game.db, game.players["Alice"]
    # Create three balls: red (carried), blue (on an open table), and green (in the room).
    for line in (
        "@create a red ball",
        "@create a blue ball",
        "@create a green ball",
        "@create container called a wooden table",
        "open table",
        "put blue ball on table",
        "drop table",
        "drop green ball",
    ):
        assert game.do("Alice", line) == ("done", None), line
    assert db.get_value(game.named("a wooden table"), "shows_contents") is True
    assert alice and objref
    game.heard()
    return game


def examined(game) -> str:
    """Run ``line`` as Alice and return the first output line from ``@examine``."""
    return game.heard()["Alice"][0]


def test_examine_names_by_my_an_ordinal_a_pronoun_where_it_is_and_an_answer(game):
    red, blue, green = (game.named(f"a {c} ball") for c in ("red", "blue", "green"))
    for line, oid in [
        ("@examine my ball", red),  # carried by Alice
        ("@exam second ball", green),  # ordered carried first, then room
        ("@examine it", green),  # last referenced object
        ("@examine ball on table", blue),  # nested container path
        ("@examine #" + str(blue), blue),
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert examined(game).startswith(f"{game.db.name(oid)} (#{oid}) is a generic thing"), line
    # Ambiguous @examine prompts for disambiguation and accepts the next line.
    assert game.do("Alice", "@examine ball") == (
        "failed",
        f'Which "ball" do you mean: a red ball (#{red}) or a green ball (#{green})?',
    )
    game.heard()
    assert game.do("Alice", "2") == ("done", None)
    assert examined(game).startswith(f"a green ball (#{green})")
    # Unresolved IDs and names return standard @examine error messages.
    assert game.do("Alice", "@examine #99999") == ("failed", "There is no #99999.")
    assert game.do("Alice", "@examine zebra") == ("failed", 'I see no "zebra" here.')
    assert game.do("Alice", "@examine pin on table") == ("failed", 'I see no "pin on table" here.')


def test_move_names_what_and_where_by_their_slots_and_nowhere_by_its_word(game):
    db = game.db
    red, blue, green = (game.named(f"a {c} ball") for c in ("red", "blue", "green"))
    table, start = game.named("a wooden table"), game.sys("start_room")
    assert game.do("Alice", "@move my ball to table") == ("done", None)
    assert game.where(red) == table
    assert game.heard()["Alice"] == [f"You move a red ball (#{red}) to a wooden table (#{table})."]
    assert game.do("Alice", "@move second ball on table to me") == ("done", None)  # container item order
    assert game.where(red) == game.players["Alice"]
    assert game.do("Alice", "@move it into here") == ("done", None)  # last referenced ball
    assert game.where(red) == start
    assert game.do("Alice", "@move ball on table to nowhere") == ("done", None)
    assert game.where(blue) is None
    game.heard()
    # Ambiguous @move prompts for disambiguation and executes with the reply.
    assert game.do("Alice", "@move ball to table") == (
        "failed",
        f'Which "ball" do you mean: a green ball (#{green}) or a red ball (#{red})?',  # room contents order
    )
    assert game.do("Alice", "green") == ("done", None)
    assert game.where(green) == table
    # Literal 'to nowhere' pattern beats matching an object named 'nowhere box'.
    assert game.do("Alice", "@create a nowhere box") == ("done", None)
    assert game.do("Alice", "@move green ball on table to nowhere") == ("done", None)
    assert game.where(green) is None
    # Invalid @move targets produce standard refusal messages.
    for line, said in [
        ("@move lantern to #9999", 'I see no "lantern" here.'),
        ("@move red ball to #9999", "There is no #9999."),
        ("@move red ball to zebra", 'I see no "zebra" here.'),
        ("@move me to here", "You can't @move yourself. Walk, or type home."),
        ("@move red ball to red ball", "You can't move a red ball into something inside it."),
    ]:
        assert game.do("Alice", line) == ("failed", said), line
    assert db.valid(red)


def test_create_from_names_its_parent_by_its_slot(game):
    db = game.db
    red, blue, green = (game.named(f"a {c} ball") for c in ("red", "blue", "green"))
    for line, parent, name in [
        ("@create from ball on table called a blue marble", blue, "a blue marble"),
        ("@create from my ball called a red marble", red, "a red marble"),
        ("@create from it called a red bead", red, "a red bead"),
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert db.obj(game.named(name))["parent"] == parent, line
    game.heard()
    assert game.do("Alice", "@create from green called a green marble") == ("done", None)
    assert db.obj(game.named("a green marble"))["parent"] == green
    # Ambiguous '@create from marble' asks which instead of falling through to '@create <kind>'.
    marbles = [game.named("a blue marble"), game.named("a red marble"), game.named("a green marble")]
    asked = game.do("Alice", "@create from marble called a dull marble")
    assert asked == (
        "failed",
        'Which "marble" do you mean: '
        + ", ".join(f"{db.name(m)} (#{m})" for m in marbles[:2])
        + f" or {db.name(marbles[2])} (#{marbles[2]})?",
    )
    assert game.do("Alice", "3rd") == ("done", None)
    assert db.obj(game.named("a dull marble"))["parent"] == marbles[2]
    assert game.do("Alice", "@create from #9999 called a ghost") == ("failed", "There is no #9999.")
    assert game.do("Alice", "@create from zebra called a ghost") == ("failed", 'I see no "zebra" here.')
