"""Tests for ``@eject <person>``: removing a visitor from an owned room.

Covers permission restrictions (owner/wizard only; cannot eject self, admins, or wizards), destination
fallback (home -> start room -> nowhere), bypassing room/visitor traps, and customizable messages.
"""

from __future__ import annotations

import pytest
from core_helpers import FIRST_ROOM, TRAP
from game import new_game

from moot.runtime import objref
from moot.world import permissions

WIZARD = 2

# Player before_move vetoing non-self moves; @eject must still bypass it.
STAY = """
def before_move(event):
    if event.subject == this and caller != this:
        fail('Pip will not budge.')
"""

# Destination room before_move that refuses all incoming arrivals.
NO_VACANCY = """
def before_move(event):
    if event.destination == this and event.subject != owner(this):
        fail('No vacancy.')
"""

# Item in the start room vetoing Pip's arrival when moved by a room.
RIG = """
def before_move(event):
    if event.destination == this.location and event.subject == owner(this) and isa(event.actor, sys.room):
        fail('Not here either.')
"""


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.join("Vex")
    game.join("Pip")
    game.players["Wizard"] = WIZARD
    game.server.presence = lambda oid: (0.0, 0.0)  # mark all players online
    return game


def parlour(game) -> tuple[int, int]:
    """Create Vex's Parlour east of start with Vex, Pip, and Alice inside; return ``(room, start)``."""
    first = game.sys("start_room")
    assert game.do("Vex", "@dig east to The Parlour") == ("done", None)
    room = game.named("The Parlour")
    for name in ("Vex", "Pip", "Alice"):
        assert game.do(name, "east") == ("done", None)
        assert game.where(game.players[name]) == room
    game.heard()
    game.server.drain_events()
    return room, first


def test_the_owner_ejects_someone_who_goes_to_the_first_room_and_sees_it(game):
    room, first = parlour(game)
    pip = game.players["Pip"]
    assert game.do("Vex", "@eject Pip") == ("done", None)
    assert game.where(pip) == first
    events = game.server.drain_events()
    to_pip = [e for who, e in events if who == pip]
    # Pip receives the ejection notice, updated location, and destination room card (all attributed to Vex).
    vex = [{"id": game.players["Vex"], "name": "Vex"}]
    assert (to_pip[0]["text"], to_pip[0]["via"]) == ("Vex ejects you from The Parlour.", vex)
    assert [(e["type"], e.get("kind")) for e in to_pip[1:]] == [("location", None), ("text", "room")]
    assert to_pip[2]["text"].split("\n") == [*FIRST_ROOM, "Bob is here."]
    assert to_pip[2]["parts"][0]["id"] == to_pip[1]["id"] == first
    assert [e.get("via") for e in to_pip] == [vex, None, vex]
    heard = {game.db.name(who): [] for who, _e in events}
    for who, e in events:
        if e["type"] == "text" and e.get("kind") != "room":
            heard[game.db.name(who)].append(e["text"])
    assert heard["Vex"] == ["You eject Pip from The Parlour."]
    assert heard["Alice"] == ["Vex ejects Pip."]  # eject message replaces leave_msg
    # Destination room announces Pip's arrival to players there.
    assert heard["Bob"] == ["Pip arrives."]
    # @eject does not ban re-entry; locking the room keeps visitors out.
    assert game.do("Pip", "east") == ("done", None)
    assert game.do("Vex", "@lock here") == ("done", None)
    assert game.do("Vex", "@eject Pip") == ("done", None)
    assert game.do("Pip", "east") == ("failed", "The Parlour is locked.")


def test_nobody_but_the_owner_or_a_wizard_ejects_and_nobody_ejects_a_wizard_an_admin_or_themself(game):
    room, _first = parlour(game)
    pip, alice = game.players["Pip"], game.players["Alice"]
    assert game.do("Alice", "@eject Pip") == (
        "failed",
        "You can't eject anyone from The Parlour. It isn't yours.",
    )
    assert game.do("Vex", "@eject Vex") == ("failed", "You can't eject yourself. Type home to leave.")
    assert game.do("Vex", "@eject me") == ("failed", "You can't eject yourself. Type home to leave.")
    game.db.set_value(alice, permissions.GRANTS, ["admin"])
    assert game.do("Vex", "@eject Alice") == ("failed", "You can't eject Alice, an admin.")
    assert game.do("Wizard", f"@go #{room}") == ("done", None)
    assert game.do("Vex", "@eject Wizard") == ("failed", "You can't eject Wizard, a wizard.")
    # Absent players fail with 'isn't here.'.
    assert game.do("Vex", "@eject Bob") == ("failed", "Bob isn't here.")
    assert game.do("Vex", "@eject lamp") == ("failed", 'I see nobody called "lamp" here.')
    assert all(game.where(p) == room for p in (pip, alice, WIZARD))
    # Wizards can eject from any room; help shows @eject only to room owners and wizards.
    assert game.do("Wizard", "@eject Pip") == ("done", None)
    assert game.where(pip) != room
    game.heard()
    assert game.do("Vex", "help @eject") == ("done", None)
    assert game.heard()["Vex"][0] == "Make someone or something leave this room of yours."


