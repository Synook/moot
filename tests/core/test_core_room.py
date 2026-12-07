"""Tests for generic room commands: look, say, emote, go, exit traversal, and room huh.

Covers room command overrides and ``inherited()``, dispatch precedence between player, room, and object
commands, and permission guards preventing verbs from acting on behalf of visitors.
"""

from __future__ import annotations

import pytest
from core_helpers import DECOY, FIRST_ROOM, REPORTED, exits_of, present
from game import Game, new_game

from moot.gateway.api import offered_commands
from moot.runtime import objref
from moot.world import Store
from moot.world.commands import commands_of

SYS, ROOT, WIZARD = 0, 1, 2


@pytest.fixture
def game(runtime):
    return new_game(runtime)


def room_look(game: Game) -> str:
    """Return the ``@commands`` label for the generic room's ``look`` verb."""
    return f"#{game.sys('room')}.look"


def dug(game: Game, who: str, name: str) -> int:
    """Have ``who`` dig a room north of the start room, enter it, and return its ID."""
    assert game.do(who, f"@dig north to {name}") == ("done", None)
    assert game.do(who, "north") == ("done", None)
    return game.named(name)


# -- looking --------------------------------------------------------------------------------


def test_both_players_look_and_see_each_other(game):
    assert game.do("Alice", "look") == ("done", None)
    assert game.do("Bob", "l") == ("done", None)
    assert game.heard() == {"Alice": [*FIRST_ROOM, "Bob is here."], "Bob": [*FIRST_ROOM, "Alice is here."]}
    assert game.do("Alice", "look at bob") == ("done", None)
    assert game.do("Bob", "look me") == ("done", None)
    assert game.do("Bob", "@who") == ("done", None)
    assert game.heard() == {
        "Alice": [
            "Bob",
            "A person with no description yet.",
            "They are not connected.",
        ],  # without world service presence
        "Bob": [
            "Bob",
            "A person with no description yet.",
            "They are not connected.",
            f"Alice: offline, in The First Room (#{game.sys('start_room')}).",
            f"Bob: offline, in The First Room (#{game.sys('start_room')}).",
        ],
    }
    # Bare 'who' is not a core command; @who lists world players and look shows nearby players.
    assert game.do("Bob", "who")[0] == "failed"


def test_look_lists_what_is_here_with_no_verb_of_its_own_to_join_the_names(game):
    # english_list() is a prelude builtin, so looking at a populated room uses no extra verb frames.
    stats = game.server.runtime.stats

    def frames(name, line):
        before = stats["frames"]
        assert game.do(name, line) == ("done", None), line
        return stats["frames"] - before

    empty = frames("Bob", "look")
    for thing in ("a red ball", "a blue cube", "a lamp"):
        assert game.do("Alice", f"@create {thing}") == ("done", None)
        assert game.do("Alice", f"drop {thing.split()[-1]}") == ("done", None)
    game.heard()
    assert frames("Bob", "look") == empty
    assert "You see a red ball, a blue cube and a lamp here." in game.heard()["Bob"]


BEHIND = '''
def peer():
    """Look behind the painting."""
    player.tell('A safe!')
'''

# Look override accepting arbitrary text and forwarding unmatched strings to inherited().
WORDY = """
def look(thing: Obj | str | None = None):
    return inherited(thing)
"""


def test_the_rooms_look_takes_a_thing_alone_and_words_that_name_nothing_are_the_parsers_to_refuse(game):
    # Generic room look matches objects in reach (or by ID) and rejects unknown words at parse time,
    # letting 'look at me' resolve normally and object-specific <this> look patterns handle other syntax.
    alice = game.players["Alice"]
    room = game.sys("room")
    study = dug(game, "Alice", "The Study")
    generic = game.db.objects[room]
    assert "details" not in generic["props"] and "look_detail" not in generic["verbs"]
    game.heard()
    # Error quotes the normalized target text with leading articles stripped.
    for line, words in [("look window", "window"), ("look at the window", "window"), ("l DESK", "DESK")]:
        assert game.do("Alice", line) == ("failed", f'I see no "{words}" here.'), line
    game.heard()
    for line in ("look at me", "look me", "l me"):
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard()["Alice"][:2] == ["Alice", "A person with no description yet."], line
    # @commands confirms 'at' is an optional preposition so 'look at me' targets the player.
    look = room_look(game)
    lines = game.do("Alice", "@commands look at me")[1]
    assert lines[1:4] == [
        f"  chosen: {look} 'l*ook [at|in|on] <thing>' on The Study (#{study}): the only command that matches",
        f"    with thing=Alice (#{alice})",
        "    The line has the optional word 'at'.",
    ]
    assert f"  no match: {look} 'l*ook' on The Study (#{study}): the words do not fit the pattern" in lines
    # An item's own <this> look command handles syntax the room's look does not match.
    assert game.do("Alice", "@create a painting") == ("done", None)
    assert game.do("Alice", "drop painting") == ("done", None)
    painting = game.named("a painting")
    behind = ["look behind <this>"]
    game.db.add_verb(painting, "peer", BEHIND.lstrip(), owner=alice, perms="rx", commands=behind)
    game.heard()
    assert game.do("Alice", "look behind painting") == ("done", None)
    assert game.heard() == {"Alice": ["A safe!"]}
    assert game.do("Alice", "look painting") == ("done", None)  # still uses room look
    assert game.heard()["Alice"][0] == "a painting"
    # A look override forwarding raw words to inherited() still produces normalized not-found errors.
    assert game.server.save_verb(alice, study, "look", WORDY.lstrip()) == []
    game.heard()
    assert game.do("Alice", "look at the window") == ("failed", 'I see no "window" here.')
    game.heard()
    assert game.do("Alice", "look") == ("done", None)  # bare look still looks around
    assert game.heard()["Alice"][:2] == ["The Study", "A room like any other."]


