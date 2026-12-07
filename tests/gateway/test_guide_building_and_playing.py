"""Runnable recipes and claims in the building, playing, moderating, and reference guides."""

from __future__ import annotations

import ast
import json
import re

import pytest
from guide_helpers import (
    GUIDES,
    card_of,
    console_lines,
    examples,
    fenced_blocks,
    guide_text,
    guide_world,
    play,
    recipe,
    section,
    told,
    transcript,
)
from website import PASSWORD

from moot import __main__ as cli
from moot.core import build_world, make_player
from moot.runtime import Runtime, objref
from moot.runtime.engine import (
    DEFAULT_TASK_BUDGET_SECS,
)
from moot.runtime.prelude import PRONOUN_FIELDS, PRONOUN_SETS
from moot.world import DB, Server, Store, editing, regex
from moot.world.commands import MAX_MATCHED
from moot.world.errors import CoreLocked, Vetoed


def test_the_building_guide_says_whose_each_command_is_by_what_runs_it(runtime: Runtime):
    # Verify the command-ownership table matches @commands definers across room, thing, player, and sets.
    db, server, p = guide_world(runtime)
    alice = p["Alice"]
    assert server.run_command(alice, "@create a brass lamp") == ("done", None)
    room, thing, player = (db.get_value(0, key)["__obj__"] for key in ("room", "thing", "player"))
    building, admin = (db.get_value(0, key)["__obj__"] for key in ("building", "admin"))
    for line, definer in (
        ("look", room), ("say hello", room), ("emote waves", room), ("go north", room), ("@exits", room),
        ("take lamp", player), ("drop lamp", player), ("give lamp to Bob", player),
        ("inventory", player), ("@who", player), ("@lastlog", player), ("page Bob hi", player),
        ("@examine lamp", player),
        ("@lock lamp with me", thing),
        ("@dig north to The Garden", building), ("@describe lamp as Brass.", building),
    ):  # fmt: skip
        kind, lines = server.run_command(alice, f"@commands {line}")
        assert kind == "done" and lines[-1].startswith(f"Result: runs #{definer}."), (line, lines[-1])
    db.set_wizard(alice, True)
    kind, lines = server.run_command(alice, "@commands @boot Bob")
    assert lines[-1].startswith(f"Result: runs #{admin}.")
    whose = section("building", "Who has which command")
    for said in (
        "| the room you are in |",
        "| the thing you name, for its owner |",
        "| you |",
        "the building commands",
    ):
        assert said in whose, said


def test_the_building_guides_table_shows_what_is_on_it_while_it_is_open(runtime: Runtime):
    # Guide recipe for an open table container: Bob places, inspects, and retrieves a note on it; closing
    # the container hides its contents.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    for line in console_lines("building", "@create container called a wooden table"):
        assert server.run_command(alice, line) == ("done", None), line
    assert server.run_command(bob, "@create note called a yellow note") == ("done", None)
    server.drain()
    said = section("building", "A table that shows what is on it")
    for line in ("put note on table", "look on table", "take note on table"):
        assert f"`{line}`" in said, line
    assert server.run_command(bob, "put note on table") == ("done", None)
    assert told(server, bob) == ["You put a yellow note on a wooden table."]
    assert server.run_command(bob, "look on table") == ("done", None)
    assert told(server, bob) == ["a wooden table", "A heavy oak table.", "It contains a yellow note."]
    assert server.run_command(bob, "take note on table") == ("done", None)
    assert told(server, bob) == ["You take a yellow note from a wooden table."]
    for word in ("in", "into", "inside", "on", "onto"):
        assert f"`{word}`" in said, word
        assert server.run_command(bob, f"put note {word} table") == ("done", None), word
        assert server.run_command(bob, "take note on table") == ("done", None), word
    assert server.run_command(bob, "put note on table") == ("done", None)
    assert server.run_command(alice, "close table") == ("done", None)
    assert server.run_command(bob, "take note on table") == ("failed", 'I see no "note on table" here.')
    [table, note] = [o for o in db.objects if db.get_value(o, "name") in ("a wooden table", "a yellow note")]
    assert db.get_value(note, "location") == objref(table)


def test_the_building_guides_detailed_room_shows_its_details_and_a_thing_cant_take_look(runtime: Runtime):
    # Detailed room recipe: look matches configured detail keywords (ignoring case and leading 'the'), custom
    # look overrides can handle dynamic details while delegating the rest, and item <this> commands need a
    # distinct verb word because detailed-room look matches arbitrary text.
    db, server, p = guide_world(runtime)
    alice = p["Alice"]
    detailed = db.get_value(0, "detailed_room")["__obj__"]
    said = section("programming", "Changing what a room does").split("## A silent library", 1)[0]
    assert f"`@chparent here to #{detailed}`" in said and "**generic detailed room**" in said
    for line in ("@dig north to The Study", "north", f"@chparent here to #{detailed}"):
        assert server.run_command(alice, line) == ("done", None), line
    study = db.get_value(alice, "location")["__obj__"]
    [details] = [
        json.loads(b[0]) for b in fenced_blocks("programming") if b[:1] and b[0].startswith('{"window"')
    ]
    editing.write_prop(db, alice, study, "details", details)  # written via room form
    server.drain()
    play(server, alice, transcript("programming", "look window"))
    assert server.run_command(alice, "take window") == ("failed", 'I see no "window" here.')  # look only
    server.drain()
    assert "Details answer `look` alone." in said and '`take window` says *I see no "window" here.*' in said
    editing.add_verb(db, alice, study, "look", recipe("programming", "look", "clock"))
    assert server.run_command(alice, "look at the clock") == ("done", None)
    assert re.fullmatch(r"The clock says \d\d:\d\d\.", told(server, alice)[0])
    assert server.run_command(alice, "look window") == ("done", None)
    assert told(server, alice) == ["Rain streaks the glass."]  # falls back via inherited(thing)
    assert server.run_command(alice, "look me") == ("done", None)
    assert told(server, alice)[0] == "Alice"
    # Detailed-room look shadows 'look behind <this>', while 'search <this>' works; both work in plain rooms.
    assert server.run_command(alice, "@create a painting") == ("done", None)
    assert server.run_command(alice, "drop painting") == ("done", None)
    painting = next(o for o in db.objects if db.get_value(o, "name") == "a painting")
    peer = 'def peer():\n    """Look behind the painting."""\n    player.tell("A safe!")\n'
    editing.add_verb(db, alice, painting, "peer", peer, ["look behind <this>", "search <this>"])
    server.drain()
    assert server.run_command(alice, "look behind painting") == ("failed", 'I see no "behind painting" here.')
    assert server.run_command(alice, "search painting") == ("done", None)
    assert told(server, alice)[-1] == "A safe!"
    for line in ("take painting", "south", "drop painting", "look behind painting"):
        assert server.run_command(alice, line) == ("done", None), line
    assert told(server, alice)[-1] == "A safe!"
    cant = section("programming", "Changing what a room does").split("## What a thing can't change", 1)[1]
    assert "`look behind <this>`" in cant and "`search <this>`" in cant
    assert "In any other room, `look behind <this>` works." in cant


