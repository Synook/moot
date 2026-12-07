"""End-to-end tests for builder features: pronouns, keyed locks, messages, and feature objects."""

from __future__ import annotations

from unittest.mock import ANY

import pytest
from core_helpers import ASK_THE_OWNER
from game import Game, new_game
from guide_helpers import examples

from moot.bundled.containers import CONTAINER_MESSAGES
from moot.bundled.poses import POSE_MESSAGES
from moot.core.things import THING_MESSAGES
from moot.runtime import objref
from moot.world.commands import MAX_FEATURES

SYS, ROOT, WIZARD = 0, 1, 2


@pytest.fixture
def game(runtime) -> Game:
    game = new_game(runtime)
    game.server.set_default_quota(20)
    return game


def done(game: Game, name: str, *lines: str) -> None:
    """Run each command line as ``name`` and assert it succeeds."""
    for line in lines:
        outcome = game.do(name, line)
        assert outcome == ("done", None), (line, outcome)


def make(game: Game, owner: str, kind: str, name: str) -> int:
    done(game, owner, f"@create {kind} called {name}")
    game.heard()
    return game.named(name)


def fill(game: Game, template: str, who: int, fields: dict | None = None) -> str:
    """Call the ``fill()`` builtin from a verb owned by Alice."""
    alice = game.players["Alice"]
    if "fmt" not in game.db.objects[alice]["verbs"]:
        source = "def fmt(t, fields, who):\n    return fill(t, fields, who)\n"
        game.builder_verb(alice, source, owner="Alice")
    kind, filled = game.server.command(alice, alice, "fmt", [template, fields or {}, objref(who)])
    assert kind == "done", filled
    return filled


# -- pronouns ---------------------------------------------------------------------------------

EVERY = "{they} {them} {their} {theirs} {themself} | {They} {Them} {Their} {Theirs} {Themself}"


@pytest.mark.parametrize(
    ("pronouns", "filled"),
    [
        ("they", "they them their theirs themself | They Them Their Theirs Themself"),
        ("she", "she her her hers herself | She Her Her Hers Herself"),
        ("he", "he him his his himself | He Him His His Himself"),
        ("it", "it it its its itself | It It Its Its Itself"),
        ("ze/zir/zir/zirs/zirself", "ze zir zir zirs zirself | Ze Zir Zir Zirs Zirself"),
    ],
)
def test_pronouns_fill_every_message_for_each_set_capitalised_too(game, pronouns, filled):
    bob = game.players["Bob"]
    done(game, "Bob", f"@pronouns {pronouns}")
    assert game.db.get_value(bob, "pronouns") == pronouns
    assert fill(game, EVERY, bob) == filled
    assert fill(game, "{Name} and {name}: {thing}, {Thing}.", bob, {"thing": "a lamp"}) == (
        "Bob and Bob: a lamp, A lamp."
    )


def test_pronouns_are_they_by_default_it_for_a_thing_and_they_for_what_will_not_do(game):
    db, bob = game.db, game.players["Bob"]
    assert db.get_value(bob, "pronouns") == "they"
    assert db.objects[bob]["props"].get("pronouns") is None  # inherited from sys.player
    assert fill(game, "{They} {theirs}", bob) == "They theirs"
    lamp = make(game, "Alice", "thing", "a lamp")
    assert fill(game, "{name}: {they}, {themself}", lamp) == "a lamp: it, itself"
    for odd in ("zebra", "a/b/c", "a/b/c/d/{e}", 5, None, "x" * 30 + "/b/c/d/e"):
        db.set_value(bob, "pronouns", odd)  # as a verb owned by Bob might set it
        assert fill(game, "{they}/{them}", bob) == "they/them", odd
    # Explicit fields take precedence over ``who``'s attributes.
    db.set_value(bob, "pronouns", "he")
    assert fill(game, "{name} {they}", bob, {"name": "Robert", "they": "zie"}) == "Robert zie"


def test_a_builders_verb_fills_a_message_about_another_with_what_it_may_read_and_call_of_them(game):
    # fill() runs with the calling verb's permissions: a builder's verb can read another player's
    # readable pronouns (rc) and raw name (regardless of get_display_name). Unreadable pronouns fall
    # back to "they", while the owner's verb and core wizard verbs can still read them. Core look
    # renders Bob's raw name via Text without calling his get_display_name.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    done(game, "Bob", "@pronouns she")
    game.builder_verb(bob, "def get_display_name():\n    return 'Bob the Bold'\n", owner="Bob")
    assert (
        fill(game, "{Name} waves to {them}self. {They} smiles.", bob) == "Bob waves to herself. She smiles."
    )
    db.set_verb(bob, "get_display_name", perms="r")  # callable only by Bob or a wizard
    assert fill(game, "{name} waves.", bob) == "Bob waves."
    game.heard()
    assert game.do("Alice", "look bob") == ("done", None)  # core look runs as a wizard verb
    assert game.heard()["Alice"][0] == "Bob"
    # Private pronouns on a thing cannot be read by another player's verb.
    lamp = make(game, "Bob", "thing", "a lamp")
    db.add_prop(lamp, "pronouns", "he", owner=bob, perms="")
    assert fill(game, "{they} {them}", lamp) == "they them"  # Alice's verb cannot read private pronouns
    game.builder_verb(bob, "def fmt(t, who):\n    return fill(t, {}, who)\n", owner="Bob")
    assert game.server.command(bob, bob, "fmt", ["{they} {them}", objref(lamp)]) == ("done", "he him")
    assert fill(game, "{they}", alice) == "they"  # Alice's own pronouns still resolve


