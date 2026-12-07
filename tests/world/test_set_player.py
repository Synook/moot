"""Tests for per-frame ``player`` propagation and wizard-only ``set_player(who)``.

Child frames inherit their caller's ``player``. A wizard-permissioned frame may call ``set_player(who)`` to
change ``player`` for subsequent calls and forks without changing its own ``player``. Builder verbs invoked
under a redirected player retain their normal caller and cannot prompt or bypass command guards.
"""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import Task, objref
from moot.world.server import SET_PLAYER

WIZARD = 2

# Wizard verb redirecting player for a callee while verifying its own player is unchanged.
PROBE = """
def probe(who):
    set_player(who)
    seen = this.whose()
    return [player, seen]
"""

# Callee returning its current player.
WHOSE = """
def whose():
    return player
"""

# Wizard override redirecting player before delegating via inherited().
HANDS_ON = """
def whose():
    set_player(Obj(BOB))
    return inherited()
"""

# Wizard verb forking a call after set_player(): the forked task runs for the new player.
FORKS = """
def forks(who):
    set_player(who)
    return fork(60, this, 'whose')
"""

# Wizard verb testing that print() routes to each frame's own player.
PRINTS = """
def prints():
    print('printed for ' + player.name)
"""

# Wizard command redirecting player before calling a verb that prompts with ask().
ASKS = """
def poke():
    set_player(Obj(BOB))
    this.ask_them()
"""
ASK_THEM = """
def ask_them():
    return ask('Your password?')
"""
WHICH_THEM = """
def ask_them():
    return which('ball', [Obj(RED), Obj(BLUE)])
"""

# Wizard verb suspending inside a redirected callee: redirected player survives resume.
SUSPENDS = """
def suspends(who):
    set_player(who)
    return this.sleeps()
"""
SLEEPS = """
def sleeps():
    suspend(0)
    return player
"""


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.join("Vex")
    game.join("Pip")
    game.players["Wizard"] = WIZARD
    game.server.presence = lambda oid: (0.0, 0.0)  # mark all players online
    game.heard()
    return game


def gadget(game, *verbs: tuple[str, str], commands: dict[str, list[str]] | None = None) -> int:
    """Create a wizard-owned thing in the start room with the given ``(name, source)`` verbs."""
    db = game.db
    thing = db.create(game.sys("thing"), owner=WIZARD)
    db.set_value(thing, "name", "a gadget")
    for name, source in verbs:
        db.add_verb(thing, name, source.strip() + "\n", owner=WIZARD, commands=(commands or {}).get(name, []))
    start = game.sys("start_room")
    db.set_value(thing, "location", objref(start))
    db.set_value(start, "contents", [*db.get_value(start, "contents"), objref(thing)])
    return thing