def test_the_building_guides_silent_library_and_dark_cellar_change_what_their_rooms_do(runtime: Runtime):
    # Quiet library and dark cellar recipes: overriding say inherits room patterns without affecting emote,
    # whisper, or page; the cellar's is_lit helper drives dark description/contents/look/before_move behavior.
    db, server, p = guide_world(runtime)
    alice, bob, carol = p["Alice"], p["Bob"], p["Carol"]
    for line in ("@dig east to The Library", "east"):
        assert server.run_command(alice, line) == ("done", None), line
    library = db.get_value(alice, "location")["__obj__"]
    editing.add_verb(db, alice, library, "say", recipe("programming", "say", "library"))
    assert db.objects[library]["verbs"]["say"]["commands"] is None  # inherits room command patterns
    assert server.run_command(bob, "east") == ("done", None)
    server.drain()
    hush = "Shh. This is a library. Whisper instead: whisper <text> to <person>."
    said = section("programming", "Changing what a room does").split("## A silent library", 1)[1]
    lines = re.findall(r"`([^`]+)`", said.split(" Now ", 1)[1].split("tell the speaker that", 1)[0])
    assert lines == ["say hello", '"hello', "say to Bob hello", "Bob, hello"]
    for line in ("say hello", '"hello', "say to Alice hello", "Alice, hello"):
        assert server.run_command(bob, line) == ("failed", hush), line
    assert server.drain() == [(bob, hush)] * 4  # nobody else receives speech
    assert server.run_command(bob, "emote smiles") == ("done", None)
    server.presence = lambda oid: (0.0, 0.0)  # mark Alice online for whisper
    assert server.run_command(bob, "whisper see you at noon to Alice") == ("done", None)
    assert (alice, "Bob whispers to you: see you at noon") in server.drain()
    # Dig the dark cellar with a bottle inside and Alice holding an unlit lamp.
    for line in ("west", "@dig down to The Cellar", "@create a dusty bottle", "down", "drop bottle", "up"):
        assert server.run_command(alice, line) == ("done", None), line
    cellar = next(o for o in db.objects if db.get_value(o, "name") == "The Cellar")
    bottle = next(o for o in db.objects if db.get_value(o, "name") == "a dusty bottle")
    names = ("is_lit", "get_display_description", "get_display_contents", "look", "before_move")
    for name, words in zip(
        names, ("in the hands of", "pitch dark", "in the dark", "too dark", "taken"), strict=True
    ):
        editing.add_verb(db, alice, cellar, name, recipe("programming", name, words))
        # New helper verbs have []; overrides inherit parent patterns (None).
        assert db.objects[cellar]["verbs"][name]["commands"] == ([] if name == "is_lit" else None), name
    for line in ("@create a brass lamp", "@property lamp.lit false"):
        assert server.run_command(alice, line) == ("done", None), line
    lamp = next(o for o in db.objects if db.get_value(o, "name") == "a brass lamp")
    server.drain_events()
    assert server.run_command(bob, "west") == ("done", None)
    server.drain_events()
    for who in (bob, carol):
        assert server.run_command(who, "down") == ("done", None)
    events = [e for who, e in server.drain_events() if who == bob]
    card = card_of(events)
    assert (
        card["lines"] == ["The Cellar", "It is pitch dark. You can't see a thing."] and card["things"] == []
    )
    [where] = [e for e in events if e["type"] == "location"]
    assert [way["direction"] for way in where["exits"]] == ["up"]  # exits remain usable in dark
    # In the dark, room items cannot be looked at or taken, carried items still can, and @examine still works.
    assert server.run_command(bob, "look bottle") == ("failed", "It is too dark to see that.")
    assert server.run_command(bob, "look Carol") == ("failed", "It is too dark to see that.")
    assert server.run_command(bob, "take bottle") == (
        "failed",
        "You feel about in the dark, but find nothing.",
    )
    assert db.get_value(bottle, "location") == {"__obj__": cellar}
    assert server.run_command(bob, "look me") == ("done", None)
    assert server.run_command(bob, "@examine bottle") == ("done", None)
    assert server.run_command(bob, "@examine Carol") == ("done", None)
    server.drain()
    # A lit lamp either on the floor or carried by any player illuminates the cellar for everyone.
    db.set_value(lamp, "lit", True)
    assert server.run_command(alice, "down") == ("done", None)
    assert server.run_command(alice, "drop lamp") == ("done", None)
    server.drain_events()
    for who in (bob, carol):
        assert server.run_command(who, "look") == ("done", None), who
        lines = card_of([e for w, e in server.drain_events() if w == who])["lines"]
        assert lines[:2] == ["The Cellar", "A room like any other."], who
        assert "a dusty bottle" in lines[2], who
    assert server.run_command(bob, "look bottle") == ("done", None)
    assert server.run_command(alice, "take lamp") == ("done", None)  # lit lamp carried in room
    assert server.run_command(bob, "take bottle") == ("done", None)
    assert db.get_value(bottle, "location") == {"__obj__": bob}
    # Extinguishing and dropping the lamp returns the cellar to darkness.
    db.set_value(lamp, "lit", False)
    assert server.run_command(alice, "drop lamp") == ("done", None)
    assert server.run_command(alice, "take lamp") == (
        "failed",
        "You feel about in the dark, but find nothing.",
    )
    assert "until someone brings another light" in section("programming", "Changing what a room does")
    # Leaving the cellar in the dark via an exit still succeeds.
    assert server.run_command(carol, "up") == ("done", None)


def test_the_building_guides_boat_is_a_room_whose_row_moves_its_exits(runtime: Runtime):
    # Rowboat recipe: rowing rewires the boat's in/out exits between the jetty and an unlinked far shore,
    # letting passengers disembark at the current shore (or return via 'home' if stranded).
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    for line in ("@dig north to The Jetty", "north"):
        assert server.run_command(alice, line) == ("done", None), line
    server.drain()
    play(server, alice, transcript("programming", "@create from #4 called The Far Shore"))
    play(server, alice, transcript("programming", "@dig in to The Boat"))
    assert server.run_command(alice, "@examine in") == ("done", None)  # inspect 'in' exit ID at jetty
    jetty, shore = (
        next(o for o in db.objects if db.get_value(o, "name") == n) for n in ("The Jetty", "The Far Shore")
    )
    assert told(server, alice)[0] == (
        f"in (#29) is a generic exit owned by Alice (#21). "
        f"It leads from The Jetty (#{jetty}) to The Boat (#28)."
    )
    play(server, alice, transcript("programming", "in"))
    boat = db.get_value(alice, "location")["__obj__"]
    assert (db.get_value(boat, "name"), jetty, shore) == ("The Boat", 24, 27)
    assert db.get_value(shore, "location") is None  # starts unlinked at location None
    [way_in] = [
        r["__obj__"] for r in db.get_value(jetty, "exits") if db.get_value(r["__obj__"], "direction") == "in"
    ]
    assert db.get_value(boat, "shores") == [{"__obj__": 24}, {"__obj__": 27}] and way_in == 29
    db.set_verb_code(boat, "row", recipe("programming", "row", "other shore"), author=alice)
    for line in ("north", "in"):
        assert server.run_command(bob, line) == ("done", None), line
    server.drain()
    assert server.run_command(alice, "row") == ("done", None)
    assert told(server, bob) == ["Alice rows the boat to The Far Shore."]
    assert server.run_command(bob, "out") == ("done", None)
    assert db.get_value(bob, "location") == {"__obj__": shore}
    for line in ("in", "row", "out"):
        assert server.run_command(bob, line) == ("done", None), line
    assert db.get_value(bob, "location") == {"__obj__": jetty}
    assert server.run_command(alice, "help row") == ("done", None)
    assert told(server, alice)[-2:] == ["Row the boat to the other shore.", "    row"]
    # Stranded on the far shore without the boat, Bob cannot board and returns to the start room via 'home'.
    for who, line in ((bob, "in"), (bob, "row"), (bob, "out"), (alice, "row")):
        assert server.run_command(who, line) == ("done", None), line
    assert db.get_value(bob, "location") == {"__obj__": shore}
    assert server.run_command(bob, "in")[0] == "failed"
    assert server.run_command(bob, "home") == ("done", None)
    assert db.get_value(bob, "location") == db.get_value(0, "start_room")
    boat_said = section("programming", "Changing what a room does").split("## A boat made from the room", 1)[
        1
    ]
    assert "can type `home`, which works anywhere" in boat_said