def test_at_pronouns_says_sets_and_refuses_and_look_and_examine_show_them(game):
    db, alice = game.db, game.players["Alice"]
    done(game, "Alice", "@pronouns")
    assert game.heard()["Alice"] == [
        "Your pronouns are they/them. Type @pronouns she, he, they or it to change them. Or give five, "
        "such as @pronouns ze/zir/zir/zirs/zirself."
    ]
    done(game, "Alice", "@pronouns She")
    assert game.heard()["Alice"] == [
        "Your pronouns are now she, her, her, hers and herself. "
        "For example: Alice sees herself in her mirror."
    ]
    record = db.objects[alice]["props"]["pronouns"]
    assert (record["value"], record["owner"]) == ("she", alice)  # owned by Alice via the 'c' flag on rc
    done(game, "Alice", "@pronouns he/him", "@pronouns they/them/their")  # prefix selects preset
    assert db.get_value(alice, "pronouns") == "they"
    done(game, "Alice", "@pronouns xe xem xyr xyrs xemself")  # five space-separated forms
    assert db.get_value(alice, "pronouns") == "xe/xem/xyr/xyrs/xemself"
    refusal = (
        "Pronouns are she, he, they or it. Or give five words with / between, such as "
        "ze/zir/zir/zirs/zirself. Each is 20 letters at most."
    )
    for odd in ("zebra", "she/him", "a/b/c/d", "a/b/c/d/e/f", "a/b/c/d/{e}", "a/b//d/e"):
        assert game.do("Alice", f"@pronouns {odd}") == ("failed", refusal), odd
    assert db.get_value(alice, "pronouns") == "xe/xem/xyr/xyrs/xemself"
    game.heard()
    done(game, "Bob", "look alice")
    assert game.heard()["Bob"] == [
        "Alice",
        "A person with no description yet.",
        "Xe is not connected.",  # uses xyr pronouns; @examine shows the full pronoun set
    ]
    done(game, "Alice", "@pronouns she")
    game.heard()
    done(game, "Alice", "@examine me")
    events = [event for who, event in game.server.drain_events() if who == alice]
    assert {"type": "text", "kind": "examine", "text": "Pronouns: she/her.", "run": ANY} in events
    assert events[-1]["pronouns"] == "she/her"
    # Only the player can set their own pronouns; another player's verb is refused.
    game.builder_verb(game.players["Bob"], f"def make():\n    Obj({alice}).set_pronouns('he')\n", owner="Bob")
    assert game.server.command(alice, game.players["Bob"], "make")[0] == "error"
    assert db.get_value(alice, "pronouns") == "she"


def test_every_message_the_core_formats_says_the_pronouns_of_who_it_is_about(game):
    db = game.db
    done(game, "Alice", "@pronouns she", "@dig north to The Garden")
    game.heard()
    start = game.sys("start_room")
    db.set_value(start, "leave_msg", "{name} leaves, {their} hat in {their} hand.")
    garden = game.named("The Garden")
    db.set_value(garden, "arrive_msg", "{Name} arrives; {they} looks about {themself}.")
    north = game.db.get_value(start, "exits")[0]["__obj__"]
    db.set_value(north, "use_msg", "You go {direction}, {their} way.")
    done(game, "Bob", "north")
    done(game, "Alice", "north")
    heard = game.heard()
    assert "You go north, her way." in heard["Alice"]
    assert heard["Bob"][-1] == "Alice arrives; she looks about herself."
    # Pronouns interpolate into locked door messages and chatterbox greetings.
    done(game, "Bob", "@pronouns he")
    done(game, "Alice", "@create chatterbox called a parrot", "drop parrot")
    db.set_value(game.named("a parrot"), "greeting", "Hello, {name}! Mind {their} step.")
    done(game, "Bob", "south", "north")
    assert 'A parrot says, "Hello, Bob! Mind his step."' in game.heard()["Bob"]


# -- keyed locks ------------------------------------------------------------------------------