def test_neither_the_room_nor_what_is_in_it_nor_whom_it_ejects_keeps_them_in(game):
    room, first = parlour(game)
    pip, vex = game.players["Pip"], game.players["Vex"]
    game.builder_verb(room, TRAP, "Vex")  # trap vetoes non-owner moves out of room
    game.builder_verb(pip, STAY, "Pip")
    # Add an item inside the room that vetoes all departures.
    assert game.do("Alice", "@create a sticky mat") == ("done", None)
    assert game.do("Alice", "drop mat") == ("done", None)
    game.builder_verb(game.named("a sticky mat"), TRAP.replace("owner(this)", "this.owner"), "Alice")
    assert game.do("Vex", "@eject Pip") == ("done", None)
    assert game.where(pip) == first and game.where(vex) == room
    # All three traps still veto regular @move and item removal even though @eject bypassed them.
    assert game.do("Wizard", f"@move #{pip} to #{room}") == ("failed", "Pip will not budge.")
    assert game.where(pip) == first
    assert game.do("Alice", "take mat") == ("failed", "A sticky enchantment holds you in The Parlour.")


def test_a_home_that_refuses_sends_them_to_the_first_room_and_a_first_room_that_refuses_too_nowhere(game):
    room, first = parlour(game)
    db, pip, alice = game.db, game.players["Pip"], game.players["Alice"]
    # Set Pip's home to a room that refuses his arrival.
    home = db.create(game.sys("room"), owner=alice)
    db.set_value(home, "name", "The Annex")
    db.set_value(home, "allowed", [objref(pip)])
    db.set_value(pip, "home", objref(home))
    game.builder_verb(home, NO_VACANCY, "Alice")
    assert game.do("Vex", "@eject Pip") == ("done", None)
    assert game.where(pip) == first
    # If the player's home is the current room, @eject falls back to the start room.
    assert game.do("Pip", "east") == ("done", None)
    db.set_value(pip, "home", objref(room))
    assert game.do("Vex", "@eject Pip") == ("done", None)
    assert game.where(pip) == first
    # If even the start room refuses Pip on eject, he falls back to None (and 'home' still reaches start).
    db.set_value(pip, "home", None)
    assert game.do("Pip", "@create a rig") == ("done", None)
    assert game.do("Pip", "drop rig") == ("done", None)
    game.builder_verb(game.named("a rig"), RIG, "Pip")
    assert game.do("Pip", "east") == ("done", None)
    game.heard()
    assert game.do("Vex", "@eject Pip") == ("done", None)
    assert game.where(pip) is None
    assert game.heard()["Pip"] == ["Vex ejects you from The Parlour."]
    assert game.do("Pip", "home") == ("done", None)
    assert game.where(pip) == first


def test_the_owner_sets_what_an_eject_says(game):
    room, _first = parlour(game)
    for line in (
        "@eject_msg here is You show {person} the door.",
        "@oeject_msg here is {name} shows {person} the door of {here}.",
        "@ejected_msg here is {Name} shows you the door. {They} {person} must go.",
    ):
        assert game.do("Vex", line) == ("done", None), line
    game.heard()
    assert game.do("Vex", "@eject Pip") == ("done", None)
    heard = game.heard()
    assert heard["Vex"] == ["You show Pip the door."]
    assert heard["Alice"] == ["Vex shows Pip the door of The Parlour."]
    assert heard["Pip"][0] == "Vex shows you the door. They Pip must go."
    # @messages lists the room's eject message properties.
    assert game.do("Vex", "@messages here") == ("done", None)
    listed = "\n".join(game.heard()["Vex"])
    for name in ("eject_msg", "oeject_msg", "ejected_msg"):
        assert f"@{name} The Parlour is" in listed or f"@{name} here is" in listed, name