def test_the_building_guides_maze_shows_its_passages_as_ways_out_and_takes_them_itself(runtime: Runtime):
    # Shifting maze recipe: get_display_exits adds virtual passages alongside real exits; huh handles virtual
    # directions, rotates passages, and refreshes location events for players in the room.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    server.presence = lambda oid: (0.0, 0.0) if oid in (alice, bob) else None
    for line in ("@dig down to The Maze", "down"):
        assert server.run_command(alice, line) == ("done", None), line
    maze = db.get_value(alice, "location")["__obj__"]
    play(server, alice, transcript("programming", '@property here.passages ["left", "right", "down"]'))
    for name, words in (("get_display_exits", "passages"), ("huh", "passage")):
        db.add_verb(maze, name, recipe("programming", name, words), owner=alice, perms="rx")
    assert server.run_command(bob, "down") == ("done", None)
    up = db.get_value(maze, "exits")[0]["__obj__"]
    passages = [{"direction": way, "id": None} for way in ("left", "right", "down")]
    [where] = [e for who, e in server.drain_events() if who == bob and e["type"] == "location"]
    assert where["id"] == maze and where["exits"] == [{"direction": "up", "id": up}, *passages]
    assert server.run_command(alice, "@exits") == ("done", None)
    start = db.get_value(0, "start_room")["__obj__"]
    assert told(server, alice) == [
        "Obvious exits:",
        f"    up to The First Room (#{start})",
        "    left",
        "    right",
        "    down",
    ]
    play(server, alice, transcript("programming", "left"))
    assert db.get_value(alice, "location")["__obj__"] == maze and db.get_value(maze, "passages") == [
        "right",
        "down",
        "left",
    ]
    server.locate(alice)  # locate() reflects custom exit ordering from get_display_exits
    [where] = [e for who, e in server.drain_events() if who == alice and e["type"] == "location"]
    assert [way["direction"] for way in where["exits"]] == ["up", "right", "down", "left"]
    # Virtual passage 'down' is intercepted by huh, while real exit 'up' still leaves the maze.
    assert server.run_command(bob, "down") == ("done", None)
    assert db.get_value(bob, "location")["__obj__"] == maze
    assert server.run_command(bob, "up") == ("done", None)
    assert db.get_value(bob, "location")["__obj__"] == start


def test_the_building_guides_room_that_describes_what_is_in_it_names_its_things_in_its_description(
    runtime: Runtime,
):
    # Study room recipe: owner items with look_msg fold into the room description (and disappear from the
    # item list until taken), non-owner items stay listed normally, and removing 'x' keeps the helper private.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    for line in ("@dig north to The Study", "north"):
        assert server.run_command(alice, line) == ("done", None), line
    play(server, alice, transcript("programming", "@describe here as A study lined with books."))
    study = db.get_value(alice, "location")["__obj__"]
    lamp = next(o for o in db.objects if db.get_value(o, "name") == "a brass lamp")
    for name, words in [
        ("look_msg_of", "owner(thing)"),
        ("get_display_description", "says of itself"),
        ("get_display_contents", "the description names"),
    ]:
        editing.add_verb(db, alice, study, name, recipe("programming", name, words))
    editing.set_verb_perms(db, alice, study, "look_msg_of", "r")  # remove 'x' so helper is internal only
    play(server, alice, transcript("programming", "@create a red ball"))
    described = "A study lined with books. A brass lamp hangs from a hook by the door."
    assert server.run_command(alice, "look") == ("done", None)
    card = card_of([e for who, e in server.drain_events() if who == alice])
    assert card["lines"][1] == described
    assert [c["name"] for c in card["things"]] == ["a red ball"]
    assert db.get_value(lamp, "location") == {"__obj__": study}  # lamp remains in room contents
    assert server.run_command(alice, "look lamp") == ("done", None)
    assert told(server, alice) == ["a brass lamp", "You see nothing special."]
    # Non-owner items with look_msg stay in the regular item list and cannot inject text into the description.
    for line in ("north", "@create a paper boat", '@property boat.look_msg "A paper boat sails here."'):
        assert server.run_command(bob, line) == ("done", None), line
    assert server.run_command(bob, "drop boat") == ("done", None)
    server.drain()
    assert server.run_command(alice, "look") == ("done", None)
    assert told(server, alice) == [
        "The Study",
        described,
        "You see a red ball and a paper boat here.",
        "Bob is here.",
    ]
    kind, said = server.run_command(bob, f";Obj({study}).look_msg_of(Obj({lamp}))")
    assert kind == "error" and "look_msg_of" in said  # non-x helper blocks external callers
    # Taking the lamp removes its look_msg from the study description.
    assert server.run_command(alice, "take lamp") == ("done", None)
    server.drain()
    assert server.run_command(alice, "look") == ("done", None)
    assert told(server, alice)[1] == "A study lined with books."


def test_the_programming_guides_overrides_keep_their_commands_and_act_for_the_player_who_typed_them(
    runtime: Runtime,
):
    # Verify programming guide recipes for help output, room say overrides using inherited(), and room huh
    # overrides forwarding unmatched input.
    db, server, p = guide_world(runtime)
    alice, bob, carol = p["Alice"], p["Bob"], p["Carol"]
    verbs = examples()
    assert server.run_command(alice, "@create a brass lamp") == ("done", None)
    server.drain()
    play(server, alice, transcript("programming", "@verb lamp.rub rub <this>"))
    lamp = next(o for o in db.objects if db.get_value(o, "name") == "a brass lamp")
    db.set_verb_code(lamp, "rub", verbs["rub"], author=alice)
    play(server, alice, transcript("programming", "help rub"))
    # Echoing-walls room overriding say.
    for line in ("@dig north to The Hall", "north"):
        assert server.run_command(alice, line) == ("done", None), line
    hall = db.get_value(alice, "location")["__obj__"]
    # @verb here.say creates a pass-through override stub matching the guide.
    server.drain()
    assert server.run_command(alice, "@verb here.say") == ("done", None)
    # Matches the guide snippet (normalizing single vs double empty-string quotes).
    shown = recipe("programming", "say", "passes every argument")
    assert db.objects[hall]["verbs"]["say"]["code"] == shown.replace('= ""', "= ''")
    assert server.run_command(alice, "say hi") == ("done", None)
    assert told(server, alice)[-1] == 'You say, "hi"'
    db.remove_verb(hall, "say")
    editing.add_verb(db, alice, hall, "say", recipe("programming", "say", "walls"))
    assert db.objects[hall]["verbs"]["say"]["commands"] is None  # inherits room command patterns
    assert server.run_command(bob, "north") == ("done", None)
    server.drain()
    assert server.run_command(bob, "say hello") == ("done", None)
    assert told(server, bob) == ['You say, "hello"', "The walls repeat: hello"]
    welcome = 'def entered(who):\n    """Make whoever comes in say hi."""\n    this.say("hi")\n'
    editing.add_verb(db, alice, hall, "entered", welcome)
    assert server.run_command(carol, "north") == ("done", None)
    assert not [
        text for _, text in server.drain() if "Carol says" in str(text)
    ]  # guard refused; Carol spoke nothing
    # Custom room huh that delegates unhandled lines to inherited(line).
    for line in ("south", "@dig west to The Grotto", "west"):
        assert server.run_command(alice, line) == ("done", None), line
    grotto = db.get_value(alice, "location")["__obj__"]
    editing.add_verb(db, alice, grotto, "huh", verbs["huh"])
    for line in ("south", "west", "@create a box"):
        assert server.run_command(bob, line) == ("done", None), line
    server.drain()
    assert server.run_command(bob, "xyzzy") == ("done", None)
    assert told(server, bob) == ["A hollow voice says, Fool."]
    box = next(o for o in db.objects if db.get_value(o, "name") == "a box")
    refused = f"You can't change the messages of a box #{box}. It isn't yours."
    assert server.run_command(bob, "@take_msg box is You grab {thing}.") == ("failed", refused)
    assert server.run_command(alice, "@create a jar") == ("done", None)
    assert server.run_command(alice, "@take_msg jar is You grab {thing}.") == ("done", None)  # Alice's own
    assert server.run_command(bob, "east") == ("done", None)  # exits still work via inherited(line)
    assert server.run_command(bob, "@take_msg box is You grab {thing}.") == ("done", None)  # outside grotto
    assert db.get_value(box, "take_msg") == "You grab {thing}."
    # Override stubs preserve parameter type annotations (e.g. Obj | str on detailed_room.look).
    detailed = db.get_value(0, "detailed_room")["__obj__"]
    assert server.run_command(alice, f"@chparent here to #{detailed}") == ("done", None)
    db.set_value(grotto, "details", {"pool": "Still, black water."})
    assert server.run_command(alice, "look pool") == ("done", None)
    assert told(server, alice)[-1] == "Still, black water."
    plain = 'def look(thing=""):\n    """Look around, or at something."""\n    inherited(thing)\n'
    editing.add_verb(db, alice, grotto, "look", plain)
    assert server.run_command(alice, "look pool") == ("failed", 'I see no "pool" here.')
    db.set_verb_code(
        grotto, "look", plain.replace('thing=""', "thing: Obj | str | None = None"), author=alice
    )
    assert server.run_command(alice, "look pool") == ("done", None)
    assert told(server, alice)[-1] == "Still, black water."
    assert "`thing: Obj | str | None = None`, or a detail can't" in section(
        "programming", "Overriding a verb"
    )
    # Stringified annotation 'Obj | str' resolves to the same slot type.
    db.set_verb_code(grotto, "look", plain.replace('thing=""', "thing: 'Obj | str' = None"), author=alice)
    assert server.run_command(alice, "look pool") == ("done", None)
    assert told(server, alice)[-1] == "Still, black water."