def test_a_thing_locked_with_a_key_is_taken_only_by_whoever_has_it(game):
    db, alice = game.db, game.players["Alice"]
    statue = make(game, "Alice", "thing", "a marble statue")
    key = make(game, "Alice", "thing", "a brass key")
    done(game, "Alice", "drop statue", "@lock statue with brass key")
    assert game.heard()["Alice"][-1] == (
        f"You lock a marble statue with a brass key (#{key}). Only you, wizards and whoever has the key "
        "can take it."
    )
    assert db.get_value(statue, "key") == objref(key)
    assert db.objects[statue]["props"]["key"]["owner"] == alice  # owned by Alice via the 'c' flag on rc
    assert game.do("Bob", "get statue") == ("failed", "You can't take a marble statue. It is locked.")
    assert game.where(statue) == game.sys("start_room")
    # Holding the key (directly or inside a carried container), owning the object, or being a wizard unlocks.
    done(game, "Alice", "give key to Bob", "@create container called a satchel", "open satchel")
    done(game, "Bob", "get statue", "drop statue")
    box = game.named("a satchel")
    done(game, "Bob", "drop key")
    done(game, "Alice", "get key", "put key in satchel", "give satchel to Bob")
    done(game, "Bob", "get statue", "drop statue")
    done(game, "Bob", "give satchel to Alice")
    assert game.where(key) == box and game.where(box) == alice
    done(game, "Alice", "drop satchel", "get statue", "drop statue")  # owner bypasses lock without key
    assert game.do("Bob", "get statue")[0] == "failed"
    assert game.server.command(WIZARD, statue, "is_unlocked_for", [objref(WIZARD)]) == ("done", True)
    # take_failed_msg explains the refusal and supports standard message fields.
    db.set_value(statue, "take_failed_msg", "{Thing} will not budge for {name}, try as {they} might.")
    assert game.do("Bob", "get statue") == (
        "failed",
        "A marble statue will not budge for Bob, try as they might.",
    )
    # Once unlocked, anyone can take it.
    done(game, "Alice", "@unlock statue")
    assert game.heard()["Alice"][-1] == "You unlock a marble statue. Anyone can take it now."
    assert db.get_value(statue, "key") is None
    done(game, "Bob", "get statue")
    assert game.do("Bob", "@unlock statue") == ("failed", "A marble statue is not locked.")


def test_a_list_of_keys_any_of_which_will_do_and_me_or_a_number_as_a_key(game):
    db, bob = game.db, game.players["Bob"]
    chest = make(game, "Alice", "container", "an iron chest")
    brass = make(game, "Alice", "thing", "a brass key")
    silver = make(game, "Alice", "thing", "a silver key")
    done(game, "Alice", "drop chest", f"@lock chest with brass key, #{silver}, Bob")
    assert db.get_value(chest, "key") == [objref(brass), objref(silver), objref(bob)]
    # Bob is listed as a key directly; Carol has no key until given the silver key.
    game.join("Carol")
    done(game, "Bob", "get chest", "drop chest")
    assert game.do("Carol", "get chest")[0] == "failed"
    done(game, "Alice", "give silver key to Carol")
    done(game, "Carol", "get chest", "drop chest")
    done(game, "Alice", "@lock chest with me")
    assert db.get_value(chest, "key") == objref(game.players["Alice"])
    assert game.do("Carol", "get chest")[0] == "failed"
    for line, why in [
        ("@lock chest with a zebra", 'I see no "a zebra" here.'),
        ("@lock chest with #99999", "There is no #99999."),
        ("@lock chest with ,", "Name a key: something you carry or that is here, me, or #12."),
    ]:
        assert game.do("Alice", line) == ("failed", why)


def test_only_its_owner_or_a_wizard_locks_or_unlocks_a_thing(game):
    db = game.db
    lamp = make(game, "Alice", "thing", "a lamp")
    make(game, "Bob", "thing", "a stick")
    done(game, "Alice", "drop lamp")
    assert game.do("Bob", "@lock lamp with stick") == ("failed", "You can't lock a lamp. It isn't yours.")
    done(game, "Alice", "@lock lamp with me")
    assert game.do("Bob", "@unlock lamp") == ("failed", "You can't unlock a lamp. It isn't yours.")
    assert db.get_value(lamp, "key") == objref(game.players["Alice"])
    # Bob's verb cannot call Alice's lock command on her behalf.
    game.builder_verb(game.players["Bob"], f"def pick():\n    Obj({lamp}).unlock_thing()\n", owner="Bob")
    assert game.server.command(game.players["Alice"], game.players["Bob"], "pick")[0] == "error"
    assert db.get_value(lamp, "key") is not None


