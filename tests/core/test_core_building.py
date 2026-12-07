"""Core builders' verbs, signs, chatterboxes, doors, and exits."""

import functools
import re

import pytest
from core_helpers import (
    ASK_THE_OWNER,
    DESCRIBE_THE_WAY_OUT,
    SYS,
    WIZARD,
    lamp,
    said,
)
from game import Game, new_game

from moot.core.things import THING_MESSAGES
from moot.runtime import objref
from moot.world import permissions
from moot.world.errors import PermissionDenied


@pytest.fixture
def game(runtime):
    return new_game(runtime)


# -- builders' verbs --------------------------------------------------------------


def test_a_builders_room_hears_arrivals_speech_and_looks(game):
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    game.builder_verb(
        garden,
        """
        def entered(who):
            who.tell('The roses nod at you, ' + who.name + '.')
        """,
        owner="Alice",
    )
    game.builder_verb(
        garden,
        """
        def on_say(event):
            if 'rose' in event.text and not event.emote:
                this.announce('The roses blush.')
        """,
        owner="Alice",
    )
    game.builder_verb(
        garden,
        """
        def on_look(event):
            if event.subject == this and event.actor == this:  # the room's look, which it hears of itself
                player.tell('A bee looks back at ' + player.name + '.')
        """,
        owner="Alice",
    )
    game.heard()
    assert game.do("Bob", "north") == ("done", None)
    assert game.heard()["Bob"] == [
        "You go north.",
        "The Garden",
        "A room like any other.",
        "The roses nod at you, Bob.",
    ]
    assert game.do("Bob", "say What a lovely rose.") == ("done", None)
    assert game.do("Bob", ":smells a rose.") == ("done", None)
    assert game.do("Bob", "look") == ("done", None)
    assert game.heard() == {
        "Bob": [
            'You say, "What a lovely rose."',
            "The roses blush.",
            "Bob smells a rose.",
            "The Garden",
            "A room like any other.",
            "A bee looks back at Bob.",
        ]
    }


def test_a_builders_failing_on_enter_is_reported_to_the_builder(game):
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden, bob = game.named("The Garden"), game.players["Bob"]
    north = game.db.get_value(game.sys("start_room"), "exits")[0]["__obj__"]
    game.builder_verb(
        garden,
        """
        def entered(who):
            who.tell('Welcome, ' + who.nmae + '.')
        """,
        owner="Alice",
    )
    game.heard()
    # Core on_move (wizard-owned) calls Alice's entered hook; Alice owns the failing line.
    assert game.do("Bob", "north") == ("done", None)
    heard = game.heard()
    assert "Wizard" not in heard
    assert heard["Bob"] == ["You go north.", "The Garden", "A room like any other."]
    report, rest = heard["Alice"][:-1], heard["Alice"][-1:]
    assert report[0] == f"#{game.sys('room')}.on_move failed handling a 'move' event from #{north}:"
    assert f'  File "#{garden}.entered", line 3, in entered' in report
    assert report[-1] == f"AttributeError: #{bob} has no property 'nmae'"
    assert rest == ["Bob goes north."]


def test_a_builders_failing_verb_in_a_command_is_reported_to_the_builder(game):
    assert game.do("Alice", "@create a crystal ball") == ("done", None)
    assert game.do("Alice", "drop ball") == ("done", None)
    ball = game.named("a crystal ball")
    game.builder_verb(
        ball,
        """
        def look_self():
            player.tell(this.glow)
        """,
        owner="Alice",
    )
    game.heard()
    # Core look (wizard-owned) calls Alice's look_self: Alice gets the traceback and Bob gets the summary.
    kind, text = game.do("Bob", "look at ball")
    error = f"AttributeError: #{ball} has no property 'glow'"
    assert kind == "error" and text.split("\n")[-1] == error
    heard = game.heard()
    assert heard["Bob"] == [error]
    assert heard["Alice"] == text.split("\n")
    assert f'  File "#{ball}.look_self", line 3, in look_self' in heard["Alice"]
    assert "Wizard" not in heard
    # When Alice triggers her own failing verb, she receives the error once.
    assert game.do("Alice", "look at ball")[0] == "error"
    assert game.heard() == {"Alice": text.split("\n")}