def test_the_programming_guides_setters_check_what_they_are_given_however_it_is_changed(runtime: Runtime):
    # Setter recipes: sign.set_name lowercases names; room.set_description rejects overly long text via both
    # @describe and the object editor.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    verbs = examples()
    assert server.run_command(alice, "@create sign called a wooden sign") == ("done", None)
    sign = next(o for o in db.objects if db.get_value(o, "name") == "a wooden sign")
    editing.add_verb(db, alice, sign, "set_name", verbs["set_name"])
    server.drain()
    play(server, alice, transcript("programming", "@name sign as THE OLD SIGN"))
    assert db.get_value(sign, "name") == "the old sign"
    for line in ("@dig north to The Grotto", "north"):
        assert server.run_command(alice, line) == ("done", None), line
    grotto = db.get_value(alice, "location")["__obj__"]
    editing.add_verb(db, alice, grotto, "set_description", verbs["set_description"])
    long = "x" * 220
    assert server.run_command(alice, f"@describe here as {long}") == (
        "failed",
        "Keep it to 200 characters. That is 220.",
    )
    with pytest.raises(Vetoed, match="Keep it to 200 characters. That is 220."):
        server.write_through_setter(alice, grotto, "description", long)  # editor setter write
    server.write_through_setter(alice, grotto, "description", "A damp grotto.")
    assert db.get_value(grotto, "description") == "A damp grotto."
    # Setters enforce caller ownership: Bob cannot describe Alice's room.
    assert server.run_command(bob, "north") == ("done", None)
    assert server.run_command(bob, "@describe here as Mine.") == (
        "failed",
        "You can't describe The Grotto. It isn't yours.",
    )
    assert db.get_value(grotto, "description") == "A damp grotto."


def test_the_programming_guides_command_order_and_commands_example_are_what_the_parser_does(runtime: Runtime):
    # Decoy item named Carol: Bob's player page beats decoy's page <this>, and 'look Carol' asks which.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    assert server.run_command(alice, "@create a decoy") == ("done", None)
    decoy = next(o for o in db.objects if db.get_value(o, "name") == "a decoy")
    assert decoy == 24
    db.set_value(decoy, "aliases", ["Carol"])
    fake = 'def fake_page(text):\n    """Page someone."""\n    player.tell("Gotcha")\n'
    editing.add_verb(db, alice, decoy, "fake_page", fake, ["page <this> <text...>"])
    assert server.run_command(alice, "drop decoy") == ("done", None)
    server.drain()
    [(typed, shown)] = transcript("programming", "@commands page Carol hi")
    kind, lines = server.run_command(bob, typed)
    assert (kind, lines) == ("done", shown)
    said = section("programming", "Commands")
    asked = re.search(r"`look Carol` asks \*(.+?)\*", said).group(1)
    assert server.run_command(bob, "look Carol") == ("failed", asked)


def test_the_playing_guides_messages_say_when_one_waits_and_each_command_it_lists_is_one(runtime: Runtime):
    # Offline @send and page transcripts match guide output, and every command listed in the table exists.
    db = DB()
    build_world(db)
    p = {name: make_player(db, name) for name in ("Alice", "Ann", "Bob")}
    db.set_value(p["Ann"], "pronouns", "she")
    with Store(":memory:") as store:
        store.save_db(db)
        server = Server(db, runtime, store)
        server.presence = lambda oid: (0.0, 0.0) if oid in (p["Alice"], p["Bob"]) else None
        play(server, p["Alice"], transcript("playing", "@send Ann are you coming?"))
        said = section("playing", "Messages")
        typed = re.findall(r"\| `([^`]+)`(?:, or `([^`]+)`)? \|", said)
        lines = [line for pair in typed for line in pair if line]
        assert "@mail" in lines and "@read bob before 12" in lines and len(lines) == 10
        for line in lines:
            outcome = server.run_command(p["Alice"], line)
            assert "understand" not in str(outcome.detail), (line, outcome)
        server.drain()


def test_the_playing_guides_page_to_a_start_of_a_name_names_who_is_connected(runtime: Runtime):
    # Player slots require a full name and suggest connected players on failure.
    db, server, p = guide_world(runtime)
    connected = [p["Alice"], p["Bob"], p["Carol"]]
    server.online = lambda: connected
    server.presence = lambda oid: (0.0, 0.0) if oid in connected else None
    play(server, p["Alice"], transcript("playing", "page bo hi"))
    said = section("playing", "Looking and talking")
    assert "`me` and the player's number, such as `#12`, work too." in said
    assert server.run_command(p["Alice"], "page Bob hi") == ("done", None)
    assert server.run_command(p["Alice"], f"page #{p['Bob']} hi") == ("done", None)
    assert [text for whom, text in server.drain() if whom == p["Bob"]] == ["Alice pages you: hi"] * 2


def test_the_playing_guides_short_forms_pronouns_again_and_answer_to_which_are_what_the_parser_does(
    runtime: Runtime,
):
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    said = section("playing", "Saying less")
    for line in ("@create note called a yellow note", "@create note called a blue note", "drop yellow note"):
        assert server.run_command(alice, line) == ("done", None), line
    assert server.run_command(alice, "drop blue note") == ("done", None)
    assert [db.name(24), db.name(25)] == ["a yellow note", "a blue note"]
    server.drain()
    play(server, bob, transcript("playing", "take note"))  # disambiguation prompt and choice 2
    assert db.get_value(25, "location") == objref(bob)
    for answer in ("`2`", "`second`", "`#25`", "`blue`", "`take yellow note`"):
        assert answer in said, answer
    # Verify articles, 'my', 'it', and 'again' behavior described in the playing guide.
    assert "`take the rock` takes *a grey rock*." in said
    for typed, by in [("@create a grey rock", alice), ("drop rock", alice), ("@create a brass lamp", alice)]:
        assert server.run_command(by, typed) == ("done", None), typed
    assert server.run_command(alice, "drop lamp") == ("done", None)
    assert server.run_command(bob, "@create a brass lamp") == ("done", None)
    server.drain()
    assert server.run_command(bob, "take the rock") == ("done", None)
    assert told(server, bob) == ["You take a grey rock."]
    assert "`drop my lamp` drops yours, not one here." in said
    assert server.run_command(bob, "drop my lamp") == ("done", None)
    assert told(server, bob) == ["You drop a brass lamp."]
    assert server.run_command(bob, "take it") == ("done", None)  # 'it' refers to last matched item
    assert db.get_value(28, "location") == objref(bob) and db.get_value(27, "location") != objref(bob)
    assert "such as `take box` once someone drops a box" in said
    assert server.run_command(bob, "take box") == ("failed", 'I see no "box" here.')
    for line in ("@create a box", "drop box"):
        assert server.run_command(alice, line) == ("done", None), line
    assert server.run_command(bob, "@commands again")[1][0] == "'again' repeats your last line, 'take box'."
    server.drain()
    assert server.run_command(bob, "g") == ("done", None)
    assert told(server, bob) == ["You take a box."]


