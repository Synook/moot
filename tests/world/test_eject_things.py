"""Tests for ``@eject <thing>``: returning another player's item from an owned room to its owner.

Covers return placement (owner inventory or nowhere), bypassing source/item traps, refusal rules, name
disambiguation against players, customizable messages, and strict limits on trap-bypassing moves.
"""

from __future__ import annotations

import pytest
from core_helpers import TRAP
from game import keeping, new_game

from moot.runtime import objref
from moot.world import moderation
from moot.world.db import INHERIT

WIZARD = 2

# Item before_move vetoing all moves; @eject must bypass it.
STUCK = """
def before_move(event):
    if event.subject == this:
        fail('The notice will not budge.')
"""

# Room item before_move vetoing any other object leaving the room.
MAT = """
def before_move(event):
    if event.source == this.location and event.subject != this:
        fail('The mat holds it fast.')
"""

# Carried item before_move vetoing incoming items to its holder.
CHARM = """
def before_move(event):
    if event.destination == this.location and event.subject != this:
        fail('The charm wants no company.')
"""

# Player before_move vetoing items sent back by a room.
REFUSE = """
def before_move(event):
    if event.destination == this and isa(event.actor, sys.room):
        fail('Pip wants none of it back.')
"""

# Contained item before_move vetoing movement of its container.
CLINGS = """
def before_move(event):
    if event.subject == this.location:
        fail('The gem clings to the floor.')
"""

# Item on_move trying to smuggle another item out of the trapped room during an eject.
FETCH = """
def on_move(event):
    if event.subject == this and event.destination == player:
        try:
            move(this.gem, player)
            this.fetched = True
        except Failure:
            this.fetched = False
"""

# Item on_move that immediately moves itself back into the room after being moved out.
BOOMERANG = """
def on_move(event):
    if event.subject == this and this.location != this.haunt:
        try:
            move(this, this.haunt)
        except Failure:
            pass
"""

# Wizard helper using set_player(who) then move(what, where).
SENDS = """
def sends(who, what, where):
    set_player(who)
    move(what, where)
"""

# Wizard helper using set_player(who) then delegating to a builder verb.
CALLS = """
def calls(who, what):
    set_player(who)
    what.fetch()
"""

# Builder verb attempting to move itself into the active player's inventory.
FETCHES = """
def fetch():
    move(this, player)
"""

# Verb attempting to move an object to None (nowhere).
SWEEPS = """
def sweep(what):
    move(what, None)
"""

# Builder verb attempting to call set_player() directly (must fail).
NAMES = """
def names(what):
    set_player(player)
    move(what, player)
"""

# Custom room eject override substituting a different target before calling inherited().
OVERRIDE = """
def eject(person=None, thing=None):
    return inherited(None, this.target)
"""

# Third-party object attempting to call room.eject() on the pulling player's behalf.
LEVER = """
def pull():
    player.location.eject(thing=this.target)
"""


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.join("Vex")
    game.join("Pip")
    game.players["Wizard"] = WIZARD
    game.server.presence = lambda oid: (0.0, 0.0)  # mark all players online
    return game


def parlour(game) -> tuple[int, int, int]:
    """Create Vex's Parlour with Vex, Pip, Alice, and Pip's notice; return ``(room, start, notice)``."""
    assert game.do("Vex", "@dig east to The Parlour") == ("done", None)
    room = game.named("The Parlour")
    for name in ("Vex", "Pip", "Alice"):
        assert game.do(name, "east") == ("done", None)
    notice = made(game, "Pip", "a notice from lark")
    game.heard()
    game.server.drain_events()
    return room, game.sys("start_room"), notice


def made(game, who: str, name: str, *, drop: bool = True) -> int:
    """Have ``who`` create ``name`` (and optionally drop it) and return its object ID."""
    assert game.do(who, f"@create {name}") == ("done", None)
    thing = max(oid for oid in game.db.objects if game.db.get_value(oid, "name") == name)
    if drop:
        assert game.do(who, f"drop #{thing}") == ("done", None)
    return thing


