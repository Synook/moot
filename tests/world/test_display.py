"""Tests for ``get_display_*`` hooks and the ``obvious`` visibility flag on rooms and inventories.

Verifies that display hooks leave raw DB properties intact, and that ``obvious=False`` hides objects from
room looks, cards, and tab completions only when owned by the room/carrier owner or a wizard.
"""

from __future__ import annotations

import pytest
from game import new_game

from moot.core import build_world, make_player
from moot.gateway.api import things_in_reach
from moot.runtime import objref
from moot.world import DB, Server, commands, editing

WIZARD = 2


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.server.presence = lambda oid: (0.0, 0.0)  # mark all players connected
    game.heard()
    return game


def made(game, owner: str, name: str, where: int | None = None, parent: str = "thing") -> int:
    """Create a thing owned by ``owner`` (name or ``'Wizard'``) in ``where`` (defaulting to their room)."""
    db = game.db
    who = WIZARD if owner == "Wizard" else game.players[owner]
    where = game.sys("start_room") if where is None and owner == "Wizard" else where
    where = game.where(who) if where is None else where
    oid = db.create(game.sys(parent), owner=who)
    db.set_value(oid, "name", name)
    db.set_value(oid, "location", objref(where))
    db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(oid)])
    return oid


def room_of(game, owner: str, name: str) -> int:
    """Create a room owned by ``owner``, place Alice and Bob inside, and return its ID."""
    db = game.db
    room = db.create(game.sys("room"), owner=game.players[owner])
    db.set_value(room, "name", name)
    for who in ("Alice", "Bob"):
        oid = game.players[who]
        here = game.where(oid)
        db.set_value(here, "contents", [r for r in db.get_value(here, "contents") if r != objref(oid)])
        db.set_value(oid, "location", objref(room))
        db.set_value(room, "contents", [*db.get_value(room, "contents"), objref(oid)])
    return room


def looked(game, who: str, line: str = "look") -> tuple[list[str], dict | None]:
    """Run ``line`` as ``who`` and return ``(lines, card_or_None)`` including ``things`` and ``exits``."""
    game.server.drain_events()
    assert game.do(who, line) == ("done", None), line
    events = [e for oid, e in game.server.drain_events() if oid == game.players[who]]
    lines = [part for e in events if e["type"] == "text" for part in e["text"].split("\n")]
    cards = [e for e in events if e["type"] == "text" and e.get("kind") == "room"]
    if not cards:
        return lines, None
    things = [p["id"] for p in cards[-1]["parts"] if isinstance(p, dict) and p["kind"] == "thing"]
    return lines, {**cards[-1], "things": things}


def tab(game, who: str) -> list[int]:
    """Return object IDs offered to ``who`` for Tab completion by ``things_in_reach``."""
    return [entry["id"] for entry in things_in_reach(game.db, game.players[who])]


# -- the display hooks ------------------------------------------------------------------------------------


def test_each_display_hook_shapes_what_a_look_shows_and_the_property_stays_the_truth(game):
    # Custom get_display_* hooks control look cards, @exits, and exit lists without mutating raw properties.
    db = game.db
    study = room_of(game, "Alice", "The Study")
    lamp, ball = made(game, "Alice", "a brass lamp", study), made(game, "Alice", "a red ball", study)
    game.builder_verb(lamp, "def get_display_name():\n    return 'a lit lamp'\n", "Alice")
    game.builder_verb(lamp, "def get_display_description():\n    return 'It glows.'\n", "Alice")
    game.builder_verb(
        study,
        f"def get_display_contents():\n    return [t for t in inherited() if t != Obj({ball})]\n",
        "Alice",
    )
    game.builder_verb(study, "def get_display_exits():\n    return [{'direction': 'up'}]\n", "Alice")
    lines, card = looked(game, "Bob")
    assert lines == ["The Study", "A room like any other.", "You see a lit lamp here.", "Alice is here."]
    hers = {"id": game.players["Alice"], "name": "Alice"}  # owner metadata on room card
    assert card["things"] == [lamp]
    assert {"id": lamp, "name": "a lit lamp", "kind": "thing", "owner": hers} in card["parts"]
    assert looked(game, "Bob", "look lamp")[0] == ["a lit lamp", "It glows."]
    assert looked(game, "Bob", "@exits")[0] == ["Obvious exits:", "    up"]
    # Underlying DB contents and raw object names remain untouched.
    assert db.get_value(study, "contents")[-1] == objref(ball) and db.name(lamp) == "a brass lamp"
    assert game.do("Bob", "take ball") == ("done", None)  # hidden items remain targetable by command


