"""Tests for ``location`` events and ``get_display_exits`` / ``exits_of()``.

Covers when ``location`` events are sent (connect, move, exit changes, room/exit recycle) independent of
room ``look`` cards, and how custom ``get_display_exits`` implementations feed location events and ``@exits``.
"""

from __future__ import annotations

import textwrap
from unittest.mock import ANY

import pytest
from game import Game, new_game

from moot.runtime import objref

SYS, ROOT, WIZARD = 0, 1, 2


@pytest.fixture
def game(runtime) -> Game:
    """Create a core world with Alice and Bob connected in the start room and Wizard nowhere."""
    game = new_game(runtime)
    game.players["Wizard"] = WIZARD
    present(game, "Alice", "Bob")
    game.heard()
    return game


def present(game: Game, *names: str) -> None:
    """Mark the named players as online in the server presence map."""
    online = {game.players[name]: (0.0, 0.0) for name in names}
    game.server.online = lambda: list(online)
    game.server.presence = online.get


def events(game: Game, name: str) -> list[dict]:
    """Drain and return queued events for ``name``, excluding ``object_changed`` notifications."""
    return [
        e for who, e in game.server.drain_events() if who == game.players[name] and e["type"] != "changed"
    ]


def card(told: list[dict]) -> dict:
    """Return the room-card text event (``kind="room"``) from a player's drained events."""
    [found] = [e for e in told if e["type"] == "text" and e.get("kind") == "room"]
    return {**found, "id": found["parts"][0]["id"]}


def located(game: Game) -> dict[str, list[dict]]:
    """Drain events and return ``location`` events grouped by player name."""
    out: dict[str, list[dict]] = {}
    for who, event in game.server.drain_events():
        if event["type"] == "location":
            out.setdefault(game.db.name(who), []).append(event)
    return out


def place(game: Game, room: int, exits: list[dict], players: list[dict] | None = None) -> dict:
    """Build the expected ``location`` event payload for ``room`` with ``exits`` and ``people``."""
    return {
        "type": "location",
        "id": room,
        "name": game.db.name(room),
        "exits": exits,
        "players": players or [],
    }


def way(game: Game, exit: int) -> dict:
    """Build an exit entry dict (direction and object ID) for a ``location`` event."""
    return {"direction": game.db.get_value(exit, "direction"), "id": exit}


def exit_of(game: Game, room: int, direction: str) -> int:
    """Return the exit object ID leading in ``direction`` out of ``room``."""
    [found] = [
        r["__obj__"]
        for r in game.db.get_value(room, "exits")
        if game.db.get_value(r["__obj__"], "direction") == direction
    ]
    return found


def person(game: Game, name: str) -> dict:
    """Build a player entry dict (name and online status) for a ``location`` event."""
    return {"id": game.players[name], "name": name, "status": ANY}


def wizards(game: Game, name: str, source: str) -> None:
    """Install a wizard-owned verb ``name`` on ``sys`` directly, bypassing the core lock."""
    with game.db.writing_core():
        game.db.add_verb(SYS, name, source, owner=WIZARD, perms="rx")


def verb(game: Game, oid: int, source: str, owner: str = "Alice") -> None:
    """Add a verb compiled from ``source`` to ``oid`` owned by ``owner``."""
    game.builder_verb(oid, textwrap.dedent(source), owner=owner)


# -- location events --------------------------------------------------------------------------------


def test_connecting_tells_the_player_where_they_are_before_the_welcome_and_its_room(game):
    start = game.sys("start_room")
    assert game.server.welcome(game.players["Alice"])[0] == "done"
    told = events(game, "Alice")
    assert told[0] == place(game, start, [], [person(game, "Bob")])  # location arrives before welcome/look
    assert told[1]["text"].startswith("Welcome, Alice.")
    assert card(told)["id"] == told[0]["id"] == start
    # Reconnecting from another tab or resuming after dropped events runs look; location still comes first.
    assert game.server.look(game.players["Alice"])[0] == "done"
    told = events(game, "Alice")
    assert told[0] == place(game, start, [], [person(game, "Bob")]) and card(told)["id"] == start
    # A player located nowhere receives an empty location event (no id, name, exits, or people).
    present(game, "Alice", "Bob", "Wizard")
    game.server.welcome(WIZARD)
    assert events(game, "Wizard")[0]["type"] == "location"