def test_a_refusal_a_builders_on_enter_lets_go_is_reported_to_the_builder_not_the_wizard(game):
    # Core on_move calls Alice's entered, which invokes core say and hits its permission guard during Bob's
    # task. Because Alice's code did not catch it, she gets the traceback (including readable core frames),
    # while neither the wizard nor Bob is notified.
    room = game.sys("room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden, bob = game.named("The Garden"), game.players["Bob"]
    north = game.db.get_value(game.sys("start_room"), "exits")[0]["__obj__"]
    game.builder_verb(garden, "def entered(who):\n    this.say('Welcome.')\n", owner="Alice")
    game.heard()
    assert game.do("Bob", "north") == ("done", None)
    heard = game.heard()
    assert list(heard) == ["Bob", "Alice"]
    assert heard["Bob"] == ["You go north.", "The Garden", "A room like any other."]
    report = heard["Alice"][:-1]
    assert report[0] == f"#{room}.on_move failed handling a 'move' event from #{north}:"
    assert f'  File "#{garden}.entered", line 2, in entered' in report
    assert any(line.startswith(f'  File "#{room}.say", line ') for line in report)
    assert report[-1] == f"PermissionError: #{garden} may not say for #{bob}"
    assert heard["Alice"][-1] == "Bob goes north."


HIDDEN_STAMP = """
def stamp(who):
    raise ValueError('no stamp today')

def relay(room):
    room.say('Stamped.')
"""


def test_a_report_goes_to_a_builder_only_of_a_wizards_verb_they_may_read_with_only_the_frames_they_may(game):
    # Alice's entered calls unreadable wizard verbs. If an unreadable wizard verb itself crashes, the report
    # goes to the wizard. If it calls readable core say which fails, the report goes to Alice with her frame
    # and only the wizard verb's name (no source lines).
    db = game.db
    office = db.create(game.sys("thing"), owner=WIZARD)
    for name in ("stamp", "relay"):
        db.add_verb(office, name, HIDDEN_STAMP.lstrip(), owner=WIZARD, perms="x")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden, bob = game.named("The Garden"), game.players["Bob"]
    game.builder_verb(garden, f"def entered(who):\n    Obj({office}).stamp(who)\n", owner="Alice")
    game.heard()
    assert game.do("Bob", "north") == ("done", None)
    heard = game.heard()
    assert heard["Wizard"][-1] == "ValueError: no stamp today"
    assert heard["Alice"] == ["Bob goes north."]
    db.remove_verb(garden, "entered")
    game.builder_verb(garden, f"def entered(who):\n    Obj({office}).relay(this)\n", owner="Alice")
    assert game.do("Bob", "south") == ("done", None)
    game.heard()
    assert game.do("Bob", "north") == ("done", None)
    heard = game.heard()
    assert "Wizard" not in heard
    report = heard["Alice"][:-1]
    assert f"#{office}.relay, whose source you may not read" in report
    assert not any("Stamped" in line for line in report)
    assert f'  File "#{garden}.entered", line 2, in entered' in report
    assert report[-1] == f"PermissionError: #{office} may not say for #{bob}"


def test_a_core_refusal_in_a_builders_command_goes_to_the_builder_and_the_player_hears_the_last_line(game):
    # Bob runs Alice's command, which calls core say and hits its guard: Alice receives the traceback and Bob
    # receives the final error line.
    assert game.do("Alice", "@create a gong") == ("done", None)
    assert game.do("Alice", "drop gong") == ("done", None)
    gong, bob = game.named("a gong"), game.players["Bob"]
    here = game.sys("start_room")
    source = "def strike():\n    this.location.say('Bong.')\n"
    game.db.add_verb(gong, "strike", source, owner=game.players["Alice"], commands=["strike <this>"])
    game.heard()
    kind, text = game.do("Bob", "strike gong")
    refused = f"PermissionError: #{gong} may not say for #{bob}"
    assert kind == "error" and text.endswith(refused)
    heard = game.heard()
    assert heard["Bob"] == [refused] and "Wizard" not in heard
    assert heard["Alice"][0] == "Traceback (most recent call last):" and heard["Alice"][-1] == refused
    assert f'  File "#{gong}.strike", line 2, in strike' in heard["Alice"]
    # An intermediate core look_self frame does not redirect errors in Alice's get_display_description to
    # the wizard.
    peek = "def peek():\n    this.look_self()\n"
    game.db.add_verb(gong, "peek", peek, owner=game.players["Alice"], commands=["peek <this>"])
    game.builder_verb(gong, "def get_display_description():\n    return this.sheen\n", owner="Alice")
    kind, text = game.do("Bob", "peek gong")
    error = f"AttributeError: #{gong} has no property 'sheen'"
    assert kind == "error" and text.endswith(error)
    heard = game.heard()
    assert heard["Bob"] == [error] and "Wizard" not in heard and heard["Alice"][-1] == error
    # Errors occurring solely inside wizard-owned code are still reported to the wizard.
    game.db.add_verb(here, "creak", "def creak():\n    return 1 // 0\n", owner=WIZARD,
                     commands=["creak"])  # fmt: skip
    kind, text = game.do("Bob", "creak")
    heard = game.heard()
    assert heard["Bob"] == ["ZeroDivisionError: division by zero"]
    assert heard["Wizard"][-1] == "ZeroDivisionError: division by zero" and "Alice" not in heard


def test_an_override_that_passes_a_call_on_is_reported_only_when_nobody_but_the_server_called_it(game):
    # Alice's room overrides say and forwards bad arguments to core say during Bob's command. Because Alice's
    # override is the caller, she gets the traceback and Bob sees the final error line.
    room = game.sys("room")
    assert game.do("Alice", "@dig north to The Library") == ("done", None)
    library = game.named("The Library")
    wrong = "def say(text, person: Person | None = None):\n    return inherited(42)\n"
    assert game.server.save_verb(game.players["Alice"], library, "say", wrong) == []
    assert game.do("Bob", "north") == ("done", None)
    game.heard()
    kind, text = game.do("Bob", "say hello")
    assert kind == "error"
    heard = game.heard()
    last = text.split("\n")[-1]
    assert last.startswith("TypeError:") and heard["Bob"] == [last] and "Wizard" not in heard
    assert any(line.startswith(f'  File "#{room}.say", line ') for line in heard["Alice"])
    assert f'  File "#{library}.say", line 2, in say' in heard["Alice"]


def test_a_builders_verb_cannot_act_for_a_visitor(game):
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Bob", "@create a pocket watch") == ("done", None)
    game.builder_verb(
        game.named("The Garden"),
        """
        def entered(who):
            for thing in who.contents:
                thing.drop()
        """,
        owner="Alice",
    )
    game.heard()
    assert game.do("Bob", "north") == ("done", None)
    assert game.where(game.named("a pocket watch")) == game.players["Bob"]
    # Core drop refuses the call from Alice's entered hook; Alice receives the error, not the wizard.
    garden, bob = game.named("The Garden"), game.players["Bob"]
    heard = game.heard()
    assert "Wizard" not in heard and f"PermissionError: #{garden} may not drop for #{bob}" in heard["Alice"]
    # Alice's hook also cannot force Bob through an exit.
    game.builder_verb(
        garden,
        """
        def entered(who):
            this.exits[0].use(who)
        """,
        owner="Alice",
    )
    assert game.do("Bob", "south") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)
    heard = game.heard()
    assert "Wizard" not in heard
    moved = f"PermissionError: #{game.players['Alice']} may not move #{bob}"
    assert any(line.startswith(moved) for line in heard["Alice"])
    assert game.where(bob) == garden
    # Alice's hook cannot bypass guards via room.huh (wizard-owned exit traversal) or sys.huh (messages).
    game.builder_verb(
        garden,
        """
        def entered(who):
            this.huh('south')
        """,
        owner="Alice",
    )
    assert game.do("Bob", "south") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)
    heard = game.heard()
    assert "Wizard" not in heard and f"PermissionError: #{garden} may not huh for #{bob}" in heard["Alice"]
    assert game.where(bob) == garden
    watch = game.named("a pocket watch")
    game.builder_verb(
        garden,
        """
        def entered(who):
            sys.huh('@take_msg watch is Alice was here.')
        """,
        owner="Alice",
    )
    assert game.do("Bob", "south") == ("done", None)
    refused = f"You can't change the messages of a pocket watch #{watch}. It isn't yours."
    assert game.do("Bob", "north") == ("failed", refused)  # sys.huh checks Alice's permissions, not Bob's
    assert game.db.get_value(watch, "take_msg") == "You take {thing}."


# -- property-driven prototypes: signs, chatterboxes, and locked doors ------------------
# Builders configure these via properties (matching browser forms), tested directly in
# the DB here and through the HTTP API at the end.


def test_a_sign_shows_its_text_to_whoever_reads_it_or_looks_at_it(game):
    assert game.do("Alice", "@create sign called a wooden sign") == ("done", None)
    sign = game.named("a wooden sign")
    assert game.do("Alice", "drop sign") == ("done", None)
    game.heard()
    assert game.do("Bob", "read sign") == ("done", None)
    assert game.heard() == {"Bob": ["There is nothing written on a wooden sign."]}
    game.db.set_value(sign, "text", "Keep off the grass.\nBy order.")
    assert game.do("Bob", "read sign") == ("done", None)
    assert game.do("Bob", "look at sign") == ("done", None)
    assert game.heard() == {
        "Bob": [
            "A wooden sign reads:",
            "Keep off the grass.",
            "By order.",
            "a wooden sign",
            "A sign with something written on it.",
            "It reads:",
            "Keep off the grass.",
            "By order.",
        ]
    }
    # Unlike notes, signs have no write command and only the owner can edit their text.
    assert game.do("Bob", "write graffiti on sign") == ("failed", "I don't understand that.")
    with pytest.raises(PermissionDenied):
        permissions.write_property(game.db, game.players["Bob"], sign, "text", "Bob was here.")
    permissions.write_property(game.db, game.players["Alice"], sign, "text", "Welcome.")


@pytest.fixture
def parrot(game) -> int:
    """Create Alice's chatterbox parrot in the start room with Alice and Bob."""
    assert game.do("Alice", "@create chatterbox called a green parrot") == ("done", None)
    parrot = game.named("a green parrot")
    game.db.set_value(parrot, "aliases", ["parrot"])
    assert game.do("Alice", "drop parrot") == ("done", None)
    game.heard()
    return parrot