def test_a_locked_container_cannot_be_opened_or_emptied_but_by_its_key_and_shows_what_it_holds(game):
    db, bob = game.db, game.players["Bob"]
    chest = make(game, "Alice", "container", "an iron chest")
    coin = make(game, "Alice", "thing", "a gold coin")
    key = make(game, "Alice", "thing", "an iron key")
    done(game, "Alice", "open chest", "put coin in chest", "drop chest", "@lock chest with iron key")
    game.heard()
    refused = ("failed", "An iron chest is locked.")
    assert game.do("Bob", "take coin from chest") == refused  # open, but locked to Bob
    make(game, "Bob", "thing", "a pebble")
    assert game.do("Bob", "put pebble in chest") == refused
    game.heard()
    # An open locked container still reveals its contents when looked at, and notes that it is locked.
    done(game, "Bob", "look chest")
    assert game.heard()["Bob"] == [
        "an iron chest",
        "Something to keep things in.",
        "It contains a gold coin.",
        "It is locked. Whoever carries its key can reach in.",
    ]
    # Bob cannot close a locked container (which would lock him out), but its owner can.
    assert game.do("Bob", "close chest") == refused
    done(game, "Alice", "close chest")
    assert game.do("Bob", "open chest") == refused
    db.set_value(chest, "open_failed_msg", "{Name} tugs at {this}, but {they} cannot lift the lid.")
    assert game.do("Bob", "open chest") == (
        "failed",
        "Bob tugs at an iron chest, but they cannot lift the lid.",
    )
    # With the key, Bob can operate the container.
    done(game, "Alice", "give iron key to Bob")
    done(game, "Bob", "open chest", "look chest")
    assert game.heard()["Bob"][-1] == "It contains a gold coin."
    done(game, "Bob", "take coin from chest", "put pebble in chest")
    assert game.where(coin) == bob and game.where(key) == bob
    # A locked item inside an unlocked container cannot be taken without its key.
    done(game, "Bob", "put coin in chest", "drop key")
    done(game, "Alice", "get key", "@unlock chest")
    db.set_value(coin, "key", objref(key))  # set directly because the coin inside the chest is out of reach
    assert game.do("Bob", "take coin from chest") == ("failed", "You can't take a gold coin. It is locked.")