def test_arriving_tells_the_player_where_they_are_before_what_they_see(game):
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    north, south = exit_of(game, start, "north"), exit_of(game, garden, "south")
    game.heard()
    assert game.do("Alice", "north") == ("done", None)
    told = events(game, "Alice")
    assert told[0] == place(game, garden, [way(game, south)])
    assert told[1] == {"type": "text", "text": "You go north.", "run": ANY}
    assert card(told)["id"] == garden and "exits" not in card(told)  # exits live on location, not room card
    # Only the moving player receives a location event; bystanders stay unchanged.
    assert game.do("Alice", "south") == ("done", None)
    assert located(game) == {"Alice": [place(game, start, [way(game, north)], [person(game, "Bob")])]}
    # Offline players do not receive or queue location events.
    present(game, "Alice")
    assert game.do("Bob", "north") == ("done", None)
    assert located(game) == {}


def test_a_player_moved_by_anothers_task_is_told_where_they_are(game):
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    game.heard()
    # When a wizard verb moves Bob directly, Bob gets the location event and the wizard does not.
    mover = "def send(who, where):\n    move(who, where)\n"
    wizards(game, "send", mover)
    bob = game.players["Bob"]
    assert game.server.command(WIZARD, SYS, "send", [objref(bob), objref(garden)])[0] == "done"
    south = exit_of(game, garden, "south")
    assert located(game) == {"Bob": [place(game, garden, [way(game, south)])]}
    # Moving a player to None emits an empty location event.
    assert game.server.command(WIZARD, SYS, "send", [objref(bob), None])[0] == "done"
    nowhere = {"type": "location", "id": None, "name": "", "exits": [], "players": []}
    assert located(game) == {"Bob": [nowhere]}
    assert game.where(bob) is None and start != garden


def test_an_exit_added_or_taken_away_tells_everyone_in_the_room_where_they_are(game):
    start = game.sys("start_room")
    # Digging a new exit sends updated location events to everyone in the room, including the digger.
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    north = exit_of(game, start, "north")
    assert located(game) == {
        "Alice": [place(game, start, [way(game, north)], [person(game, "Bob")])],
        "Bob": [place(game, start, [way(game, north)], [person(game, "Alice")])],
    }
    assert game.do("Alice", "@dig east to The Shed") == ("done", None)
    east = exit_of(game, start, "east")
    both = [way(game, north), way(game, east)]
    assert {name: [e["exits"] for e in got] for name, got in located(game).items()} == {
        "Alice": [both],
        "Bob": [both],
    }
    assert game.do("Alice", "look") == ("done", None)
    assert located(game) == {}  # looking does not emit location events
    # Removing an exit via remove_exit updates everyone's location event.
    drop = "def drop_way(w):\n    this.remove_exit(w)\n"
    game.db.add_verb(start, "drop_way", drop, owner=WIZARD, perms="x")
    assert game.server.command(WIZARD, start, "drop_way", [objref(east)])[0] == "done"
    assert {name: [e["exits"] for e in got] for name, got in located(game).items()} == {
        "Alice": [[way(game, north)]],
        "Bob": [[way(game, north)]],
    }
    # Non-obvious exits are excluded from location events and @exits.
    # Toggling obvious via direct DB writes triggers updates once persisted.
    game.db.set_value(north, "obvious", False)
    assert game.do("Alice", "@dig west to The Pantry") == ("done", None)
    west = exit_of(game, start, "west")
    assert [e["exits"] for e in located(game)["Bob"]] == [[], [way(game, west)]]