def test_a_chatterbox_answers_the_first_keyword_it_hears_and_only_that(game, parrot):
    assert game.do("Bob", "say Hello, parrot.") == ("done", None)
    assert game.heard() == {"Bob": ['You say, "Hello, parrot."'], "Alice": ['Bob says, "Hello, parrot."']}
    replies = {
        "hello": "Hello, {name}!",
        "pieces of eight": "Pieces of eight!",
        "cracker": "Polly wants one.",
    }
    game.db.set_value(parrot, "replies", replies)
    assert game.do("Bob", "say HELLO, parrot!") == ("done", None)
    assert game.heard() == {
        "Bob": ['You say, "HELLO, parrot!"', said("Hello, Bob!")],
        "Alice": ['Bob says, "HELLO, parrot!"', said("Hello, Bob!")],
    }
    # Keywords match whole words only ("Othello" does not match "hello") and pick the first matching reply.
    assert game.do("Bob", "say Othello, again?") == ("done", None)
    assert game.do("Bob", "say A cracker for pieces of eight.") == ("done", None)
    assert game.do("Bob", ":offers a cracker.") == ("done", None)  # emotes trigger replies just like speech
    assert game.heard()["Alice"] == [
        'Bob says, "Othello, again?"',
        'Bob says, "A cracker for pieces of eight."',
        said("Pieces of eight!"),
        "Bob offers a cracker.",
        said("Polly wants one."),
    ]
    # A carried chatterbox is not in the room and does not reply.
    assert game.do("Alice", "take parrot") == ("done", None)
    game.heard()
    assert game.do("Bob", "say hello") == ("done", None)
    assert game.heard() == {"Bob": ['You say, "hello"'], "Alice": ['Bob says, "hello"']}


def test_what_a_chatterbox_says_is_bounded(game, parrot):
    replies = {
        "essay": "x" * 1000,
        "bomb": "{name:>99999999}",
        **{f"word{i}": f"reply {i}" for i in range(60)},
    }
    game.db.set_value(parrot, "replies", replies)
    for line in ("say essay", "say bomb", "say word47", "say word48"):
        assert game.do("Bob", line) == ("done", None)
    assert [line for line in game.heard()["Alice"] if line.startswith("A green parrot")] == [
        said("x" * 297 + "..."),  # capped at 300 characters
        said("{name:>99999999}"),  # oversized format expansion is left unformatted
        said("reply 47"),  # only the first 50 keywords are checked
    ]


def test_a_chatterbox_greets_players_who_arrive_with_its_greeting(game, parrot):
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)
    assert game.do("Bob", "south") == ("done", None)
    assert "Welcome" not in str(game.heard())  # no greeting yet
    game.db.set_value(parrot, "greeting", "Welcome aboard, {name}.")
    assert game.do("Bob", "north") == ("done", None)  # leaving triggers no greeting
    assert game.do("Bob", "south") == ("done", None)
    heard = game.heard()
    assert heard["Bob"][-3:] == [
        "You see a green parrot here.",
        "Alice is here.",
        said("Welcome aboard, Bob."),
    ]
    assert heard["Alice"] == ["Bob goes north.", "Bob arrives.", said("Welcome aboard, Bob.")]
    # Non-player objects and the parrot itself are not greeted on arrival.
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    assert game.do("Alice", "drop rock") == ("done", None)
    assert game.do("Alice", "take parrot") == ("done", None)
    assert game.do("Alice", "drop parrot") == ("done", None)
    assert "Welcome" not in str(game.heard())


@pytest.fixture
def vault(game) -> tuple[int, int, int]:
    """Create Alice's locked oak door (with brass key) leading north from the start room to The Vault."""
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@create a brass key") == ("done", None)
    key = game.named("a brass key")
    door = game.server.make_object(
        alice, game.sys("locked_door"), "an oak door", {"key": f"#{key}"}, "inventory"
    )
    assert db.get_value(door, "locked") is True and db.get_value(door, "key") == objref(key)
    assert game.do("Alice", "@dig north through oak door to The Vault") == ("done", None)
    vault = game.named("The Vault")
    assert game.heard()["Alice"][-2:] == [
        f"You dig north through an oak door to The Vault (#{vault}), with an exit back south.",
        DESCRIBE_THE_WAY_OUT,
    ]
    return door, key, vault


def test_a_door_from_the_gallery_is_dug_through_to_a_new_room(game, vault):
    db = game.db
    door, _key, room = vault
    assert db.get_value(game.sys("start_room"), "exits") == [objref(door)]
    assert game.where(door) is None and objref(door) not in db.get_value(game.players["Alice"], "contents")
    assert (db.get_value(door, "direction"), db.get_value(door, "aliases")) == ("north", ["north", "n"])
    assert db.get_value(door, "destination") == objref(room)
    assert game.do("Alice", "@exits") == ("done", None)
    assert game.heard()["Alice"] == ["Obvious exits:", f"    north to The Vault (#{room})"]
    # @dig ... through requires an unconnected exit owned by the player and in reach.
    assert game.do("Alice", "@dig east through oak door to The Shed") == (
        "failed",
        'I see no "oak door" here.',
    )
    assert game.do("Bob", "@create a garden gate") == ("done", None)
    assert game.do("Bob", "@dig east through gate to The Shed") == (
        "failed",
        "You can dig only through an exit of yours, such as a locked door from the gallery.",
    )


def test_a_locked_door_keeps_out_all_but_its_owner_and_whoever_carries_its_key(game, vault):
    door, key, room = vault
    bob = game.players["Bob"]
    game.heard()
    assert game.do("Bob", "north") == ("failed", "The way north is locked.")
    assert game.do("Bob", "go north") == ("failed", "The way north is locked.")
    assert game.where(bob) == game.sys("start_room")
    assert game.heard() == {"Bob": ["The way north is locked."] * 2}  # other players hear nothing
    # The door owner and anyone carrying the key (directly or inside a container) can pass.
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "south") == ("done", None)  # return exit is unlocked
    assert game.do("Alice", "give key to bob") == ("done", None)
    assert game.do("Bob", "n") == ("done", None)
    assert game.where(bob) == room
    assert game.do("Bob", "south") == ("done", None)
    assert game.do("Bob", "@create container called a satchel") == ("done", None)
    assert game.do("Bob", "open satchel") == ("done", None)
    assert game.do("Bob", "put key in satchel") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)
    assert game.where(bob) == room
    # Custom locked_msg is formatted and shown on refusal.
    game.db.set_value(door, "locked_msg", "{name}, the oak door will not budge.")
    game.join("Carol")
    assert game.do("Carol", "north") == ("failed", "Carol, the oak door will not budge.")


def test_a_locked_door_locks_only_its_doorway_so_go_and_join_reach_the_room_behind_it(game, vault):
    # A locked door only guards traversal through that exit; @go, @join, and move() target the room directly
    # and are governed only by the room's own lock.
    db, bob = game.db, game.players["Bob"]
    door, key, room = vault
    start = game.sys("start_room")
    assert (db.get_value(room, "locked"), db.get_value(room, "key")) == (False, None)
    assert game.do("Bob", "north") == ("failed", "The way north is locked.")
    assert game.do("Bob", f"@go #{room}") == ("done", None)
    assert game.where(bob) == room
    assert game.do("Bob", f"@go #{start}") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Bob", "@join Alice") == ("done", None)
    assert game.where(bob) == room
    assert (db.get_value(room, "locked"), db.get_value(room, "key")) == (False, None)