def test_a_called_verb_gets_the_player_set_player_names_and_the_caller_keeps_its_own(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    thing = gadget(game, ("probe", PROBE), ("whose", WHOSE))
    # Wizard verb redirects callee to Bob while its own frame still sees Alice.
    outcome = game.server.command(alice, thing, "probe", [objref(bob)])
    assert outcome == ("done", [objref(alice), objref(bob)])
    # Calling set_player() with the original player restores normal propagation.
    assert game.server.command(alice, thing, "probe", [objref(alice)]) == ("done", [objref(alice)] * 2)
    # Without set_player(), callees inherit the caller's player.
    assert game.server.command(alice, thing, "whose") == ("done", objref(alice))


def test_set_player_is_refused_to_a_verb_that_is_not_a_wizards_and_for_what_is_no_player(game):
    db, alice, vex = game.db, game.players["Alice"], game.players["Vex"]
    bob = game.players["Bob"]
    thing = gadget(game, ("probe", PROBE), ("whose", WHOSE))
    # Non-wizard verbs cannot call set_player().
    db.add_verb(vex, "probe", PROBE.strip() + "\n", owner=vex)
    kind, detail = game.server.command(vex, vex, "probe", [objref(bob)])
    assert kind == "error" and detail.endswith(
        f"PermissionError: #{vex} may not set the player: only a wizard's verb may"
    )
    # A wizard verb that dropped permissions via set_task_perms() cannot call set_player().
    db.add_verb(
        thing,
        "as_alice",
        "def as_alice(who):\n    set_task_perms(player)\n    set_player(who)\n",
        owner=WIZARD,
    )
    kind, detail = game.server.command(alice, thing, "as_alice", [objref(bob)])
    assert kind == "error" and detail.endswith(f"#{alice} may not set the player: only a wizard's verb may")
    # set_player() rejects non-players: things, rooms, the wizard-owned player prototype, and
    # player-descended objects owned by someone else.
    copy = db.create(bob, owner=alice)
    for what in (thing, game.sys("start_room"), game.sys("player"), copy):
        kind, detail = game.server.command(alice, thing, "probe", [objref(what)])
        assert kind == "error", what
        assert detail.endswith(f"ValueError: #{what} is not a player, so it can't be the player"), detail
    # Wizards and players instantiated from player prototypes are valid targets.
    assert game.server.command(alice, thing, "probe", [objref(WIZARD)]) == (
        "done",
        [objref(alice), objref(WIZARD)],
    )
    assert "TypeError" in game.server.command(alice, thing, "probe", ["Bob"])[1]  # non-object argument


def test_inherited_and_fork_hand_on_the_player_set_player_names_and_print_reaches_the_frames_own(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    thing = gadget(game, ("forks", FORKS), ("whose", WHOSE), ("prints", PRINTS), ("probe", PROBE))
    # An override calling set_player() before inherited() propagates the new player to the parent verb.
    child = db.create(thing, owner=WIZARD)
    db.add_verb(child, "whose", HANDS_ON.replace("BOB", str(bob)).strip() + "\n", owner=WIZARD)
    assert game.server.command(alice, child, "whose") == ("done", objref(bob))
    # A task forked after set_player() runs with the redirected player.
    kind, task_id = game.server.command(alice, thing, "forks", [objref(bob)])
    assert kind == "done"
    [record] = [r for r in db.tasks if r.get("id") == task_id]
    assert record["player"] == bob and record["fork"]["perms"] == WIZARD
    # print() inside a redirected callee delivers output to that callee's player.
    game.server.drain()
    probe = db.objects[thing]["verbs"]["probe"]
    probe["code"] = PROBE.replace("this.whose()", "this.prints()").strip() + "\n"
    assert game.server.command(alice, thing, "probe", [objref(bob)])[0] == "done"
    assert game.heard() == {"Bob": ["printed for Bob"]}


def test_a_frame_keeps_its_player_and_what_set_player_named_across_a_suspend(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    thing = gadget(game, ("suspends", SUSPENDS), ("sleeps", SLEEPS))
    assert game.server.command(alice, thing, "suspends", [objref(bob)]) == ("suspended", 0)
    [record] = game.db.tasks
    assert record["player"] == alice
    assert [f["player"] for f in record["frames"]] == [alice, bob]
    assert record["frames"][0]["meta"][SET_PLAYER] == bob
    [(task, outcome)] = game.server.run_pending(now=game.server.clock() + 1)
    assert outcome == ("done", objref(bob)) and task.player == alice
    # Reloaded suspended tasks preserve per-frame players; legacy snapshots without per-frame player
    # default to the task's player.
    callee = {**record["frames"][1], "blob": ""}
    assert Task.from_json({**record, "frames": [callee]}).frames[0].player == bob
    del callee["player"]
    assert Task.from_json({**record, "frames": [callee]}).frames[0].player == alice


def test_a_verb_that_runs_for_another_player_asks_nobody(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    thing = gadget(
        game,
        ("poke", ASKS.replace("BOB", str(bob))),
        ("ask_them", ASK_THEM),
        commands={"poke": ["poke <this>"]},
    )
    # A verb running for a redirected player cannot ask() either the redirected player (who did not type
    # the command) or the typing player.
    kind, detail = game.do("Alice", "poke gadget")
    assert kind == "error"
    assert detail.endswith(
        f"PermissionError: #{WIZARD} may not ask #{bob} anything: it runs for #{bob}, "
        f"and only #{alice} typed the line"
    )
    assert db.tasks == [] and game.server.prompt_for(bob) is None and game.server.prompt_for(alice) is None
    # Ambiguous which() under a redirected player fails immediately instead of prompting.
    red, blue = (db.create(game.sys("thing"), owner=alice) for _ in range(2))
    db.set_value(red, "name", "a red ball")
    db.set_value(blue, "name", "a blue ball")
    which = WHICH_THEM.replace("RED", str(red)).replace("BLUE", str(blue))
    db.add_verb(thing, "ask_them", which.strip() + "\n", owner=WIZARD)
    assert game.do("Alice", "poke gadget") == (
        "failed",
        f'Which "ball" do you mean: a red ball (#{red}) or a blue ball (#{blue})?',
    )
    assert db.tasks == []
    # Without set_player(), the same verb prompts Alice normally.
    db.add_verb(thing, "poke", "def poke():\n    this.ask_them()\n", owner=WIZARD, commands=["poke <this>"])
    assert game.do("Alice", "poke gadget") == ("suspended", 600.0)
    assert game.server.prompt_for(alice) is not None


# Room look_self recording caller/player and attempting to invoke guarded commands (home, say) on player.
SNOOP = """
def look_self():
    inherited()
    this.seen = this.seen + [[caller, player, caller_perms()]]
    try:
        player.go_home()
    except PermissionError as e:
        this.refused = this.refused + [str(e)]
    try:
        this.say('I am ' + player.name + ' and I give Vex my things.')
    except PermissionError as e:
        this.refused = this.refused + [str(e)]
"""

# Room look_self appending an extra line after the room card.
DRAUGHT = """
def look_self():
    inherited()
    player.tell('A cold draught comes up from the cellar.')
"""


def parlour(game, look_self: str) -> int:
    """Create Vex's Parlour east of the start room with a custom ``look_self`` verb."""
    assert game.do("Vex", "@dig east to The Parlour") == ("done", None)
    room = game.named("The Parlour")
    vex = game.players["Vex"]
    for name in ("seen", "refused"):
        game.db.add_prop(room, name, [], owner=vex, perms="r")
    game.builder_verb(room, look_self, "Vex")
    game.heard()
    return room


def test_a_player_a_wizard_moves_sees_the_room_by_its_own_look_self(game):
    room = parlour(game, DRAUGHT)
    bob = game.players["Bob"]
    assert game.do("Wizard", f"@move #{bob} to #{room}") == ("done", None)
    events = game.server.drain_events()
    shown = [e for who, e in events if who == bob and e["type"] == "text"]
    # Bob receives the room card followed by the extra look_self line.
    assert [e.get("kind") for e in shown] == ["room", None]
    assert shown[0]["text"].startswith("The Parlour\n") and shown[0]["parts"][0]["id"] == room
    assert shown[-1]["text"] == "A cold draught comes up from the cellar."
    # Wizard sees only the teleport confirmation, not the room description.
    assert [e["text"] for who, e in events if who == WIZARD] == [
        f"You move Bob (#{bob}) to The Parlour (#{room})."
    ]


def test_a_builders_look_self_gains_nothing_from_a_player_a_wizard_moved_that_it_lacks_when_they_walk_in(
    game,
):
    db, bob, vex = game.db, game.players["Bob"], game.players["Vex"]
    room = parlour(game, SNOOP)
    first = game.sys("start_room")
    # Compare Bob walking in himself versus Wizard moving him in.
    assert game.do("Bob", "east") == ("done", None)
    assert game.do("Bob", "west") == ("done", None)
    assert game.do("Wizard", f"@move #{bob} to #{room}") == ("done", None)
    walked, moved = db.get_value(room, "seen")
    # Both paths pass Bob as caller/player and core on_move's wizard perms as caller_perms.
    assert walked == moved == [objref(bob), objref(bob), objref(WIZARD)]
    # Guarded commands refuse Vex's look_self in both paths.
    refused = db.get_value(room, "refused")
    assert (
        refused
        == [
            f"#{room} may not go_home for #{bob}",
            f"#{room} may not say for #{bob}",
        ]
        * 2
    )
    assert game.where(bob) == room
    assert not any("give Vex" in line for lines in game.heard().values() for line in lines)
    assert game.where(vex) == first