def put(game, what: int, holder: int | None) -> None:
    """Move ``what`` into ``holder`` directly in the DB without firing move events."""
    db = game.db
    old = game.where(what)
    if old is not None:
        db.set_value(old, "contents", [c for c in db.get_value(old, "contents") if c != objref(what)])
    db.set_value(what, "location", None if holder is None else objref(holder))
    if holder is not None:
        db.set_value(holder, "contents", [*db.get_value(holder, "contents"), objref(what)])


def gadget(game, *verbs: tuple[str, str]) -> int:
    """Create a wizard-owned object at None with the given ``(name, source)`` verbs."""
    thing = game.db.create(game.sys("thing"), owner=WIZARD)
    for name, source in verbs:
        game.db.add_verb(thing, name, source.strip() + "\n", owner=WIZARD)
    return thing


def toad(game, name: str) -> None:
    """Delete ``name``'s account while keeping their objects (converting them to a former player)."""
    keeping(game).create_account(name, None, game.players[name])
    moderation.delete_player(game.server, game.players[name], "keep")


def told(game) -> dict[str, list[str]]:
    """Return drained non-card text lines per player."""
    out: dict[str, list[str]] = {}
    for who, event in game.server.drain_events():
        if event["type"] == "text" and event.get("kind") != "room":
            out.setdefault(game.db.name(who), []).append(event["text"])
    return out


# -- destination placement and notifications -----------------------------------------------------------------


def test_the_owner_ejects_a_thing_into_its_owners_hands_wherever_they_are_connected_or_not(game):
    room, first, notice = parlour(game)
    pip, vex = game.players["Pip"], game.players["Vex"]
    assert game.do("Pip", "west") == ("done", None)
    game.heard()
    game.server.drain_events()
    assert game.do("Vex", "@eject a notice from lark") == ("done", None)
    assert game.where(notice) == pip and game.where(pip) == first
    events = game.server.drain_events()
    # Item owner receives a tagged Text notice naming the ejector, item, and room.
    [line] = [e for who, e in events if who == pip and e["type"] == "text"]
    assert line["text"] == "Vex ejects a notice from lark from The Parlour. You have it now."
    assert line["via"] == [{"id": vex, "name": "Vex"}]
    marked = [(p["id"], p["kind"]) for p in line["parts"] if isinstance(p, dict)]
    assert marked == [(vex, "player"), (notice, "thing"), (room, "room")]
    heard = {}
    for who, e in events:
        if e["type"] == "text":
            heard.setdefault(game.db.name(who), []).append(e["text"])
    # Only the ejector, room occupants, and item owner are notified; bystanders in other rooms hear nothing.
    assert heard == {
        "Vex": ["You eject a notice from lark from The Parlour."],
        "Alice": ["Vex ejects a notice from lark."],
        "Pip": ["Vex ejects a notice from lark from The Parlour. You have it now."],
    }
    # Offline owners receive the item silently without queuing an event.
    assert game.do("Pip", "east") == ("done", None)
    assert game.do("Pip", "drop notice") == ("done", None)
    assert game.do("Pip", "west") == ("done", None)
    game.server.presence = lambda oid: None if oid == pip else (0.0, 0.0)
    game.server.drain_events()
    assert game.do("Vex", "@eject notice") == ("done", None)
    assert game.where(notice) == pip
    assert "Pip" not in told(game)  # no notification queued for offline owner


def test_a_wizard_ejects_from_the_first_room_what_nobody_else_can(game):
    # Only a wizard (owner of the start room) can eject a player's item left in the start room.
    vex = game.players["Vex"]
    notice = made(game, "Vex", "a notice from lark")
    assert game.do("Alice", "@eject notice") == (
        "failed",
        "You can't eject anything from The First Room. It isn't yours.",
    )
    assert game.do("Wizard", f"@go #{game.sys('start_room')}") == ("done", None)
    assert game.do("Wizard", "@eject notice") == ("done", None)
    assert game.where(notice) == vex