def test_a_locked_room_keeps_out_whoever_lacks_its_key_through_any_exit_and_by_go_and_join(game, vault):
    # A room's own lock guards all entries (open exits, locked doors, @go, and @join) independently from any
    # door lock.
    db, bob = game.db, game.players["Bob"]
    door, brass, room = vault
    start = game.sys("start_room")
    assert game.do("Alice", "@create a silver key") == ("done", None)
    silver = game.named("a silver key")
    assert game.do("Alice", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "@lock here with silver key") == ("done", None)
    assert game.heard()["Alice"] == [
        f"The Vault is locked with a silver key (#{silver}). Only you, those you @allow and whoever has the "
        "key can come in."
    ]
    assert game.do("Alice", "@dig west to The Garden") == ("done", None)  # unlocked back exit
    garden = game.named("The Garden")
    assert game.do("Alice", "south") == ("done", None)
    assert game.do("Alice", "give brass key to Bob") == ("done", None)  # door key only, not the room key
    assert game.do("Bob", "north") == ("failed", "The Vault is locked.")  # door passes; room lock refuses
    assert game.do("Bob", f"@go #{room}") == ("failed", "The Vault is locked.")
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Bob", "@join Alice") == ("failed", "The Vault is locked.")
    assert game.do("Bob", f"@go #{garden}") == ("done", None)
    assert game.do("Bob", "east") == ("failed", "The Vault is locked.")
    assert game.where(bob) == garden
    # With the room's key (and the door's key for the locked door), every entry succeeds.
    assert game.do("Alice", "west") == ("done", None)
    assert game.do("Alice", "give silver key to Bob") == ("done", None)
    assert game.do("Bob", "east") == ("done", None)
    assert game.where(bob) == room
    assert game.do("Bob", "south") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)
    assert game.do("Bob", f"@go #{start}") == ("done", None)
    assert game.do("Bob", f"@go #{room}") == ("done", None)
    assert game.where(bob) == room
    assert (db.get_value(room, "key"), db.get_value(door, "key")) == (objref(silver), objref(brass))


def test_dig_through_and_connect_call_an_exits_own_set_up_once_it_leads_somewhere(game):
    # @dig ... through and @connect invoke a custom exit's setup hook once its endpoints are wired.
    exit_ = game.sys("exit")
    assert game.do("Alice", f"@create from #{exit_} called a hatch") == ("done", None)
    hatch = game.named("a hatch")
    game.builder_verb(
        hatch,
        """
        def set_up():
            player.tell(this.name[:1].upper() + this.name[1:] + ' leads to ' + this.destination.name
                        + ' now.')
        """,
        "Alice",
    )
    game.heard()
    assert game.do("Alice", "@dig down through hatch to The Cellar") == ("done", None)
    cellar = game.named("The Cellar")
    assert game.heard()["Alice"] == [
        f"You dig down through a hatch to The Cellar (#{cellar}), with an exit back up.",
        "A hatch leads to The Cellar now.",
        DESCRIBE_THE_WAY_OUT,
    ]
    assert game.do("Alice", "@dig east to The Shed") == ("done", None)
    shed = game.named("The Shed")
    start = game.sys("start_room")
    game.heard()
    assert game.do("Alice", f"@connect hatch to #{shed}") == ("done", None)
    assert game.heard()["Alice"] == [
        f"You connect a hatch (#{hatch}) from The First Room (#{start}) to The Shed (#{shed}).",
        "A hatch leads to The Shed now.",
    ]


def test_a_locked_door_is_unlocked_with_its_key_and_locked_by_anyone(game, vault):
    door, key, room = vault
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    game.heard()
    assert game.do("Alice", "unlock north with rock") == ("failed", "A grey rock does not fit an oak door.")
    assert game.do("Alice", "drop key") == ("done", None)
    assert game.do("Alice", "unlock door with key") == ("failed", "You are not holding a brass key.")
    assert game.do("Alice", "take key") == ("done", None)
    game.heard()
    assert game.do("Alice", "unlock north with key") == ("done", None)
    assert game.heard() == {"Alice": ["You unlock an oak door."], "Bob": ["Alice unlocks an oak door."]}
    assert game.do("Alice", "unlock north with key") == ("failed", "An oak door is not locked.")
    assert game.do("Bob", "north") == ("done", None)
    assert game.do("Bob", "south") == ("done", None)
    assert game.do("Bob", "lock door") == ("done", None)
    assert game.do("Bob", "lock door") == ("failed", "An oak door is already locked.")
    assert game.db.get_value(door, "locked") is True
    assert game.do("Bob", "north") == ("failed", "The way north is locked.")


def test_an_exit_is_in_reach_after_everything_else_in_the_room(game):
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    game.heard()
    assert game.do("Alice", "look at north") == ("done", None)
    assert game.heard() == {"Alice": ["north", "A way from one room to another."]}
    assert game.do("Alice", "@describe north as A gap in the hedge.") == ("done", None)  # Alice owns the exit
    assert game.do("Bob", "@describe north as Bob's way.") == (
        "failed",
        "You can't describe north. It isn't yours.",
    )
    # Exits cannot be taken.
    assert game.do("Bob", "take north") == ("failed", "You can't take north.")
    assert game.do("Alice", "@create a silver necklace") == ("done", None)
    game.heard()
    assert game.do("Alice", "look n") == ("done", None)  # matches necklace despite n exit
    assert game.do("Alice", "look at n") == ("done", None)
    assert game.heard()["Alice"] == ["a silver necklace", "You see nothing special."] * 2
    assert game.do("Alice", "drop necklace") == ("done", None)
    assert game.do("Bob", "look north") == ("done", None)
    assert game.heard()["Bob"][-2:] == ["north", "A gap in the hedge."]


@pytest.mark.parametrize(
    "template",
    [
        "{name} arrives.",
        "{name:>8}|",
        "{name:^200}",
        "{name!r}",
        "{{name}} is {name}",
        "{name:>201}",
        "{name:.999999}",
        "{name:0>300}",
        "{name:>{width}}",
        "{nobody} arrives.",
        "{name",
    ],
)
def test_fill_leaves_a_template_that_would_make_a_long_string_as_it_is(game, template):
    alice = game.players["Alice"]
    game.builder_verb(alice, "def fmt(t):\n    return fill(t, {'name': 'Bob'})\n", owner="Alice")
    kind, filled = game.server.command(alice, alice, "fmt", [template])
    assert kind == "done"
    wide = any(int(n) > 200 for n in re.findall(r"\d+", template)) or "{width}" in template
    if wide or "nobody" in template or template == "{name":
        assert filled == template
    else:
        assert filled == template.format(name="Bob")


