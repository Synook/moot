"""Tests ensuring rooms cannot trap players: a player's own move skips source-room ``before_move`` vetoes.

Destination rooms and traversed exits still run ``before_move``, non-player items can still be held by rooms
or containers, and third-party moves of players still consult the source room.
"""

from __future__ import annotations

import pytest
from game import Game, new_game
from guide_helpers import section

from moot.runtime import objref

WIZARD = 2

# Trapped room before_move that attempts to veto all non-owner departures and item removals.
TRAP = """
def before_move(event):
    if event.source == this and caller_perms() != owner(this):
        fail('A sticky enchantment holds you in ' + this.name + '.')
"""

# Room left() hook recording which objects departed.
ON_LEAVE = """
def left(who):
    this.heard_leave = this.heard_leave + [who]
"""

# Exit before_move counting checks and vetoing traversal while shut.
GATE = """
def before_move(event):
    this.asked = this.asked + 1
    if this.shut and event.actor == this:
        fail('The gate is shut.')
"""


@pytest.fixture
def game(runtime) -> Game:
    game = new_game(runtime)
    game.join("Vex")
    game.join("Pip")
    game.heard()
    return game


def trap(game: Game) -> tuple[int, int]:
    """Create Vex's trapped Parlour east of the start room with Pip inside; return ``(parlour, start)``."""
    first = game.where(game.players["Pip"])
    assert game.do("Vex", "@dig east to The Parlour") == ("done", None)
    parlour = game.named("The Parlour")
    vex = game.players["Vex"]
    game.db.add_prop(parlour, "heard_leave", [], owner=vex, perms="r")
    game.builder_verb(parlour, TRAP, "Vex")
    game.builder_verb(parlour, ON_LEAVE, "Vex")
    assert game.do("Pip", "east") == ("done", None)
    assert game.where(game.players["Pip"]) == parlour
    game.heard()
    return parlour, first


def test_vexs_trap_keeps_no_one_in_by_walking_home_go_or_join(game):
    parlour, first = trap(game)
    pip = game.players["Pip"]
    # Verify Pip can leave via exit, home, @go, and @join.
    for line in ("west", "home", f"@go #{first}", "@join Alice"):
        assert game.do("Pip", line) == ("done", None), line
        assert game.where(pip) == first, line
        assert game.do("Pip", "east") == ("done", None)
        assert game.where(pip) == parlour
    # Source room's post-move left() hook still fires for each departure.
    assert game.db.get_value(parlour, "heard_leave") == [objref(pip)] * 4
    # The room owner can also leave normally.
    assert game.do("Vex", "east") == ("done", None)
    assert game.do("Vex", "west") == ("done", None)


def test_a_room_of_a_wizards_keeps_no_one_in_either(game):
    # Even a wizard-owned room's before_move cannot block a player's own move out.
    parlour, first = trap(game)
    jail = "def before_move(event):\n    if event.source == this:\n        fail('Jailed.')\n"
    game.db.objects[parlour]["owner"] = WIZARD
    game.db.add_verb(parlour, "before_move", jail, owner=WIZARD)
    assert game.do("Pip", "home") == ("done", None)
    assert game.where(game.players["Pip"]) == first


def test_the_room_still_keeps_things_from_leaving_it(game):
    # Non-player items are still subject to source-room before_move vetoes.
    parlour, _first = trap(game)
    assert game.do("Pip", "@create a brass trinket") == ("done", None)
    assert game.do("Pip", "drop trinket") == ("done", None)
    trinket = game.named("a brass trinket")
    assert game.do("Pip", "take trinket") == ("failed", "A sticky enchantment holds you in The Parlour.")
    assert game.where(trinket) == parlour
    # Items already carried in inventory leave with the player.
    assert game.do("Pip", "@create a pebble") == ("done", None)
    assert game.do("Pip", "home") == ("done", None)
    assert game.where(game.named("a pebble")) == game.players["Pip"]


def test_a_player_moved_by_someone_elses_task_is_still_asked_of_the_room_they_leave(game):
    # Moves initiated by another task (not the player's own) still ask source-room before_move.
    parlour, first = trap(game)
    pip = game.players["Pip"]
    source = f"def fetch():\n    move(Obj({pip}), Obj({first}))\n"
    game.db.add_verb(WIZARD, "fetch", source, owner=WIZARD)
    assert game.server.command(WIZARD, WIZARD, "fetch") == (
        "failed",
        "A sticky enchantment holds you in The Parlour.",
    )
    assert game.where(pip) == parlour


