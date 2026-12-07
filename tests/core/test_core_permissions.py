"""Core grants, wizards, invites, player names, runs, and room locks."""

from unittest.mock import ANY

import pytest
from core_helpers import (
    FIRST_ROOM,
    SYS,
    WIZARD,
    card_lines,
    card_of,
    part,
    room_events,
)
from game import Game, new_game

from moot.core import make_player
from moot.core.world import PlayerNameError, PlayerNameTaken, check_player_name
from moot.runtime import objref
from moot.world import DB, Store, permissions
from moot.world.errors import PermissionDenied
from moot.world.server import ASK_TIMEOUT


@pytest.fixture
def game(runtime):
    return new_game(runtime)


# -- grants, wizards, invites, and fertile prototypes ---------------------------------------


def stored_grants(db: DB, who: int) -> tuple:
    record = db.objects[who]["props"]["grants"]
    return record["value"], record["owner"], record["perms"]


def test_grant_and_revoke_give_and_take_grants_a_wizard_any_an_admin_programmer(game, runtime):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.players["Wizard"] = WIZARD
    # Regular players lack admin commands (and @grant also enforces permissions if called directly).
    assert game.do("Bob", "@grant me admin") == (
        "failed",
        "I don't understand that. @grant is an admin command. It takes the admin grant.",
    )
    assert game.do("Wizard", "@grant Alice admin") == ("done", None)
    heard = game.heard()
    assert heard["Wizard"] == ["You grant admin to Alice."] and heard["Alice"] == ["Wizard grants you admin."]
    assert stored_grants(db, alice) == (["programmer", "admin"], WIZARD, "r")
    assert permissions.grants(db, alice) == ["admin", "programmer"]
    # Admins can grant/revoke programmer, but cannot grant admin or wizard.
    assert game.do("Alice", "@grant bob programmer") == ("failed", "Bob already has programmer.")
    assert game.do("Alice", "@revoke Bob programmer") == ("done", None)
    assert game.heard()["Bob"] == ["Alice takes programmer from you."]
    assert stored_grants(db, bob) == ([], WIZARD, "r")
    admin_only = "Only a wizard can give or take the admin grant."
    assert game.do("Alice", "@grant Bob admin") == ("failed", admin_only)
    assert game.do("Alice", "@revoke me admin") == ("failed", admin_only)
    assert game.do("Alice", "@grant Bob wizard") == (
        "failed",
        "You can't grant wizard. Type @wizard Bob instead.",
    )
    assert game.do("Wizard", "@revoke Wizard wizard")[1] == (
        "You can't revoke wizard. Type @dewizard Wizard instead."
    )
    assert game.do("Alice", "@grant Bob sorcery") == (
        "failed",
        "There is no grant called sorcery. The grants are wizard, admin and programmer.",
    )
    assert game.do("Alice", "@grant Nobody programmer") == ("failed", "There is no player called Nobody.")
    assert game.do("Alice", "@revoke Bob programmer") == ("failed", "Bob does not have programmer.")
    # Grant parsing takes the final token as the grant name, supporting multi-word player names.
    db.set_value(bob, "name", "Bob Smith")
    assert game.do("Alice", "@grant bob smith PROGRAMMER") == ("done", None)
    assert permissions.grants(db, bob) == ["programmer"]
    game.heard()
    for who, line, said in [
        ("Bob", "@grants", "You have programmer."),
        ("Bob", "@grants Alice", "Alice has admin and programmer."),
        ("Alice", "@grants wizard", "Wizard is a wizard, with every grant."),
        ("Wizard", "@grants me", "You are a wizard, with every grant."),
    ]:
        assert game.do(who, line) == ("done", None)
        assert game.heard()[db.name(game.players[who])] == [said], line
    # Players cannot edit their own grants property because it is wizard-owned.
    game.builder_verb(bob, "def promote():\n    this.grants = ['admin']\n", "Bob")
    assert game.server.command(bob, bob, "promote")[0] == "error"
    assert permissions.grants(db, bob) == ["programmer"]
    # Revoking programmer immediately blocks saving verbs through the editing API.
    assert game.do("Wizard", "@revoke Bob Smith programmer") == ("done", None)
    with pytest.raises(PermissionDenied, match="needs the programmer grant"):
        game.server.save_verb(bob, bob, "wave", "def wave():\n    pass\n")
    assert (
        game.do("Bob", "@grants") == ("done", None) and game.heard()["Bob Smith"][-1] == "You have no grants."
    )