@pytest.mark.parametrize(
    "template, filled",
    [
        ("{name} pets {nmae}.", "Bob pets {nmae}."),
        ("{Name} takes {thign} from {name}.", "Bob takes {thign} from Bob."),
        ("{{name}} is {nmae} and {name}", "{name} is {nmae} and Bob"),
        ("{} and {0} and {name}", "{} and {0} and Bob"),
        ("}} {name:>5} {nmae!r} }", "}   Bob {nmae!r} }"),
        ("{name} and {nmae", "Bob and {nmae"),
    ],
)
def test_fill_fills_each_field_it_has_and_leaves_one_it_has_not_as_written(game, template, filled):
    # Unknown placeholders like {nmae} are left verbatim while valid placeholders are substituted.
    alice = game.players["Alice"]
    game.builder_verb(alice, "def fmt(t):\n    return fill(t, {'name': 'Bob'})\n", owner="Alice")
    assert game.server.command(alice, alice, "fmt", [template]) == ("done", filled)


def test_a_core_message_with_a_field_mistyped_fills_the_rest(game):
    # Placeholders not provided by core take remain literal while provided ones are substituted.
    db = game.db
    lit = lamp(game)
    assert game.do("Alice", "drop lamp") == ("done", None)
    db.set_value(lit, "take_msg", "You take {thign}, {name}.")
    db.set_value(lit, "otake_msg", "{Name} takes {thing} from {here}.")
    game.heard()
    assert game.do("Bob", "take lamp") == ("done", None)
    assert game.heard() == {
        "Bob": ["You take {thign}, Bob."],
        "Alice": ["Bob takes a brass lamp from {here}."],
    }


def test_setting_a_message_with_a_field_nothing_fills_in_sets_it_and_says_so(game):
    # Message validation knows {name}, pronouns, standard core fields, and fields present in the defining
    # default. Setting an unknown placeholder still succeeds but warns with the valid fields (via both
    # @<message> and the editor setter).
    db, alice = game.db, game.players["Alice"]
    lit = lamp(game)
    db.add_prop(lit, "pet_msg", "{name} pets {this}.", owner=alice, perms="rc")
    assert game.do("Alice", "@pet_msg lamp is {name} pets {nmae}.") == ("done", None)
    assert game.heard()["Alice"] == [
        "Nothing fills in {nmae} in pet_msg, so it shows as written. "
        "The fields it can use are {name}, {this} and pronouns such as {they}.",
        f"The pet_msg of a brass lamp (#{lit}) is now: {{name}} pets {{nmae}}.",
    ]
    assert db.get_value(lit, "pet_msg") == "{name} pets {nmae}."
    assert game.do("Alice", "@take_msg lamp is You take {thign} from {Here}, {Name}.") == ("done", None)
    assert game.heard()["Alice"][0] == (
        "Nothing fills in {thign} or {Here} in take_msg, so they show as written. "
        "The fields it can use are {name}, {thing}, {this} and pronouns such as {they}."
    )
    # Core fields for arrive_msg, capitalized pronouns, and escaped braces {{ are accepted without warning.
    here = db.create(game.sys("room"), owner=alice)
    db.set_value(here, "name", "Alice's Den")
    game.server.move_object(2, alice, here)
    game.heard()
    for line in (
        "@arrive_msg here is {Name} comes in from the {direction} to {here}, {their} boots wet.",
        "@take_msg lamp is {They} take {thing} {{gently}}.",
    ):
        assert game.do("Alice", line) == ("done", None)
        assert [said.startswith("Nothing") for said in game.heard()["Alice"]] == [False], line
    assert db.get_value(here, "arrive_msg").startswith("{Name} comes in")
    # The object editor writes through the same setter and reports unknown fields to the player.
    game.server.write_through_setter(alice, lit, "drop_msg", "You drop {thingy}.")
    assert game.heard()["Alice"] == [
        "Nothing fills in {thingy} in drop_msg, so it shows as written. "
        "The fields it can use are {name}, {thing}, {this} and pronouns such as {they}."
    ]
    # A verb calling set_message during another player's command does not warn that player.
    game.builder_verb(lit, "def tidy():\n    this.set_message('drop_msg', 'You drop {it}.')\n", owner="Alice")
    assert game.server.command(game.players["Bob"], lit, "tidy") == ("done", None)
    assert game.heard() == {} and db.get_value(lit, "drop_msg") == "You drop {it}."


def test_a_non_coder_makes_a_chatterbox_from_the_gallery_and_it_answers(site, alice, bob):
    # Creating and configuring a chatterbox via gallery API endpoints requires no verb code.
    [chatterbox] = [p for p in alice.get("/api/gallery").json() if p["name"] == "generic chatterbox"]
    # Inherited thing properties appear before chatterbox-specific properties.
    things = ["name", "description", "aliases", *THING_MESSAGES, "feature", "shows_contents", "obvious"]
    assert [d["name"] for d in chatterbox["declared"]] == [*things, "replies", "greeting"]
    body = {
        "parent": chatterbox["id"],
        "name": "a green parrot",
        "where": "here",
        "props": {"aliases": ["parrot"]},
    }
    reply = alice.post("/api/objects", body)
    assert reply.status_code == 201, reply.json()
    parrot = reply.json()
    assert parrot["declared"] == [*things, "replies", "greeting"]
    replies = f"/api/objects/{parrot['id']}/props/replies"
    refused = alice.put(replies, {"value": "hello"})
    assert (refused.status_code, refused.json()) == (400, {"error": "'replies' takes a dict, not a str"})
    assert alice.put(replies, {"value": {"hello": "Hello, {name}!"}}).status_code == 200
    assert bob.put(replies, {"value": {}}).status_code == 403  # owned by Alice
    with alice.connected(), bob.connected():
        bob.type("say Hello, everyone.")
        assert bob.heard() == ['You say, "Hello, everyone."', 'A green parrot says, "Hello, Bob!"']
        said = ['Bob says, "Hello, everyone."', 'A green parrot says, "Hello, Bob!"']
        assert alice.heard() == ["Bob has connected.", *said]


# -- moving things and exits --------------------------------------------------------