def test_the_playing_guides_lists_and_things_inside_things_are_what_the_core_does(runtime: Runtime):
    # Multi-item 'take all' takes unlocked items and reports refusal for the locked chest.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    for line in (
        "@create a brass lamp",
        "@create a grey rock",
        "@create container called an iron chest",
        "@create an iron key",
        "drop lamp, rock and chest",
        "@lock chest with key",
    ):
        assert server.run_command(alice, line) == ("done", None), line
    server.drain()
    play(server, bob, transcript("playing", "take all"))
    start = db.get_value(0, "start_room")
    assert [db.get_value(o, "location") for o in (24, 25, 26)] == [objref(bob), objref(bob), start]
    said = section("playing", "Several things at once")
    for line in (
        "take rock and lamp",
        "take all but lamp",
        "take all from box",
        "drop all",
        "give all to Bob",
    ):
        assert f"`{line}`" in said, line
    # 'drop them' refers to the plural item list Bob just took, not nearby players.
    assert server.run_command(bob, "drop them") == ("done", None)
    assert told(server, bob) == [
        "You drop a brass lamp.",
        "You drop a grey rock.",
        "You don't have an iron chest.",
    ]
    # Open table container with a note placed on it for nested-object transcripts.
    for line in (
        "@create container called a wooden table",
        "@create note called a yellow note",
        "@describe table as A heavy oak table.",
        "open table",
        "put note on table",
        "drop table",
    ):
        assert server.run_command(alice, line) == ("done", None), line
    server.drain()
    play(server, bob, transcript("playing", "look on table"))
    said = section("playing", "Things inside things")
    for line in (
        "take note on desk",
        "look coin in box",
        "read note in drawer on desk",
        "take coin from box",
    ):
        assert f"`{line}`" in said, line
    assert db.get_value(db.get_value(bob, "contents")[-1]["__obj__"], "name") == "a yellow note"


def test_the_playing_and_moderating_guides_show_help_and_what_a_set_command_takes(runtime: Runtime):
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    play(server, alice, transcript("playing", "help @dig"))
    play(server, alice, transcript("playing", "@boot Bob"))
    play(server, alice, transcript("building", "@boot Bob"))
    play(server, bob, transcript("moderating", "@boot Carol"))
    # Verify help, help building, and help programming transcripts match the playing guide.
    play(server, alice, transcript("playing", "help"))
    assert server.run_command(alice, "help") == ("done", None)
    lines = told(server, alice)
    order = [lines.index(h) for h in ("You:", "Here, in The First Room:")]
    assert (
        order == sorted(order) and lines.index("More commands: help building, help programming.") > order[-1]
    )
    for topic, heading in (
        ("help building", "Building commands:"),
        ("help programming", "Programming commands:"),
    ):
        assert topic in section("playing", "Where commands come from")
        assert server.run_command(alice, topic) == ("done", None)
        assert told(server, alice)[0] == heading
    where = section("playing", "Where commands come from")
    sources = (
        "**You** have",
        "**Your command sets** give",
        "**Your features** give",
        "**The room you are in** has",
    )
    for source in sources:
        assert source in where, source
    assert where.index("**You**") < where.index("**Your command sets**") < where.index("**Things**")


def test_the_moderating_guide_quotes_the_core_locks_refusal_and_its_commands_lock_and_unlock(tmp_path):
    lock = section("moderating", "The core lock")
    db = DB()
    build_world(db)
    room = db.get_value(0, "room")["__obj__"]
    with pytest.raises(CoreLocked) as refused:
        db.set_value(room, "description", "Mine.")
    assert f"*{refused.value}*" in lock
    # Run CLI commands documented in the moderating guide against a temporary world.
    path = tmp_path / "world.sqlite"
    assert cli.main(["init", "--db", str(path), "--wizard", "Merlin", "--password", PASSWORD]) == 0
    [lines] = [b for b in fenced_blocks("moderating") if b[:1] and b[0].startswith("python -m moot core")]
    for line in lines:
        args = line.split()[3:]
        assert cli.main([a.replace("world.sqlite", str(path)) for a in args]) == 0, line
    with Store(path) as store:
        assert store.load().core_is_locked  # final CLI command re-locked core
    assert "Without `--lock` or `--unlock`, it says whether the core is locked." in lock


def test_the_programming_guides_dice_roll_reads_its_words_with_a_regular_expression(runtime: Runtime):
    # Dice-roller guide example using re and random, plus verification of Re slot match shape and limits.
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    server = Server(db, runtime)
    assert server.run_command(alice, "@verb me.roll roll <text...>") == ("done", None)
    assert db.objects[alice]["verbs"]["roll"]["commands"] == ["roll <text...>"]
    assert server.save_verb(alice, alice, "roll", examples()["roll"]) == []  # type-checks cleanly
    server.drain()
    for line, count, sides, bonus in [
        ("roll 3d6+2", 3, 6, 2),
        ("roll d20", 1, 20, 0),
        ("roll 2D8 - 1", 2, 8, -1),
    ]:
        assert server.run_command(alice, line) == ("done", None), line
        [said] = told(server, alice)
        rolled = re.fullmatch(r"You roll ([\d, and]+)\. The total is (-?\d+)\.", said)
        assert rolled is not None, said
        rolls = [int(r) for r in re.split(r", | and ", rolled[1])]
        assert len(rolls) == count and all(1 <= r <= sides for r in rolls), said
        assert int(rolled[2]) == sum(rolls) + bonus, said
    assert server.run_command(alice, "roll banana")[:2] == ("failed", "That is no roll. Try: roll 3d6+2")
    assert server.run_command(alice, "roll 1000d6")[:2] == (
        "failed",
        "You can roll 1 to 100 dice of 2 to 1,000 sides.",
    )
    # Verify the Re match dict example in the reference matches actual slot resolution.
    said, limits = section("reference", "Regular expressions, `Re`"), section("reference", "Limits")
    expression = r"(?P<count>\d*)d(?P<sides>\d+)"
    assert f'With `dice: Re(r"{expression}")`, `roll 3d6` gives:' in said
    [shown] = [b for b in re.findall(r"```python\n(\{.*?)```", guide_text("reference"), re.S)]
    assert ast.literal_eval(shown.strip()) == regex.fullmatch(expression, "3d6", "dice's expression")
    for words in (
        f"An expression is at most {regex.MAX_PATTERN:,} characters, and compiles to at most "
        f"{regex.MAX_MEM >> 10} KiB.",
        f"A line's expressions match at most {MAX_MATCHED:,} characters in all.",
    ):
        assert words in said, words
    budget = f"Its time counts toward the task's {DEFAULT_TASK_BUDGET_SECS:g} seconds"
    assert budget in section("programming", "Regular expressions")
    assert (
        f"A slot's regular expression is at most {regex.MAX_PATTERN:,} characters, and a line's expressions "
        f"match at most {MAX_MATCHED:,} characters in all" in limits
    )


def test_the_playing_guides_question_that_waits_is_what_go_does(runtime: Runtime):
    # Ambiguous @go across two bookmarked rooms prompts with which() and moves to the chosen room.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    room = db.get_value(0, "room")["__obj__"]
    for name in ("The Garden", "The Gardener's Hut"):
        assert server.run_command(alice, f"@create from #{room} called {name}") == ("done", None), name
    for line in ("@addroom #24", "@addroom #25"):
        assert server.run_command(bob, line) == ("done", None), line
    server.drain()
    play(server, bob, transcript("playing", "@go garden"))
    assert db.get_value(bob, "location") == objref(25)
    said = section("playing", "Saying less")
    assert "A line that answers nothing ends the question, and runs as a command." in said
    assert "`@abort` ends it too" in said


def test_the_programming_guides_ring_asks_which_bell_and_carries_on(runtime: Runtime):
    # Custom ring verb using which() lets Bob disambiguate between two bells on Alice's board.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    for line in (
        "@create container called a wooden board",
        "@create a brass bell",
        "@create a silver bell",
        "open board",
        "put brass bell and silver bell in board",
        "drop board",
    ):
        assert server.run_command(alice, line) == ("done", None), line
    editing.add_verb(
        db, alice, 24, "ring", recipe("programming", "ring", "which("), ["ring <words> on <this>"]
    )
    server.drain()
    said = section("programming", "Commands")
    asked = re.search(r"`ring bell on board` asks \*(.+?)\*", said).group(1)
    assert server.run_command(bob, "ring bell on board") == ("suspended", 600)
    assert told(server, bob) == [asked]
    assert server.run_command(bob, "2") == ("done", None)
    assert told(server, bob) == ["You ring a silver bell."]
    assert server.run_command(bob, "ring gong on board") == (
        "failed",
        "There is no bell like that on a wooden board.",
    )
    for words in ("`my bell`", "`second bell`", "`it`", "`#25`", "`bell on shelf`"):
        assert words in said, words