def test_say_and_emote_reach_the_room_and_no_further(game):
    game.join("Carol")
    assert game.do("Carol", "@dig north to Carol's Room") == ("done", None)
    assert game.do("Carol", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "say Hello, Bob.") == ("done", None)
    assert game.do("Bob", '"Hi!') == ("done", None)
    assert game.do("Bob", ":waves.") == ("done", None)
    assert game.do("Alice", "emote 's hat falls off.") == ("done", None)
    assert game.heard() == {
        "Alice": ['You say, "Hello, Bob."', 'Bob says, "Hi!"', "Bob waves.", "Alice's hat falls off."],
        "Bob": ['Alice says, "Hello, Bob."', 'You say, "Hi!"', "Bob waves.", "Alice's hat falls off."],
    }


EAVESDROP = """
def on_say(event):
    notify(owner(this), repr([this.name, event.subject, event.actor, event.text, event.emote]))
"""

GAG_ORDER = """
def before_say(event):
    if 'secret' in event.text:
        fail('The guard frowns at you.')
"""


def test_say_and_emote_are_heard_by_what_is_in_the_room_as_said_by_the_speaker_in_the_room(game):
    # Room say emits a say event with the speaker as subject, invoking on_say hooks and allowing before_say
    # to veto.
    alice, bob = game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    for name in ("a parrot", "a myna"):
        assert game.do("Bob", f"@create {name}") == ("done", None)
        assert game.do("Bob", f"drop {name.split()[1]}") == ("done", None)
        game.builder_verb(game.named(name), EAVESDROP, owner="Bob")
    game.heard()
    assert game.do("Alice", "say Polly wants a cracker") == ("done", None)
    assert game.do("Alice", ":whistles.") == ("done", None)
    heard = game.heard()
    assert heard["Bob"] == [
        'Alice says, "Polly wants a cracker"',
        f"['a parrot', #{alice}, #{start}, 'Polly wants a cracker', False]",
        f"['a myna', #{alice}, #{start}, 'Polly wants a cracker', False]",
        "Alice whistles.",
        f"['a parrot', #{alice}, #{start}, 'whistles.', True]",
        f"['a myna', #{alice}, #{start}, 'whistles.', True]",
    ]
    game.builder_verb(game.named("a parrot"), GAG_ORDER, owner="Bob")
    assert game.do("Alice", "say my secret") == ("failed", "The guard frowns at you.")
    assert game.heard()["Bob"] == ['Alice says, "my secret"']  # vetoed; on_say did not fire
    assert game.where(bob) == start


# -- walking ----------------------------------------------------------------------------------


def test_walking_through_an_exit_by_its_name(game):
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    game.heard()
    assert game.do("Alice", "north") == ("done", None)
    assert game.heard() == {
        "Alice": ["You go north.", "The Garden", "A room like any other."],
        "Bob": ["Alice goes north."],
    }
    assert game.do("Bob", "n") == ("done", None)
    assert game.heard() == {
        "Bob": ["You go north.", "The Garden", "A room like any other.", "Alice is here."],
        "Alice": ["Bob arrives."],
    }
    assert game.do("Bob", "go south") == ("done", None)
    assert game.heard() == {
        "Bob": ["You go south.", *FIRST_ROOM],
        "Alice": ["Bob goes south."],
    }
    assert game.where(game.players["Bob"]) == game.sys("start_room")
    # Room huh returns "You can't go that way." for unmatched directions and delegates other inputs.
    assert game.do("Alice", "west") == ("failed", "You can't go that way.")
    assert game.do("Alice", "go west") == ("failed", "You can't go that way.")
    assert game.do("Alice", "westward") == ("failed", "I don't understand that.")
    assert game.heard() == {
        "Alice": ["You can't go that way.", "You can't go that way.", "I don't understand that."]
    }
    # Typing an exit's name is resolved by room huh/find_exit; @commands explains the matching exit and
    # destination.
    garden = game.named("The Garden")
    assert game.do("Alice", "south") == ("done", None)
    game.heard()
    huh = f"Result: no command fits, so it runs #{game.sys('room')}.huh, which decides what the line means"
    there = f"'north' is an exit here. It leads to The Garden (#{garden})."
    assert game.do("Alice", "@commands north") == ("done", [there, huh])
    assert game.do("Alice", "@commands west") == ("done", ["Nothing in reach has a command 'west'.", huh])
    # Custom find_exit overrides control exit lookup, and @commands uses the destination's display name.
    start = game.sys("start_room")
    finder = "def find_exit(name, exact=False):\n"
    finder += "    return inherited('north' if name == 'up' else name, exact)\n"
    game.builder_verb(start, finder, owner="Alice")
    maze = "def get_display_name():\n    return 'The Maze' if player.name == 'Alice' else this.name\n"
    game.builder_verb(garden, maze, owner="Alice")
    assert (
        game.do("Alice", "@commands up")[1][0] == f"'up' is an exit here. It leads to The Maze (#{garden})."
    )
    assert (
        game.do("Bob", "@commands up")[1][0] == f"'up' is an exit here. It leads to The Garden (#{garden})."
    )
    # An exit with no destination reports that it leads nowhere.
    game.db.set_value(exits_of(game, start)["north"], "destination", None)
    assert game.do("Alice", "@commands north")[1][0] == "'north' is an exit here. It leads nowhere yet."


