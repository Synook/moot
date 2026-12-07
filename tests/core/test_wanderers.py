"""Tests for non-player objects traversing exits via their own inherited verbs (wanderers).

Verifies that ``exit.use(this)`` works when called from a prototype verb running on a child owned by another
player, respects room and door locks, refuses third-party callers, and never applies to players.
"""

from __future__ import annotations

import pytest
from game import Game, new_game

from moot.runtime import objref

# Prototype verb that walks ``this`` through the exit matching ``this.heading``.
WANDER = """
def wander():
    here = this.location
    way = here.find_exit(this.heading) if valid(here) else None
    if way is not None:
        way.use(this)
"""

# Third-party object verb attempting to push another object through the north exit.
PUSH = """
def push(thing):
    thing.location.find_exit('north').use(thing)
"""


@pytest.fixture
def game(runtime) -> Game:
    game = new_game(runtime)
    game.join("Carol")
    return game


def wanderers(game: Game) -> tuple[int, int, int]:
    """Create Alice's fertile wanderer prototype, Bob's child minstrel, and The Garden north; return IDs."""
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "@create a generic wanderer") == ("done", None)
    proto = game.named("a generic wanderer")
    assert game.do("Alice", "@fertile wanderer") == ("done", None)
    db.add_prop(proto, "heading", "north", owner=alice, perms="rc")
    game.builder_verb(proto, WANDER, "Alice")
    assert game.do("Bob", f"@create from #{proto} called a minstrel") == ("done", None)
    minstrel = game.named("a minstrel")
    assert game.do("Bob", "drop minstrel") == ("done", None)
    game.heard()
    return proto, minstrel, game.named("The Garden")


def run_schedule(game: Game, who: str, thing: int, verb: str):
    """Schedule ``thing.verb`` as ``who``, run it once, and return the task outcome."""
    due = game.server.schedule(game.players[who], thing, verb, every=60)
    [(_task, outcome)] = game.server.run_schedules(due)
    return outcome


def test_a_wanderer_made_from_anothers_prototype_walks_by_its_owners_schedule(game):
    # Alice's inherited wander runs on Bob's minstrel (``this``), so exit.use moves it and announces travel.
    _proto, minstrel, garden = wanderers(game)
    assert run_schedule(game, "Bob", minstrel, "wander") == ("done", None)
    assert game.where(minstrel) == garden
    assert game.heard() == {name: ["a minstrel goes north."] for name in ("Alice", "Bob", "Carol")}
    # Calling exit.use from a different object's verb uses caller permissions and is refused.
    alice, start = game.players["Alice"], game.sys("start_room")
    game.server.move_object(game.players["Bob"], minstrel, start)
    assert game.do("Alice", "@create a whistle") == ("done", None)
    whistle = game.named("a whistle")
    game.builder_verb(whistle, PUSH, "Alice")
    game.heard()
    kind, detail = game.server.command(alice, whistle, "push", [objref(minstrel)])
    assert (kind, detail.split("\n")[-1]) == ("error", f"PermissionError: #{alice} may not move #{minstrel}")
    assert game.where(minstrel) == start and set(game.heard()) == {"Alice"}  # only Alice gets the traceback


def test_a_locked_room_bob_cant_enter_and_a_locked_door_still_keep_his_wanderer_out(game):
    db = game.db
    _proto, minstrel, garden = wanderers(game)
    start = game.sys("start_room")
    # A locked room that rejects Bob also rejects Bob's wanderer.
    db.set_value(garden, "locked", True)
    assert run_schedule(game, "Bob", minstrel, "wander") == ("failed", "The Garden is locked.")
    assert game.where(minstrel) == start
    db.set_value(garden, "allowed", [objref(game.players["Bob"])])  # allowing Bob allows his wanderer
    assert run_schedule(game, "Bob", minstrel, "wander") == ("done", None)
    assert game.where(minstrel) == garden
    # A locked door still blocks a wanderer that does not carry its key.
    assert game.do("Alice", "@create a brass key") == ("done", None)
    key = game.named("a brass key")
    alice = game.players["Alice"]
    game.server.make_object(alice, game.sys("locked_door"), "an oak door", {"key": f"#{key}"}, "inventory")
    assert game.do("Alice", "@dig east through oak door to The Vault") == ("done", None)
    db.set_value(minstrel, "heading", "east")
    game.server.move_object(game.players["Bob"], minstrel, start)
    assert game.where(minstrel) == start
    assert run_schedule(game, "Bob", minstrel, "wander") == ("failed", "The way east is locked.")
    assert game.where(minstrel) == start


def test_a_player_is_moved_as_before_by_go_and_never_by_a_verb_on_a_players_prototype(game):
    db = game.db
    alice, bob = game.players["Alice"], game.players["Bob"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden, start = game.named("The Garden"), game.sys("start_room")
    # A verb on a player prototype cannot bypass exit.use permission checks to move a player.
    rambler = db.create(game.sys("player"), owner=alice)
    db.set_fertile(rambler, True)
    db.add_prop(rambler, "heading", "north", owner=alice, perms="rc")
    game.builder_verb(rambler, WANDER.replace("wander", "stroll"), "Alice")
    assert game.do("Bob", f"@chparent me to #{rambler}") == ("done", None)
    assert game.do("Bob", "go north") == ("done", None) and game.where(bob) == garden
    assert game.do("Bob", "south") == ("done", None) and game.where(bob) == start
    # Scheduled under Alice's task, stroll cannot move Bob.
    kind, detail = run_schedule(game, "Alice", bob, "stroll")
    assert (kind, detail.split("\n")[-1]) == ("error", f"PermissionError: #{alice} may not move #{bob}")
    assert game.where(bob) == start
    # Even invoked from Bob's own eval, Alice's prototype verb cannot move Bob.
    assert game.do("Bob", ";me.stroll()")[0] == "error"
    assert game.where(bob) == start