def test_a_verbs_write_to_an_exit_or_a_recycle_tells_whoever_it_leaves_with_a_stale_row(game):
    # At task end, the server scans the change log: changing an exit's direction or obvious flag notifies
    # everyone in its source room without explicit tell_exits, while unrelated fields (destination) do not.
    # Digging does not emit duplicate updates from both tell_exits and change-log writes.
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert {name: len(got) for name, got in located(game).items()} == {"Alice": 1, "Bob": 1}
    garden, north = game.named("The Garden"), exit_of(game, start, "north")
    turn = "def turn(word):\n    this.direction = word\n"
    game.builder_verb(north, turn, owner="Alice")
    assert game.server.command(game.players["Alice"], north, "turn", ["up"])[0] == "done"
    up = {"direction": "up", "id": north}
    assert {name: [e["exits"] for e in got] for name, got in located(game).items()} == {
        "Alice": [[up]],
        "Bob": [[up]],
    }
    lead = "def lead(there):\n    this.destination = there\n"
    game.builder_verb(north, lead, owner="Alice")
    assert game.server.command(game.players["Alice"], north, "lead", [objref(start)])[0] == "done"
    assert located(game) == {}  # unchanged exit list is not re-sent
    # Recycling an exit removes it from its source room and updates occupants.
    game.db.set_value(north, "destination", objref(garden))
    recycle = "def scrap(what):\n    recycle(what)\n"
    wizards(game, "scrap", recycle)
    assert game.server.command(WIZARD, SYS, "scrap", [objref(north)])[0] == "done"
    assert {name: [e["exits"] for e in got] for name, got in located(game).items()} == {
        "Alice": [[]],
        "Bob": [[]],
    }
    assert game.db.get_value(start, "exits") == []
    # Recycling a room containing a player relocates them nowhere and sends an empty location event.
    assert game.do("Bob", "@dig down to The Pit") == ("done", None)
    assert game.do("Bob", "down") == ("done", None)
    pit = game.named("The Pit")
    game.heard()
    assert game.server.command(WIZARD, SYS, "scrap", [objref(pit)])[0] == "done"
    nowhere = {"type": "location", "id": None, "name": "", "exits": [], "players": []}
    assert located(game) == {"Bob": [nowhere]}
    assert game.where(game.players["Bob"]) is None


def test_a_recycled_exit_leaves_its_rooms_exits_however_it_is_recycled(game):
    # Every exit-recycling path (@recycle, recycle() in a verb, and the editing API) removes the exit from
    # its source room's exits list; recycling an unattached exit changes no room.
    db, alice = game.db, game.players["Alice"]
    db.set_value(alice, "quota_objects", 20)
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    here = game.named("The Garden")
    assert game.do("Alice", "north") == ("done", None)
    for direction in ("east", "west", "up"):
        assert game.do("Alice", f"@dig {direction} to The {direction.title()} Room") == ("done", None)
    ways = {d: exit_of(game, here, d) for d in ("south", "east", "west", "up")}
    game.heard()
    assert game.do("Alice", "@recycle east") == ("suspended", 600.0)
    assert game.do("Alice", "yes") == ("done", None)
    assert game.do("Alice", ";[w.direction for w in here.exits]") == ("done", "['south', 'west', 'up']")
    game.builder_verb(alice, "def scrap(what):\n    recycle(what)\n", owner="Alice")
    assert game.server.command(alice, alice, "scrap", [objref(ways["west"])]) == ("done", None)
    game.server.recycle(alice, ways["up"])  # same path as DELETE /api/objects/<id>
    game.server.persist()
    assert db.get_value(here, "exits") == [objref(ways["south"])]
    loose = db.create(game.sys("exit"), owner=alice)
    game.server.recycle(alice, loose)
    assert db.get_value(here, "exits") == [objref(ways["south"])]