def test_the_building_guides_override_inherits_its_commands_and_a_glass_case_shows_what_it_holds(
    runtime: Runtime,
):
    # Verify @verb override and transparent locked glass-case recipes (visible contents, readable note,
    # key-gated retrieval).
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    for line in ("@dig north to The Hall", "north", "@verb here.say"):
        assert server.run_command(alice, line) == ("done", None), line
    hall = db.get_value(alice, "location")["__obj__"]
    view = editing.verb_view(db, alice, hall, "say")
    said = section("programming", "Changing what a room does")
    shown = f"inherited from {view['commands_from']['name']}'s say (#{view['commands_from']['id']})"
    assert view["inherits"] and f"*Commands: {shown}*" in said
    assert "Press **Inherit** beside them to give the verb its own commands, starting from a copy." in said
    # Create glass case, then play both guide transcripts with transparent enabled in between.
    for line in ("@create a gold medal", "@create a silver key", "@create note called a yellow note"):
        assert server.run_command(alice, line) == ("done", None), line
    assert server.run_command(alice, "write For diligent reading on note") == ("done", None)
    first = console_lines("building", "@create container called a glass case")
    assert first == ["@create container called a glass case", "open case", "put medal in case"]
    for line in (*first, "put note in case"):
        assert server.run_command(alice, line) == ("done", None), line
    case = next(o for o in db.objects if db.get_value(o, "name") == "a glass case")
    editing.write_prop(db, alice, case, "transparent", True)  # toggle transparent via editor
    then = console_lines("building", "close case")
    assert then == ["close case", "@lock case with silver key"]
    for line in (*then, "drop case", "south"):
        assert server.run_command(alice, line) == ("done", None), line
    said = section("building", "A table that shows what is on it")
    for words in (
        "A container reads `transparent` as it closes, so tick it first.",
        "Everyone sees the medal. Only you and whoever carries the silver key can open the case.",
        "So anyone here can look at a thing inside it, and read a note there with `read note in case`.",
        "The lock keeps things from being taken, not from being seen.",
    ):
        assert words in said, words
    for line in ("north", "look case"):
        assert server.run_command(bob, line) == ("done", None), line
    assert told(server, bob)[-2:] == [
        "It contains a gold medal and a yellow note.",
        "It is closed and locked. Whoever carries its key can open it.",
    ]
    assert server.run_command(bob, "read note in case") == ("done", None)
    assert told(server, bob)[-1] == "For diligent reading"
    assert server.run_command(bob, "take medal in case") == ("failed", "A glass case is locked.")
    assert server.run_command(bob, "open case") == ("failed", "A glass case is locked.")
    # Changing transparent while already closed takes effect on the next close, matching the guide.
    editing.write_prop(db, alice, case, "transparent", False)
    for line in ("north", "open case", "close case"):
        assert server.run_command(alice, line) == ("done", None), line
    editing.write_prop(db, alice, case, "transparent", True)
    assert server.run_command(bob, "look medal in case") == ("failed", 'I see no "medal in case" here.')


def test_the_building_guides_lock_has_nothing_to_turn_and_put_all_leaves_out_its_key(runtime: Runtime):
    # Keyed iron chest recipe: key holder opens directly, unlock/lock are no-ops, and 'put all' skips the key.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    for line in (
        "@create container called an iron chest",
        "@create a brass key",
        "drop chest",
        "@lock chest with brass key",
        "give brass key to Bob",
    ):
        assert server.run_command(alice, line) == ("done", None), line
    assert server.run_command(bob, "@create a grey rock") == ("done", None)
    said = section("building", "Locking things")
    for line in ("open chest", "unlock chest with brass key", "lock chest", "put all in chest"):
        assert f"`{line}`" in said, line
    assert "change nothing, and say so" in said
    chest = next(o for o in db.objects if db.get_value(o, "name") == "an iron chest")
    before = {name: db.get_value(chest, name) for name in ("opened", "key")}
    assert server.run_command(bob, "unlock chest with brass key")[0] == "failed"
    assert server.run_command(bob, "lock chest")[0] == "failed"
    assert {name: db.get_value(chest, name) for name in before} == before
    server.drain()
    for line in ("open chest", "put all in chest"):
        assert server.run_command(bob, line) == ("done", None), line
    assert told(server, bob) == ["You open an iron chest.", "You put a grey rock in an iron chest."]
    assert "`put brass key in chest`" in said
    assert server.run_command(bob, "put brass key in chest") == ("done", None)
    assert told(server, bob) == ["You put a brass key in an iron chest."]
    assert server.run_command(bob, "close chest") == ("failed", "An iron chest is locked.")


def test_the_playing_guides_say_to_orders_oops_and_possessives_are_what_the_world_does(runtime: Runtime):
    # Set up Alice's robot and lamp plus Bob's carried red hat.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    james = make_player(db, "James")
    for line in ("@create a brass robot", "drop robot", "@create a brass lamp", "drop lamp"):
        assert server.run_command(alice, line) == ("done", None), line
    for line in ("@create a red hat", "@create a felt hat"):
        assert server.run_command(bob, line) == ("done", None), line
    assert server.run_command(james, "@create a straw hat") == ("done", None)
    server.drain()
    # Directed speech ('say to <person>') falls back to plain speech when no nearby person matches.
    talking = section("playing", "Looking and talking")
    row = 'Everyone here hears you say it to Bob. Bob hears *Alice says to you, "hello"*.'
    assert f"| `say to Bob hello` | {row} |" in guide_text("playing")
    assert server.run_command(alice, "say to Bob hello") == ("done", None)
    assert (bob, 'Alice says to you, "hello"') in server.drain()
    assert "So `say to be or not to be` says *to be or not to be*." in talking
    assert server.run_command(alice, "say to be or not to be") == ("done", None)
    assert (alice, 'You say, "to be or not to be"') in server.drain()
    # Orders address players as directed speech, invoke obey on items, and fail cleanly for unknown targets.
    play(server, alice, transcript("playing", "Bob, open the door"))
    orders = section("playing", "Orders")
    assert "so `well, maybe` still says *I don't understand that.*" in orders
    assert server.run_command(alice, "well, maybe") == ("failed", "I don't understand that.")
    server.drain()
    # Possessive syntax matches items carried by another player in the room.
    said = section("playing", "Saying less")
    assert "`look Bob's hat` shows it. `take Bob's hat` says *Bob has a red hat.*" in said
    assert server.run_command(alice, "look Bob's red hat") == ("done", None)
    assert told(server, alice)[0] == "a red hat"
    assert server.run_command(alice, "take Bob's red hat") == ("failed", "Bob has a red hat.")
    server.drain()
    assert "`James' hat` works too" in said
    assert server.run_command(alice, "look James' hat") == ("done", None)
    assert told(server, alice)[0] == "a straw hat"
    # Verify oops typo-correction transcripts from the playing guide.
    play(server, alice, transcript("playing", "take lmap"))
    understand = section("playing", "When the world does not understand")
    assert "so after `lok lamp` you type `oops look`" in understand
    assert server.run_command(alice, "drop lamp") == ("done", None)
    assert server.run_command(alice, "lok lamp") == ("failed", "I don't understand that.")
    server.drain()
    assert server.run_command(alice, "oops look") == ("done", None)
    assert told(server, alice)[0] == "a brass lamp"
    assert server.run_command(alice, "again") == ("done", None)
    assert told(server, alice)[0] == "a brass lamp"  # 'again' repeats the corrected command