def test_a_room_locked_with_a_key_lets_in_whoever_carries_it(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    done(game, "Alice", "@dig north to The Vault")
    vault = game.named("The Vault")
    key = make(game, "Alice", "thing", "a brass key")
    done(game, "Alice", "north", "@lock here with brass key")
    assert game.heard()["Alice"][-1] == (
        f"The Vault is locked with a brass key (#{key}). Only you, those you @allow and whoever has the "
        "key can come in."
    )
    assert (db.get_value(vault, "locked"), db.get_value(vault, "key")) == (True, objref(key))
    assert game.do("Bob", "north") == ("failed", "The Vault is locked.")
    done(game, "Alice", "south", "give key to Bob")
    done(game, "Bob", "north")
    assert game.where(bob) == vault
    # @unlock clears the room key; @lock without a key falls back to the allowed-players list.
    done(game, "Bob", "south")
    done(game, "Alice", "north", "@unlock here")
    assert (db.get_value(vault, "locked"), db.get_value(vault, "key")) == (False, None)
    done(game, "Alice", "@lock here", "south")
    assert game.do("Bob", "north") == ("failed", "The Vault is locked.")
    assert game.do("Bob", "@lock here with key") == (
        "failed",
        "You can't lock The First Room. It isn't yours.",
    )
    assert alice


def test_a_locked_door_and_a_room_open_to_one_key(game):
    db, bob = game.db, game.players["Bob"]
    key = make(game, "Alice", "thing", "a brass key")
    door = game.db.create(game.sys("locked_door"), owner=game.players["Alice"])
    db.set_value(door, "name", "an oak door")
    db.set_value(door, "key", objref(key))
    game.server.created(door)
    done(game, "Alice", f"@move #{door} to me", "@dig north through oak door to The Vault")
    done(game, "Alice", "north", "@lock here with brass key", "south", "give key to Bob")
    game.heard()
    done(game, "Bob", "north")  # one key opens both the door and the room
    assert game.where(bob) == game.named("The Vault")
    done(game, "Bob", "south", "drop key")
    assert game.do("Bob", "north") == ("failed", "The way north is locked.")


# -- messages ---------------------------------------------------------------------------------


def test_the_prototypes_declare_their_messages_with_defaults_a_form_offers(game):
    db = game.db
    thing, container = game.sys("thing"), game.sys("container")
    for proto, messages in ((thing, THING_MESSAGES), (container, CONTAINER_MESSAGES)):
        own = db.get_value(proto, "declarations")
        for name, declared in messages.items():
            assert own[name]["type"] == "str" and own[name]["description"], name
            assert db.get_value(proto, name) == declared["default"], name
            assert db.objects[proto]["props"][name]["perms"] == "rc", name
    declared = db.get_value(game.sys("exit"), "declarations")
    assert {"use_msg", "leave_msg", "arrive_msg"} <= set(declared) and "default" not in declared["arrive_msg"]
    assert db.get_value(game.sys("thing"), "take_msg") == "You take {thing}."


def test_at_messages_lists_what_something_says_and_each_line_sets_it(game):
    db = game.db
    box = make(game, "Alice", "container", "a wooden box")
    done(game, "Alice", "@messages box")
    lines = game.heard()["Alice"]
    assert lines[0] == f"Messages of a wooden box (#{box}). Type a line with new text to change it:"
    names = [*THING_MESSAGES, *CONTAINER_MESSAGES]
    assert lines[1:-2] == [f"@{name} box is {db.get_value(box, name)}" for name in names]
    assert lines[-2] == "{name} is who does it, {thing} the thing and {this} the container or room."
    assert lines[-1].startswith("{they}, {them}, {their}, {theirs} and {themself} are their pronouns")
    # Message commands accept names with or without the _msg suffix.
    done(game, "Alice", "@take_msg box is You heave {thing} onto your back.")
    assert game.heard()["Alice"] == [
        f"The take_msg of a wooden box (#{box}) is now: You heave {{thing}} onto your back."
    ]
    done(game, "Alice", "@otake box is   {name} heaves {thing} onto {their} back.")
    assert db.get_value(box, "otake_msg") == "{name} heaves {thing} onto {their} back."
    game.heard()
    record = db.objects[box]["props"]["take_msg"]
    assert (record["value"], record["owner"]) == (
        "You heave {thing} onto your back.",
        game.players["Alice"],
    )
    done(game, "Alice", "@drop_msg box is")  # empty value suppresses the message
    assert game.heard()["Alice"] == [f"The drop_msg of a wooden box (#{box}) is now empty."]
    # Messages substitute the actor's pronouns; an empty message produces no output.
    done(game, "Alice", "@pronouns she", "drop box")
    done(game, "Bob", "@pronouns he")
    game.heard()
    done(game, "Bob", "get box")
    assert game.heard() == {
        "Bob": ["You heave a wooden box onto your back."],
        "Alice": ["Bob heaves a wooden box onto his back."],
    }
    done(game, "Bob", "drop box")
    assert game.heard() == {"Alice": ["Bob drops a wooden box."]}
    # Rooms and exits expose their own messages; non-message properties are not message commands.
    done(game, "Alice", "@dig north to The Garden", "@messages here", "@messages north")
    lines = game.heard()["Alice"]
    assert "@arrive_msg here is {name} arrives." in lines and "@leave_msg here is {name} leaves." in lines
    assert "@use_msg north is You go {direction}." in lines and "@arrive_msg north is (unset)" in lines
    done(
        game, "Alice", "@arrive north is {Name} strolls in from the south, {their} hands in {their} pockets."
    )
    north = db.get_value(game.sys("start_room"), "exits")[0]["__obj__"]
    assert db.get_value(north, "arrive_msg").startswith("{Name} strolls in")
    assert game.do("Alice", "@colour_msg box is red")[0] == "failed"  # Bob's box is not owned by Alice
    assert game.do("Alice", "@take box") == ("failed", "I don't understand that.")
    assert game.do("Alice", "@colour box is red") == ("failed", "I don't understand that.")


def test_only_its_owner_sets_a_message_and_what_is_not_there_is_said(game):
    db = game.db
    rock = make(game, "Alice", "thing", "a grey rock")
    done(game, "Alice", "drop rock")
    assert game.do("Bob", "@take_msg rock is Mine now.") == (
        "failed",
        f"You can't change the messages of a grey rock #{rock}. It isn't yours.",
    )
    assert db.get_value(rock, "take_msg") == "You take {thing}."
    assert game.do("Alice", "@colour_msg rock is red") == (
        "failed",
        f"A grey rock #{rock} has no message colour_msg. Type @messages rock to list its messages.",
    )
    assert game.do("Alice", "@take_msg zebra is Ow.") == ("failed", 'I see no "zebra" here.')
    game.heard()
    done(game, "Bob", "@messages rock")  # anyone can inspect messages
    assert game.heard()["Bob"][1] == "@take_msg rock is You take {thing}."
    assert game.do("Bob", "@messages zebra") == ("failed", 'I see no "zebra" here.')
    # Object names containing "is" resolve using the last "is" that leaves a valid target before it.
    done(game, "Alice", "@name rock as this is it")
    done(game, "Alice", "@take_msg this is it is You take it.")
    assert db.get_value(rock, "take_msg") == "You take it."


def test_give_put_take_from_open_and_close_say_their_messages(game):
    db = game.db
    box = make(game, "Alice", "container", "a wooden box")
    coin = make(game, "Alice", "thing", "a gold coin")
    done(game, "Alice", "@pronouns she", "drop box")
    for name, text in [
        ("open_msg", "You lift {their} lid of {this}."),
        ("oopen_msg", "{name} lifts the lid of {this}."),
        ("put_msg", "You drop {thing} into {this}: clink."),
        ("oput_msg", "{name} drops {thing} into {this}."),
        ("remove_msg", "You fish {thing} out of {this}."),
        ("oremove_msg", "{name} fishes {thing} out of {this}."),
        ("close_msg", ""),
        ("oclose_msg", "{Name} shuts {this} with a bang."),
    ]:
        db.set_value(box, name, text)
    db.set_value(coin, "give_msg", "You press {thing} into {person}'s palm.")
    db.set_value(coin, "ogive_msg", "{name} presses something into {person}'s palm.")
    db.set_value(coin, "receive_msg", "{name} presses {thing} into your palm, {their} eyes on yours.")
    game.heard()
    game.server.presence = lambda oid: (0.0, 0.0)  # Bob is connected, so no offline notice is shown
    done(game, "Alice", "open box", "put coin in box", "take coin from box", "close box", "give coin to Bob")
    game.join("Carol")
    heard = game.heard()
    assert heard["Alice"] == [
        "You lift her lid of a wooden box.",
        "You drop a gold coin into a wooden box: clink.",
        "You fish a gold coin out of a wooden box.",
        "You press a gold coin into Bob's palm.",
    ]
    assert heard["Bob"] == [
        "Alice lifts the lid of a wooden box.",
        "Alice drops a gold coin into a wooden box.",
        "Alice fishes a gold coin out of a wooden box.",
        "Alice shuts a wooden box with a bang.",
        "Alice presses a gold coin into your palm, her eyes on yours.",
    ]
    done(game, "Bob", "give coin to Carol")
    assert game.heard()["Alice"] == ["Bob presses something into Carol's palm."]


# -- features ---------------------------------------------------------------------------------


def test_a_feature_makes_its_commands_the_players_anywhere_with_this_the_feature(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    poses = game.sys("pose_feature")
    assert (db.get_value(poses, "name"), db.is_fertile(poses), db.get_value(poses, "feature")) == (
        "social poses",
        True,
        True,
    )
    assert game.do("Alice", "wave") == ("failed", "I don't understand that.")
    game.heard()
    done(game, "Alice", "@features")
    building, programming = game.sys("building"), game.sys("programming")  # built-in command sets first
    sets = f"Your command sets: building commands (#{building}) and programming commands (#{programming})."
    assert game.heard()["Alice"] == [
        sets,
        f"You have no features. @add-feature #{poses} adds social poses: wave, bow and hug.",
    ]
    done(game, "Alice", f"@add-feature #{poses}")
    assert game.heard()["Alice"] == [
        f"You add social poses (#{poses}) as a feature. Its commands work anywhere: wave, bow, hug <person>."
    ]
    record = db.objects[alice]["props"]["features"]
    assert (record["value"], record["owner"]) == ([objref(poses)], alice)
    done(game, "Alice", "@pronouns she")
    game.heard()
    done(game, "Alice", "wave", "bow", "hug Bob", "hug me")
    assert game.heard() == {
        "Alice": ["You wave.", "You bow.", "You hug Bob.", "You hug yourself."],
        "Bob": [
            "Alice waves.",
            "Alice bows.",
            "Alice hugs you.",
            "Alice hugs herself.",
        ],
    }
    # Feature commands work anywhere, even when the feature object has no location.
    done(game, "Alice", "@dig north to The Den", "north")
    game.heard()
    [won, *_] = game.server.explain_command(alice, "bow")
    assert (won.status, won.scope, won.this, won.label) == ("won", "feature", poses, f"#{poses}.bow")
    done(game, "Alice", "bow")
    assert game.heard() == {"Alice": ["You bow."]}
    assert game.where(poses) is None
    # help lists feature commands after carried items and before room commands.
    done(game, "Alice", "help")
    lines = game.heard()["Alice"]
    at = lines.index("Social poses, a feature of yours:")
    assert lines[at + 1 : at + 4] == ["    wave", "    bow", "    hug <person>"]
    assert at < lines.index("Here, in The Den:") and "    @lock social poses with <key>" not in lines
    # Bob cannot use the feature until he adds it to his own list.
    assert game.do("Bob", "wave") == ("failed", "I don't understand that.")
    done(game, "Alice", "@features", "@remove-feature social poses")
    assert game.heard()["Alice"] == [
        sets,
        f"Your features: social poses (#{poses}).",
        f"You remove social poses (#{poses}) from your features.",
    ]
    assert db.get_value(alice, "features") == [] and game.do("Alice", "wave")[0] == "failed"
    assert game.do("Alice", "@remove-feature social poses") == (
        "failed",
        'You have no feature "social poses". @features lists yours.',
    )
    assert bob


def test_who_may_add_what_as_a_feature_and_a_feature_shared_without_being_fertile(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    fan = make(game, "Alice", "thing", "a paper fan")
    game.builder_verb(fan, "def flutter():\n    player.tell('You flutter ' + this.name + '.')\n", "Alice")
    db.set_verb(fan, "flutter", commands=["flutter"])
    done(game, "Alice", "drop fan")
    refusal = (
        f"You can't add a paper fan #{fan}. It isn't yours or fertile, and its owner hasn't made it a "
        "feature."
    )
    assert game.do("Bob", "@add-feature fan") == ("failed", refusal)
    # Sharing an object via feature=True lets Bob add it by name or ID even when it is not fertile.
    db.set_value(fan, "feature", True)
    done(game, "Bob", "@add-feature fan")
    already = f"A paper fan #{fan} is already one of your features."
    assert game.do("Bob", "@add-feature #" + str(fan)) == ("failed", already)
    game.heard()
    done(game, "Bob", "flutter")
    assert game.heard()["Bob"] == ["You flutter a paper fan."]
    # Unsharing a feature immediately disables it for other players even if it remains in their list.
    db.set_value(fan, "feature", False)
    assert game.do("Bob", "flutter") == ("failed", "I don't understand that.")
    db.set_fertile(fan, True)  # fertile objects can also be added as features
    done(game, "Bob", "flutter")
    # Owners can add their own objects and wizards can add any object, except players and rooms.
    db.set_fertile(fan, False)
    done(game, "Alice", "@add-feature fan")
    for line, why in [
        ("@add-feature me", "Bob #{bob} can't be a feature. A feature is a thing."),
        ("@add-feature here", "The First Room #{start} can't be a feature. A feature is a thing."),
        ("@add-feature zebra", 'I see no "zebra" here.'),
        ("@add-feature #99999", 'I see no "#99999" here.'),
    ]:
        why = why.format(bob=bob, start=game.sys("start_room"))
        assert game.do("Bob", line) == ("failed", why)
    # Writing directly to the features property cannot bypass eligibility checks (e.g. adding a player).
    game.builder_verb(alice, "def secret():\n    player.tell('A secret of Alice.')\n", "Alice")
    db.set_verb(alice, "secret", commands=["secret"])
    db.set_value(bob, "features", [objref(alice), objref(fan), objref(fan)])  # direct verb property write
    assert game.do("Bob", "secret") == ("failed", "I don't understand that.")
    assert game.do("Bob", "flutter") == ("failed", "I don't understand that.")
    db.set_value(fan, "feature", True)
    done(game, "Bob", "flutter")


def test_of_features_that_offer_one_command_the_first_listed_wins_and_there_are_at_most_twenty(game):
    db, bob = game.db, game.players["Bob"]
    poses = game.sys("pose_feature")
    held = []
    for i in range(MAX_FEATURES):
        oid = db.create(poses, owner=bob)
        db.set_value(oid, "name", f"pose {i}")
        db.set_value(oid, "wave_msg", f"You wave, as pose {i} has it.")
        held.append(objref(oid))
    db.set_value(bob, "features", held)
    assert game.do("Bob", f"@add-feature #{poses}") == (
        "failed",
        f"You already have {MAX_FEATURES} features. @remove-feature one first.",
    )
    game.heard()
    done(game, "Bob", "wave")
    assert game.heard()["Bob"] == ["You wave, as pose 0 has it."]
    [won, *lost] = game.server.explain_command(bob, "wave")
    assert won.this == held[0]["__obj__"] and all(c.status == "lost" for c in lost)
    assert lost[0].reason.endswith(f"pose 0 (#{held[0]['__obj__']}) comes first in the player's features")
    # A feature with a more specific verb override takes priority regardless of list position.
    last = held[-1]["__obj__"]
    game.builder_verb(last, "def wave():\n    player.tell('A wave of my own.')\n", "Bob")
    db.set_verb(last, "wave", commands=["wave"])
    done(game, "Bob", "wave")
    assert game.heard()["Bob"] == ["A wave of my own."]
    # Features beyond the 20-item limit are ignored.
    extra = db.create(None, owner=bob)
    db.add_prop(extra, "name", "a whistle", owner=bob)
    game.builder_verb(extra, "def whistle():\n    pass\n", "Bob")
    db.set_verb(extra, "whistle", commands=["whistle"])
    db.set_value(bob, "features", [*held, objref(extra)])
    assert game.do("Bob", "whistle") == ("failed", "I don't understand that.")
    db.set_value(bob, "features", [objref(extra)])
    done(game, "Bob", "whistle")


def test_a_feature_made_from_the_social_poses_says_what_its_owner_sets(game):
    db, alice = game.db, game.players["Alice"]
    poses = game.sys("pose_feature")
    done(game, "Alice", f"@create from #{poses} called my poses")
    mine = game.named("my poses")
    assert db.get_value(mine, "feature") is True  # matches bundled social poses
    done(game, "Alice", "@add-feature my poses", "@owave my poses is {name} waves both arms, wildly.")
    game.heard()
    done(game, "Alice", "wave", "@messages my poses")
    heard = game.heard()
    assert heard["Bob"] == ["Alice waves both arms, wildly."]
    assert [line.split(" is ")[0] for line in heard["Alice"][2:-2]][-len(POSE_MESSAGES) :] == [
        f"@{name} my poses" for name in POSE_MESSAGES
    ]
    assert alice


# -- custom room add_exit overrides --------------------------------------------------------------

TRY_ADD = """
def try_add(room, way):
    try:
        room.add_exit(way)
    except (PermissionError, ValueError, Failure) as e:
        return str(e)
    return 'added'
"""

# A hall whose custom add_exit allows other players to attach exits only to the west.
WEST_ONLY = """
def add_exit(way):
    if caller_perms() != owner(this) and way.direction != 'west':
        fail('Dig west from this hall.')
    inherited(way)
"""


def hall(game: Game, add_exit: str) -> int:
    """Create Alice's Hall north of the start room with a custom ``add_exit`` and move Bob and Carol there."""
    game.join("Carol")
    done(game, "Alice", "@dig north to The Hall", "north")
    made = game.named("The Hall")
    game.builder_verb(made, add_exit, owner="Alice")
    done(game, "Bob", "north")
    done(game, "Carol", "north")
    game.heard()
    return made


def exits_of(game: Game, room: int) -> dict[str, int]:
    """Return a mapping of exit direction names to exit IDs for ``room``."""
    ways = [ref["__obj__"] for ref in game.db.get_value(room, "exits")]
    return {game.db.get_value(way, "direction"): way for way in ways}


def owned(game: Game, name: str) -> list[int]:
    return sorted(oid for oid in game.db.objects if game.db.owner(oid) == game.players[name])


def form_exit(game: Game, owner: str, name: str, direction: str) -> int:
    """Create an unconnected exit owned and held by ``owner``, matching the gallery form."""
    who = game.players[owner]
    return game.server.make_object(who, game.sys("exit"), name, {"direction": direction}, "inventory")


def test_a_rooms_own_add_exit_lets_others_dig_from_it_one_door_each_in_its_own_words(game):
    # Custom add_exit allowing each player to add at most one exit in any direction.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    here = hall(game, examples("building")["add_exit"])
    done(game, "Bob", "@dig e to Bob's Den")
    den = game.named("Bob's Den")
    assert db.owner(exits_of(game, here)["east"]) == db.owner(den) == bob
    # On the second attempt, the custom refusal message is shown and no stray objects remain.
    mine = owned(game, "Bob")
    assert game.do("Bob", "@dig west to Bob's Shed") == (
        "failed",
        "This hall already has a door of yours. It takes one each.",
    )
    assert owned(game, "Bob") == mine and set(exits_of(game, here)) == {"south", "east"}
    # Players can only attach their own exits; Bob cannot connect Alice's unconnected exit.
    side = form_exit(game, "Alice", "a side door", "west")
    game.builder_verb(bob, TRY_ADD, owner="Bob")
    told = game.server.command(bob, bob, "try_add", [objref(here), objref(side)])
    assert told == ("done", "This hall takes only an exit of yours.")
    # Carol can connect one unconnected exit of her own, but not a second.
    flat = form_exit(game, "Carol", "a flat door", "up")
    done(game, "Carol", f"@connect flat door from here to #{game.sys('start_room')}")
    assert exits_of(game, here)["up"] == flat and db.get_value(flat, "source") == objref(here)
    # The hall owner can add multiple exits of her own, but cannot steal someone else's exit.
    [back] = (ref["__obj__"] for ref in db.get_value(den, "exits"))
    game.builder_verb(alice, TRY_ADD, owner="Alice")
    assert game.server.command(alice, alice, "try_add", [objref(here), objref(back)]) == (
        "done",
        "You can't add west to The Hall. It isn't yours.",
    )
    assert db.get_value(back, "source") == objref(den)
    # Removing the custom add_exit restores the default owner-only digging rule.
    db.remove_verb(here, "add_exit")
    assert game.do("Carol", "@dig northeast to Carol's Loft") == (
        "failed",
        f"You can't dig from The Hall. It isn't yours. {ASK_THE_OWNER}",
    )


def test_a_door_dug_through_is_read_by_the_way_it_is_dug_as_the_room_asks(game):
    # @dig assigns the requested direction before calling add_exit and restores the original name on refusal.
    db = game.db
    here = hall(game, WEST_ONLY)
    carol = game.players["Carol"]
    door = game.server.make_object(carol, game.sys("locked_door"), "an oak door", {}, "inventory")
    assert db.get_value(door, "direction") == ""
    assert game.do("Carol", "@dig north through oak door to Carol's Vault") == (
        "failed",
        "Dig west from this hall.",
    )
    assert game.where(door) == carol and db.get_value(door, "direction") == ""
    done(game, "Carol", "@dig west through oak door to Carol's Vault")
    assert exits_of(game, here)["west"] == door and db.get_value(door, "source") == objref(here)