def test_a_players_get_display_contents_shapes_carrying_and_their_hands_stay_the_truth(game):
    db = game.db
    alice = game.players["Alice"]
    ring, coin = made(game, "Alice", "a gold ring", alice), made(game, "Alice", "a copper coin", alice)
    game.builder_verb(
        alice,
        f"def get_display_contents():\n    return [t for t in inherited() if t != Obj({coin})]\n",
        "Alice",
    )
    lines = looked(game, "Bob", "look Alice")[0]
    assert lines[-2:] == ["Carrying:", "  a gold ring"]
    assert db.get_value(alice, "contents")[-2:] == [objref(ring), objref(coin)]


@pytest.mark.parametrize("old", ["get_name", "get_description", "get_contents", "get_exits"])
def test_a_verb_named_like_an_old_hook_is_ignored_by_display(runtime, old):
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    room = db.get_value(alice, "location")["__obj__"]
    lamp = db.create(db.get_value(0, "thing")["__obj__"], owner=alice)
    db.set_value(lamp, "name", "a brass lamp")
    db.set_value(lamp, "location", objref(room))
    db.set_value(room, "contents", [*db.get_value(room, "contents"), objref(lamp)])
    shown = {
        "get_name": (lamp, "def get_name():\n    return 'a lit lamp'\n"),
        "get_description": (room, "def get_description():\n    return 'Dark.'\n"),
        "get_contents": (room, "def get_contents():\n    return []\n"),
        "get_exits": (room, "def get_exits():\n    return [{'direction': 'up'}]\n"),
    }
    oid, source = shown[old]
    with db.writing_core():  # start_room is core-owned (but unlocked)
        db.add_verb(oid, old, source, owner=WIZARD)
    server = Server(db, runtime)
    assert server.run_command(alice, "look") == ("done", None)
    told = [text for _who, text in server.drain()]
    assert told[:3] == ["The First Room", db.get_value(room, "description"), "You see a brass lamp here."]
    assert server.run_command(alice, "@exits") == ("done", None)
    assert server.drain() == [(alice, "There are no obvious exits.")]


# -- obvious ------------------------------------------------------------------------------------------------


def test_a_thing_of_the_rooms_owner_that_is_not_obvious_is_left_out_of_the_list_the_card_and_tab(game):
    # Setting obvious=False hides Alice's trapdoor from room look, card, and Tab completions while leaving it
    # targetable by commands and visible in the object editor.
    db = game.db
    alice, bob = game.players["Alice"], game.players["Bob"]
    study = room_of(game, "Alice", "The Study")
    trapdoor, rug = made(game, "Alice", "a trapdoor", study), made(game, "Alice", "a rug", study)
    assert db.get_value(trapdoor, "obvious") is True  # things default to obvious=True
    editing.write_prop(db, alice, trapdoor, "obvious", False)
    for who in ("Alice", "Bob"):
        lines, card = looked(game, who)
        assert lines[2] == "You see a rug here.", who
        assert card["things"] == [rug], who
        assert trapdoor not in tab(game, who) and rug in tab(game, who), who
    assert looked(game, "Bob", "look trapdoor")[0] == ["a trapdoor", "You see nothing special."]
    assert looked(game, "Bob", "look at the trapdoor")[0][0] == "a trapdoor"
    assert objref(trapdoor) in db.get_value(study, "contents")
    assert {"id": trapdoor, "name": "a trapdoor"} in editing.describe(db, bob, study)["contents"]
    # Restoring obvious=True makes the item visible again.
    editing.write_prop(db, alice, trapdoor, "obvious", True)
    assert looked(game, "Bob")[0][2] == "You see a trapdoor and a rug here."