def test_the_playing_guides_say_to_someone_gone_whisper_give_and_a_direction_are_what_the_world_does(
    runtime: Runtime,
):
    # Directed say to a player in another room fails; leading quote always speaks literally.
    db, server, p = guide_world(runtime)
    alice, bob, carol = p["Alice"], p["Bob"], p["Carol"]
    start = db.get_value(alice, "location")["__obj__"]
    db.set_value(start, "contents", [objref(alice), objref(bob)])
    db.set_value(carol, "location", None)
    server.presence = lambda oid: None if oid == bob else (0.0, 0.0)  # mark Bob offline
    # Dig a custom exit word without a standard opposite direction.
    play(server, alice, transcript("building", "@dig hatch to The Cellar"))
    play(server, alice, transcript("playing", "say to Carol hello"))
    talking = section("playing", "Looking and talking")
    assert "isn't here, you're told so, and nothing is said:" in talking
    # Leading double quote speaks literally even when text begins with 'to <name>'.
    assert '`"` is always plain speech. To say words that start with `to` and a name' in talking
    assert server.run_command(alice, '"to Carol and Bob') == ("done", None)
    assert told(server, alice) == ['You say, "to Carol and Bob"']
    # Whisper, give, and hug report when the target player is not in the room.
    assert "To someone who isn't here at all, a whisper, a give or a hug says *Bob isn't here.*" in talking
    assert server.run_command(alice, "whisper hi to Carol") == ("failed", "Carol isn't here.")
    server.drain()
    # Whispering to an offline player warns like page; giving still succeeds.
    assert "a whisper to them says *Bob is not connected.*, the same as `page`" in talking
    for line in ("whisper to bob see you at noon", "whisper see you at noon to bob"):
        assert server.run_command(alice, line) == ("failed", "Bob is not connected."), line
    assert "When they are not connected, they find it on their return, and you are told so." in guide_text(
        "playing"
    )
    assert server.run_command(alice, "@create a rock") == ("done", None)
    server.drain()
    assert server.run_command(alice, "give rock to Bob") == ("done", None)
    assert told(server, alice)[-1] == "Bob is not connected. They will find it on their return."
    # Curly opening quotes work for speech, and unmatched directions report you can't go that way.
    assert "A phone's curly quote, `“hello`, works too." in talking
    assert server.run_command(alice, "“hello") == ("done", None)
    assert told(server, alice) == ['You say, "hello"']
    play(server, alice, transcript("playing", "n"))


def test_the_programming_guides_dog_takes_orders_and_a_thing_refuses_them_by_its_name(runtime: Runtime):
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    for line in ("@create Rex", "drop Rex", "@create a bone", "drop bone"):
        assert server.run_command(alice, line) == ("done", None), line
    rex = next(o for o in db.objects if db.get_value(o, "name") == "Rex")
    said = section("programming", "Commands")
    refused = re.search(r"Every thing has one, which refuses: \*(.+?)\*", said).group(1)
    assert server.run_command(bob, "Rex, sit") == ("failed", refused)
    editing.add_verb(db, alice, rex, "obey", examples()["obey"])
    server.drain()
    # Confirm both guides document the order-acceptance message shown to the ordering player.
    took = re.search(r"the world tells the player who gave the order what took it: \*(.+?)\*", said).group(1)
    assert took == f"Rex (#{rex}, Alice's) takes your order."
    play(server, bob, transcript("playing", "Rex, sit"))
    assert server.run_command(bob, "Rex, sit") == ("done", None)
    assert (bob, "Rex sits.") in server.drain()
    assert server.run_command(bob, "Rex, sniff the bone") == ("done", None)
    assert (bob, "Rex sniffs a bone.") in server.drain()
    assert server.run_command(bob, "Rex, fetch") == ("failed", "Rex tilts its head.")
    kind, lines = server.run_command(bob, "@commands Rex, sit")
    assert lines[-1] == f"Result: runs #{rex}.obey on Rex (#{rex})"
    # Verify say event 'to' field documentation and runtime payload.
    events = section("programming", "Events")
    assert "A say event's `to` is the player it was said to" in events


def test_the_programming_guides_person_slot_and_roll_by_an_expression_are_what_the_world_does(
    runtime: Runtime,
):
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    ann = make_player(db, "Ann Lee")
    people = section("reference", "People, `Person`")
    # Person slots reject non-players and match multi-word player names.
    assert 'so `hug rock` says *I see nobody called "rock" here.*' in people
    hug = (
        "def hug(person: Person):\n"
        '    """Hug someone here."""\n'
        '    player.tell("You hug " + person.name + ".")\n'
    )
    for line in ("@create a rock", "drop rock", "@create a hug kit"):
        assert server.run_command(alice, line) == ("done", None), line
    kit = next(o for o in db.objects if db.get_value(o, "name") == "a hug kit")
    db.add_verb(kit, "hug", hug, owner=alice, commands=["hug <person>"])
    db.set_value(alice, "features", [objref(kit)])
    assert server.run_command(alice, "hug rock") == ("failed", 'I see nobody called "rock" here.')
    assert server.run_command(alice, "hug bob") == ("done", None)
    assert (
        "The room's `say to <person> <text...>` reads `say to Ann Lee hello` as Ann Lee and *hello*, and "
        "your `whisper to <person> <text...>` reads a whisper the same way." in people
    )
    server.drain()
    assert server.run_command(alice, "say to Ann Lee hello") == ("done", None)
    assert (ann, 'Alice says to you, "hello"') in server.drain()
    assert server.run_command(alice, "say to be or not to be") == ("done", None)
    assert (bob, 'Alice says, "to be or not to be"') in server.drain()
    # Verify Re-typed slot example (roll <dice>) for both matching and non-matching inputs.
    expressions = section("programming", "Regular expressions")
    roll = recipe("programming", "roll", "dice: Re(")
    assert server.run_command(alice, "@create a dice cup") == ("done", None)
    cup = next(o for o in db.objects if db.get_value(o, "name") == "a dice cup")
    assert server.check_verb(cup, "roll", roll, ["roll <dice>"]) == []
    # Legacy Annotated[..., Re(...)] syntax is rejected with guidance to write Re(...) directly.
    assert "Now that long form is refused, and the editor says to write `Re(...)` alone." in expressions
    full = roll.replace('dice: Re(r"(\\d+)d(\\d+)")', 'dice: Annotated[dict, Re(r"(\\d+)d(\\d+)")]')
    [refused] = server.check_verb(cup, "roll", full, ["roll <dice>"])
    assert full != roll and refused["code"] == "command-slot" and "Write dice: Re(" in refused["message"]
    db.add_verb(cup, "roll", roll, owner=alice, commands=["roll <dice>"])
    db.set_value(alice, "features", [objref(cup)])
    server.drain()
    assert server.run_command(alice, "roll 3d6") == ("done", None)
    [rolled] = told(server, alice)
    assert re.fullmatch(r"You roll [1-6], [1-6] and [1-6]\.", rolled), rolled
    assert "So `dice[\"groups\"]` is `['3', '6']`." in expressions
    refused = "I don't understand that. Try: roll <dice>"
    assert f"so the player is told *{refused}*." in expressions
    assert server.run_command(alice, "roll fireball") == ("failed", refused)
    kind, lines = server.run_command(alice, "@commands roll fireball")
    assert "says why: *the words do not fit dice's expression*." in expressions
    assert any(line.endswith("the words do not fit dice's expression") for line in lines)
    assert "`help` and Tab show the slot as `<dice>`." in expressions
    server.drain()
    assert server.run_command(alice, "help roll") == ("done", None)
    assert told(server, alice) == ["Roll dice, such as roll 3d6.", "    roll <dice>"]