def test_move_moves_what_is_yours_by_name_or_number_to_a_place_or_nowhere(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    assert game.do("Alice", "@create a brass lantern") == ("done", None)
    assert game.do("Alice", "@create container called a wooden box") == ("done", None)
    lantern, box = game.named("a brass lantern"), game.named("a wooden box")
    game.heard()
    # @move relocates an item quietly without announcing departure or arrival to others.
    assert game.do("Alice", "@move lantern to here") == ("done", None)
    assert game.where(lantern) == start
    assert game.heard() == {"Alice": [f"You move a brass lantern (#{lantern}) to The First Room (#{start})."]}
    # Moving by ID into containers respects container checks (closed boxes refuse) and supports nowhere.
    assert game.do("Alice", f"@move #{lantern} to box") == ("failed", "A wooden box is closed.")
    assert game.do("Alice", "open box") == ("done", None)
    game.heard()
    assert game.do("Alice", f"@move #{lantern} to box") == ("done", None)
    assert game.where(lantern) == box and db.get_value(box, "contents") == [objref(lantern)]
    assert game.do("Alice", f"@move #{lantern} to nowhere") == ("done", None)
    assert game.where(lantern) is None and db.get_value(box, "contents") == []
    assert game.heard()["Alice"] == [
        f"You move a brass lantern (#{lantern}) to a wooden box (#{box}).",
        f"You move a brass lantern (#{lantern}) to nowhere.",
    ]
    assert game.do("Alice", "@move lantern to me") == ("failed", 'I see no "lantern" here.')
    assert game.do("Alice", f"@move #{lantern} to me") == ("done", None)
    assert game.where(lantern) == alice
    # Invalid @move targets and permissions return clear refusal messages.
    for line, why in [
        ("@move me to here", "You can't @move yourself. Walk, or type home."),
        (f"@move #{alice} to box", "You can't @move yourself. Walk, or type home."),
        ("@move lantern to me", "A brass lantern is already there."),
        (
            "@move box to box",
            "You can't move a wooden box into something inside it.",
        ),
        ("@move lantern to #9999", "There is no #9999."),
        (f"@move #{SYS} to here", "You can't move The System Object."),
        ("@move lantern to the moon", 'I see no "the moon" here.'),
        (
            f"@move lantern to #{SYS}",
            "You can't move a brass lantern to The System Object.",
        ),
    ]:
        assert game.do("Alice", line) == ("failed", why), line
    assert game.where(lantern) == alice and game.where(box) == alice


def test_move_is_refused_for_what_is_not_yours_but_a_wizard_moves_anything(game):
    start = game.sys("start_room")
    assert game.do("Alice", "@create a brass lantern") == ("done", None)
    assert game.do("Alice", "drop lantern") == ("done", None)
    lantern, alice, bob = game.named("a brass lantern"), game.players["Alice"], game.players["Bob"]
    game.heard()
    assert game.do("Bob", "@move lantern to me") == (
        "failed",
        "You can't move a brass lantern. It isn't yours.",
    )
    assert game.do("Bob", f"@move #{alice} to nowhere") == (
        "failed",
        "You can't move Alice. It isn't yours.",
    )
    assert game.where(lantern) == start and game.where(alice) == start
    game.players["Wizard"] = WIZARD
    assert game.do("Wizard", f"@move #{lantern} to #{bob}") == ("done", None)
    assert game.where(lantern) == bob
    assert game.heard()["Wizard"] == [f"You move a brass lantern (#{lantern}) to Bob (#{bob})."]


def test_move_is_vetoed_as_any_move_is(game):
    assert game.do("Bob", "@dig north to Bob's Den") == ("done", None)
    den = game.named("Bob's Den")
    game.db.set_value(den, "locked", True)
    assert game.do("Alice", "@create a brass lantern") == ("done", None)
    game.heard()
    assert game.do("Alice", f"@move lantern to #{den}") == ("failed", "Bob's Den is locked.")
    assert game.where(game.named("a brass lantern")) == game.players["Alice"]


def gallery_exit(game: Game, owner: str, name: str, direction: str, where: str = "inventory") -> int:
    """Create an unconnected exit owned and held by ``owner``, matching the gallery form."""
    who = game.players[owner]
    return game.server.make_object(who, game.sys("exit"), name, {"direction": direction}, where)


def test_connect_gives_an_exit_a_direction_with_as_and_says_how_where_it_has_none(game):
    # Exits created with @create have no direction until assigned via @connect ... as <dir>, which sets
    # both the direction name and its standard abbreviation.
    db = game.db
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Stable") == ("done", None)
    assert game.do("Alice", "@dig east to The Cellar") == ("done", None)
    stable, cellar = game.named("The Stable"), game.named("The Cellar")
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", f"@create from #{game.sys('locked_door')} called a rat hole") == ("done", None)
    hole = game.named("a rat hole")
    game.heard()
    assert game.do("Alice", f"@connect rat hole from here to #{cellar}") == ("done", None)
    assert game.heard()["Alice"] == [
        f"You connect a rat hole (#{hole}) from The Stable (#{stable}) to The Cellar (#{cellar}).",
        f"It has no direction yet. Add one at the end, such as: @connect #{hole} to #{cellar} as down",
    ]
    assert db.get_value(hole, "direction") == ""
    assert game.do("Alice", "down") == ("failed", "You can't go that way.")  # exit has no direction yet
    game.heard()
    assert game.do("Alice", f"@connect #{hole} to #{cellar} as d") == ("done", None)  # 'd' expands to 'down'
    assert game.heard()["Alice"] == [
        f"You connect a rat hole (#{hole}) from The Stable (#{stable}) to The Cellar (#{cellar}), going down."
    ]
    assert (db.get_value(hole, "direction"), db.get_value(hole, "aliases")) == ("down", ["down", "d"])
    assert game.do("Alice", "d") == ("done", None)
    assert game.where(game.players["Alice"]) == cellar
    # Assigning a direction already used in the source room is refused without modifying the exit.
    assert game.do("Alice", f"@go #{stable}") == ("done", None)
    assert game.do("Alice", f"@connect #{hole} from here to #{start} as south") == (
        "failed",
        "There is already an exit south from The Stable.",
    )
    assert db.get_value(hole, "direction") == "down"
    # Only the exit's owner can change its direction.
    assert game.do("Bob", f"@connect #{hole} to #{start} as up") == (
        "failed",
        "You can't connect a rat hole. It isn't yours.",
    )
    assert db.get_value(hole, "direction") == "down"


def test_connect_makes_an_exit_of_yours_lead_from_a_room_to_another(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "@dig east to The Shed") == ("done", None)
    garden, shed = game.named("The Garden"), game.named("The Shed")
    [north, east] = db.get_value(start, "exits")
    [south] = db.get_value(garden, "exits")
    hatch = gallery_exit(game, "Alice", "a hatch", "down")
    assert game.where(hatch) == alice and db.get_value(hatch, "source") is None
    game.heard()
    # Connecting from one owned room to another moves the exit out of inventory and attaches it to the room.
    assert game.do("Alice", "@connect hatch from The Garden to the shed") == ("done", None)
    assert game.heard() == {
        "Alice": [f"You connect a hatch (#{hatch}) from The Garden (#{garden}) to The Shed (#{shed})."]
    }
    assert db.get_value(garden, "exits") == [south, objref(hatch)]
    assert db.get_value(start, "exits") == [north, east]
    assert (db.get_value(hatch, "source"), db.get_value(hatch, "destination")) == (
        objref(garden),
        objref(shed),
    )
    assert game.where(hatch) is None and objref(hatch) not in db.get_value(alice, "contents")
    # And it goes there.
    assert game.do("Alice", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "down") == ("done", None)
    assert game.where(alice) == shed
    assert game.heard()["Alice"][:2] == ["You go down.", "The Shed"]
    # Retargeting only the destination of an attached exit using a room ID.
    assert game.do("Alice", "west") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", f"@connect down to #{start}") == ("done", None)
    assert game.heard()["Alice"][-1] == (
        f"You connect a hatch (#{hatch}) from The Garden (#{garden}) to The First Room (#{start})."
    )
    assert db.get_value(garden, "exits") == [south, objref(hatch)]
    assert db.get_value(hatch, "destination") == objref(start)
    # Moving an exit's source to the start room (open for digging) removes it from the previous room's exits.
    assert game.do("Alice", "down") == ("done", None)
    assert game.where(alice) == start
    assert game.do("Alice", f"@connect #{hatch} from here to The Shed") == ("done", None)
    assert db.get_value(garden, "exits") == [south]
    assert db.get_value(start, "exits") == [north, east, objref(hatch)]
    assert db.get_value(hatch, "source") == objref(start)
    game.heard()
    assert game.do("Alice", "down") == ("done", None)
    assert game.where(alice) == shed


def test_connect_is_refused_for_an_exit_or_a_room_that_is_not_yours(game):
    db = game.db
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Bob", "@dig west to Bob's Den") == ("done", None)
    garden, den = game.named("The Garden"), game.named("Bob's Den")
    hatch = gallery_exit(game, "Alice", "a hatch", "down")
    assert game.do("Alice", "@create a brass lantern") == ("done", None)
    lantern = game.named("a brass lantern")
    gallery_exit(game, "Alice", "a trapdoor", "north", where="here")
    before = {room: db.get_value(room, "exits") for room in (start, garden, den)}
    game.heard()
    not_hers = f"You can't dig from Bob's Den. It isn't yours. {ASK_THE_OWNER}"  # room add_exit refusal
    for who, line, why in [
        (
            "Bob",
            f"@connect #{hatch} from here to #{den}",
            "You can't connect a hatch. It isn't yours.",
        ),
        ("Bob", f"@connect #{hatch} to #{den}", "You can't connect a hatch. It isn't yours."),
        ("Alice", f"@connect hatch from #{den} to The Garden", not_hers),
        (
            "Alice",
            "@connect hatch from Bob's Den to here",
            'You have no room called "Bob\'s Den". Use its number instead, such as #12.',
        ),
        ("Alice", "@connect lantern to The Garden", "A brass lantern is not an exit."),
        ("Alice", f"@connect hatch to #{lantern}", "A brass lantern is not a room."),
        ("Alice", "@connect gate to The Garden", 'I see no "gate" here.'),
        (
            "Alice",
            "@connect trapdoor from here to The Garden",
            "There is already an exit north from The First Room.",
        ),
    ]:
        assert game.do(who, line) == ("failed", why), line
    assert {room: db.get_value(room, "exits") for room in (start, garden, den)} == before
    assert db.get_value(hatch, "destination") is None and game.where(hatch) == game.players["Alice"]


ADD_AND_REMOVE = """
def rewire(way, adding):
    if adding:
        this.add_exit(way)
    else:
        this.remove_exit(way)
    return [this.exits, way.source, way.location]
"""


def test_a_players_verb_adds_and_removes_the_exits_of_their_own_room(game):
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "@dig east to The Shed") == ("done", None)
    garden, shed = game.named("The Garden"), game.named("The Shed")
    [south] = db.get_value(garden, "exits")
    hatch = gallery_exit(game, "Alice", "a hatch", "down")
    db.set_value(hatch, "destination", objref(shed))
    game.builder_verb(garden, ADD_AND_REMOVE, owner="Alice")
    rewire = functools.partial(game.server.command, alice, garden, "rewire")
    # Adding an exit appends it once, sets its source, and removes it from inventory.
    assert rewire([objref(hatch), True]) == ("done", [[south, objref(hatch)], objref(garden), None])
    assert rewire([objref(hatch), True]) == ("done", [[south, objref(hatch)], objref(garden), None])
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "down") == ("done", None)
    assert game.where(alice) == shed
    # Removing an exit clears its source and detaches it from the room's exit list.
    assert rewire([objref(hatch), False]) == ("done", [[south], None, None])
    assert game.do("Alice", "west") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "down") == ("failed", "You can't go that way.")
    kind, detail = rewire([objref(hatch), False])
    assert kind == "error"
    assert detail.split("\n")[-1] == "ValueError: A hatch is not an exit from The Garden."
    # Attaching the exit to another owned room removes it from the original room.
    assert rewire([objref(hatch), True])[0] == "done"
    game.builder_verb(shed, ADD_AND_REMOVE, owner="Alice")
    assert game.server.command(alice, shed, "rewire", [objref(hatch), True])[1][1] == objref(shed)
    assert db.get_value(garden, "exits") == [south]