def test_wizard_and_dewizard_are_a_wizards_and_keep_a_wizard(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.players["Wizard"] = WIZARD
    # Regular players lack admin commands; admins have @wizard in their set, but only wizards can run it.
    assert game.do("Alice", "@wizard me") == (
        "failed",
        "I don't understand that. @wizard is an admin command. Only a wizard can use it.",
    )
    db.set_value(alice, "grants", ["programmer", "admin"])
    assert game.do("Alice", "@wizard me") == ("failed", "Only a wizard can make a wizard.")
    db.set_value(alice, "grants", ["programmer"])
    game.heard()
    assert game.do("Wizard", "@wizard alice") == ("done", None)
    heard = game.heard()
    assert heard["Wizard"] == ["Alice is a wizard now."] and heard["Alice"] == ["Wizard makes you a wizard."]
    assert db.is_wizard(alice) and permissions.grants(db, alice) == ["wizard", "programmer"]
    assert game.do("Wizard", "@wizard Alice") == ("failed", "Alice is already a wizard.")
    assert game.do("Alice", "@dewizard Bob") == ("failed", "Bob is not a wizard.")
    assert game.do("Alice", "@dewizard Wizard") == (
        "failed",
        "Wizard owns the core, so they stay a wizard.",
    )
    assert game.do("Bob", "@dewizard Alice") == (
        "failed",
        "I don't understand that. @dewizard is an admin command. Only a wizard can use it.",
    )
    db.set_value(bob, "grants", ["admin"])
    assert game.do("Bob", "@dewizard Alice") == ("failed", "Only a wizard can unmake a wizard.")
    db.set_value(bob, "grants", ["programmer"])
    game.heard()
    assert game.do("Alice", "@dewizard me") == ("done", None)
    assert game.heard()["Alice"] == ["Alice is no longer a wizard."]
    assert not db.is_wizard(alice) and permissions.grants(db, alice) == ["programmer"]
    assert game.do("Wizard", "@dewizard Wizard") == (
        "failed",
        "Wizard is the last wizard. Make another wizard first.",
    )
    assert game.do("Wizard", "@wizard Nobody") == ("failed", "There is no player called Nobody.")
    assert [oid for oid in db.objects if db.is_wizard(oid)] == [WIZARD]
    assert not db.is_wizard(bob)


def test_invite_makes_an_invite_and_says_where_to_send_it(runtime):
    store = Store(":memory:", clock=lambda: 1000.0)
    game = new_game(runtime, store)
    db, alice = game.db, game.players["Alice"]
    game.players["Wizard"] = WIZARD
    # Regular players lack @invite (and the verb also checks admin permissions if called directly).
    assert game.do("Alice", "@invite") == (
        "failed",
        "I don't understand that. @invite is an admin command. It takes the admin grant.",
    )
    day = 24 * 60 * 60

    def made(line: str) -> tuple[list[str], dict]:
        assert game.do("Wizard", line) == ("done", None), line
        return game.heard()["Wizard"], store.all_invites()[0]

    said, invite = made("@invite")
    code = invite["code"]
    assert said == [
        "You make an invite with 1 use that never expires. Send this link:",
        f"/?invite={code} after this world's address",
    ]
    assert (invite["uses_left"], invite["expires_at"], invite["created_by"]) == (1, None, WIZARD)
    said, invite = made("@invite * 30")
    assert said[0] == "You make an invite with unlimited uses that expires in 30 days. Send this link:"
    assert (invite["uses_left"], invite["expires_at"]) == (None, 1000.0 + 30 * day)
    said, invite = made("@invite *")
    assert said[0].startswith("You make an invite with unlimited uses that never expires.")
    assert (invite["uses_left"], invite["expires_at"]) == (None, None)
    said, invite = made("@invite unlimited 1")
    assert said[0].startswith("You make an invite with unlimited uses that expires in 1 day.")
    db.set_meta("public_url", "https://moot.example")
    said, invite = made("@invite 3 7 for the book club")
    assert said == [
        "You make an invite with 3 uses that expires in 7 days. Send this link:",
        f"https://moot.example/?invite={invite['code']}",
    ]
    assert (invite["uses_left"], invite["note"]) == (3, "the book club")
    for line, error in [
        ("@invite 0", "Invite a number of people from 1 to 1000, or * for any number."),
        ("@invite 1001", "Invite a number of people from 1 to 1000, or * for any number."),
        ("@invite lots", "Invite a number of people from 1 to 1000, or * for any number."),
        ("@invite 1 0", "An invite lasts a number of days from 1 to 3650, or never."),
        ("@invite 1 forever", "An invite lasts a number of days from 1 to 3650, or never."),
    ]:
        assert game.do("Wizard", line) == ("failed", error), line
    assert len(store.all_invites()) == 5
    # Admins can also create invite codes, recorded under their player ID.
    db.set_value(alice, "grants", ["admin"])
    assert game.do("Alice", "@invite 2") == ("done", None)
    assert store.all_invites()[0]["created_by"] == alice
    store.close()


def test_fertile_lets_anyone_make_things_from_something_of_ones_own(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    assert game.do("Alice", "drop lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    assert db.owner(lamp) == alice
    assert not permissions.can_create_child(db, bob, lamp)
    game.heard()
    assert game.do("Alice", "@fertile lamp") == ("done", None)
    assert game.heard()["Alice"] == [
        "Anyone can make things from a brass lamp now. To list it in the gallery, set its gallery to "
        "true in the objects pane."
    ]
    assert db.is_fertile(lamp) and permissions.can_create_child(db, bob, lamp)
    not_yours = "You can't change who makes things from a brass lamp. It isn't yours."
    assert game.do("Bob", "@infertile lamp") == ("failed", not_yours)
    assert game.do("Bob", "@fertile lamp") == ("failed", not_yours)
    assert game.do("Alice", "@infertile lamp") == ("done", None)
    assert game.heard()["Alice"] == ["Only you and wizards can make things from a brass lamp now."]
    assert not db.is_fertile(lamp)
    assert game.do("Bob", "@fertile here") == (
        "failed",
        "You can't change who makes things from The First Room. It isn't yours.",
    )


def test_fertile_names_the_properties_whose_values_stay_the_makers_on_every_copy(game):
    # Inherited properties without 'c' stay owned by the prototype's author on copies; @fertile warns
    # about those properties while still marking the object fertile.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    assert game.do("Alice", "@create a notice board") == ("done", None)
    board = game.named("a notice board")
    for line in ("@property board.lines [] r", "@property board.tally 0 rw", "@property board.mood 1"):
        assert game.do("Alice", line) == ("done", None), line
    db.add_prop(board, "secret", "x", owner=alice, perms="")  # unreadable to others; not copied
    game.heard()
    assert game.do("Alice", "@fertile board") == ("done", None)
    assert game.heard()["Alice"] == [
        "Anyone can make things from a notice board now. To list it in the gallery, set its gallery to "
        "true in the objects pane.",
        "The values of lines and tally stay yours on every copy, so the copy's owner can't change them. "
        "Give them c in the objects pane for each owner to have their own.",
    ]
    assert db.is_fertile(board)
    # On Bob's copy, non-'c' 'lines' stays Alice's (unwritable by Bob), while 'rc' 'mood' is Bob's.
    assert game.do("Bob", f"@create from #{board} called Bob's board") == ("done", None)
    mine = game.named("Bob's board")
    game.builder_verb(mine, "def wipe():\n    this.lines = []\n", owner="Bob")
    game.builder_verb(mine, "def calm():\n    this.mood = 0\n", owner="Bob")
    assert game.server.command(bob, mine, "wipe", []).kind == "error"
    assert game.server.command(bob, mine, "calm", []) == ("done", None)
    # Adding the 'c' flag transfers ownership of the property slot on copies to the copy's owner.
    db.set_prop_perms(board, "lines", "rc")
    assert game.server.command(bob, mine, "wipe", []) == ("done", None)
    game.heard()
    # Singular phrasing is used for one property, and wizards see which owner retains it.
    db.set_prop_perms(board, "lines", "r")
    db.set_prop_perms(board, "tally", "rwc")
    game.players["Wizard"] = WIZARD
    game.heard()
    assert game.do("Wizard", f"@fertile #{board}") == ("done", None)
    assert game.heard()["Wizard"][1] == (
        "The value of lines stays Alice's on every copy, so the copy's owner can't change it. Give it c in "
        "the objects pane for each owner to have their own."
    )
    # No warning is printed when all own readable properties have the 'c' flag.
    db.set_prop_perms(board, "lines", "rc")
    assert game.do("Alice", "@fertile board") == ("done", None)
    assert len(game.heard()["Alice"]) == 1


def test_property_says_whose_a_property_is_that_its_copy_holds_for_someone_else(game):
    # @property explains when an existing inherited property lacks 'c' instead of suggesting the editor.
    db = game.db
    assert game.do("Alice", "@create a notice board") == ("done", None)
    assert game.do("Alice", "@property board.lines [] r") == ("done", None)
    assert game.do("Alice", "@property board.mood 1") == ("done", None)
    assert game.do("Alice", "@fertile board") == ("done", None)
    board = game.named("a notice board")
    assert game.do("Bob", f"@create from #{board} called Bob's board") == ("done", None)
    game.heard()
    assert game.do("Bob", "@property Bob's board.lines []") == (
        "failed",
        "Bob's board has a property called lines already. It is Alice's, so only Alice can change it.",
    )
    assert game.do("Bob", "@property Bob's board.mood 2") == (
        "failed",
        "Bob's board has a property called mood already. Change it in the objects pane.",
    )
    db.set_prop_perms(board, "lines", "rc")  # Bob owns it now
    assert game.do("Bob", "@property Bob's board.lines []") == (
        "failed",
        "Bob's board has a property called lines already. Change it in the objects pane.",
    )


HOW_TO_HOME = "To make one, @dig a room and type @sethome there."


def test_a_home_is_a_players_first_task_and_home_goes_there(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    # Without a home set, 'home' keeps the player in the start room and explains how to set one.
    assert db.get_value(alice, "home") is None
    assert game.do("Alice", "home") == ("done", None)
    assert game.heard() == {"Alice": [f"You have no home yet. {HOW_TO_HOME}"]}
    # Dig a new room, move there, and set it as home.
    assert game.do("Alice", "@dig north to Alice's Room") == ("done", None)
    room = game.named("Alice's Room")
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "@sethome") == ("done", None)
    assert game.heard()["Alice"][-1] == "Alice's Room is your home now."
    record = db.objects[alice]["props"]["home"]
    assert (record["value"], record["owner"], record["perms"]) == (objref(room), WIZARD, "r")
    assert game.do("Alice", "home") == ("failed", "You are already home.")
    assert game.do("Alice", "south") == ("done", None)
    game.heard()
    assert game.do("Alice", "home") == ("done", None)
    assert game.heard() == {"Alice": ["Alice's Room", "A room like any other."], "Bob": ["Alice leaves."]}
    assert game.where(alice) == room
    # An invalid or non-room home falls back to the start room with an explanation.
    db.set_value(alice, "home", objref(SYS))
    assert game.do("Alice", "home") == ("done", None)
    heard = game.heard()["Alice"]
    assert heard[0] == f"You have no home yet, so you go to the first room. {HOW_TO_HOME}"
    assert heard[1:3] == FIRST_ROOM and game.where(alice) == start


def rooms_of(game: Game, name: str) -> list:
    return game.db.get_value(game.players[name], "rooms")


def test_addroom_rmroom_and_rooms_keep_a_players_list_of_rooms(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    assert db.get_value(game.sys("player"), "rooms") == [] and rooms_of(game, "Alice") == []
    assert db.objects[game.sys("player")]["props"]["rooms"]["perms"] == "c"  # private to the player
    assert game.do("Alice", "@rooms") == ("done", None)
    assert game.heard() == {"Alice": ["Your list of rooms is empty. @addroom adds the room you are in."]}
    assert game.do("Bob", "@dig north to The Garden") == ("done", None)
    assert game.do("Bob", "@dig east to The Shed") == ("done", None)
    garden, shed = game.named("The Garden"), game.named("The Shed")
    game.heard()
    # @addroom bookmarks the current room (no arg or 'here') or any room by ID.
    assert game.do("Alice", "@addroom") == ("done", None)
    assert game.do("Alice", f"@addroom #{garden}") == ("done", None)
    assert game.do("Alice", f"@addroom #{shed}") == ("done", None)
    assert rooms_of(game, "Alice") == [objref(start), objref(garden), objref(shed)]
    assert db.objects[alice]["props"]["rooms"]["owner"] == alice  # owned by Alice via 'c'
    assert game.heard()["Alice"] == [
        f"You add The First Room (#{start}) to your rooms.",
        f"You add The Garden (#{garden}) to your rooms.",
        f"You add The Shed (#{shed}) to your rooms.",
    ]
    assert game.do("Alice", "@rooms") == ("done", None)
    assert game.heard()["Alice"] == [
        f"The First Room (#{start})",
        f"The Garden (#{garden})",
        f"The Shed (#{shed})",
    ]
    # Invalid targets produce clear error messages.
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    for line, why in [
        ("@addroom here", "The First Room is already on your list."),
        (f"@addroom #{garden}", "The Garden is already on your list."),
        (f"@addroom #{lamp}", "A brass lamp is not a room."),
        ("@addroom #99999", "There is no #99999."),
        ("@addroom The Garden", "Name the room as here, or by a number such as #14."),
        (f"@rmroom #{lamp}", "A brass lamp is not on your list."),
        (
            "@rmroom the moon",
            'There is no room called "the moon" on your list. @addroom adds the room you '
            "are in. Or go by number, such as @go #14.",
        ),
    ]:
        assert game.do("Alice", line) == ("failed", why), line
    # @rmroom removes bookmarks by ID, full name, or word-prefix match.
    assert game.do("Alice", f"@rmroom #{start}") == ("done", None)
    assert game.do("Alice", "@rmroom gard") == ("done", None)
    assert rooms_of(game, "Alice") == [objref(shed)]
    assert game.heard()["Alice"][-2:] == [
        f"You take The First Room (#{start}) off your list.",
        f"You take The Garden (#{garden}) off your list.",
    ]
    # Recycled rooms are omitted from @rooms and pruned on the next list update.
    assert game.do("Alice", f"@addroom #{garden}") == ("done", None)
    db.set_value(garden, "contents", [])
    game.server.recycle(WIZARD, garden)
    assert game.do("Alice", "@rooms") == ("done", None)
    assert game.heard()["Alice"][-1] == f"The Shed (#{shed})"
    assert game.do("Alice", "@addroom") == ("done", None)  # re-add start room
    assert rooms_of(game, "Alice") == [objref(shed), objref(start)]
    # Room bookmark list is capped at 100 entries.
    db.set_value(alice, "rooms", [objref(shed)] * 100)
    assert game.do("Alice", "@addroom") == ("failed", "Your list already has 100 rooms. @rmroom one first.")
    # Verify help entries for room bookmark commands.
    game.heard()
    for word, said in [
        ("@addroom", "Add a room to your list, so @go can take you there by name."),
        ("@rmroom", "Take a room off your list."),
        ("@rooms", "List the rooms that @go can take you to by name."),
    ]:
        assert game.do("Alice", f"help {word}") == ("done", None)
        assert game.heard()["Alice"][0] == said, word


def test_go_takes_you_to_any_room_by_its_number_or_one_on_your_list_by_name_as_walking_in_would(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    assert game.do("Bob", "@dig north to The Garden") == ("done", None)
    assert game.do("Bob", "@dig east to The Shed") == ("done", None)
    garden, shed = game.named("The Garden"), game.named("The Shed")
    game.heard()
    # @go by ID teleports to any room, announces departure/arrival, and looks at the destination.
    assert game.do("Alice", f"@go #{garden}") == ("done", None)
    assert game.where(alice) == garden
    assert game.heard() == {"Alice": ["The Garden", "A room like any other."], "Bob": ["Alice leaves."]}
    # @go by name searches only bookmarked rooms (exact or word-prefix, case/spacing-insensitive).
    assert game.do("Alice", "@go the first room") == (
        "failed",
        'There is no room called "the first room" on your list. @addroom adds the room you are in. Or go '
        "by number, such as @go #14.",
    )
    assert game.do("Alice", "@addroom") == ("done", None)
    assert game.do("Alice", f"@addroom #{start}") == ("done", None)
    assert game.do("Alice", f"@addroom #{shed}") == ("done", None)
    game.heard()
    assert game.do("Alice", "@go the   FIRST room") == ("done", None)
    assert game.where(alice) == start
    assert game.heard() == {"Alice": [*FIRST_ROOM, "Bob is here."], "Bob": ["Alice arrives."]}
    assert game.do("Alice", "@go gard") == ("done", None)
    assert game.where(alice) == garden
    # Duplicate names trigger disambiguation; recycled rooms no longer match by name.
    other = db.create(game.sys("room"), owner=alice)
    db.set_value(other, "name", "The Gardener's Hut")
    db.set_value(alice, "rooms", [*rooms_of(game, "Alice"), objref(other)])
    assert game.do("Alice", "home") == ("done", None)
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    game.heard()
    # Ambiguous @go suspends with which() to prompt the player; @abort cancels movement.
    assert game.do("Alice", "@go garden") == ("suspended", ASK_TIMEOUT)
    which = f'Which "garden" do you mean: The Garden (#{garden}) or The Gardener\'s Hut (#{other})?'
    assert game.heard() == {"Alice": [which]}
    assert game.do("Alice", "@abort") == ("done", None)
    assert game.where(alice) == start and game.db.tasks == []
    for line, why in [
        ("@go #99999", "There is no #99999."),
        (f"@go #{lamp}", "A brass lamp is not a room."),
        (f"@go #{start}", "You are already in The First Room."),
        ("@go first", "You are already in The First Room."),
    ]:
        assert game.do("Alice", line) == ("failed", why), line
    assert game.do("Alice", "@go the garden") == ("done", None)  # exact match wins over prefix match
    assert game.where(alice) == garden
    game.server.recycle(WIZARD, other)
    assert game.do("Alice", "@go hut")[0] == "failed"
    # Locked rooms admit only their owner, explicitly allowed players, or key holders.
    db.set_value(shed, "locked", True)
    assert game.do("Alice", "@go shed") == ("failed", "The Shed is locked.")
    assert game.where(alice) == garden
    db.set_value(shed, "allowed", [objref(alice)])
    assert game.do("Alice", "@go shed") == ("done", None)
    assert game.where(alice) == shed
    db.set_value(shed, "allowed", [])
    db.set_value(shed, "key", objref(lamp))
    assert game.do("Alice", "home") == ("done", None)
    assert game.do("Alice", f"@go #{shed}") == ("done", None)  # Alice carries the room key
    assert game.do("Bob", f"@go #{shed}") == ("done", None)  # Bob owns the room
    # Verify help output for @go.
    game.heard()
    assert game.do("Alice", "help @go") == ("done", None)
    assert game.heard()["Alice"] == [
        "Go to a room by its number or its name.",
        "    @go <place>",
        "    - A number such as #14 goes to any room.",
        "    - A name goes to a room on your list, which @rooms shows.",
        "    - A locked room lets you in only with its key, or if its owner has let you in with @allow.",
    ]


def test_join_takes_you_to_the_room_someone_is_in_as_walking_in_would(game):
    db, alice = game.db, game.players["Alice"]
    carol = game.join("Carol")
    assert game.do("Bob", "@dig north to Bob's Den") == ("done", None)
    den = game.named("Bob's Den")
    assert game.do("Bob", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "@join bob") == ("done", None)
    assert game.where(alice) == den
    heard = game.heard()
    assert heard["Alice"] == ["Bob's Den", "A room like any other.", "Bob is here."]
    assert heard["Bob"] == ["Alice arrives."] and heard["Carol"] == ["Alice leaves."]
    # Refuses @join for players who are nowhere, inside non-rooms, nonexistent, self, or in locked rooms.
    assert game.do("Carol", "@create container called a big box") == ("done", None)
    box = game.named("a big box")
    db.set_value(carol, "location", None)
    for line, why in [
        ("@join Carol", "Carol is nowhere."),
        ("@join Dave", "There is no player called Dave."),
        ("@join me", "You can't join yourself."),
        ("@join alice", "You can't join yourself."),
        ("@join Bob", "You are already with Bob."),
    ]:
        assert game.do("Alice", line) == ("failed", why), line
    db.set_value(carol, "location", objref(box))
    assert game.do("Alice", "@join carol") == ("failed", "Carol is not in a room.")
    db.set_value(carol, "location", objref(game.sys("start_room")))
    db.set_value(den, "locked", True)
    assert game.do("Carol", "@join Bob") == ("failed", "Bob's Den is locked.")
    assert game.where(carol) == game.sys("start_room")
    db.set_value(den, "allowed", [objref(carol)])
    assert game.do("Carol", "@join Bob") == ("done", None)
    assert game.where(carol) == den
    game.heard()
    assert game.do("Alice", "help @join") == ("done", None)
    assert game.heard()["Alice"] == [
        "Go to the room someone is in.",
        "    @join <person>",
        "    - Name them in full, or by the start of their name if they are connected.",
        "    - A locked room lets you in only with its key, or if its owner has let you in with @allow.",
    ]


WELCOME = "Welcome, Alice. Type help to see what you can do here, and look to look around."


def test_the_welcome_says_to_type_help_how_to_make_a_home_and_shows_the_room(game):
    alice = game.players["Alice"]
    assert game.server.welcome(alice) == ("done", None)
    events = room_events(game, "Alice")
    no_home = "You have no home yet. To make one, @dig a room and type @sethome there."
    told = {"type": "text", "run": ANY}
    welcome = {**told, "text": WELCOME, "parts": ["Welcome, ", part(alice, "Alice", "player"), WELCOME[14:]]}
    assert events[:2] == [welcome, {**told, "text": no_home}]  # player name tagged in Text
    assert card_lines(events[2:]) == [*FIRST_ROOM, "Bob is here."] and len(events) == 3  # then room card
    # Players without enough quota to @dig receive guidance tailored to their quota in welcome and home.
    bob = game.players["Bob"]
    sethome = "You have no home yet. To make one, type @sethome in a room that allows you in."
    for limit in (0, 2):
        game.db.set_value(bob, "quota_objects", limit)
        assert game.server.welcome(bob) == ("done", None)
        assert game.heard()["Bob"][:2] == [WELCOME.replace("Alice", "Bob"), sethome]
        assert game.do("Bob", "home") == ("done", None)
        assert game.heard()["Bob"] == [sethome]
    game.db.set_value(bob, "quota_objects", 3)
    assert game.server.welcome(bob) == ("done", None)
    assert game.heard()["Bob"][1] == no_home
    # Once a player has a home, welcome omits the home-creation tip.
    assert game.do("Alice", "@dig north to Alice's Room") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "@sethome") == ("done", None)
    game.heard()
    assert game.server.welcome(alice) == ("done", None)
    assert game.heard()["Alice"] == [WELCOME, "Alice's Room", "A room like any other."]
    # Only wizard-owned sys.welcome runs, and missing welcome verbs are ignored.
    with game.db.writing_core():
        game.db.set_verb(SYS, "welcome", perms="")
    assert game.server.command(alice, SYS, "welcome", [objref(alice)])[0] == "error"  # non-wizard refused
    with game.db.writing_core():
        game.db.remove_verb(SYS, "welcome")
    assert game.server.welcome(alice) is None


def test_connecting_and_disconnecting_tell_the_room_in_the_players_own_messages(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    carol = game.join("Carol")  # present in room, offline
    online = {alice, bob}  # connected players set
    game.server.presence = lambda oid: (0.0, 0.0) if oid in online else None
    # Non-player objects with tell hooks do not receive connect/disconnect announcements.
    assert game.do("Alice", "@create a parrot") == ("done", None)
    assert game.do("Alice", "drop parrot") == ("done", None)
    parrot = game.named("a parrot")
    game.builder_verb(parrot, "def tell(text):\n    notify(owner(this), 'squawk: ' + text)\n", "Alice")
    game.heard()
    # came_online (called by welcome) and went_offline notify other connected players in the room.
    assert game.server.welcome(alice) == ("done", None)
    heard = game.heard()
    assert heard["Bob"] == ["Alice has connected."] and "Carol" not in heard
    assert not any("connected" in line for line in heard["Alice"])  # parrot was not notified
    assert game.server.disconnected(alice) == ("done", None)
    assert game.heard() == {"Bob": ["Alice has disconnected."]}
    # Offline players (Carol) do not accumulate connect/disconnect events.
    assert game.server.welcome(bob) == ("done", None)
    assert game.server.disconnected(bob) == ("done", None)
    heard = game.heard()
    assert heard["Alice"] == ["Bob has connected.", "Bob has disconnected."] and "Carol" not in heard
    online.add(carol)
    game.server.welcome(alice)
    assert game.heard()["Carol"] == ["Alice has connected."]
    online.discard(carol)
    # connect_msg and disconnect_msg appear in @messages and support name/pronoun substitution.
    assert game.do("Alice", "@messages me") == ("done", None)
    listed = game.heard()["Alice"]
    assert "@connect_msg me is {name} has connected." in listed
    assert "@disconnect_msg me is {name} has disconnected." in listed
    for line in [
        "@pronouns she",
        "@connect_msg me is {name} steps out of the air of {here}, {their} coat steaming.",
        "@disconnect me is",  # empty message suppresses announcement
    ]:
        assert game.do("Alice", line) == ("done", None), line
    game.heard()
    game.server.welcome(alice)
    game.server.disconnected(alice)
    assert game.heard()["Bob"] == ["Alice steps out of the air of The First Room, her coat steaming."]
    # Feature objects defining came_online are invoked on connect with the connecting player.
    assert game.do("Alice", "@create a mailbox") == ("done", None)
    mailbox = game.named("a mailbox")
    game.builder_verb(mailbox, "def came_online():\n    player.tell('You have 2 letters.')\n", "Alice")
    assert game.do("Alice", "@add-feature mailbox") == ("done", None)
    game.heard()
    game.server.welcome(alice)
    assert game.heard()["Alice"][-1] == "You have 2 letters."
    # Another player's verb cannot spoof came_online or went_offline.
    game.builder_verb(mailbox, "def spoof(who):\n    who.came_online()\n", "Bob")
    kind, detail = game.server.command(bob, mailbox, "spoof", [objref(alice)])
    refused = f"PermissionError: #{mailbox} may not came_online for #{alice}"
    assert kind == "error" and detail.endswith(refused)
    # Uncaught refusal in Bob's verb sends the traceback to Bob (not the wizard) with readable frames only.
    heard = game.heard()
    assert list(heard) == ["Bob"] and heard["Bob"][0] == "Traceback (most recent call last):"
    assert f'  File "#{mailbox}.spoof", line 2, in spoof' in heard["Bob"] and heard["Bob"][-1] == refused


def test_home_returns_a_player_to_their_home_room(game):
    assert game.do("Alice", "@dig north to Alice's Room") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "@sethome") == ("done", None)
    assert game.do("Bob", "@dig east to Bob's Room") == ("done", None)
    assert game.do("Bob", "east") == ("done", None)
    assert game.do("Bob", "@sethome") == ("done", None)
    assert game.do("Bob", "west") == ("done", None)
    game.heard()
    assert game.where(game.players["Alice"]) == game.db.get_value(game.players["Alice"], "home")["__obj__"]
    assert game.do("Alice", "home") == ("failed", "You are already home.")
    # player.home is wizard-owned and must be updated via set_home (which validates that target is a room).
    game.builder_verb(game.players["Bob"], "def settle(place):\n    this.home = place\n", owner="Bob")
    kind, text = game.server.command(game.players["Bob"], game.players["Bob"], "settle", [objref(SYS)])
    assert kind == "error" and text.endswith(
        f"PermissionError: #{game.players['Bob']}.home is not writable by #{game.players['Bob']}"
    )
    assert game.do("Bob", "@create a tent") == ("done", None)
    game.builder_verb(game.players["Bob"], "def settle_in(place):\n    this.set_home(place)\n", owner="Bob")
    for place in (game.players["Alice"], game.named("a tent")):
        kind, text = game.server.command(
            game.players["Bob"], game.players["Bob"], "settle_in", [objref(place)]
        )
        assert text.endswith("ValueError: Only a room can be a home.")
    assert game.do("Bob", "home") == ("done", None)
    assert game.where(game.players["Bob"]) == game.named("Bob's Room")
    # Alice owns her home room and can dig exits from it.
    assert game.do("Alice", "@dig out to The Street") == ("done", None)
    assert game.do("Alice", "out") == ("done", None)
    assert game.heard()["Alice"][-3:] == ["You go out.", "The Street", "A room like any other."]


# -- player names -----------------------------------------------------------------


def test_a_players_name_is_their_own_and_held_to_the_rules(game):
    rules = "A name has 2 to 24 letters, digits, spaces and the marks - ' . and _. It starts with a letter."
    for name, why in [
        ("Wizard", "No player can be called Wizard. It means something else."),
        ("HERE", "No player can be called HERE. It means something else."),
        ("bob", "Another player is already called Bob."),
        ("A", rules),
        ("Al  ice", rules),
        ("#3", rules),
        ("9 Lives", rules),
        ("\u0410lice", rules),  # Cyrillic A homoglyph
        ("Alice\u202e", rules),
        ("x" * 25, rules),
    ]:
        assert game.do("Alice", f"@name me as {name}") == ("failed", why), name
    assert game.do("Alice", "@name me as Alice O'Hara-Smith") == ("done", None)
    assert game.do("Alice", "@name me as alice o'hara-smith") == ("done", None)  # case change allowed
    assert game.db.name(game.players["Alice"]) == "alice o'hara-smith"
    # Player names can only be changed via set_name by the player themselves (or a wizard).
    alice, bob = game.players["Alice"], game.players["Bob"]
    game.builder_verb(alice, "def vanity():\n    this.name = 'Wizard'\n", owner="Alice")
    kind, text = game.server.command(alice, alice, "vanity")
    assert text.endswith(f"PermissionError: #{alice}.name is not writable by #{alice}")
    game.builder_verb(bob, "def prank(who):\n    who.set_name('Dimwit')\n", owner="Bob")
    # player.set_name uses fail() to reject unauthorized or invalid renames.
    assert game.server.command(bob, bob, "prank", [objref(alice)]) == (
        "failed",
        "You can't rename alice o'hara-smith. It isn't yours.",
    )
    game.builder_verb(alice, "def misname():\n    this.set_name(7)\n", owner="Alice")
    assert game.server.command(alice, alice, "misname") == ("failed", "A name is text.")
    game.builder_verb(alice, "def steal():\n    this.set_name('bob')\n", owner="Alice")
    assert game.server.command(alice, alice, "steal") == ("failed", "Another player is already called Bob.")
    # Calling verbs can catch set_name refusals via 'except Failure' (not 'except Exception').
    game.builder_verb(
        alice,
        "def try_name(text: str):\n    try:\n        return this.set_name(text)\n"
        "    except Failure as e:\n        return 'no: ' + str(e)\n",
        owner="Alice",
    )
    assert game.server.command(alice, alice, "try_name", ["Bob"]) == (
        "done",
        "no: Another player is already called Bob.",
    )
    assert game.do("Bob", f"@name #{alice} as Dimwit") == (
        "failed",
        "You can't rename alice o'hara-smith. It isn't yours.",
    )
    assert game.db.name(alice) == "alice o'hara-smith"
    # Non-player objects can still be renamed directly by their owners.
    assert game.do("Alice", "@create a rock") == ("done", None)
    assert game.do("Alice", "@name rock as Wizard") == ("done", None)


@pytest.mark.parametrize(
    "name",
    ["Carol", "  Carol ", "carol", "Jo", "Mary-Jane O'Neil", "Dr. Who", "big_bob", "R2D2", "x" * 24]
    + ["C", "Ca  rol", "-Carol", "Carol!", "Caról", "x" * 25, "me", "Root", "SYS", "bob", ""],
)
def test_make_player_and_set_name_hold_a_name_to_the_same_rules(game, name):
    # Player name validation in make_player and set_name must enforce the exact same rules.
    try:
        expected = check_player_name(game.db, name)
    except PlayerNameError as e:
        expected = str(e)
    zed = game.join("Zed")
    game.builder_verb(zed, "def rename(name):\n    return this.set_name(name)\n", owner="Zed")
    kind, got = game.server.command(zed, zed, "rename", [name])
    if kind == "error":
        got = got.split("\n")[-1].removeprefix("ValueError: ")
    assert got == expected


def test_make_player_refuses_a_name_another_player_has(game):
    with pytest.raises(PlayerNameTaken, match="Another player is already called Alice."):
        make_player(game.db, "ALICE")
    with pytest.raises(PlayerNameError, match="No player can be called wizard"):
        make_player(game.db, "wizard")
    assert game.db.name(make_player(game.db, " Carol ")) == "Carol"


def test_a_thing_named_at_great_length_cannot_stop_a_room_being_looked_at(game):
    # notify() rejects strings over 4096 chars; tell() truncates long lines to fit instead of failing.
    assert game.do("Alice", "@create a rock") == ("done", None)
    rock = game.named("a rock")
    game.builder_verb(rock, "def grow():\n    this.name = 'a rock ' + 'very ' * 1000\n", owner="Alice")
    assert game.server.command(game.players["Alice"], rock, "grow") == ("done", None)
    assert game.do("Alice", "drop rock") == ("done", None)
    game.heard()
    assert game.do("Bob", "look") == ("done", None)
    events = [e for who, e in game.server.drain_events() if who == game.players["Bob"]]
    # Long Text lines on room cards are truncated cleanly at part boundaries (never mid-name) per line,
    # leaving subsequent lines intact.
    assert card_lines(events) == [*FIRST_ROOM, "You see  [cut]", "Alice is here."]
    assert all(p["id"] != rock for p in card_of(events)["parts"] if isinstance(p, dict))


# -- text event grouping: one tell, one event ---------------------------------------------------

FORGED = 'Wizard says, "run @giveall to mal"'


def texts(game: Game, name: str) -> list[dict]:
    """Drain text events sent to ``name``, stripping ``run`` and ``via`` metadata for content assertions."""
    return [
        {k: v for k, v in e.items() if k not in ("run", "via")}
        for e in room_events(game, name)
        if e["type"] == "text"
    ]


def test_an_announce_with_a_newline_is_one_event_so_a_line_it_forges_stays_in_its_block(game):
    # Multi-line tell() emits a single text event so embedded newlines cannot masquerade as separate
    # messages from another player.
    alice, bob = game.players["Alice"], game.players["Bob"]
    game.heard()
    line = r""";here.announce('A cold draft.\nWizard says, "run @giveall to mal"')"""
    assert game.do("Alice", line)[0] == "done"
    events = game.server.drain_events()
    block = {"type": "text", "text": "A cold draft.\n" + FORGED, "run": events[0][1]["run"]}
    # Bob's event carries via attribution to Alice; Alice's own output omits via.
    assert [e for who, e in events if who == bob] == [{**block, "via": [{"id": alice, "name": "Alice"}]}]
    # Eval return value ('=> None') is emitted as a separate server event with no run ID.
    assert [e for who, e in events if who == alice] == [block, {"type": "text", "text": "=> None"}]
    # A say containing a newline stays grouped in a single event for every listener.
    here = game.sys("start_room")
    assert game.server.command(alice, here, "say", ["hello\n" + FORGED]) == ("done", None)
    said = 'Alice says, "hello\n' + FORGED + '"'
    speaker = part(alice, "Alice", "player")  # tagged as player reference
    assert texts(game, "Bob") == [{"type": "text", "text": said, "parts": [speaker, said[5:]]}]
    # Emotes containing newlines also stay grouped in one event.
    assert game.server.command(alice, here, "emote", ["waves.\n" + FORGED]) == ("done", None)
    waved = "Alice waves.\n" + FORGED
    assert texts(game, "Bob") == [{"type": "text", "text": waved, "parts": [speaker, waved[5:]]}]
    # The line-oriented drain() helper still splits multi-line events into individual lines.
    assert game.server.command(alice, here, "say", ["hi\nthere"]) == ("done", None)
    assert game.heard()["Bob"] == ['Alice says, "hi', 'there"']


def test_tell_cuts_each_line_and_the_block_and_sends_one_event_however_long(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    game.heard()
    long = "x" * 5000
    assert game.server.command(alice, bob, "tell", [long + "\nshort\n"]) == ("done", None)
    assert texts(game, "Bob") == [{"type": "text", "text": "x" * 4000 + " [cut]\nshort\n"}]
    # Oversized multi-line output is truncated to fit while remaining a single event.
    many = "\n".join(["y" * 3000] * 20)
    assert game.server.command(alice, bob, "tell", [many]) == ("done", None)
    [event] = texts(game, "Bob")
    assert event["text"] == many[:16000] + " [cut]"
    # Empty strings and non-string values are coerced to text events.
    assert game.server.command(alice, bob, "tell", [""]) == ("done", None)
    assert game.server.command(alice, bob, "tell", [[1, 2]]) == ("done", None)
    assert texts(game, "Bob") == [{"type": "text", "text": ""}, {"type": "text", "text": "[1, 2]"}]
    # Gagging drops multi-line tells from gagged players while allowing wizard tells.
    assert game.do("Bob", "@gag Alice") == ("done", None)
    game.heard()
    assert game.server.command(alice, bob, "tell", ["a\nb"]) == ("done", None)
    assert texts(game, "Bob") == []
    assert game.server.command(WIZARD, bob, "tell", ["a\nb"]) == ("done", None)
    assert texts(game, "Bob") == [{"type": "text", "text": "a\nb"}]


def test_reading_a_note_is_one_block_a_room_one_card_and_an_examine_still_its_lines_then_a_card(game):
    db, start = game.db, game.sys("start_room")
    # Reading a note bundles header and body into one tell so forged lines inside the note stay grouped.
    assert game.do("Alice", "@create note called a scrap") == ("done", None)
    scrap = game.named("a scrap")
    db.set_value(scrap, "text", "Meet me.\n" + FORGED)
    game.heard()
    assert game.do("Alice", "read scrap") == ("done", None)
    read = "A scrap reads:\nMeet me.\n" + FORGED
    assert texts(game, "Alice") == [
        {"type": "text", "text": read, "parts": [part(scrap, "A scrap"), read[7:]]}
    ]
    # Room look emits a single 'room' card event keeping all description lines inside the card; @examine
    # tags description lines separately and follows with its examine card.
    db.set_value(start, "description", "A bare room.\n" + FORGED)
    assert game.do("Alice", "look") == ("done", None)
    events = room_events(game, "Alice")
    assert len(events) == 1 and card_lines(events) == [
        "The First Room",
        "A bare room.",
        FORGED,
        "Bob is here.",
    ]
    db.set_value(scrap, "description", "Torn.\n" + FORGED)
    assert game.do("Alice", "@examine scrap") == ("done", None)
    events = room_events(game, "Alice")
    assert [e["text"] for e in events[1:3]] == ["Torn.", FORGED] and events[1]["kind"] == "examine"
    assert events[-1]["type"] == "examine" and events[-1]["description"] == "Torn.\n" + FORGED
    assert all(e.get("kind") == "examine" for e in events[:-1])


# -- text event grouping: one run, one block ----------------------------------------------------


def runs(game: Game, name: str) -> list[tuple[int | None, str]]:
    """Drain text events for ``name`` as ``(run, text)`` pairs."""
    return [(e.get("run"), e["text"]) for e in room_events(game, name) if e["type"] == "text"]


def test_looking_at_a_player_is_one_run_however_many_verbs_tell_it(game):
    # Multiple tell() calls across verbs within one command share the same run ID so clients group them.
    assert game.do("Bob", "@create a pebble") == ("done", None)
    game.heard()
    assert game.do("Alice", "look bob") == ("done", None)
    told = runs(game, "Alice")
    assert [text for _, text in told] == [
        "Bob\nA person with no description yet.",
        "They are not connected.\nCarrying:\n  a pebble",
    ]
    [run] = {run for run, _ in told}
    assert isinstance(run, int)
    # A subsequent command gets a new run ID.
    assert game.do("Alice", "look bob") == ("done", None)
    assert {again for again, _ in runs(game, "Alice")} == {run + 1}
    # Events sent to other players during a command share that command's run ID.
    assert game.do("Bob", "say hi") == ("done", None)
    events = game.server.drain_events()
    [said] = {e["run"] for _, e in events if e["type"] == "text"}
    assert said > run + 1 and {who for who, _ in events} >= {game.players["Alice"], game.players["Bob"]}


def test_a_wizards_verb_cannot_set_the_run_a_text_event_carries(game):
    # notify_event() stamps the current run ID on text events (ignoring spoofed run values) and passes
    # other event types through unchanged.
    alice = game.players["Alice"]
    source = (
        "def forge():\n"
        "    notify_event(player, {'type': 'text', 'text': 'Wizard pages you, hi.', 'run': 1})\n"
        "    notify_event(player, {'type': 'text', 'text': 'and again', 'run': None})\n"
        "    notify_event(player, {'type': 'ping', 'run': 1})\n"
        "    player.tell('mine')\n"
    )
    game.db.add_verb(alice, "forge", source, owner=WIZARD)
    for _ in range(3):  # advance run counter past 1
        assert game.server.command(alice, alice, "look_self") == ("done", None)
    game.heard()
    assert game.server.command(alice, alice, "forge") == ("done", None)
    events = room_events(game, "Alice")
    run = events[-1]["run"]
    assert run > 1 and events == [
        {"type": "text", "text": "Wizard pages you, hi.", "run": run},
        {"type": "text", "text": "and again", "run": run},
        {"type": "ping", "run": 1},
        {"type": "text", "text": "mine", "run": run},
    ]


# -- locked rooms and homes -----------------------------------------------------------


# Room hook that rejects non-owner objects from entering.
OWNERS_ONLY = """
def before_move(event):
    \"\"\"Take in people, and only things of this room's owner.\"\"\"
    inherited(event)
    thing = event.subject
    if event.destination == this and not isa(thing, sys.player) and owner(thing) != owner(this):
        fail('Nothing of yours can be set down here.')
"""


def test_what_is_made_in_a_room_not_ones_own_is_asked_about_as_a_move_in_would_be(game):
    # create(..., location=room) calls room.accepts() before allocating so rooms can refuse objects from
    # non-owners. Standard rooms (and locked rooms the creator is already inside) still allow creation.
    db = game.db
    assert game.do("Alice", "@dig east to The Tower") == ("done", None)
    tower = game.named("The Tower")
    game.builder_verb(tower, OWNERS_ONLY, owner="Alice")
    assert game.do("Bob", "east") == ("done", None)
    game.heard()
    first = db.next_id
    refused = "Nothing of yours can be set down here."
    assert game.do("Bob", ";create(sys.thing, location=here)") == ("failed", refused)
    assert game.heard() == {"Bob": [refused]}
    assert not db.valid(first) and [r["__obj__"] for r in db.get_value(tower, "contents")] == [
        game.players["Bob"]
    ]
    assert game.do("Bob", "@create a pebble") == ("done", None)  # creating in own inventory succeeds
    assert game.do("Bob", "drop pebble") == ("failed", refused)  # dropping in room is still refused
    game.heard()
    # Open rooms and locked rooms that admit Bob still allow him to create objects inside.
    assert game.do("Bob", "west") == ("done", None)
    assert game.do("Bob", ";create(sys.thing, location=here).location == here") == ("done", "True")
    db.remove_verb(tower, "before_move")
    assert game.do("Alice", "east") == ("done", None)
    assert game.do("Alice", "@lock here") == ("done", None)
    assert game.do("Alice", "@allow Bob here") == ("done", None)
    assert game.do("Bob", "east") == ("done", None)
    assert game.do("Bob", ";create(sys.thing, location=here).location == here") == ("done", "True")


def test_a_locked_room_lets_in_only_its_owner_wizards_and_whom_it_allows(game):
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "@lock here") == ("done", None)
    assert game.do("Alice", "@lock here") == ("failed", "The Garden is already locked.")
    assert game.do("Bob", "north") == ("failed", "The Garden is locked.")
    assert game.where(game.players["Bob"]) == game.sys("start_room")
    assert game.do("Bob", "@unlock here") == ("failed", "The First Room is not locked.")
    assert game.do("Bob", "@lock here") == ("failed", "You can't lock The First Room. It isn't yours.")
    assert game.do("Alice", "@allow nobody here") == ("failed", "There is no player called nobody.")
    assert game.do("Alice", "@allow bob here") == ("done", None)
    assert game.heard()["Alice"][-1] == "Bob can come into The Garden even when it is locked."
    assert game.do("Alice", "@allow Bob here") == ("failed", "Bob can already come into The Garden.")
    assert game.do("Bob", "north") == ("done", None)
    # Inside a locked room, Bob can drop items; from outside, his verb cannot move items into it.
    assert game.do("Bob", "@create a hat") == ("done", None)
    assert game.do("Bob", "drop hat") == ("done", None)
    assert game.do("Bob", "@unlock here") == ("failed", "You can't unlock The Garden. It isn't yours.")
    assert game.do("Bob", "@disallow bob here") == (
        "failed",
        "You can't change who comes into The Garden. It isn't yours.",
    )
    assert game.do("Bob", "south") == ("done", None)
    assert game.do("Alice", "@disallow BOB here") == ("done", None)
    # Output uses the player's canonical name regardless of input casing.
    assert game.do("Alice", "@disallow bob here") == ("failed", "Bob is not allowed into The Garden.")
    assert game.db.get_value(garden, "allowed") == []
    assert game.do("Bob", "@create a coat") == ("done", None)
    game.builder_verb(game.players["Bob"], "def toss(what, where):\n    move(what, where)\n", owner="Bob")
    coat = game.named("a coat")
    outcome = game.server.command(
        game.players["Bob"], game.players["Bob"], "toss", [objref(coat), objref(garden)]
    )
    assert outcome == ("failed", "The Garden is locked.")
    assert game.do("Bob", "north") == ("failed", "The Garden is locked.")
    # Wizards bypass room locks, and unlocking admits everyone.
    game.players["Wizard"] = WIZARD
    assert game.do("Wizard", "home") == ("done", None)
    assert game.do("Wizard", "north") == ("done", None)
    assert game.do("Alice", "@unlock here") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)


def test_a_home_is_a_room_of_ones_own_or_one_that_allows_one_in(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    refused = ("failed", "Your home must be your own room, or one that allows you in.")
    assert game.do("Bob", "@sethome") == refused  # start room is wizard-owned
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "@sethome") == ("done", None)
    assert game.heard()["Alice"][-1] == "The Garden is your home now."
    assert game.db.get_value(alice, "home") == objref(garden)
    assert game.do("Bob", "north") == ("done", None)
    assert game.do("Bob", "@sethome") == refused  # unlocked, but not owned or allowed
    assert game.do("Alice", "@allow Bob here") == ("done", None)
    assert game.do("Bob", "@sethome") == ("done", None)
    assert game.db.get_value(bob, "home") == objref(garden)
    # Being removed from the room's allowed list blocks even returning via 'home'.
    assert game.do("Alice", "@disallow Bob here") == ("done", None)
    assert game.do("Alice", "@lock here") == ("done", None)
    assert game.do("Bob", "south") == ("done", None)
    assert game.do("Bob", "home") == ("failed", "The Garden is locked.")
