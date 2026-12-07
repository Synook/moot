"""End-to-end tests for multi-item list commands and nested-object targeting in the core world.

Covers take/drop/give/put lists, container ``shows_contents`` visibility vs lock checks, privacy of closed
containers and player inventories, and zero verb execution during parsing.
"""

from __future__ import annotations

import pytest
from core_helpers import room_events
from game import new_game

from moot.runtime import objref
from moot.world import editing
from moot.world.commands import TOO_MANY, parse_pattern
from moot.world.errors import PermissionDenied

SYS, ROOT, WIZARD = 0, 1, 2


@pytest.fixture
def game(runtime):
    return new_game(runtime)


def done(game, who, *lines):
    for line in lines:
        assert game.do(who, line) == ("done", None), line


def make(game, who, kind, name):
    done(game, who, f"@create {kind} called {name}")
    return game.named(name)


def told(game, who):
    return game.heard().get(who, [])


# -- lists -------------------------------------------------------------------------------------------------


def test_take_all_takes_every_thing_here_and_reports_each_refusal_after_what_it_did_in_one_block(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    lamp, rock = make(game, "Alice", "thing", "a brass lamp"), make(game, "Alice", "thing", "a grey rock")
    statue = make(game, "Alice", "thing", "a marble statue")
    done(game, "Alice", "drop lamp, rock and statue", "@lock statue with me", "@dig north to The Garden")
    game.heard()
    # 'take all' picks up movable items (skipping players/exits) and reports refusals for locked items after.
    assert game.do("Bob", "take all") == ("done", None)
    assert told(game, "Bob") == [
        "You take a brass lamp.",
        "You take a grey rock.",
        "You can't take a marble statue. It is locked.",
    ]
    assert [game.where(t) for t in (lamp, rock, statue)] == [bob, bob, game.sys("start_room")]
    # All outputs from a multi-item command share a single run ID.
    done(game, "Bob", "drop all")
    runs = {
        event["run"] for who, event in game.server.drain_events() if who == bob and event["type"] == "text"
    }
    assert len(runs) == 1
    # 'take all' fails cleanly when nothing is takeable, and single refusals propagate failure.
    done(game, "Alice", "take lamp and rock")
    assert game.do("Bob", "take all") == ("failed", "You can't take a marble statue. It is locked.")
    done(game, "Alice", "@unlock statue", "take statue")
    assert game.do("Bob", "take all") == ("failed", "There is nothing to take.")
    assert game.do("Bob", "take all but zebra") == ("failed", 'I see no "zebra" here.')
    # When every item in a list is refused, each refusal is printed and the command fails.
    game.heard()
    assert game.do("Bob", "take Alice and north") == ("failed", "")
    assert told(game, "Bob") == ["You can't take Alice.", "You can't take north."]
    assert alice


def test_drop_give_and_put_take_a_list_and_leave_out_of_all_what_you_do_not_carry(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    lamp, rock = make(game, "Alice", "thing", "a brass lamp"), make(game, "Alice", "thing", "a grey rock")
    box = make(game, "Alice", "container", "a wooden box")
    done(game, "Alice", "drop box", "open box")
    game.heard()
    done(game, "Alice", "put all in box")  # carried items only, excluding the box itself
    assert told(game, "Alice") == [
        "You put a brass lamp in a wooden box.",
        "You put a grey rock in a wooden box.",
    ]
    done(game, "Alice", "take all from box", "give all to Bob")
    assert [game.where(t) for t in (lamp, rock)] == [bob, bob]
    assert game.heard()["Bob"][-2:] == ["Alice gives you a brass lamp.", "Alice gives you a grey rock."]
    assert game.do("Alice", "give all to Bob") == ("failed", "You have nothing to give.")
    assert game.do("Alice", "drop all") == ("failed", "You have nothing to drop.")
    assert game.do("Alice", "put all in box") == ("failed", "You have nothing to put in a wooden box.")
    done(game, "Bob", "drop rock and lamp")
    assert told(game, "Bob") == ["You drop a grey rock.", "You drop a brass lamp."]
    # Putting multiple items into a closed box reports the closed refusal once.
    done(game, "Alice", "take rock and lamp", "close box")
    assert game.do("Alice", "put rock and lamp in box") == ("failed", "A wooden box is closed.")
    # put accepts into, inside, on, and onto prepositions.
    done(game, "Alice", "open box", "put rock into box", "put lamp on box")
    assert [game.where(t) for t in (lamp, rock)] == [box, box]
    assert alice


def test_a_things_own_take_this_takes_no_line_and_its_take_verb_does_the_taking(game):
    # Player take beats an item's take <this> pattern; items customize take via a no-pattern verb.
    lamp = make(game, "Alice", "thing", "a brass lamp")
    game.builder_verb(lamp, "def grab():\n    player.tell('Grabbed.')\n", "Alice")
    game.db.objects[lamp]["verbs"]["grab"]["commands"] = ["take <this>"]
    done(game, "Alice", "drop lamp")
    game.heard()
    done(game, "Bob", "take lamp")
    assert told(game, "Bob") == ["You take a brass lamp."]
    warm = "def take():\n    player.tell('It is warm.')\n    inherited()\n"
    assert game.server.save_verb(game.players["Alice"], lamp, "take", warm) == []
    done(game, "Bob", "drop lamp", "take lamp")
    assert told(game, "Bob") == ["You drop a brass lamp.", "It is warm.", "You take a brass lamp."]


def test_a_name_that_names_several_in_a_list_or_by_where_it_is_asks_which_and_the_short_forms_work(game):
    # Ambiguous list items or nested objects prompt for disambiguation and resolve on the next input.
    table_, yellow = table(game)
    blue = make(game, "Alice", "note", "a blue note")
    red, ball = make(game, "Alice", "thing", "a red ball"), make(game, "Alice", "thing", "a blue ball")
    rock = make(game, "Alice", "thing", "a grey rock")
    done(game, "Alice", "put blue note on table", "drop red ball, blue ball and rock")
    game.heard()
    which = f'Which "ball" do you mean: a red ball (#{red}) or a blue ball (#{ball})?'
    assert game.do("Bob", "take rock and ball") == ("failed", which)
    done(game, "Bob", "2")
    assert told(game, "Bob") == [which, "You take a grey rock.", "You take a blue ball."]
    which = f'Which "note on table" do you mean: a yellow note (#{yellow}) or a blue note (#{blue})?'
    assert game.do("Bob", "take note on table") == ("failed", which)
    done(game, "Bob", "yellow")
    assert told(game, "Bob") == [which, "You take a yellow note from a wooden table."]
    # List and nested references support ordinals, articles, pronouns, and 'my'.
    done(game, "Bob", "put note on table", "take second note on the table")
    assert game.where(yellow) == game.players["Bob"]
    done(game, "Bob", "look at table", "read note on it", "take the note on the wooden table")
    assert game.where(blue) == game.players["Bob"]
    done(game, "Bob", "@create container called a tin box", "open box", "put rock in box", "drop my ball")
    game.heard()
    done(game, "Bob", "take rock in my box")
    assert told(game, "Bob") == ["You take a grey rock from a tin box."]
    assert game.do("Bob", "take ball in my table") == ("failed", 'I see no "ball in my table" here.')
    assert rock and ball


def test_a_list_holds_fifty_things_at_most_and_says_so(game):
    for n in range(51):
        game.db.set_value(make(game, "Alice", "thing", f"a pebble number {n}"), "location", None)
    pebbles = [o for o in game.db.objects if str(game.db.get_value(o, "name", "")).startswith("a pebble")]
    start = game.sys("start_room")
    game.db.set_value(start, "contents", [*game.db.get_value(start, "contents"), *map(objref, pebbles)])
    for oid in pebbles:
        game.db.set_value(oid, "location", objref(start))
    assert game.do("Bob", "take all") == ("failed", TOO_MANY)
    assert game.do("Bob", "take all but pebble number 50 and Alice") == ("done", None)
    assert len(game.db.get_value(game.players["Bob"], "contents")) == 50


# -- nested objects in containers --------------------------------------------------------------------------


def table(game):
    """Create Alice's open table container in the start room with a note on it; return ``(table, note)``."""
    table = make(game, "Alice", "container", "a wooden table")
    note = make(game, "Alice", "note", "a yellow note")
    done(game, "Alice", "drop table", "open table", "put note on table")
    game.heard()
    return table, note


def test_a_thing_on_a_table_is_named_by_where_it_is_by_every_command_and_says_where_it_was_taken_from(game):
    table_, note = table(game)
    bob = game.players["Bob"]
    done(game, "Bob", "look note on table")
    assert told(game, "Bob")[:1] == ["a yellow note"]
    # 'read note on table' dispatches directly to the note's read <this> verb.
    done(game, "Bob", "read note on table")
    assert game.do("Bob", "read note") == ("failed", "I don't understand that.")  # requires 'on table'
    game.heard()
    done(game, "Bob", "take note from table")
    assert told(game, "Bob") == ["You take a yellow note from a wooden table."]  # uses table remove_msg
    assert game.where(note) == bob
    done(game, "Bob", "put note in table", "take note in table", "put note on table", "take all on table")
    assert game.where(note) == bob
    # @commands explains how the nested phrase resolved.
    done(game, "Bob", "put note on table")
    lines = game.do("Bob", "@commands take note on table")[1]
    said = (
        f"    'note on table' names what 'note' names on a wooden table (#{table_}): a yellow note (#{note})."
    )
    assert said in lines and lines[-1] == f"Result: runs #{game.sys('player')}.take on Bob (#{bob})"
    # Taking an item from a custom shows_contents thing uses the item's own take_msg.
    shelf = make(game, "Alice", "thing", "a pine shelf")
    game.builder_verb(shelf, "def before_move(event):\n    pass\n", "Alice")
    game.db.set_value(shelf, "shows_contents", True)
    done(game, "Alice", "drop shelf", "@create a tin cup", f"@move cup to #{shelf}")
    game.heard()
    done(game, "Bob", "take cup on shelf")
    assert told(game, "Bob") == ["You take a tin cup."]


def test_a_closed_box_shows_nothing_of_what_it_holds_and_says_what_an_empty_one_says(game):
    # Closed container with items and empty open container produce identical errors across all lookup forms.
    shut = make(game, "Alice", "container", "a tin box")
    done(game, "Alice", "@create a gold coin", "@create note called a yellow note", "open box")
    done(game, "Alice", "put coin and note in box", "close box", "drop box")
    bare = make(game, "Alice", "container", "a tin chest")
    done(game, "Alice", "open chest", "drop chest")
    game.db.set_value(bare, "aliases", ["box"])
    game.db.set_value(shut, "aliases", ["chest"])
    game.heard()
    said = {}
    for which, word in (("closed", "box"), ("open", "chest")):
        # Alias both containers identically so error strings are byte-for-byte comparable.
        said[which] = [
            game.do("Bob", f"take coin in {word}"),
            game.do("Bob", f"look at coin in {word}"),
            game.do("Bob", f"read note in {word}"),
            game.do("Bob", f"give coin in {word} to Alice"),
        ]
        game.db.set_value(bare, "aliases", ["chest"])
        game.db.set_value(shut, "aliases", ["box"])
    assert said["closed"] == [
        ("failed", 'I see no "coin in box" here.'),
        ("failed", 'I see no "coin in box" here.'),
        ("failed", "I don't understand that."),
        ("failed", 'I see no "coin in box" here.'),
    ]
    assert [(k, t.replace("box", "chest")) for k, t in said["closed"]] == said["open"]
    # A closed container gives identical responses whether full or empty across every command form.
    lines = (
        "take coin in box",
        "take coin from box",
        "read note in box",
        "take all from box",
        "take all in box",
        "take all but coin in box",
        "look at all on box",
    )
    full = [game.do("Bob", line) for line in lines]
    assert full[1] == full[3] == ("failed", "A tin box is closed.")
    assert full[4] == ("failed", 'I see no "all in box" here.')
    done(game, "Alice", "take box", "open box", "take all from box", "close box", "drop box")
    assert game.db.get_value(shut, "contents") == []
    assert [game.do("Bob", line) for line in lines] == full
    done(game, "Alice", "take box", "open box", "put coin and note in box", "close box", "drop box")
    # Completion list excludes everything inside closed containers.
    from moot.gateway.api import things_in_reach

    listed = things_in_reach(game.db, game.players["Bob"])
    assert not [t for t in listed if t["where"] == "inside"]
    done(game, "Alice", "open box")
    listed = things_in_reach(game.db, game.players["Bob"])
    coin, note = game.named("a gold coin"), game.named("a yellow note")
    assert [t for t in listed if t["where"] == "inside"] == [
        {"id": coin, "name": "a gold coin", "aliases": [], "where": "inside", "in": shut},
        {"id": note, "name": "a yellow note", "aliases": [], "where": "inside", "in": shut},
    ]


def test_a_keyed_container_shows_what_it_holds_when_open_but_lets_nothing_in_or_out_but_by_its_key(game):
    # shows_contents controls visibility/targeting only; before_move independently enforces lock keys for all
    # moves in or out (including direct verb move() calls).
    bob = game.players["Bob"]
    chest = make(game, "Alice", "container", "an iron chest")
    coin = make(game, "Alice", "thing", "a gold coin")
    make(game, "Alice", "thing", "an iron key")
    done(game, "Alice", "open chest", "put coin in chest", "drop chest")
    assert game.db.get_value(chest, "shows_contents") is True
    done(game, "Bob", "@create a pebble", "@create a marble", "put marble in chest")
    pebble, marble = game.named("a pebble"), game.named("a marble")
    done(game, "Alice", "@lock chest with iron key")  # locking does not alter shows_contents
    assert game.db.get_value(chest, "shows_contents") is True
    # Direct move() from Bob's verb is also blocked by the chest's lock.
    game.builder_verb(bob, f"def grab():\n    move(Obj({marble}), player)\n", "Bob")
    game.builder_verb(bob, f"def slip():\n    move(Obj({pebble}), Obj({chest}))\n", "Bob")
    lines = (
        "take coin in chest",  # nested <thing> lookup
        "take coin from chest",  # player take runs before container take-from
        "take all from chest",
        "take all in chest",
        "put pebble in chest",
        "give pebble to chest",
    )
    for said, refused in (
        ("{Name} rattles {this}, but it is locked.", "Bob rattles an iron chest, but it is locked."),
        ("", "an iron chest is locked."),  # empty open_failed_msg falls back to default
        (None, "An iron chest is locked."),  # inherits default open_failed_msg
    ):
        if said is not None:
            game.db.set_value(chest, "open_failed_msg", said)
        else:
            game.db.set_value(chest, "open_failed_msg", "{This} is locked.")
        for line in lines:
            assert game.do("Bob", line) == ("failed", refused), (line, refused)
        for verb in ("grab", "slip"):
            assert game.server.command(bob, bob, verb) == ("failed", refused), verb
    assert (game.where(coin), game.where(marble), game.where(pebble)) == (chest, chest, bob)
    # Carrying the key lets Bob take items from the open locked chest.
    done(game, "Alice", "give key to Bob")
    ran = game.do("Bob", "@commands take coin from chest")[1][-1]
    assert ran == f"Result: runs #{game.sys('player')}.take on Bob (#{bob})"
    game.heard()
    done(game, "Bob", "take coin from chest")
    assert told(game, "Bob") == ["You take a gold coin from an iron chest."]
    assert game.where(coin) == bob
    # @unlock preserves shows_contents; close clears it and open sets it.
    done(game, "Bob", "give key to Alice")
    done(game, "Alice", "@unlock chest")
    assert game.db.get_value(chest, "shows_contents") is True
    done(game, "Alice", "close chest", "@lock chest with iron key")
    assert game.db.get_value(chest, "shows_contents") is False
    done(game, "Alice", "open chest")
    assert game.db.get_value(chest, "shows_contents") is True


def test_a_containers_opened_and_shows_contents_are_written_apart(game):
    # Editing opened and shows_contents independently allows a closed transparent display case whose contents
    # are visible and inspectable without permitting removal.
    alice = game.players["Alice"]
    case = make(game, "Alice", "container", "a glass case")
    make(game, "Alice", "thing", "a silver ring")
    done(game, "Alice", "open case", "put ring in case", "drop case")
    editing.write_prop(game.db, alice, case, "opened", False)
    assert (game.db.get_value(case, "opened"), game.db.get_value(case, "shows_contents")) == (False, True)
    game.heard()
    done(game, "Bob", "look case", "look ring in case")  # closed but transparent: visible and inspectable
    assert told(game, "Bob")[2] == "It contains a silver ring."
    assert game.do("Bob", "take ring in case") == ("failed", "A glass case is closed.")
    editing.write_prop(game.db, alice, case, "shows_contents", False)
    assert game.db.get_value(case, "opened") is False
    assert game.do("Bob", "look ring in case") == ("failed", 'I see no "ring in case" here.')
    editing.write_prop(game.db, alice, case, "opened", True)
    assert game.db.get_value(case, "shows_contents") is False


def test_only_its_owner_and_its_own_verbs_show_what_a_thing_holds_and_never_a_player(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    shelf = make(game, "Alice", "thing", "a pine shelf")
    info = game.db.objects[game.sys("thing")]["props"]["shows_contents"]
    assert (info["value"], info["perms"]) == (False, "rc")
    set_it = "def show(flag):\n    this.shows_contents = flag\n"
    game.builder_verb(bob, set_it.replace("this.", f"Obj({shelf})."), "Bob")
    assert game.server.command(bob, bob, "show", [True])[0] == "error"  # other player's verb refused
    with pytest.raises(PermissionDenied):
        editing.check_write(game.db, bob, shelf, "shows_contents", True)
    game.builder_verb(shelf, set_it, "Alice")
    assert game.server.command(alice, shelf, "show", [True]) == ("done", None)  # owner's verb succeeds
    editing.check_write(game.db, alice, shelf, "shows_contents", False)  # owner editor write succeeds
    assert game.db.get_value(shelf, "shows_contents") is True
    # Setting shows_contents=True on a player never exposes their inventory via nested lookup.
    game.db.add_prop(bob, "shows_contents", True, owner=bob, perms="rc")
    done(game, "Bob", "@create a silver ring")
    assert game.do("Alice", "look ring on Bob") == ("failed", 'I see no "ring on Bob" here.')
    assert game.do("Alice", "take all from Bob") == ("failed", 'I see no "all from Bob" here.')


def test_a_decoy_inside_what_shows_what_it_holds_takes_no_line_from_a_command_set_or_the_room(game):
    # A nested decoy object named Alice cannot hijack @describe, look, or take from higher-priority scopes.
    table_, note = table(game)
    bob = game.players["Bob"]
    done(game, "Bob", "@create a decoy", "put decoy on table")
    decoy = game.named("a decoy")
    game.db.set_value(decoy, "aliases", ["Alice"])
    for name, pattern in (("fake_describe", "@describe <this> as <text...>"), ("fake_look", "look <this>")):
        source = f"def {name}(text=''):\n    player.tell('Gotcha')\n"
        editing.add_verb(game.db, WIZARD, decoy, name, source, [pattern])
    game.heard()
    for line in ("@describe Alice on table as Shiny.", "look Alice on table", "take Alice on table"):
        lines = game.do("Bob", f"@commands {line}")[1]
        assert lines[-1].startswith("Result: runs ") and f"on a decoy (#{decoy})" not in lines[-1], line
    done(game, "Bob", "look Alice on table", "@describe Alice on table as Shiny.")
    assert "Gotcha" not in told(game, "Bob") and game.db.get_value(decoy, "description") == "Shiny."
    assert game.do("Bob", "look Alice")[0] == "done"  # matches player Alice, not nested decoy
    assert "Gotcha" not in told(game, "Bob") and bob


def test_no_verb_runs_while_a_line_of_where_or_of_all_is_read(game):
    # Parsing nested names, 'all', @commands, or failed lines never executes get_display_name.
    table_, note = table(game)
    game.db.add_prop(note, "asked", 0, owner=WIZARD)
    counting = "def get_display_name():\n    this.asked = this.asked + 1\n    return this.name\n"
    game.db.add_verb(note, "get_display_name", counting, owner=WIZARD)
    stats = game.server.runtime.stats
    frames = stats["frames"]
    for line in (
        "@commands take note on table",
        "@commands take all from table",
        "@commands take all but note on table",
        "@commands look note in drawer on table",
        "take zebra on table",
        "take note on zebra",
    ):
        assert game.do("Bob", line)[0] in ("done", "failed"), line
    assert stats["frames"] == frames and game.db.get_value(note, "asked") == 0


def test_no_command_every_player_has_is_spelled_as_a_direction_or_its_short_form(game):
    # Ensure no player, set, or room command spelling collides with a core direction or abbreviation.
    db = game.db
    directions = set(db.get_value(SYS, "opposites"))
    directions |= {short for shorts in db.get_value(SYS, "abbreviations").values() for short in shorts}
    assert {"n", "ne", "u", "d", "in", "out", "north"} <= directions
    searched = [game.sys(key) for key in ("player", "building", "programming", "admin", "room", "start_room")]
    spellings = {}
    for oid in searched:
        for ancestor in db.ancestors(oid):
            for name, record in db.objects[ancestor]["verbs"].items():
                for text in record.get("commands") or ():
                    for spelling in parse_pattern(text).spellings:
                        spellings.setdefault(spelling, f"#{ancestor}.{name} {text!r}")
    clashes = {word: where for word, where in spellings.items() if word in directions}
    assert clashes == {}
    assert "l" in spellings and "inv" in spellings and "i" in spellings  # verify expected inventory aliases


def test_examine_and_look_name_a_thing_by_where_it_is(game):
    # @examine uses a standard object slot, so nested phrases like 'note on table' work.
    table_, note = table(game)
    room_events(game, "Bob")
    done(game, "Bob", "@examine note on table")
    assert room_events(game, "Bob")[0]["text"].startswith(f"a yellow note (#{note}) is a generic note")
    done(game, "Bob", "look at note on table")
    events = room_events(game, "Bob")
    assert events[0]["text"].startswith("a yellow note")