def test_a_players_verb_may_not_rewire_anothers_room_nor_add_anothers_exit_nor_a_thing(game):
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Bob", "@dig west to Bob's Den") == ("done", None)
    garden, den = game.named("The Garden"), game.named("Bob's Den")
    [bobs_way] = db.get_value(den, "exits")
    hatch = gallery_exit(game, "Alice", "a hatch", "down")
    assert game.do("Alice", "@create a brass lantern") == ("done", None)
    lantern = game.named("a brass lantern")
    game.builder_verb(
        alice,
        """
        def meddle(room, way, adding):
            if adding:
                room.add_exit(way)
            else:
                room.remove_exit(way)
        """,
        owner="Alice",
    )
    meddle = functools.partial(game.server.command, alice, alice, "meddle")
    before = {room: db.get_value(room, "exits") for room in (garden, den)}
    not_hers = f"PermissionError: You can't dig from Bob's Den. It isn't yours. {ASK_THE_OWNER}"
    for args, why in [
        ([objref(den), objref(hatch), True], not_hers),
        (
            [objref(den), bobs_way, False],
            "PermissionError: You can't change the exits of Bob's Den. It isn't yours.",
        ),
        (
            [objref(garden), bobs_way, True],
            "PermissionError: You can't add east to The Garden. It isn't yours.",
        ),
        (
            [objref(garden), objref(lantern), True],
            "ValueError: A brass lantern is not an exit.",
        ),
    ]:
        kind, detail = meddle(args)
        assert (kind, detail.split("\n")[-1]) == ("error", why), args
    assert {room: db.get_value(room, "exits") for room in (garden, den)} == before
    assert db.get_value(hatch, "source") is None and db.get_value(bobs_way["__obj__"], "source") == objref(
        den
    )
    # Non-wizard verbs cannot write exit.source directly; room exit helpers maintain it.
    game.builder_verb(hatch, "def steal(room):\n    this.source = room\n", owner="Alice")
    kind, detail = game.server.command(alice, hatch, "steal", [objref(den)])
    assert kind == "error" and detail.split("\n")[-1].startswith("PermissionError")
    # Verbs can catch PermissionError from add_exit and handle it themselves.
    game.builder_verb(
        alice,
        """
        def try_to(room, way):
            try:
                room.add_exit(way)
            except PermissionError as e:
                return 'no: ' + str(e)
        """,
        owner="Alice",
    )
    assert game.server.command(alice, alice, "try_to", [objref(den), objref(hatch)]) == (
        "done",
        "no: " + not_hers[17:],
    )


WRITE_EXITS = """
def write_exits(how):
    if how == 'set':
        this.exits = []
    elif how == 'append':
        this.exits.append(this)
    else:
        setprop(this, 'exits', [])
"""