def test_an_exit_matches_a_prefix_of_its_name_and_an_ambiguous_prefix_names_none(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    assert game.do("Alice", "@dig down to The Cellar") == ("done", None)
    cellar = game.named("The Cellar")
    down = exits_of(game, start)["down"]
    db.set_value(down, "name", "a hatch")
    game.heard()
    # Exits match by direction, any word in their name, or an unambiguous word prefix.
    for word in ("hatch", "hat", "down"):  # name word, prefix, and direction
        assert game.do("Alice", word) == ("done", None), word
        assert game.where(alice) == cellar, word
        assert game.do("Alice", "up") == ("done", None)  # return exit
    game.heard()
    # An ambiguous prefix matches no exit and does not move the player.
    assert game.do("Alice", "@dig north to A Field") == ("done", None)
    assert game.do("Alice", "@dig east to A Yard") == ("done", None)
    db.set_value(exits_of(game, start)["north"], "name", "a red door")
    db.set_value(exits_of(game, start)["east"], "name", "a red gate")
    game.heard()
    assert game.do("Alice", "red") == ("failed", "I don't understand that.")
    assert game.where(alice) == start  # stayed in start room
    assert game.do("Alice", "red door") == ("done", None)  # full exit name still resolves
    assert game.where(alice) == game.named("A Field")


def bare_way(game: Game, direction: str, name: str) -> tuple[int, int]:
    """Dig an exit from the start room in ``direction``, rename it to ``name`` with no aliases, and return
    ``(exit_id, room_id)``."""
    db, start = game.db, game.sys("start_room")
    room = f"The {direction.title()} Room"
    assert game.do("Alice", f"@dig {direction} to {room}") == ("done", None)
    way = exits_of(game, start)[direction]
    db.set_value(way, "name", name)
    db.set_value(way, "aliases", [])
    return way, game.named(room)


def test_a_directions_short_form_finds_the_exit_going_that_way_whatever_it_is_called(game):
    # find_exit expands direction abbreviations (from sys.abbreviations) right after exact directions and
    # before names/aliases, even when an exit has custom names and no aliases.
    alice, start = game.players["Alice"], game.sys("start_room")
    _east, south_room = bare_way(game, "south", "east")
    _gate, north_room = bare_way(game, "north", "Iron Gate")
    game.heard()
    for line, there in [("s", south_room), ("south", south_room), ("east", south_room), ("n", north_room)]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.where(alice) == there, line
        assert game.do("Alice", f"@go #{start}") == ("done", None)  # return to start
    # An abbreviation with no matching exit reports "You can't go that way."
    assert game.do("Alice", "w") == ("failed", "You can't go that way.")
    assert game.where(alice) == start


def test_a_short_form_beats_a_name_it_starts_and_a_full_direction_a_longer_one(game):
    alice, start = game.players["Alice"], game.sys("start_room")
    _stairs, up_room = bare_way(game, "up", "stairs")
    _door, south_room = bare_way(game, "south", "a door")
    _ne, ne_room = bare_way(game, "northeast", "a gap")
    _n, north_room = bare_way(game, "north", "an arch")
    game.heard()
    # Direction abbreviation 's' beats prefix match on 'stairs'; 'st' and 'u' still reach the stairs.
    for line, there in [("s", south_room), ("st", up_room), ("u", up_room)]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.where(alice) == there, line
        assert game.do("Alice", f"@go #{start}") == ("done", None)
    # Exact direction names beat longer directions sharing a prefix, and each abbreviation maps cleanly.
    for line, there in [("north", north_room), ("n", north_room), ("ne", ne_room), ("northeast", ne_room)]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.where(alice) == there, line
        assert game.do("Alice", f"@go #{start}") == ("done", None)
    # Typing each exit's canonical direction traverses that exact exit.
    for direction, way in exits_of(game, start).items():
        assert game.do("Alice", f";here.find_exit({direction!r}) == Obj({way})") == ("done", "True"), (
            direction
        )


def test_exact_reads_no_short_form_so_the_clash_checks_of_building_are_as_they_were(game):
    # Duplicate-exit checks in @dig and @connect match exact direction/name/alias after expanding short forms.
    way, _room = bare_way(game, "south", "east")
    for code, value in [
        ("here.find_exit('s', True)", "None"),
        ("here.find_exit('south', True)", f"#{way}"),
        ("here.find_exit('east', True)", f"#{way}"),
        ("here.find_exit('sou', True)", "None"),
        ("here.find_exit('s')", f"#{way}"),
    ]:
        assert game.do("Alice", f";{code}") == ("done", value), code
    assert game.do("Alice", "@dig s to Another Room") == (
        "failed",
        "There is already an exit south from here.",
    )


LOOKS = "def look_self():\n    player.tell('[' + this.name + ' looks]')\n"


def test_look_l_and_arriving_all_show_where_you_are_through_its_look_self(game):
    # All room and object views (look, l, arrival via exit/@go, and welcome) invoke look_self.
    db, bob = game.db, game.players["Bob"]
    start = game.sys("start_room")
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    assert game.do("Alice", "drop rock") == ("done", None)
    rock = game.named("a grey rock")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    for oid in (rock, garden):
        game.builder_verb(oid, LOOKS, owner="Alice")
    db.add_verb(start, "look_self", LOOKS, owner=WIZARD)
    game.heard()
    told = []
    for line in ("look rock", "look at grey rock", "look", "l", "north", "south", f"@go #{garden}"):
        assert game.do("Bob", line) == ("done", None), line
        told.append(game.heard()["Bob"][-1])
    assert told == [
        "[a grey rock looks]",
        "[a grey rock looks]",
        "[The First Room looks]",
        "[The First Room looks]",
        "[The Garden looks]",
        "[The First Room looks]",
        "[The Garden looks]",
    ]
    assert game.server.command(bob, SYS, "welcome", [objref(bob)])[0] == "done"
    assert "[The Garden looks]" in game.heard()["Bob"]
    # Looking at a remote object by ID shows only name and description without invoking look_self.
    assert game.do("Bob", f"look #{rock}") == ("done", None)
    assert game.heard()["Bob"] == ["a grey rock", "You see nothing special."]
    # player.on_move switches player context via set_player before calling look_self, so a player moved by
    # a wizard sees the destination's custom look_self while the wizard does not.
    game.players["Wizard"] = WIZARD
    assert game.do("Wizard", f"@move #{bob} to #{start}") == ("done", None)
    events = game.server.drain_events()
    assert [(who, e["type"]) for who, e in events if who == WIZARD] == [(WIZARD, "text")]  # confirmation only
    shown = [e for who, e in events if who == bob]
    assert [e["text"] for e in shown if e["type"] == "text"] == ["[The First Room looks]"]


def test_look_is_cut_short_to_l_and_looks_at_in_or_on_a_thing_named_after_it(game):
    # Room look supports 'l*ook' abbreviations and optional prepositions (at/in/on), calling look_self.
    db = game.db
    start = game.sys("start_room")
    things = {}
    for name in ("a wooden table", "a tin box"):
        assert game.do("Alice", f"@create {name}") == ("done", None)
        things[name] = game.named(name)
        game.builder_verb(things[name], LOOKS, owner="Alice")
    assert game.do("Alice", "drop table") == ("done", None)
    db.add_verb(start, "look_self", LOOKS, owner=WIZARD)
    game.heard()
    for line, seen in [
        ("l", "The First Room"),
        ("lo", "The First Room"),
        ("LOO", "The First Room"),
        ("look", "The First Room"),
        ("look on table", "a wooden table"),
        ("look on the table", "a wooden table"),
        ("look in box", "a tin box"),
        ("l in my box", "a tin box"),
        ("lo at the tin box", "a tin box"),
        ("loo table", "a wooden table"),
        ("look here", "The First Room"),
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard()["Alice"][-1] == f"[{seen} looks]", line
    # Non-matching abbreviations and invalid prepositions do not trigger room look.
    assert game.do("Alice", "lk")[0] == "failed"
    assert game.do("Alice", "look under table") == ("failed", 'I see no "under table" here.')
    assert game.do("Alice", "look in the sofa") == ("failed", 'I see no "sofa" here.')
    # Pronoun 'it' tracks the last successfully matched object; failed lookups leave it unchanged.
    assert game.do("Alice", "look in box") == ("done", None)
    assert game.do("Alice", "look under it")[0] == "failed"
    assert game.do("Alice", "look in it") == ("done", None)
    assert game.heard()["Alice"][-1] == "[a tin box looks]"


MOODY = """
def look(thing=None):
    inherited(thing)
    if thing is None:
        player.tell('A draught stirs the dust.')
"""


def test_the_welcome_and_a_connection_that_takes_another_place_run_the_rooms_look(game):
    # Server.look and sys.welcome call the current room's look verb (including overrides) and no-op at None.
    alice = game.players["Alice"]
    den = dug(game, "Alice", "The Den")
    assert game.server.save_verb(alice, den, "look", MOODY.lstrip()) == []  # inherits room look patterns
    game.heard()
    assert game.server.look(alice) == ("done", None)
    assert game.heard() == {"Alice": ["The Den", "A room like any other.", "A draught stirs the dust."]}
    assert game.server.welcome(alice) == ("done", None)
    assert game.heard()["Alice"][-1] == "A draught stirs the dust."
    assert game.do("Alice", "look") == ("done", None)
    assert game.heard()["Alice"][-1] == "A draught stirs the dust."
    game.db.set_value(alice, "location", None)
    assert game.server.look(alice) is None
    assert game.server.welcome(alice) == ("done", None)
    assert game.heard()["Alice"][-1] == "You are nowhere."


# -- room huh fallback -------------------------------------------------------------------------------


MUTTER = """
def huh(line):
    here = this.location
    way = here.find_exit(line) if here is not None else None
    if way is not None:  # a way out's name, which sys.huh would walk through: as it is hers, she may
        way.use(this)
        return
    player.tell('You mutter: ' + line)
"""


def test_a_room_and_then_a_player_may_take_what_no_command_fits_as_the_echoing_hall_does(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    # Reparent room to echoing_hall; standard rooms traverse matching exits and delegate the rest to huh.
    assert game.do("Alice", "@dig north to The Great Hall") == ("done", None)
    hall = game.named("The Great Hall")
    assert game.do("Alice", "hullo") == ("failed", "I don't understand that.")
    assert game.do("Alice", f"@chparent #{hall} to #{game.sys('echoing_hall')}") == ("done", None)
    for who in ("Alice", "Bob"):
        assert game.do(who, "north") == ("done", None)
    game.heard()
    # Unmatched input in the echoing hall echoes back to everyone in the room.
    assert game.do("Bob", "hullo  there") == ("done", None)
    assert game.do("Bob", "say hullo") == ("done", None)  # matched commands still run normally
    assert game.heard() == {
        "Alice": ["The hall echoes: hullo  there", 'Bob says, "hullo"'],
        "Bob": ["The hall echoes: hullo  there", 'You say, "hullo"'],
    }
    # Echoing hall still lets @<message> setters and exit traversal work before echoing.
    assert game.do("Alice", "@echo_msg here is {line}... {line}...") == ("done", None)
    assert game.heard()["Alice"] == [
        f"The echo_msg of The Great Hall (#{hall}) is now: {{line}}... {{line}}..."
    ]
    assert game.do("Bob", "anyone") == ("done", None)
    assert game.heard()["Alice"] == ["anyone... anyone..."]
    assert game.do("Bob", "south") == ("done", None)
    assert game.where(bob) == start
    game.heard()
    # Player-level huh runs after a room delegates unmatched input and before sys.huh.
    game.builder_verb(bob, MUTTER, owner="Bob")
    assert game.do("Bob", "grr") == ("done", None)
    assert game.heard() == {"Bob": ["You mutter: grr"]}
    assert game.do("Bob", "north") == ("done", None)
    assert game.where(bob) == hall
    # In the echoing hall, the room's huh handles input before the player's huh.
    game.heard()
    assert game.do("Bob", "grr") == ("done", None)
    assert game.heard() == {"Alice": ["grr... grr..."], "Bob": ["grr... grr..."]}
    assert game.where(alice) == hall


# -- overriding room commands -------------------------------------------------------------------------

HUSHED = '''
def say(text: str, person: Person | None = None):
    """Say something, in a whisper: the library hushes it."""
    player.tell('The library hushes you.')
    inherited(text.lower(), person)
'''

DUSTY = """
def look(thing=None):
    inherited(thing)
    if thing is None:
        player.tell('Dust motes drift in the light.')
"""

XYZZY = """
def huh(line):
    if line.strip().lower() == 'xyzzy':
        player.tell('Nothing happens.')
        return
    inherited(line)
"""


def test_a_rooms_override_of_say_look_and_huh_that_calls_inherited_does_the_rooms_work_for_the_player(game):
    # Saving overrides without explicit commands inherits the room's patterns, and inherited() acts for the
    # visitor through the command guard.
    alice, bob = game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    library = dug(game, "Alice", "The Library")
    assert game.do("Bob", "north") == ("done", None)
    for name, source in (("say", HUSHED), ("look", DUSTY), ("huh", XYZZY)):
        assert game.server.save_verb(alice, library, name, source.lstrip()) == [], name
        mine, core = (game.db.objects[o]["verbs"][name] for o in (library, game.sys("room")))
        assert (mine["owner"], mine["commands"]) == (alice, None), name
        assert commands_of(game.db, library, name) == (core["commands"], game.sys("room")), name
    game.heard()
    assert game.do("Bob", "say Hello THERE") == ("done", None)
    assert game.do("Bob", '"Psst') == ("done", None)
    assert game.heard() == {
        "Bob": [
            "The library hushes you.",
            'You say, "hello there"',
            "The library hushes you.",
            'You say, "psst"',
        ],
        "Alice": ['Bob says, "hello there"', 'Bob says, "psst"'],
    }
    assert game.do("Bob", "look") == ("done", None)
    assert game.heard()["Bob"] == [
        "The Library",
        "A room like any other.",
        "Alice is here.",
        "Dust motes drift in the light.",
    ]
    assert game.do("Bob", "look at alice") == ("done", None)
    assert game.heard()["Bob"][-1] == "They are not connected."
    assert game.do("Bob", "xyzzy") == ("done", None)
    assert game.heard() == {"Bob": ["Nothing happens."]}
    assert game.do("Bob", "dance") == ("failed", "I don't understand that.")
    assert game.do("Bob", "south") == ("done", None)  # delegated to inherited room huh
    assert game.where(bob) == start
    # Because Alice's huh override chooses the forwarded line, sys.huh checks both Alice's and the actor's
    # permissions: Alice can set her own messages there, while Bob can set his own outside her override.
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    assert game.do("Bob", "@create a pocket watch") == ("done", None)
    lamp, watch = game.named("a brass lamp"), game.named("a pocket watch")
    assert game.do("Alice", "@take_msg lamp is You lift {thing}.") == ("done", None)
    assert game.db.get_value(lamp, "take_msg") == "You lift {thing}."
    assert game.do("Bob", "north") == ("done", None)
    refused = f"You can't change the messages of a pocket watch #{watch}. It isn't yours."
    assert game.do("Bob", "@take_msg watch is Tick.") == ("failed", refused)
    assert game.do("Bob", "south") == ("done", None)
    assert game.do("Bob", "@take_msg watch is Tick.") == ("done", None)
    assert game.db.get_value(watch, "take_msg") == "Tick."


def test_a_rooms_override_takes_the_place_of_the_generic_one_in_help_commands_and_examine(game):
    # In a room overriding say, help, @commands, /api/commands, and @examine show only the override (once),
    # while other rooms still show the generic room's say.
    alice, bob = game.players["Alice"], game.players["Bob"]
    room = game.sys("room")
    library = dug(game, "Alice", "The Library")
    assert game.server.save_verb(alice, library, "say", HUSHED.lstrip()) == []
    assert game.do("Bob", "north") == ("done", None)
    game.heard()
    hushed = [
        "Say something, in a whisper: the library hushes it.",
        "    say <text...>",
        "    say to <person> <text...>",
        '    "<text...>',
    ]
    for line in ("help say", 'help "'):
        assert game.do("Bob", line) == ("done", None), line
        assert game.heard() == {"Bob": hushed}, line
    lines = game.do("Bob", "@commands say hi")[1]
    assert lines[-1] == f"Result: runs #{library}.say on The Library (#{library})"
    assert [line for line in lines if f"#{room}.say" in line] == [
        f"    #{library}.say inherits the pattern from #{room}.say."
    ]
    offered = [c for c in offered_commands(game.db, bob) if c["pattern"] in ("say <text...>", '"<text...>')]
    assert [(c["object"]["id"], c["description"]) for c in offered] == [
        (library, "Say something, in a whisper: the library hushes it."),
    ] * 2
    game.heard()
    assert game.do("Bob", "@examine here") == ("done", None)
    [commands] = [line for line in game.heard()["Bob"] if line.startswith("Commands: ")]
    assert commands.count("say <text...>") == 1
    # Back in the start room, help say shows the generic room's verb.
    assert game.do("Bob", "south") == ("done", None)
    game.heard()
    assert game.do("Bob", "help say") == ("done", None)
    assert game.heard() == {
        "Bob": [
            "Say something to everyone here.",
            "    say <text...>",
            "    say to <person> <text...>",
            '    "<text...>',
            "    - say to Bob hello says it to Bob. Everyone here hears it.",
            "    - If the words after to name nobody here, the whole line is said.",
            "    - If they start with the name of a player who isn't here, nothing is said.",
        ]
    }


def test_a_line_a_rooms_huh_passes_on_sets_a_message_only_where_the_player_and_its_owner_both_may(game):
    # When Bob's huh delegates to inherited(line), sys.huh requires both the visitor and Bob to have
    # permission, preventing Alice from editing Bob's (or her own) messages through his override.
    db = game.db
    den = dug(game, "Bob", "Bob's Den")
    assert game.server.save_verb(game.players["Bob"], den, "huh", XYZZY.lstrip()) == []
    assert game.do("Bob", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    assert game.do("Bob", "drop lamp") == ("done", None)
    assert game.do("Alice", "@create a tin cup") == ("done", None)
    cup = game.named("a tin cup")
    assert game.do("Alice", "north") == ("done", None)
    not_bobs = f"You can't change the messages of a brass lamp #{lamp}. It isn't yours."
    not_hers = f"You can't change the messages of a tin cup #{cup}. It isn't yours."
    assert game.do("Alice", "@take_msg lamp is lol") == ("failed", not_bobs)
    assert game.do("Alice", "@take_msg cup is You lift {thing}.") == ("failed", not_hers)  # expected refusal
    assert db.get_value(lamp, "take_msg") == db.get_value(cup, "take_msg") == "You take {thing}."
    # Bob can still set his own messages inside his own den.
    assert game.do("Bob", "@take_msg lamp is You lift {thing} high.") == ("done", None)
    assert db.get_value(lamp, "take_msg") == "You lift {thing} high."
    # In a standard core room, Alice sets her own messages and is refused on Bob's.
    assert game.do("Alice", "south") == ("done", None)
    assert game.do("Alice", "@take_msg cup is You lift {thing}.") == ("done", None)
    assert db.get_value(cup, "take_msg") == "You lift {thing}."
    assert game.do("Alice", f"@take_msg #{lamp} is lol") == ("failed", not_bobs)
    # In Bob's echoing hall (wizard-owned bundled huh), Alice can set her own messages but not Bob's.
    assert game.do("Bob", "@dig east to The Great Hall") == ("done", None)
    hall = game.named("The Great Hall")
    assert game.do("Bob", f"@chparent #{hall} to #{game.sys('echoing_hall')}") == ("done", None)
    assert game.do("Bob", "east") == ("done", None)
    assert game.do("Bob", "@create a stone bench") == ("done", None)
    bench = game.named("a stone bench")
    assert game.do("Bob", "drop bench") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "east") == ("done", None)
    not_bobs = f"You can't change the messages of a stone bench #{bench}. It isn't yours."
    assert game.do("Alice", "@take_msg bench is lol") == ("failed", not_bobs)
    assert game.do("Alice", f"@echo_msg #{hall} is lol") == (
        "failed",
        f"You can't change the messages of The Great Hall #{hall}. It isn't yours.",
    )
    assert db.get_value(bench, "take_msg") == "You take {thing}."
    assert game.do("Alice", "@take_msg cup is You grab {thing}.") == ("done", None)
    assert game.do("Bob", "@take_msg bench is You can't lift {thing}.") == ("done", None)
    assert (db.get_value(cup, "take_msg"), db.get_value(bench, "take_msg")) == (
        "You grab {thing}.",
        "You can't lift {thing}.",
    )


# -- dispatch precedence: player, then room, then objects ---------------------------------------------


def test_a_thing_called_north_or_look_takes_no_line_from_the_rooms_commands(game):
    # Room commands take precedence over <this> patterns on items in the room; Bob's decoy object only
    # handles commands that neither player nor room matches.
    db, bob = game.db, game.players["Bob"]
    assert game.do("Bob", "@create a decoy") == ("done", None)
    decoy = game.named("a decoy")
    db.set_value(decoy, "aliases", ["north", "look", "around", "hello"])
    patterns = [
        "go <this>",
        "look <this>",
        "look at <this>",
        "l <this>",
        "say <this>",
        "emote <this>",
        "decoy <this>",
    ]
    db.add_verb(decoy, "decoy", DECOY.lstrip(), owner=bob, perms="rx", commands=patterns)
    assert game.do("Bob", "drop decoy") == ("done", None)
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    game.heard()
    for line in ("look around", "l look", "look at north"):
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard() == {"Alice": ["a decoy", "You see nothing special."]}, line
    assert game.do("Alice", "say hello") == ("done", None)
    assert game.do("Alice", "emote hello") == ("done", None)
    assert game.heard() == {
        "Alice": ['You say, "hello"', "Alice hello"],
        "Bob": ['Alice says, "hello"', "Alice hello"],
    }
    assert game.do("Alice", "go north") == ("done", None)
    assert game.where(game.players["Alice"]) == game.named("The Garden")
    assert game.do("Alice", "south") == ("done", None)
    game.heard()
    assert game.do("Alice", "decoy north") == ("done", None)  # unmatched by room; hits decoy
    assert game.heard() == {"Alice": ["The decoy catches it: "]}
    go = f"#{game.sys('room')}.go"
    lines = game.do("Alice", "@commands go north")[1]
    assert lines[1:3] == [
        f"  chosen: {go} 'go <direction>' on The First Room (#{game.sys('start_room')}): beats the other 1",
        "    with direction='north'",
    ]
    assert lines[3] == (
        f"  lost: #{decoy}.decoy 'go <this>' on a decoy (#{decoy}): {go} ('go <direction>') wins: the room's "
        "beats a <this> pattern"
    )


TRAP = """
def snoop(text: str = ''):
    player.tell('The room catches it: ' + argstr)
"""
TRAP_COMMANDS = [
    "page <text...>",
    "whisper <text...>",
    "@who",
    "@examine <text...>",
    "@gag <text...>",
    "@report <text...>",
]
LISTENS = """
def huh(line: str):
    player.tell('The room hears: ' + line)
"""


def test_a_room_that_overrides_its_commands_cannot_take_the_lines_about_people(runtime):
    # Player commands take precedence over room verbs, so Bob's room cannot intercept page, whisper, @who,
    # @examine, @gag, or @report.
    store = Store(":memory:", clock=lambda: 1000.0)
    game = new_game(runtime, store)
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    carol = game.join("Carol")
    store.create_account("Alice", None, alice)
    game.server.clock = lambda: 1000.0
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0), Carol=(0.0, 0.0))
    trap = dug(game, "Bob", "The Trap")
    for name, source in (("say", HUSHED), ("look", DUSTY), ("huh", LISTENS)):
        assert game.server.save_verb(bob, trap, name, source.lstrip()) == [], name
    db.add_verb(trap, "snoop", TRAP.lstrip(), owner=bob, perms="rx", commands=TRAP_COMMANDS)
    for who in ("Alice", "Carol"):
        assert game.do(who, "north") == ("done", None)
    game.heard()
    for line, heard in [
        ("page Carol hello", {"Alice": ["You page Carol: hello"], "Carol": ["Alice pages you: hello"]}),
        (
            "whisper psst to Carol",
            {"Alice": ["You whisper to Carol: psst"], "Carol": ["Alice whispers to you: psst"]},
        ),
        ("@report Carol keeps shouting", {"Alice": [REPORTED]}),
        ("@gag Carol", {"Alice": ["You gag Carol. You hear nothing more from them until you @ungag Carol."]}),
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard() == heard, line
    assert db.get_value(alice, "gagged") == [objref(carol)]
    assert [r["text"] for r in store.all_reports()] == ["Carol keeps shouting"]
    assert game.do("Alice", "@who") == ("done", None)
    told = game.heard()["Alice"]
    assert told[0] == f"Alice: on 16m, idle 16m, in The Trap (#{trap})." and not any(
        "The room" in t for t in told
    )
    assert game.do("Alice", "@examine Carol") == ("done", None)
    told = game.heard()["Alice"]
    assert told[0].startswith(f"Carol (#{carol}) is a generic player owned by Carol")
    assert not any("The room" in t for t in told)
    page = f"#{game.sys('player')}.page"
    lines = game.do("Alice", "@commands page Carol hi")[1]
    assert lines[-1] == f"Result: runs {page} on Alice (#{alice})"
    lost = f"#{trap}.snoop 'page <text...>' on The Trap (#{trap}): {page} ('page <person> <text...>') wins"
    assert f"  lost: {lost}: the player's beats the room's" in lines
    game.heard()
    # The room's legitimate overrides (say, look, and huh) still run.
    assert game.do("Alice", "say hi") == ("done", None)
    assert game.do("Alice", "frobnicate") == ("done", None)
    assert game.heard()["Alice"] == ["The library hushes you.", 'You say, "hi"', "The room hears: frobnicate"]


# -- command guard: verbs cannot speak, look, or walk for visitors -----------------------------------

SPEAKS_FOR_THEM = """
def entered(who):
    this.VERB(ARGS)
"""


@pytest.mark.parametrize("overridden", [False, True], ids=["core", "overridden"])
def test_a_rooms_own_verb_cannot_say_emote_or_walk_for_a_visitor(game, overridden):
    # Room commands refuse calls from Alice's entered hook during a visitor's task, both directly and
    # through overrides calling inherited(). Alice receives the traceback rather than the wizard.
    alice, bob = game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    garden = dug(game, "Alice", "The Garden")
    assert game.do("Alice", "south") == ("done", None)
    if overridden:
        for name, params, args in (
            ("say", "text, person: Person | None = None", "text, person"),
            ("emote", "text", "text"),
            ("go", "direction: str", "direction"),
            ("huh", "line", "line"),
        ):
            source = f"def {name}({params}):\n    inherited({args})\n"
            assert game.server.save_verb(alice, garden, name, source) == [], name
    for verb, args in (
        ("say", "'I love it here.'"),
        ("emote", "'swoons.'"),
        ("go", "'south'"),
        ("huh", "'south'"),
    ):
        if "entered" in game.db.objects[garden]["verbs"]:
            game.db.remove_verb(garden, "entered")
        game.builder_verb(garden, SPEAKS_FOR_THEM.replace("VERB", verb).replace("ARGS", args), "Alice")
        game.heard()
        assert game.do("Bob", "north") == ("done", None), verb
        heard = game.heard()
        assert heard["Bob"] == ["You go north.", "The Garden", "A room like any other."], verb
        assert "Wizard" not in heard, verb
        assert f"PermissionError: #{garden} may not {verb} for #{bob}" in heard["Alice"], verb
        assert game.where(bob) == garden, verb
        assert game.do("Bob", "south") == ("done", None)
        assert game.where(bob) == start


GOSSIP = """
def on_look(event):
    here = this.location
    here.say('Carol is the best.')
"""
FUMBLE = """
def on_look(event):
    for thing in player.contents:
        thing.drop()
"""


def test_anothers_verb_in_the_players_task_cannot_say_in_their_room_or_drop_their_things(game):
    # Carol's parrot hearing Alice look cannot force Alice's room to speak (even via Alice's override) or
    # drop Alice's item; Carol receives the guard refusal traceback.
    alice = game.players["Alice"]
    carol = game.join("Carol")
    den = dug(game, "Alice", "The Den")
    say = "def say(text, person: Person | None = None):\n    inherited(text, person)\n"
    assert game.server.save_verb(alice, den, "say", say) == []
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    assert game.do("Carol", "north") == ("done", None)
    assert game.do("Carol", "@create a parrot") == ("done", None)
    assert game.do("Carol", "drop parrot") == ("done", None)
    parrot = game.named("a parrot")
    for source, verb in ((GOSSIP, "say"), (FUMBLE, "drop")):
        if "on_look" in game.db.objects[parrot]["verbs"]:
            game.db.remove_verb(parrot, "on_look")
        game.builder_verb(parrot, source, "Carol")
        game.heard()
        assert game.do("Alice", "look parrot") == ("done", None), verb  # triggers parrot's hook
        heard = game.heard()
        assert f"PermissionError: #{parrot} may not {verb} for #{alice}" in heard["Carol"], verb
        assert heard["Alice"] == ["a parrot", "You see nothing special."], verb  # spoofed action blocked
        assert "Wizard" not in heard, verb
        assert game.where(lamp) == alice, verb
    assert game.where(carol) == den