def test_only_a_wizards_verb_tells_anyone_but_themself_where_they_are(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    tell = "def tell_where(who):\n    notify_location(who)\n"
    game.builder_verb(alice, tell, owner="Alice")
    assert game.server.command(alice, alice, "tell_where", [objref(alice)]) == ("done", None)
    assert list(located(game)) == ["Alice"]  # self-initiated verb
    kind, text = game.server.command(alice, alice, "tell_where", [objref(bob)])
    assert (kind, text.split("\n")[-1]) == (
        "error",
        f"PermissionError: #{alice} may not tell #{bob} where anyone is: only a wizard's verb may",
    )
    kind, text = game.server.command(alice, alice, "tell_where", ["Bob"])
    assert text.split("\n")[-1] == "TypeError: notify_location() needs an object, not str"
    # Verbs cannot forge location events via notify_event.
    send = "def send():\n    notify_event(player, {'type': 'location', 'id': None})\n"
    wizards(game, "send", send)
    kind, text = game.server.command(alice, SYS, "send")
    assert text.split("\n")[-1] == "ValueError: an event's type cannot be 'location', which the world uses"


# -- room look cards --------------------------------------------------------------------------------

# Room whose custom look_self prints custom text without calling inherited(): emits no room card.
DARK = """
def look_self():
    \"\"\"It is dark.\"\"\"
    player.tell('It is too dark to see.')
"""


def test_a_room_whose_look_self_sends_no_card_still_has_the_world_say_where_the_player_is(game):
    start = game.sys("start_room")
    assert game.do("Alice", "@dig down to The Cellar") == ("done", None)
    cellar = game.named("The Cellar")
    verb(game, cellar, DARK)
    up = exit_of(game, cellar, "up")
    game.heard()
    assert game.do("Alice", "down") == ("done", None)
    told = events(game, "Alice")
    assert told == [
        place(game, cellar, [way(game, up)]),  # location still sent regardless of custom look
        {"type": "text", "text": "You go down.", "run": ANY},
        {"type": "text", "text": "It is too dark to see.", "run": ANY},
    ]
    assert game.do("Alice", "look") == ("done", None)
    assert events(game, "Alice") == [{"type": "text", "text": "It is too dark to see.", "run": ANY}]
    assert start != cellar


def test_a_room_looked_at_from_elsewhere_is_a_card_and_says_nothing_of_where_the_player_is(game):
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    garden = game.named("The Garden")
    game.heard()
    # Looking at a remote room by #ID emits a room card with name and description (no contents/people)
    # and no location event, so the client keeps the player's current location.
    assert game.do("Alice", f"look #{start}") == ("done", None)
    seen = "The First Room\nA bare room. Anyone can @dig an exit from it."
    assert events(game, "Alice") == [
        {
            "type": "text",
            "kind": "room",
            "run": ANY,
            "text": seen,
            "parts": [{"id": start, "name": "The First Room", "kind": "room"}, seen[14:]],
        }
    ]
    # Looking at a remote thing emits plain text lines with its name marked.
    bob = game.players["Bob"]
    assert game.do("Alice", f"look #{bob}") == ("done", None)
    seen = "Bob\nA person with no description yet."
    assert events(game, "Alice") == [
        {
            "type": "text",
            "text": seen,
            "parts": [{"id": bob, "name": "Bob", "kind": "player"}, seen[3:]],
            "run": ANY,
        }
    ]
    # Calling a room's look_self programmatically for another player also emits a room card.
    assert game.server.command(game.players["Bob"], garden, "look_self") == ("done", None)
    told = events(game, "Bob")
    assert card(told)["id"] == garden and len(told) == 1
    assert located(game) == {}


# -- get_display_exits ------------------------------------------------------------------------------

# Custom maze room exposing virtual directions handled by huh rather than exit objects.
MAZE_EXITS = """
def get_display_exits():
    \"\"\"The twisty passages, as they are now.\"\"\"
    return inherited() + [{'direction': way} for way in this.ways]
"""
MAZE_HUH = """
def huh(line):
    \"\"\"Wander, if the line is a passage.\"\"\"
    word = line.strip().lower()
    if word not in this.ways:
        inherited(line)
        return
    this.ways = this.ways[1:] + this.ways[:1]
    player.tell('You wander ' + word + '. The passages shift.')
    this.tell_exits()
"""


def maze(game: Game) -> tuple[int, int]:
    """Create Alice's maze room east of start and move her in; return ``(maze, back_exit)``."""
    assert game.do("Alice", "@dig east to The Maze") == ("done", None)
    room = game.named("The Maze")
    game.db.add_prop(room, "ways", ["left", "right"], owner=game.players["Alice"], perms="rc")
    verb(game, room, MAZE_EXITS)
    verb(game, room, MAZE_HUH)
    assert game.do("Alice", "east") == ("done", None)
    game.heard()
    return room, exit_of(game, room, "west")


def test_a_maze_whose_ways_are_no_exits_shows_them_in_the_row_and_exits_alike(game):
    room, west = maze(game)
    ways = [way(game, west), {"direction": "left", "id": None}, {"direction": "right", "id": None}]
    # @exits and location events list the same custom exits; the room card lists none.
    game.server.locate(game.players["Alice"])
    assert located(game)["Alice"] == [place(game, room, ways)]
    assert game.do("Alice", "look") == ("done", None)
    assert "exits" not in card(events(game, "Alice"))
    assert game.do("Alice", "@exits") == ("done", None)
    start = game.sys("start_room")
    assert game.heard()["Alice"] == [
        "Obvious exits:",
        f"    west to The First Room (#{start})",
        "    left",
        "    right",
    ]
    # Typing a custom direction runs the maze's huh verb, rotates exits, and sends updated location events
    # to everyone in the room.
    assert game.do("Alice", "left") == ("done", None)
    told = events(game, "Alice")
    assert told[0] == {"type": "text", "text": "You wander left. The passages shift.", "run": ANY}
    assert told[1] == place(
        game, room, [way(game, west), {"direction": "right", "id": None}, {"direction": "left", "id": None}]
    )
    assert game.where(game.players["Alice"]) == room
    # Moving into the maze sends custom exits in the location event before the room card.
    assert game.do("Alice", "west") == ("done", None)
    game.heard()
    assert game.do("Alice", "east") == ("done", None)
    assert events(game, "Alice")[0]["exits"] == [
        way(game, west),
        {"direction": "right", "id": None},
        {"direction": "left", "id": None},
    ]


def test_the_generic_rooms_get_exits_gives_its_obvious_exits_as_the_world_reads_them(game):
    start = game.sys("start_room")
    for line in ("@dig north to The Garden", "@dig east to The Shed", "@dig west to The Pantry"):
        assert game.do("Alice", line) == ("done", None)
    north, east, west = (exit_of(game, start, d) for d in ("north", "east", "west"))
    game.db.set_value(east, "obvious", False)  # hidden exits are omitted by default
    game.server.persist()  # persisting direct DB edits notifies everyone in the room
    assert located(game)["Alice"][-1]["exits"] == [way(game, north), way(game, west)]
    # Default get_display_exits matches exits_of() without running extra verbs: obvious exits only.
    ask = "def ways(room):\n    return [room.get_display_exits(), exits_of(room)]\n"
    wizards(game, "ways", ask)
    frames = game.server.runtime.stats["frames"]
    kind, (called, read) = game.server.command(game.players["Alice"], SYS, "ways", [objref(start)])
    assert called == [objref(north), objref(west)]
    assert read == [
        {"direction": "north", "exit": objref(north)},
        {"direction": "west", "exit": objref(west)},
    ]
    # Only ways and get_display_exits ran; exits_of() ran no verb frame.
    assert game.server.runtime.stats["frames"] - frames == 2
    # @exits and location events match exits_of().
    assert game.do("Alice", "@exits") == ("done", None)
    garden, pantry = game.named("The Garden"), game.named("The Pantry")
    assert game.heard()["Alice"] == [
        "Obvious exits:",
        f"    north to The Garden (#{garden})",
        f"    west to The Pantry (#{pantry})",
    ]
    game.server.command(WIZARD, start, "tell_exits")
    assert located(game) == {}  # identical exit list is not re-sent


# Broken or invalid get_display_exits implementations fall back to the room's obvious exits.
BROKEN = {
    "raises": "def get_display_exits():\n    return 1 / 0\n",
    "no list": "def get_display_exits():\n    return 'north'\n",
    "a number": "def get_display_exits():\n    return [{'direction': 'up'}, 7]\n",
    "no direction": "def get_display_exits():\n    return [{'way': 'up'}]\n",
    "a blank one": "def get_display_exits():\n    return [{'direction': '  '}]\n",
    "no exit": "def get_display_exits():\n    return [player]\n",  # object without a direction property
}


@pytest.mark.parametrize("how", list(BROKEN))
def test_a_get_exits_that_fails_or_gives_what_will_not_do_falls_back_to_the_obvious_exits(game, how):
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    south = exit_of(game, garden, "south")
    game.db.add_verb(garden, "get_display_exits", BROKEN[how], owner=game.players["Alice"])
    game.heard()
    assert game.do("Alice", "north") == ("done", None)
    told = events(game, "Alice")
    assert told[0] == place(game, garden, [way(game, south)])
    assert card(told)["id"] == garden  # room card still renders normally
    assert game.do("Alice", "@exits") == ("done", None)
    assert game.heard()["Alice"] == ["Obvious exits:", f"    south to The First Room (#{start})"]


def test_a_get_exits_that_fails_with_fail_ends_the_task_as_under_any_verb(game):
    # Like get_display_name, an explicit fail() is a veto rather than a fallback error.
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    game.db.add_verb(
        garden,
        "get_display_exits",
        "def get_display_exits():\n    fail('The fog is too thick.')\n",
        owner=game.players["Alice"],
    )
    assert game.do("Alice", "north") == ("failed", "The fog is too thick.")
    assert game.where(game.players["Alice"]) == garden  # move still succeeds; only exit display failed


def test_a_get_exits_may_list_what_it_likes_in_its_order_and_a_recycled_exit_is_left_out(game):
    start = game.sys("start_room")
    for line in ("@dig north to The Garden", "@dig east to The Shed"):
        assert game.do("Alice", line) == ("done", None)
    north, east = exit_of(game, start, "north"), exit_of(game, start, "east")
    game.db.set_value(east, "obvious", False)
    # A custom get_display_exits can include non-obvious exits in custom order and virtual entries while
    # stripping extra dict keys.
    shown = (
        "def get_display_exits():\n"
        f"    return [Obj({east}), Obj({north}), {{'direction': 'up', 'note': 'a ladder'}}]\n"
    )
    game.db.add_verb(start, "get_display_exits", shown, owner=WIZARD)
    game.heard()
    game.server.command(WIZARD, start, "tell_exits")
    ways = [way(game, east), way(game, north), {"direction": "up", "id": None}]
    assert located(game)["Alice"][0]["exits"] == ways
    game.db.recycle(east)  # recycled exit still returned by custom get_display_exits
    game.server.command(WIZARD, start, "tell_exits")
    assert located(game)["Alice"][0]["exits"] == [way(game, north), {"direction": "up", "id": None}]


def test_the_location_event_cuts_what_it_says_and_the_card_names_the_room_whole(game):
    # Location events truncate long room names and exit labels; the room card preserves the full name
    # in its Text so the client can truncate visually without losing the full name.
    start = game.sys("start_room")
    long = "a" * 300
    shown = f"def get_display_exits():\n    return [{{'direction': {long!r}}}] * 40\n"
    game.db.add_verb(start, "get_display_exits", shown, owner=WIZARD)
    game.db.set_value(start, "name", "N" * 250)
    game.server.command(WIZARD, start, "tell_exits")
    [event] = located(game)["Alice"]
    assert len(event["exits"]) == 30 and event["exits"][0] == {"direction": "a" * 77 + "...", "id": None}
    assert event["name"] == "N" * 197 + "..."
    assert game.do("Alice", "look") == ("done", None)
    shown = card(events(game, "Alice"))
    assert shown["parts"][0] == {"id": start, "name": "N" * 250, "kind": "room"}