def test_neither_the_thing_nor_the_room_nor_what_is_in_it_nor_what_its_owner_carries_keeps_it(game):
    room, _first, notice = parlour(game)
    pip, alice = game.players["Pip"], game.players["Alice"]
    game.builder_verb(room, TRAP, "Vex")  # trap vetoes non-owner moves out
    game.builder_verb(notice, STUCK, "Pip")
    mat = made(game, "Alice", "a sticky mat")
    game.builder_verb(mat, MAT, "Alice")
    charm = made(game, "Pip", "a charm", drop=False)
    game.builder_verb(charm, CHARM, "Pip")
    assert game.do("Vex", "@eject notice") == ("done", None)
    assert game.where(notice) == pip and game.where(charm) == pip
    # Traps still block normal moves even after @eject bypassed them.
    assert game.do("Wizard", f"@move #{notice} to #{room}") == ("failed", "The notice will not budge.")
    lamp = made(game, "Alice", "a brass lamp", drop=False)
    assert game.do("Alice", "give lamp to Pip") == ("failed", "The charm wants no company.")
    assert game.do("Alice", "drop lamp") == ("done", None)
    assert game.do("Alice", "take lamp") == ("failed", "A sticky enchantment holds you in The Parlour.")
    assert game.where(lamp) == room and game.where(alice) == room


def test_its_owner_alone_is_asked_and_what_they_refuse_goes_nowhere(game):
    _room, _first, notice = parlour(game)
    pip = game.players["Pip"]
    game.builder_verb(pip, REFUSE, "Pip")
    game.builder_verb(notice, STUCK, "Pip")
    assert game.do("Vex", "@eject notice") == ("done", None)
    assert game.where(notice) is None
    # When the owner's before_move refuses the item, it moves to None without sending the returned notice.
    assert told(game) == {
        "Vex": ["You eject a notice from lark from The Parlour."],
        "Alice": ["Vex ejects a notice from lark."],
    }


def test_a_thing_whose_owner_is_gone_goes_nowhere_and_nothing_keeps_it(game):
    room, _first, notice = parlour(game)
    db, pip = game.db, game.players["Pip"]
    game.builder_verb(room, TRAP, "Vex")
    game.builder_verb(notice, STUCK, "Pip")
    toad(game, "Pip")  # convert Pip to former player owning notice
    assert db.owner(notice) == pip and db.get_value(pip, "name") == "Pip (former player)"
    game.server.drain_events()
    assert game.do("Vex", "@eject notice") == ("done", None)
    assert game.where(notice) is None
    assert told(game) == {
        "Vex": ["You eject a notice from lark from The Parlour."],
        "Alice": ["Vex ejects a notice from lark."],
    }


def test_a_container_takes_what_it_holds_along_and_nothing_in_it_keeps_it(game):
    room, _first, _notice = parlour(game)
    pip, alice = game.players["Pip"], game.players["Alice"]
    box = made(game, "Pip", "a box")
    coin = made(game, "Pip", "a coin")
    gem = made(game, "Alice", "a gem")
    put(game, coin, box)
    put(game, gem, box)
    game.builder_verb(gem, CLINGS, "Alice")
    assert game.do("Vex", "@eject box") == ("done", None)
    assert game.where(box) == pip
    assert (game.where(coin), game.where(gem)) == (box, box)
    assert game.db.owner(gem) == alice  # gem stays Alice's inside Pip's box
    assert [c["__obj__"] for c in game.db.get_value(room, "contents")].count(box) == 0


def test_a_thing_that_comes_back_by_its_own_code_is_said_so_and_a_locked_room_keeps_it_out(game):
    # If an ejected item's on_move boomerangs it back into an unlocked room, @eject reports it came back;
    # locking the room stops the boomerang.
    room, _first, notice = parlour(game)
    db, pip = game.db, game.players["Pip"]
    db.add_prop(notice, "haunt", objref(room), owner=pip)
    game.builder_verb(notice, BOOMERANG, "Pip")
    assert game.do("Pip", "west") == ("done", None)
    game.heard()
    assert game.do("Vex", "@eject notice") == (
        "failed",
        "A notice from lark came back. Lock the room with @lock here, then eject it again.",
    )
    assert game.where(notice) == room
    assert "Pip" not in game.heard()
    assert game.do("Vex", "@lock here") == ("done", None)
    assert game.do("Vex", "@eject notice") == ("done", None)
    assert game.where(notice) == pip