def gate(game: Game, shut: bool) -> tuple[int, int]:
    """Attach ``GATE`` to the Parlour's west exit with Pip inside; return ``(gate, parlour)``."""
    assert game.do("Vex", "@dig east to The Parlour") == ("done", None)
    parlour = game.named("The Parlour")
    assert game.do("Vex", "east") == ("done", None)
    [back] = [ref["__obj__"] for ref in game.db.get_value(parlour, "exits")]
    vex = game.players["Vex"]
    game.db.add_prop(back, "asked", 0, owner=vex, perms="r")
    game.db.add_prop(back, "shut", shut, owner=vex, perms="r")
    game.builder_verb(back, GATE, "Vex")
    assert game.do("Pip", "east") == ("done", None)
    game.heard()
    return back, parlour


def test_an_exits_own_lock_still_refuses_walking_through_it_but_not_home(game):
    back, parlour = gate(game, shut=True)
    pip = game.players["Pip"]
    assert game.do("Pip", "west") == ("failed", "The gate is shut.")
    assert game.where(pip) == parlour
    assert game.db.get_value(back, "asked") == 1  # exit asked once directly, not duplicated by room
    # 'home' does not traverse an exit, so exit.before_move is not called.
    assert game.do("Pip", "home") == ("done", None)
    assert game.where(pip) != parlour and game.db.get_value(back, "asked") == 1


def test_the_exit_is_asked_once_however_the_room_left_has_its_before_move(game):
    back, parlour = gate(game, shut=False)
    # Even when source room before_move is skipped, the traversed exit's before_move still vetoes.
    assert game.do("Pip", "west") == ("done", None)
    assert game.db.get_value(back, "asked") == 1
    # A room overriding before_move without inherited() still cannot skip the exit's before_move.
    game.builder_verb(parlour, TRAP, "Vex")
    assert game.do("Pip", "east") == ("done", None)
    game.db.set_value(back, "shut", True)
    assert game.do("Pip", "west") == ("failed", "The gate is shut.")
    assert game.db.get_value(back, "asked") == 2
    # Third-party moves still consult the source room's before_move first.
    pip = game.players["Pip"]
    source = f"def push():\n    Obj({back}).use(Obj({pip}))\n"
    game.db.add_verb(WIZARD, "push", source, owner=WIZARD)
    assert game.server.command(WIZARD, WIZARD, "push")[0] == "failed"
    assert game.db.get_value(back, "asked") == 2 and game.where(pip) == parlour


def test_the_room_a_player_goes_to_is_still_asked(game):
    # Destination room locks still refuse entry from a trapped room.
    parlour, _first = trap(game)
    assert game.do("Alice", "@dig north to The Vault") == ("done", None)
    vault = game.named("The Vault")
    game.db.set_value(vault, "locked", True)
    assert game.do("Pip", f"@go #{vault}") == ("failed", "The Vault is locked.")
    assert game.where(game.players["Pip"]) == parlour
    # Custom destination before_move vetoes still block player arrivals.
    refuse = "def before_move(event):\n    if event.destination == this:\n        fail('No.')\n"
    game.db.set_value(vault, "locked", False)
    game.db.add_verb(vault, "before_move", refuse, owner=game.players["Alice"])
    assert game.do("Pip", f"@go #{vault}") == ("failed", "No.")
    assert game.where(game.players["Pip"]) == parlour


def test_the_guides_promise_that_nobody_is_trapped_and_home_works_anywhere(game):
    # Confirm the playing guide documents that players can always leave rooms via 'home'.
    getting_about = section("playing", "Getting about")
    assert "No room can keep you in. Walking out, `home`, `@go` and `@join` always leave" in getting_about
    assert "`home` takes you back from anywhere." in section("playing", "A home of your own")
    assert "No room can trap anyone" in section("programming", "Changing what a room does")
    assert "A room can keep people out, but not in." in section("programming", "Events")
    # Verify 'home' escapes a trapped room.
    _parlour, first = trap(game)
    assert game.do("Pip", "home") == ("done", None)
    assert game.where(game.players["Pip"]) == first