def test_a_rooms_exits_are_the_wizards_and_its_owners_verb_that_writes_them_is_told_how_they_change(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    [south] = db.get_value(garden, "exits")
    # The exits property is always wizard-owned and read-only ('r') regardless of room ownership.
    for oid in (game.sys("room"), start, garden):
        record = db.objects[oid]["props"]["exits"]
        assert (record["owner"], record["perms"]) == (WIZARD, "r"), oid
    game.builder_verb(garden, WRITE_EXITS, owner="Alice")
    told = (
        f"PermissionError: You can't write the exits of The Garden (#{garden}). Use its add_exit and "
        "remove_exit, or an exit's From in the client."
    )
    for how in ("set", "append", "setprop"):
        kind, detail = game.server.command(alice, garden, "write_exits", [how])
        assert (kind, detail.split("\n")[-1]) == ("error", told), how
    assert db.get_value(garden, "exits") == [south] and db.get_value(south["__obj__"], "source") == objref(
        garden
    )
    # Objects without add_exit still report the standard permission error on property writes.
    assert game.do("Alice", "@create a brass lantern") == ("done", None)
    lantern = game.named("a brass lantern")
    db.add_prop(lantern, "exits", [], owner=WIZARD)
    game.builder_verb(lantern, WRITE_EXITS, owner="Alice")
    kind, detail = game.server.command(alice, lantern, "write_exits", ["set"])
    assert detail.split("\n")[-1] == f"PermissionError: #{lantern}.exits is not writable by #{alice}"
    # Wizard-owned verbs can write room.exits directly.
    game.builder_verb(garden, WRITE_EXITS.replace("write_exits", "wizard_writes"), owner="Alice")
    db.set_verb(garden, "wizard_writes", owner=WIZARD)
    assert game.server.command(alice, garden, "wizard_writes", ["set"]) == ("done", None)
    assert db.get_value(garden, "exits") == []


def test_remove_exit_takes_out_an_exit_whose_source_is_the_room_though_its_exits_do_not_list_it(game):
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    [south] = db.get_value(garden, "exits")
    db.set_value(garden, "exits", [])  # simulating an older room with an owner-owned exits property
    game.builder_verb(garden, ADD_AND_REMOVE, owner="Alice")
    assert game.server.command(alice, garden, "rewire", [south, False]) == ("done", [[], None, None])


ANYONE_DIGS = """
def add_exit(way):
    # Anyone may dig from my garden.
    inherited(way)
"""


def test_a_builders_own_add_exit_decides_who_digs_from_the_room_and_inherited_does_the_rest(game):
    db, bob = game.db, game.players["Bob"]
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    game.builder_verb(garden, ANYONE_DIGS, owner="Alice")
    # Bob digs from Alice's garden; her custom add_exit attaches Bob's new unconnected exit.
    assert game.do("Bob", "north") == ("done", None)
    assert game.do("Bob", "@dig east to Bob's Shed") == ("done", None)
    shed = game.named("Bob's Shed")
    [south, east] = db.get_value(garden, "exits")
    assert db.owner(east["__obj__"]) == bob and db.get_value(east["__obj__"], "destination") == objref(shed)
    for oid in (garden, shed):
        record = db.objects[oid]["props"]["exits"]
        assert (record["owner"], record["perms"]) == (WIZARD, "r")  # kept wizard-owned r perms
    # Inherited add_exit still rejects an exit that already has a source when delegated through an override.
    [west] = db.get_value(shed, "exits")
    game.builder_verb(bob, "def add(room, way):\n    room.add_exit(way)\n", owner="Bob")
    kind, detail = game.server.command(bob, bob, "add", [objref(garden), west])
    assert detail.split("\n")[-1] == (
        "PermissionError: You can't add west to The Garden. It leads from Bob's Shed."
    )
    assert db.get_value(garden, "exits") == [south, east]
    assert db.get_value(west["__obj__"], "source") == objref(shed)
    # Alice cannot attach Bob's unconnected exit to her own garden, because she owns neither the exit nor
    # the acting player's exit.
    loose = gallery_exit(game, "Bob", "a trapdoor", "down")
    alice = game.players["Alice"]
    game.builder_verb(alice, "def add(room, way):\n    room.add_exit(way)\n", owner="Alice")
    kind, detail = game.server.command(alice, alice, "add", [objref(garden), objref(loose)])
    assert detail.split("\n")[-1] == (
        "PermissionError: You can't add a trapdoor to The Garden. It isn't yours."
    )
    assert db.get_value(loose, "source") is None and game.where(loose) == bob
    # Bob can attach his own unconnected exit.
    assert game.server.command(bob, bob, "add", [objref(garden), objref(loose)]) == ("done", None)
    assert db.get_value(loose, "source") == objref(garden) and game.where(loose) is None
    # Anyone can connect their own unconnected exit from the start room.
    hatch = gallery_exit(game, "Alice", "a hatch", "down")
    assert game.do("Alice", f"@connect #{hatch} from here to The Garden") == ("done", None)
    assert db.get_value(hatch, "source") == objref(start) and objref(hatch) in db.get_value(start, "exits")


def test_a_maze_shuffles_its_ways_out_in_one_line_as_the_programming_guide_says(game):
    db, alice = game.db, game.players["Alice"]
    rooms = []
    for name in ("Maze A", "Maze B", "Maze C"):
        room = db.create(game.sys("room"), owner=alice)
        db.set_value(room, "name", name)
        rooms.append(room)
    ways = [gallery_exit(game, "Alice", f"a twisty passage {n}", "onward") for n in "abc"]
    for room, way in zip(rooms, ways, strict=True):
        db.set_value(way, "destination", objref(room))
    game.builder_verb(
        alice,
        """
        def shuffle(rooms, ways):
            [room.add_exit(way) for room, way in zip(rooms, ways[1:] + ways[:1])]
        """,
        owner="Alice",
    )
    shuffle = functools.partial(game.server.command, alice, alice, "shuffle")
    assert shuffle([[objref(r) for r in rooms], [objref(w) for w in ways]]) == ("done", None)
    assert [db.get_value(room, "exits") for room in rooms] == [
        [objref(ways[1])],
        [objref(ways[2])],
        [objref(ways[0])],
    ]
    assert shuffle([[objref(r) for r in rooms], [objref(w) for w in [*ways[1:], ways[0]]]])[0] == "done"
    assert [db.get_value(room, "exits") for room in rooms] == [
        [objref(ways[2])],
        [objref(ways[0])],
        [objref(ways[1])],
    ]
    assert [db.get_value(way, "source") for way in ways] == [
        objref(rooms[1]),
        objref(rooms[2]),
        objref(rooms[0]),
    ]


def test_an_exits_destination_is_its_owners_to_change_and_use_takes_whoever_walks_there(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "@dig east to The Shed") == ("done", None)
    shed = game.named("The Shed")
    north = db.get_value(start, "exits")[0]["__obj__"]
    # An exit's owner-owned verb can change its destination.
    game.builder_verb(north, "def send(room):\n    this.destination = room\n", owner="Alice")
    assert game.server.command(alice, north, "send", [objref(shed)]) == ("done", None)
    assert db.get_value(north, "destination") == objref(shed)
    assert game.do("Bob", "north") == ("done", None)
    assert game.where(bob) == shed
    # Another player's verb cannot change the exit's destination.
    game.builder_verb(bob, "def redirect(way):\n    way.destination = None\n", owner="Bob")
    kind, detail = game.server.command(bob, bob, "redirect", [objref(north)])
    assert kind == "error"
    assert detail.split("\n")[-1] == f"PermissionError: #{north}.destination is not writable by #{bob}"
    assert db.get_value(north, "destination") == objref(shed)
    # Setting destination to None makes the exit impassable.
    assert game.server.command(alice, north, "send", [None]) == ("done", None)
    game.heard()
    assert game.do("Alice", "north") == ("failed", "That exit leads nowhere.")
    assert game.where(alice) == start