def test_a_puppet_is_a_thing_and_goes_back_to_its_owner(game):
    # A builder-owned puppet descending from sys.player is ejected like a thing, back to its owner.
    room, _first, _notice = parlour(game)
    db, pip = game.db, game.players["Pip"]
    puppet = db.create(game.sys("player"), owner=pip)
    db.set_value(puppet, "name", "a puppet")
    put(game, puppet, room)
    game.heard()
    assert game.do("Vex", "@eject puppet") == ("done", None)
    assert game.where(puppet) == pip
    heard = game.heard()
    assert heard["Vex"] == ["You eject a puppet from The Parlour."]
    assert heard["Pip"] == ["Vex ejects a puppet from The Parlour. You have it now."]
    assert "Wizard" not in heard  # no error report sent to wizard


# -- refusal cases ------------------------------------------------------------------------------------------


def test_what_eject_refuses_of_a_thing(game):
    room, first, notice = parlour(game)
    db, bob = game.db, game.players["Bob"]
    # Non-owners cannot eject items from someone else's room.
    assert game.do("Alice", "@eject notice") == (
        "failed",
        "You can't eject anything from The Parlour. It isn't yours.",
    )
    # Cannot eject your own item.
    made(game, "Vex", "a brass lamp")
    assert game.do("Vex", "@eject lamp") == (
        "failed",
        "A brass lamp is yours. Take it, or move it with @move.",
    )
    # Cannot eject items held by anyone, inside a container, or in another room.
    assert game.do("Vex", "take notice") == ("done", None)
    assert game.do("Vex", "@eject notice") == (
        "failed",
        "You have a notice from lark. Drop it, then eject it.",
    )
    assert game.do("Vex", "give notice to Alice") == ("done", None)
    held = "Alice has a notice from lark. You can eject only what is in The Parlour."
    assert game.do("Vex", "@eject Alice's notice") == ("failed", held)
    assert game.do("Vex", f"@eject #{notice}") == ("failed", held)
    box = made(game, "Pip", "a box")
    put(game, notice, box)
    assert game.do("Vex", f"@eject #{notice}") == (
        "failed",
        "A notice from lark is in a box. You can eject only what is in The Parlour.",
    )
    hat = db.create(game.sys("thing"), owner=bob)
    db.set_value(hat, "name", "a hat")
    put(game, hat, first)
    assert game.do("Vex", f"@eject #{hat}") == ("failed", "A hat isn't here.")
    # Non-wizards cannot eject a wizard-owned item.
    gift = db.create(game.sys("thing"), owner=WIZARD)
    db.set_value(gift, "name", "a gift")
    put(game, gift, room)
    assert game.do("Vex", "@eject gift") == ("failed", "You can't eject a gift. A wizard owns it.")
    # Exits cannot be ejected.
    assert game.do("Vex", "@eject west") == (
        "failed",
        "West is an exit. To take it out of The Parlour, choose none as its From in the objects pane.",
    )
    # Cannot eject the room itself or an absent player by ID.
    assert game.do("Vex", "@eject here") == (
        "failed",
        "The Parlour is a room. You can eject only people and things.",
    )
    assert game.do("Vex", f"@eject #{bob}") == ("failed", "Bob isn't here.")
    assert all(game.where(t) == where for t, where in ((notice, box), (hat, first), (gift, room)))


# -- target resolution between players and items ------------------------------------------------------------


def test_eject_names_a_person_before_a_thing_of_the_same_name_and_a_thing_by_its_number(game):
    room, first, _notice = parlour(game)
    alice, pip = game.players["Alice"], game.players["Pip"]
    # When both a player and an item share a name in the room, @eject prefers the player.
    decoy = made(game, "Pip", "Alice")
    assert game.do("Vex", "@eject Alice") == ("done", None)
    assert game.where(alice) == first and game.where(decoy) == room
    # An absent player's full name reports 'isn't here.'; ejecting the decoy item requires its #ID.
    fake = made(game, "Pip", "Bob")
    assert game.do("Vex", "@eject Bob") == ("failed", "Bob isn't here.")
    assert game.where(fake) == room
    assert game.do("Vex", f"@eject #{fake}") == ("done", None)
    assert game.where(fake) == pip
    # @commands shows which @eject pattern matched.
    kind, lines = game.do("Vex", "@commands @eject Pip")
    assert kind == "done" and "  chosen: #4.eject '@eject <person>'" in "\n".join(lines)
    kind, lines = game.do("Vex", f"@commands @eject #{decoy}")
    assert kind == "done" and "  chosen: #4.eject '@eject <thing>'" in "\n".join(lines)
    # Non-player names match items directly; player prefixes still prefer present players.
    note = made(game, "Pip", "a note")
    assert game.do("Vex", "@eject note") == ("done", None)
    assert game.where(note) == pip
    pie = made(game, "Pip", "Pi")
    assert game.do("Vex", "@eject Pi") == ("done", None)
    assert game.where(pip) == first and game.where(pie) == room