def test_a_wizards_thing_is_hidden_anywhere_and_anyone_elses_hidden_thing_is_still_listed(game):
    # Non-owner objects with obvious=False stay visible in another player's room (preventing hidden spies);
    # only the room owner's or a wizard's items can be hidden.
    db = game.db
    study = room_of(game, "Alice", "The Study")
    ear = made(game, "Bob", "a brass ear", study)
    eye = made(game, "Wizard", "an eye", study)
    for oid in (ear, eye):
        db.set_value(oid, "obvious", False)
    lines, card = looked(game, "Alice")
    assert lines[2] == "You see a brass ear here."
    assert card["things"] == [ear]
    assert ear in tab(game, "Alice") and eye not in tab(game, "Alice")
    assert commands.hidden(db, study, eye) and not commands.hidden(db, study, ear)


def test_a_players_carrying_leaves_out_a_hidden_thing_of_theirs_or_a_wizards_and_lists_anyone_elses(game):
    # Inventory display follows the same ownership rule: Alice's and wizards' hidden items stay hidden when
    # others look or Tab-complete 'Alice's ...', while Bob's hidden item in Alice's inventory remains visible.
    db = game.db
    alice = game.players["Alice"]
    purse = made(game, "Alice", "a silk purse", alice)
    note = made(game, "Alice", "a secret note", alice)
    pin = made(game, "Bob", "a tin pin", alice)
    badge = made(game, "Wizard", "a badge", alice)
    for oid in (note, pin, badge):
        db.set_value(oid, "obvious", False)
    lines = looked(game, "Bob", "look Alice")[0]
    assert lines[-3:] == ["Carrying:", "  a silk purse", "  a tin pin"]
    offered = {entry["id"]: entry for entry in things_in_reach(db, game.players["Bob"])}
    assert not {note, badge} & set(offered) and {purse, pin} <= set(offered)
    assert offered[purse]["where"] == "carried"
    assert commands.hidden(db, alice, badge) and not commands.hidden(db, alice, pin)
    assert {purse, note, pin, badge} <= set(tab(game, "Alice"))  # Alice always sees all of her own items
    assert game.do("Alice", "inventory") == ("done", None)
    assert "a secret note" in "\n".join(game.heard()["Alice"])


def test_what_is_inside_a_hidden_thing_is_left_out_of_tab_and_named_by_where_it_is(game):
    # Hiding an open chest also omits its contents from Tab completion while keeping both targetable.
    db = game.db
    study = room_of(game, "Alice", "The Study")
    chest = made(game, "Alice", "an iron chest", study)
    coin = made(game, "Alice", "a gold coin", chest)
    db.set_value(chest, "shows_contents", True)
    assert {chest, coin} <= set(tab(game, "Bob"))
    db.set_value(chest, "obvious", False)
    assert not {chest, coin} & set(tab(game, "Bob"))
    assert looked(game, "Bob", "look coin in chest")[0][0] == "a gold coin"


def test_a_look_leaves_out_what_was_recycled_and_what_is_no_object_whatever_a_room_gives(game):
    # Both get_display_contents and look_self safely skip recycled IDs and non-object values.
    db = game.db
    study = room_of(game, "Alice", "The Study")
    gone, kept = made(game, "Alice", "a paper boat", study), made(game, "Alice", "a red ball", study)
    db.recycle(gone)
    db.set_value(study, "contents", [*db.get_value(study, "contents"), objref(gone)])
    assert looked(game, "Bob")[0][2] == "You see a red ball here."
    assert kept in tab(game, "Bob")
    game.builder_verb(study, "def get_display_contents():\n    return this.contents + [3, 'x']\n", "Alice")
    lines, card = looked(game, "Bob")
    assert lines[2:] == ["You see a red ball here.", "Alice is here."]
    assert card["things"] == [kept]