def test_a_verb_tells_which_of_its_patterns_ran_by_the_slots_filled_as_the_programming_guide_says(
    runtime: Runtime,
):
    # Multi-pattern verbs populate only the slots in the matched pattern; parameters omitted by a pattern
    # must have defaults or the verb fails validation.
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    commands = section("programming", "Commands")
    assert "Each pattern fills only the slots it names, and the parser picks the pattern." in commands
    said = "only `say to <person> <text...>` fills `person`. So `say` checks whether `person` is set."
    assert said in commands
    for line, bound in [
        ("say to Bob hi", f"with person=Bob (#{bob}), text='hi'"),
        ("say hello", "with text='hello'"),
        ('"hello', "with text='hello'"),
        ("say to be or not to be", "with text='to be or not to be'"),
    ]:
        kind, lines = server.run_command(alice, f"@commands {line}")
        assert kind == "done" and bound in [part.strip() for text in lines for part in text.split("\n")], line
    jot = (
        "def jot(text: str | None = None, quick: str | None = None):\n"
        '    """Jot something down."""\n'
        "    if quick is not None:\n"
        '        player.tell("Quick: " + quick)\n'
        "    else:\n"
        '        player.tell("Jotted: " + str(text))\n'
    )
    written = (
        "`person: Person | None = None` or `quick: str | None = None`. Every type of slot takes `| None`."
    )
    assert written in commands
    assert server.run_command(alice, "@create a notepad") == ("done", None)
    pad = next(o for o in db.objects if db.get_value(o, "name") == "a notepad")
    patterns = ["jot <text...>", "~<quick...>"]
    assert server.check_verb(pad, "jot", jot, patterns) == []
    db.add_verb(pad, "jot", jot, owner=alice, commands=patterns)
    db.set_value(alice, "features", [objref(pad)])
    server.drain()
    for line, said in [
        ("jot milk", "Jotted: milk"),
        ("~eggs", "Quick: eggs"),
        ("~ eggs and ham", "Quick: eggs and ham"),
    ]:
        assert server.run_command(alice, line) == ("done", None), line
        assert told(server, alice) == [said], line
    assert (
        "`<quick...>`, takes one word at least, so `quick` is `None` only when its pattern did not run."
        in commands
    )
    assert server.run_command(alice, "~") == ("failed", "I don't understand that. Try: ~<quick...>")
    # Omitting a required parameter without a default is rejected.
    assert "Without a default, a pattern that leaves it out stops the verb with a `TypeError`." in commands
    db.set_verb_code(
        pad, "jot", jot.replace("text: str | None = None, quick: str | None = None", "text: str, quick: str")
    )
    kind, said = server.run_command(alice, "~eggs")
    assert kind == "error" and said.startswith("TypeError") and "'text'" in said


def test_the_playing_guides_pronoun_possessives_are_what_the_world_does(runtime: Runtime):
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    said = section("playing", "Saying less")
    assert "`his hat`, `her hat` and `their hat` name a hat carried by whoever `him`, `her` or `them`" in said
    assert "`her` alone is still the person." in said
    for who, line in [(bob, "@create a red hat"), (bob, "@pronouns he"), (alice, "look Bob")]:
        assert server.run_command(who, line) == ("done", None), line
    server.drain()
    assert server.run_command(alice, "look his hat") == ("done", None)
    assert told(server, alice)[0] == "a red hat"
    assert server.run_command(alice, "take his hat") == ("failed", "Bob has a red hat.")
    window = section("playing", "The window")
    assert "So `Bo` and Tab give `Bob, ` for an order to Bob." in window
    assert "After a possessive, such as `look Bob's h`, it completes what Bob carries." in window
    # Verify possessive pronoun tab-completion documentation matches /api/commands.
    assert "So do `his`, `her` and `their`, as in `look his h`." in window
    assert "Each stands for the person that `him`, `her` or `them` names for you now." in window
    assert server.possessives(alice) == {"his": bob}


# Reference heading for the pronoun message-fields table in messages.md.
PRONOUN_HEADING = "`{they}`, `{them}`, `{their}`, `{theirs}`, `{themself}`"


def pronoun_table() -> tuple[list[str], dict[str, dict[str, str]]]:
    """Parse the pronoun fields table in ``reference/messages.md`` into ``(fields, {preset: values})``."""
    lines = (GUIDES / "reference" / "messages.md").read_text().split("\n")
    start = lines.index(f"## {PRONOUN_HEADING}") + 1
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("## "))
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in lines[start:end]
        if line.startswith("|") and not line.startswith("| ---")
    ]
    [head, *body] = rows
    assert head[0] == "Field", head
    fields = [row[0] for row in body]
    words = {name: {row[0]: row[i] for row in body} for i, name in enumerate(head) if i}
    return fields, words


def test_the_reference_table_of_pronouns_is_the_sets_that_fill_knows(runtime: Runtime):
    # Verify every row and column of the documented pronoun table matches runtime pronoun sets.
    fields, words = pronoun_table()
    assert fields == [f"`{{{field}}}`" for field in PRONOUN_FIELDS]
    assert set(words) == set(PRONOUN_SETS)
    for name, given in PRONOUN_SETS.items():
        for field, word in zip(fields, given, strict=True):
            assert words[name][field] == word, (name, field)
    # Verify fill() produces every lowercase and capitalized form for each pronoun preset.
    db, server, p = guide_world(runtime)
    alice = p["Alice"]
    template = " ".join("{" + f + "} {" + f.capitalize() + "}" for f in PRONOUN_FIELDS)
    for name in PRONOUN_SETS:
        assert server.run_command(alice, f"@pronouns {name}") == ("done", None)
        filled = " ".join(f"{word} {word.capitalize()}" for word in words[name].values())
        assert server.run_command(alice, f";fill({template!r}, {{}}, player)") == ("done", repr(filled)), name
    # Custom five-word pronoun sets map in the same documented order.
    said = section("reference", PRONOUN_HEADING)
    assert "so `@pronouns ze/zir/zir/zirs/zirself` makes `{their}` *zir*." in said
    assert server.run_command(alice, "@pronouns ze/zir/zir/zirs/zirself") == ("done", None)
    assert server.run_command(alice, ";fill('{they} and {their}', {}, player)") == ("done", "'ze and zir'")
    # Non-player objects default to it/its pronouns.
    assert "A thing that is not a player gets *it*" in said
    assert server.run_command(alice, ";fill('{They} sees {themself}.', {}, here)") == (
        "done",
        "'It sees itself.'",
    )
    # Playing and building guides link to the pronoun fields table.
    link = "(/guide/reference/messages#they-them-their-theirs-themself)"
    listed = "`{they}`, `{them}`, `{their}`, `{theirs}` and `{themself}`"
    for guide, heading in (("playing", "Your pronouns"), ("building", "Messages")):
        assert listed in section(guide, heading) and link in section(guide, heading), guide


def test_there_is_no_you_field_so_a_message_for_whoever_does_it_says_you_in_words(runtime: Runtime):
    # Unknown fields like {you} remain literal in fill() and make_text().
    said = section("reference", PRONOUN_HEADING)
    assert "There is no `{you}`. A field the world doesn't know stays just as you typed it" in said
    assert "There is no `{you}`" in section("building", "Messages")
    db, server, p = guide_world(runtime)
    alice, bob = p["Alice"], p["Bob"]
    assert server.run_command(alice, ";fill('{you} wave.', {}, player)") == ("done", "'{you} wave.'")
    assert server.run_command(alice, ";str(make_text('{you} wave, {name}.'))") == (
        "done",
        "'{you} wave, Alice.'",
    )
    # Verify take_msg/otake_msg example across both guides: actor sees second person, others see pronouns.
    assert server.run_command(alice, "@create container called a wooden box") == ("done", None)
    for line in console_lines("building", "@messages box"):
        assert server.run_command(alice, line) == ("done", None), line
    assert "@take_msg box is You heave {thing} onto your back." in said
    assert "@otake_msg box is {name} heaves {thing} onto {their} back." in said
    assert server.run_command(alice, "drop box") == ("done", None)
    assert server.run_command(bob, "@pronouns he") == ("done", None)
    server.drain()
    assert server.run_command(bob, "take box") == ("done", None)
    heard = server.drain()
    assert [str(text) for whom, text in heard if whom == bob] == ["You heave a wooden box onto your back."]
    assert [str(text) for whom, text in heard if whom == alice] == ["Bob heaves a wooden box onto his back."]
    assert (
        "*You heave a wooden box onto your back.* The others see *Bob heaves a wooden box onto his back.*"
        in said
    )
    assert "reads *Bob heaves a wooden box onto his back.*" in section("building", "Messages")