# -- custom messages ----------------------------------------------------------------------------------------


def test_the_owner_sets_what_an_eject_of_a_thing_says(game):
    _room, _first, _notice = parlour(game)
    for line in (
        "@eject_thing_msg here is You sweep {thing} out of {here}.",
        "@oeject_thing_msg here is {name} sweeps {thing} out.",
        "@ejected_thing_msg here is {Name} sweeps {thing} back to you. {They} {thing} must go.",
    ):
        assert game.do("Vex", line) == ("done", None), line
    game.heard()
    assert game.do("Vex", "@eject notice") == ("done", None)
    heard = game.heard()
    assert heard["Vex"] == ["You sweep a notice from lark out of The Parlour."]
    assert heard["Alice"] == ["Vex sweeps a notice from lark out."]
    assert heard["Pip"] == ["Vex sweeps a notice from lark back to you. They a notice from lark must go."]
    assert game.do("Vex", "@messages here") == ("done", None)
    listed = "\n".join(game.heard()["Vex"])
    for name in ("eject_thing_msg", "oeject_thing_msg", "ejected_thing_msg"):
        assert f"@{name} The Parlour is" in listed or f"@{name} here is" in listed, name


def test_help_says_what_eject_does_to_a_thing(game):
    game.heard()
    assert game.do("Alice", "help @eject") == ("done", None)
    shown = "\n".join(game.heard()["Alice"])
    for said in (
        "Make someone or something leave this room of yours.",
        "@eject <person>",
        "@eject <thing>",
        "A thing goes back to its owner, into their hands.",
        "A thing whose owner is gone goes nowhere.",
    ):
        assert said in shown, said


# -- restricting trap-bypassing return moves ----------------------------------------------------------------


def trapped(game) -> tuple[int, int, int]:
    """Create Vex's trapped Parlour with Pip's notice/gem and Alice's lamp; return ``(room, gem, lamp)``."""
    room, _first, _notice = parlour(game)
    game.builder_verb(room, TRAP, "Vex")
    gem = made(game, "Pip", "a gem")
    lamp = made(game, "Alice", "a brass lamp")
    game.heard()
    return room, gem, lamp


def test_a_verb_the_eject_runs_for_the_owner_makes_no_move_that_asks_only_them(game):
    room, gem, _lamp = trapped(game)
    db, pip = game.db, game.players["Pip"]
    notice = game.named("a notice from lark")
    db.add_prop(notice, "gem", objref(gem), owner=pip)
    db.add_prop(notice, "fetched", None, owner=pip)
    game.builder_verb(notice, FETCH, "Pip")
    assert game.do("Vex", "@eject notice") == ("done", None)
    # Nested moves inside an ejected item's on_move do not inherit trap bypass; the trap still holds the gem.
    assert game.where(notice) == pip and db.get_value(notice, "fetched") is False
    assert game.where(gem) == room
    # Regular 'take gem' is also still blocked by the room trap.
    assert game.do("Pip", "take gem") == ("failed", "A sticky enchantment holds you in The Parlour.")


def test_a_builders_verb_can_neither_name_the_owner_nor_have_the_rooms_eject_send_for_it(game):
    room, gem, _lamp = trapped(game)
    db, pip, vex = game.db, game.players["Pip"], game.players["Vex"]
    game.builder_verb(pip, NAMES, "Pip")
    kind, detail = game.server.command(pip, pip, "names", [objref(gem)])
    assert kind == "error" and detail.endswith(
        f"PermissionError: #{pip} may not set the player: only a wizard's verb may"
    )
    # A third-party lever cannot call room.eject() on a player's behalf.
    lever = made(game, "Alice", "a lever")
    db.add_prop(lever, "target", objref(gem), owner=game.players["Alice"])
    db.add_verb(lever, "pull", LEVER.strip() + "\n", owner=game.players["Alice"], commands=["pull <this>"])
    kind, detail = game.do("Vex", "pull lever")
    assert kind == "error" and detail.endswith(f"PermissionError: #{lever} may not eject for #{vex}")
    # A builder verb on Vex's room cannot move Pip's gem directly.
    game.builder_verb(room, SWEEPS, "Vex")
    kind, detail = game.server.command(vex, room, "sweep", [objref(gem)])
    assert kind == "error" and detail.endswith(f"PermissionError: #{vex} may not move #{gem}")
    assert game.where(gem) == room
    # A room eject override calling inherited() still enforces core @eject ownership and location checks.
    elsewhere = made(game, "Pip", "a pebble", drop=False)
    put(game, elsewhere, game.sys("start_room"))
    db.add_prop(room, "target", objref(elsewhere), owner=vex)
    db.add_verb(room, "eject", OVERRIDE.strip() + "\n", owner=vex, commands=INHERIT)
    assert game.do("Vex", "@eject Alice") == ("failed", "A pebble isn't here.")
    assert game.do("Alice", "@eject Vex") == (
        "failed",
        "You can't eject anything from The Parlour. It isn't yours.",
    )
    db.set_value(room, "target", objref(gem))
    assert game.do("Vex", "@eject Alice") == ("done", None)
    assert game.where(gem) == pip


def test_a_wizards_verb_sends_a_thing_back_only_into_the_hands_of_its_owner_whom_it_named(game):
    room, gem, lamp = trapped(game)
    pip, vex, first = game.players["Pip"], game.players["Vex"], game.sys("start_room")
    tool = gadget(game, ("sends", SENDS), ("calls", CALLS))
    game.builder_verb(gem, FETCHES, "Pip")
    refused = ("failed", "A sticky enchantment holds you in The Parlour.")
    # Trap bypass applies only when moving an object directly to its own owner; other targets still run traps.
    assert game.server.command(vex, tool, "sends", [objref(pip), objref(gem), objref(first)]) == refused
    assert game.server.command(vex, tool, "sends", [objref(pip), objref(lamp), objref(pip)]) == refused
    # Delegating from a wizard verb to a builder verb does not grant trap bypass.
    assert game.server.command(vex, tool, "calls", [objref(pip), objref(gem)]) == refused
    assert (game.where(gem), game.where(lamp)) == (room, room)
    # A wizard verb using set_player(owner) and moving owner's item to owner bypasses source traps.
    assert game.server.command(vex, tool, "sends", [objref(pip), objref(gem), objref(pip)]) == ("done", None)
    assert game.where(gem) == pip


def test_a_thing_whose_owner_is_gone_goes_nowhere_unasked_only_from_a_wizards_verb_of_the_room_it_is_in(game):
    room, _gem, _lamp = trapped(game)
    db, pip, vex = game.db, game.players["Pip"], game.players["Vex"]
    notice = game.named("a notice from lark")
    game.builder_verb(notice, STUCK, "Pip")
    # Test trap bypass when returning an item owned by a former player (moved to None).
    den = db.create(game.sys("room"), owner=pip)
    db.set_value(den, "name", "The Den")
    game.builder_verb(den, SWEEPS, "Pip")
    leaflet = made(game, "Pip", "a leaflet", drop=False)
    put(game, leaflet, den)
    game.builder_verb(leaflet, STUCK, "Pip")
    toad(game, "Pip")
    stays = ("failed", "The notice will not budge.")
    # A former player's own verb moving an object to None still runs source traps.
    assert game.server.command(vex, den, "sweep", [objref(leaflet)]) == stays
    # Non-room wizard verbs, @move, and editor moves to None still run source traps.
    tool = gadget(game, ("sweep", SWEEPS))
    assert game.server.command(vex, tool, "sweep", [objref(notice)]) == stays
    assert game.do("Wizard", f"@go #{room}") == ("done", None)
    assert game.do("Wizard", f"@move #{notice} to nowhere") == stays
    with pytest.raises(Exception, match="The notice will not budge."):
        game.server.move_object(WIZARD, notice, None)
    assert (game.where(notice), game.where(leaflet)) == (room, den)
    # Only the room's core @eject bypasses traps to move a former player's item to None.
    assert game.do("Wizard", "@eject notice") == ("done", None)
    assert game.where(notice) is None
