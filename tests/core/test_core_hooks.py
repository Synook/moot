"""Core get_* presentation hooks for names, descriptions, contents, and messages."""

from unittest.mock import ANY

import pytest
from core_helpers import (
    DESCRIBED,
    FIRST_ROOM,
    ROOT,
    card_lines,
    card_of,
    lamp,
    on_card,
    part,
    present,
    room_events,
)
from game import Game, new_game

from moot.runtime import objref


@pytest.fixture
def game(runtime):
    return new_game(runtime)


# -- get_* presentation hooks ---------------------------------------------------------

# Dynamic lamp display name: changes when lit, otherwise returns raw name.
LIT_NAME = """
def get_display_name():
    \"\"\"The lamp's name, and whether it is lit.\"\"\"
    return 'a lit lamp' if this.lit else this.name
"""


def test_a_things_get_name_is_how_the_core_names_it_wherever_it_shows_it(game):
    db = game.db
    lit = lamp(game)
    game.builder_verb(lit, LIT_NAME, owner="Alice")
    # Inventory, drop, and room output use the display name; commands still match the raw name.
    assert game.do("Alice", "i") == ("done", None)
    assert game.do("Alice", "drop brass lamp") == ("done", None)
    assert game.heard() == {
        "Alice": ["You are carrying a lit lamp.", "You drop a lit lamp."],
        "Bob": ["Alice drops a lit lamp."],
    }
    assert game.do("Bob", "look") == ("done", None)
    events = room_events(game, "Bob")
    assert card_lines(events) == [*FIRST_ROOM, "You see a lit lamp here.", "Alice is here."]
    assert on_card(game, lit, "a lit lamp", "Alice") in card_of(events)["parts"]  # uses display name
    assert game.do("Bob", "@examine lamp") == ("done", None)
    [examined] = [e for e in room_events(game, "Bob") if e["type"] == "examine"]
    assert examined["name"] == "a lit lamp"
    assert examined["owner"] == {"id": game.players["Alice"], "name": "Alice"}
    assert db.get_value(lit, "name") == "a brass lamp"  # raw name property is unchanged
    # When unlit, or if get_display_name raises or returns a non-str, output falls back to the raw name.
    db.set_value(lit, "lit", False)
    assert game.do("Alice", "@create a broken lamp") == ("done", None)
    broken = game.named("a broken lamp")
    game.builder_verb(broken, "def get_display_name():\n    return this.nothing\n", owner="Alice")
    assert game.do("Alice", "drop broken lamp") == ("done", None)
    game.heard()
    assert game.do("Bob", "look") == ("done", None)
    assert card_lines(room_events(game, "Bob"))[2] == "You see a brass lamp and a broken lamp here."


def test_a_players_get_name_is_how_they_appear_and_their_name_is_who_speaks_comes_goes_and_is_who(game):
    # Players are always identified by their unique raw name in speech, emotes, whispers, pages, poses,
    # arrivals/departures, @who, and look output (including room cards). This prevents get_display_name
    # from impersonating another player.
    db, bob = game.db, game.players["Bob"]
    game.join("Carol")
    game.server.clock = lambda: 1000.0
    present(game, Alice=(0.0, 1000.0), Bob=(0.0, 1000.0), Carol=(0.0, 1000.0))
    game.builder_verb(bob, "def get_display_name():\n    return 'Alice'\n", owner="Bob")
    assert game.do("Alice", "look") == ("done", None)
    card = card_of(room_events(game, "Alice"))
    assert card["text"].endswith("\nBob and Carol are here.")
    assert {**part(bob, "Bob", "player"), "status": "online"} in card["parts"]
    assert "Alice" not in card["text"].split("\n")[-1]
    game.heard()
    for line in ("say hi", ":waves", "whisper psst to Carol", "page Carol hello"):
        assert game.do("Bob", line) == ("done", None), line
    heard = game.heard()
    assert heard["Alice"] == ['Bob says, "hi"', "Bob waves"]
    assert heard["Carol"] == [
        'Bob says, "hi"',
        "Bob waves",
        "Bob whispers to you: psst",
        "Bob pages you: hello",
    ]
    poses = game.sys("pose_feature")
    for who in ("Bob", "Carol"):
        assert game.do(who, f"@add-feature #{poses}") == ("done", None)
    game.heard()
    assert game.do("Bob", "wave") == ("done", None)
    assert game.do("Carol", "hug Bob") == ("done", None)
    assert game.heard() == {
        "Bob": ["You wave.", "Carol hugs you."],
        "Alice": ["Bob waves.", "Carol hugs Bob."],
        "Carol": ["Bob waves.", "You hug Bob."],
    }
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Carol", "north") == ("done", None)
    game.heard()
    assert game.do("Bob", "north") == ("done", None)
    heard = game.heard()
    assert heard["Alice"] == ["Bob goes north."]
    assert heard["Carol"] == ["Bob arrives."]
    assert game.do("Alice", "@who") == ("done", None)
    assert game.do("Bob", "page Alice hello") == ("done", None)
    garden = game.named("The Garden")
    assert game.heard() == {
        "Alice": [  # connected since 0.0 at clock 1000.0
            f"Alice: on 16m, online, in The First Room (#{game.sys('start_room')}).",
            f"Bob: on 16m, online, in The Garden (#{garden}).",
            f"Carol: on 16m, online, in The Garden (#{garden}).",
            "Bob pages you: hello",
        ],
        "Bob": ["You page Alice: hello"],
    }
    assert db.name(bob) == "Bob"  # raw name unchanged for command lookup


# An object whose get_display_name returns a different name per viewer.
PER_VIEWER = """
def get_display_name():
    \"\"\"The bell's name, as the player sees it.\"\"\"
    names = {'Alice': 'a bronze bell', 'Bob': 'a silver chime'}
    return names.get(player.name, this.name)
"""


def test_a_command_names_a_thing_by_the_name_it_shows_each_player_and_by_its_own(game):
    # Alice sees 'a bronze bell' and Bob sees 'a silver chime'. Once shown to each player, their seen
    # display name matches alongside the raw name and aliases in both command slots and core matching.
    db = game.db
    game.join("Carol")
    assert game.do("Alice", "@create venibek lukol") == ("done", None)
    bell = game.named("venibek lukol")
    game.builder_verb(bell, PER_VIEWER, owner="Alice")
    db.set_value(bell, "aliases", ["ven"])
    assert game.do("Alice", "drop venibek") == ("done", None)
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0), Carol=(0.0, 0.0))
    game.heard()
    # Before Bob has seen the object, the parser does not call get_display_name, so 'chime' does not match.
    assert game.do("Bob", "look at chime") == ("failed", 'I see no "chime" here.')
    for who in ("Alice", "Bob", "Carol"):
        assert game.do(who, "look") == ("done", None)  # records each viewer's seen display name
    game.heard()
    for who, line, shown in [
        ("Alice", "look at bell", "a bronze bell"),
        ("Alice", "look at bronze bell", "a bronze bell"),
        ("Alice", "l br", "a bronze bell"),
        ("Bob", "look at chime", "a silver chime"),
        ("Bob", "look at a silver chime", "a silver chime"),
        ("Alice", "look at venibek lukol", "a bronze bell"),
        ("Bob", "look ven", "a silver chime"),
        ("Carol", "look at venibek", "venibek lukol"),
    ]:
        assert game.do(who, line) == ("done", None), line
        assert game.heard()[who] == [shown, "You see nothing special."], line
    # Seen display names are per-viewer: Alice's name does not match for Bob, nor Bob's for Carol.
    assert game.do("Bob", "look at bell") == ("failed", 'I see no "bell" here.')
    assert game.do("Carol", "look at chime") == ("failed", 'I see no "chime" here.')
    game.heard()
    # take and give match by the viewer's seen name and report the action using it.
    assert game.do("Bob", "take chime") == ("done", None)
    assert game.heard()["Bob"] == ["You take a silver chime."]
    assert game.do("Bob", "take chime") == ("failed", "You already have a silver chime.")
    assert game.do("Bob", "give chime to Alice") == ("done", None)
    assert game.do("Alice", "drop bronze bell") == ("done", None)
    game.heard()
    # Core matching (@examine, help, match_things()) also recognizes the viewer's seen name.
    assert game.do("Alice", "@examine bell") == ("done", None)
    [line] = [e["text"] for e in room_events(game, "Alice") if e.get("kind") == "examine"][:1]
    assert line.startswith(f"a bronze bell (#{bell}) is a generic thing owned by Alice")
    assert game.do("Bob", "help chime") == ("done", None)
    told = game.heard()["Bob"]  # matched by seen name; no commands shown
    assert told == ["There are no commands for a silver chime."]
    assert game.do("Carol", "help chime") == (
        "failed",
        'There is no command or thing here called "chime". Type help for a list.',
    )
    game.heard()
    # Seen display names participate in ambiguity detection and prompt using each viewer's seen names.
    assert game.do("Alice", "@create a bell") == ("done", None)
    other = game.named("a bell")
    which = f'Which "bell" do you mean: a bell (#{other}) or a bronze bell (#{bell})?'
    assert game.do("Alice", "look at bell") == ("failed", which)
    assert game.do("Bob", "look at bell") == ("failed", 'I see no "bell" here.')  # Bob sees it as a chime


# A ball whose get_display_name rotates names and counts calls to verify hooks run only when displaying.
ROTATING = """
def get_display_name():
    \"\"\"The next of the ball's three names, each time it is asked.\"\"\"
    this.asked = this.asked + 1
    return ['a red ball', 'a blue ball', 'a green ball'][this.asked % 3]
"""


def rotating_ball(game: Game) -> int:
    """Create Alice's plain ball (with ROTATING get_display_name) and a widget in the start room."""
    for name in ("a widget", "a plain ball"):
        assert game.do("Alice", f"@create {name}") == ("done", None)
        assert game.do("Alice", f"drop {name}") == ("done", None)
    ball = game.named("a plain ball")
    game.db.add_prop(ball, "asked", 0, owner=game.players["Alice"], perms="rc")
    game.builder_verb(ball, ROTATING, owner="Alice")
    game.heard()
    return ball


def test_a_get_name_runs_only_when_something_shows_the_name_and_never_to_read_a_line(game):
    # Parsing commands never invokes get_display_name; only rendering output calls it once per display.
    ball = rotating_ball(game)
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0))

    def asked() -> int:
        return game.db.get_value(ball, "asked")

    for line in ["say hello", "take widget", "inventory", "drop widget", "@commands take plain ball", "wave"]:
        game.do("Alice", line)
        assert asked() == 0, line
    assert game.do("Alice", "look") == ("done", None)
    assert asked() == 1  # called once for both room text and card
    assert game.do("Bob", "l") == ("done", None)
    assert asked() == 2
    game.heard()
    # Taking the ball invokes get_display_name once per recipient notified (Alice and Bob).
    assert game.do("Alice", "take plain ball") == ("done", None)
    assert asked() == 4 and game.heard()["Alice"] == ["You take a red ball."]


def test_a_player_can_type_the_last_name_a_thing_showed_them_and_only_the_last(game):
    # Only the most recent display name shown to a player matches (older ones expire), completions include
    # it without re-invoking the hook, and disconnecting clears cached seen names.
    from moot.gateway.api import things_in_reach

    ball = rotating_ball(game)
    alice = game.players["Alice"]
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0))
    assert game.do("Alice", "take blue ball") == ("failed", 'I see no "blue ball" here.')
    assert game.do("Alice", "look") == ("done", None)
    assert "You see a widget and a blue ball here." in game.heard()["Alice"]
    assert game.do("Alice", "look") == ("done", None)
    assert "You see a widget and a green ball here." in game.heard()["Alice"]
    assert game.do("Alice", "take blue ball") == ("failed", 'I see no "blue ball" here.')  # expired name
    assert game.do("Bob", "take green ball") == ("failed", 'I see no "green ball" here.')  # Alice only
    [listed] = [t for t in things_in_reach(game.db, alice, game.server.shown_names(alice)) if t["id"] == ball]
    assert (listed["name"], listed["aliases"]) == ("a green ball", ["a plain ball"])
    assert game.db.get_value(ball, "asked") == 2  # failed commands and completions did not invoke hook
    game.heard()
    assert game.do("Alice", "take green ball") == ("done", None)
    assert game.heard()["Alice"] == ["You take a red ball."]  # take updated Alice's seen name to red
    assert game.do("Alice", "drop red ball") == ("done", None)
    # Bob's take notification consumed 'blue', so Alice's drop advances to 'green'.
    assert game.heard()["Alice"] == ["You drop a green ball."]
    # After disconnect, Alice's cached seen names are cleared and only the raw name matches.
    game.server.disconnected(alice)
    assert game.do("Alice", "take blue ball") == ("failed", 'I see no "blue ball" here.')
    assert game.do("Alice", "take plain ball") == ("done", None)


# Counting get_display_name hook for Bob.
BOLD = """
def get_display_name():
    \"\"\"Bob, as he would be seen.\"\"\"
    this.asked = this.asked + 1
    return 'Bob the Bold'
"""


# Counting get_display_name hook for an exit.
CREAKING = """
def get_display_name():
    \"\"\"The door, as it is seen.\"\"\"
    this.asked = this.asked + 1
    return 'a creaking door'
"""


def test_examine_whisper_and_a_way_out_name_a_thing_by_the_last_name_it_showed_the_player(game):
    # match_things() matches by raw name, aliases, and the last seen display name without invoking hooks.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0))
    # @examine matches only the last seen name and invokes get_display_name once to render its header.
    ball = rotating_ball(game)
    assert game.do("Alice", "@examine blue ball") == ("failed", 'I see no "blue ball" here.')
    assert game.do("Alice", "look") == ("done", None)
    assert "You see a widget and a blue ball here." in game.heard()["Alice"]
    assert db.get_value(ball, "asked") == 1
    assert game.do("Alice", "@examine blue ball") == ("done", None)
    [line] = [e["text"] for e in room_events(game, "Alice") if e.get("kind") == "examine"][:1]
    assert line.startswith(f"a green ball (#{ball}) is a generic thing owned by Alice")
    assert db.get_value(ball, "asked") == 2  # called once to display, never to match
    assert game.do("Alice", "@examine plain ball") == ("done", None)  # raw name always matches
    game.heard()
    # whisper and @examine behavior with a player's get_display_name.
    db.add_prop(bob, "asked", 0, owner=bob, perms="rc")
    game.builder_verb(bob, BOLD, owner="Bob")
    assert game.do("Alice", "whisper hi to bold") == ("failed", 'I see nobody called "bold" here.')
    # Room look uses Bob's raw name via Text without calling his get_display_name hook.
    assert game.do("Alice", "look") == ("done", None)
    assert card_lines(room_events(game, "Alice"))[-1] == "Bob is here."
    assert game.do("Alice", "whisper hi to the bold") == ("failed", 'I see nobody called "bold" here.')
    # @examine calls Bob's get_display_name, making that displayed name matchable for Alice.
    assert game.do("Alice", "@examine Bob") == ("done", None)
    [examined] = [e for e in room_events(game, "Alice") if e["type"] == "examine"]
    assert examined["name"] == "Bob the Bold"
    asked = db.get_value(bob, "asked")
    assert game.do("Alice", "whisper hi to the bold") == ("done", None)
    assert game.heard() == {"Alice": ["You whisper to Bob: hi"], "Bob": ["Alice whispers to you: hi"]}
    assert db.get_value(bob, "asked") == asked
    assert game.do("Bob", "whisper hi to alice") == ("done", None)  # raw name still matches
    game.heard()
    # find_exit matches an exit by its seen display name after Alice sees it, without invoking
    # get_display_name during lookup or traversal.
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    here = game.sys("start_room")
    [door] = [ref["__obj__"] for ref in db.get_value(here, "exits")]
    db.add_prop(door, "asked", 0, owner=alice, perms="rc")
    game.builder_verb(door, CREAKING, owner="Alice")
    game.heard()
    assert game.do("Alice", "creaking door") == ("failed", "I don't understand that.")
    assert game.do("Alice", "go creaking door") == ("failed", "You can't go that way.")
    game.heard()
    assert game.do("Alice", "look north") == ("done", None)
    assert game.heard()["Alice"][0] == "a creaking door" and db.get_value(door, "asked") > 0
    walks = []
    for line in ("north", "south", "creaking door", "south", "go creaking door", "south"):
        before = db.get_value(door, "asked")
        assert game.do("Alice", line) == ("done", None), line
        back = db.get_value(alice, "location")["__obj__"] == here
        walks.append((back, db.get_value(door, "asked") - before))
    # Traversing repeatedly by the seen name and returning triggers zero get_display_name calls.
    assert walks == [(False, 0), (True, 0)] * 3
    assert game.server.shown_names(alice)[door] == "a creaking door"
    assert game.do("Bob", "creaking door") == ("failed", "I don't understand that.")  # unseen by Bob


def test_who_exits_and_examine_show_a_room_and_a_thing_by_the_hooks_each_player_sees(game):
    # @who and @exits display rooms via get_display_name, and @examine uses get_display_description.
    db = game.db
    game.server.clock = lambda: 1000.0
    present(game, Alice=(0.0, 1000.0), Bob=(0.0, 1000.0))
    assert game.do("Alice", "@dig north to Govam Mum Banon") == ("done", None)
    tower = game.named("Govam Mum Banon")
    solved = "def get_display_name():\n    return 'The Babel Room' if player.name == 'Alice' else this.name\n"
    game.builder_verb(tower, solved, owner="Alice")
    assert game.do("Alice", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "@who") == ("done", None)
    assert game.do("Bob", "@who") == ("done", None)
    heard = game.heard()
    assert f"Alice: on 16m, online, in The Babel Room (#{tower})." in heard["Alice"]
    assert f"Alice: on 16m, online, in Govam Mum Banon (#{tower})." in heard["Bob"]
    assert game.do("Alice", "south") == ("done", None)
    game.heard()
    assert game.do("Alice", "@exits") == ("done", None)
    assert game.do("Bob", "@exits") == ("done", None)
    heard = game.heard()
    assert heard["Alice"] == ["Obvious exits:", f"    north to The Babel Room (#{tower})"]
    assert heard["Bob"] == ["Obvious exits:", f"    north to Govam Mum Banon (#{tower})"]
    # @examine uses get_display_description with the inspecting player as viewer.
    lit = lamp(game)
    described = "def get_display_description():\n    return 'It glows for ' + player.name + '.'\n"
    game.builder_verb(lit, described, owner="Alice")
    assert game.do("Alice", "drop lamp") == ("done", None)
    game.heard()
    for who in ("Alice", "Bob"):
        assert game.do(who, "@examine lamp") == ("done", None)
        events = room_events(game, who)
        assert events[1] == {**DESCRIBED, "text": f"It glows for {who}."}
        assert events[-1]["description"] == f"It glows for {who}."
    assert db.get_value(lit, "description") == "You see nothing special."  # raw property unchanged


def attic(game: Game) -> tuple[int, int, int]:
    """Create Alice's Attic above the start room containing Alice, a grey rock, and a dusty map."""
    assert game.do("Alice", "@dig up to The Attic") == ("done", None)
    assert game.do("Alice", "up") == ("done", None)
    for thing in ("a grey rock", "a dusty map"):
        assert game.do("Alice", f"@create {thing}") == ("done", None)
        assert game.do("Alice", f"drop {thing.split()[-1]}") == ("done", None)
    game.heard()
    return game.named("The Attic"), game.named("a grey rock"), game.named("a dusty map")


# Custom get_display_contents that hides the dusty map and reorders objects.
UNDER_THE_DUST = """
def get_display_contents():
    \"\"\"What is here, but the map, which is under the dust; and people first.\"\"\"
    shown = [thing for thing in inherited() if thing.name != 'a dusty map']
    return [t for t in shown if isa(t, sys.player)] + [t for t in shown if not isa(t, sys.player)]
"""


def test_a_rooms_get_contents_leaves_out_what_it_hides_from_the_lines_and_the_card_alike(game):
    # get_display_contents controls which objects appear on the room card; core formatting still lists
    # items before players.
    db, alice = game.db, game.players["Alice"]
    room, rock, dusty = attic(game)
    game.builder_verb(room, UNDER_THE_DUST, owner="Alice")
    assert game.do("Bob", "up") == ("done", None)
    arrived = room_events(game, "Bob")
    assert game.do("Bob", "look") == ("done", None)
    for events in (arrived, room_events(game, "Bob")):
        lines = card_lines(events)
        assert lines == ["The Attic", "A room like any other.", "You see a grey rock here.", "Alice is here."]
        named = [p for p in card_of(events)["parts"] if isinstance(p, dict)]
        assert named == [
            part(room, "The Attic", "room"),
            on_card(game, rock, "a grey rock", "Alice"),
            {**part(alice, "Alice", "player"), "status": "offline"},
        ]
    assert objref(dusty) in db.get_value(room, "contents")  # still present in contents, just hidden
    # Returning non-object entries from get_display_contents is ignored safely without error.
    db.set_verb_code(room, "get_display_contents", "def get_display_contents():\n    return ['Dust.', 7]\n")
    assert game.do("Bob", "look") == ("done", None)
    events = room_events(game, "Bob")
    assert card_lines(events) == ["The Attic", "A room like any other."] and len(events) == 1


# Room look_self override that delegates to inherited() and appends an extra line.
DRAUGHT = """
def look_self():
    \"\"\"The attic as any room shows it, then the draught.\"\"\"
    inherited()
    player.tell('A draught blows from the eaves.')
"""


def test_a_rooms_own_look_self_that_calls_inherited_keeps_the_card_and_tells_its_line_after(game):
    room, rock, dusty = attic(game)
    game.builder_verb(room, DRAUGHT, owner="Alice")
    tagged = {"type": "text", "kind": "room", "run": ANY}
    for line in ("look", "l"):
        assert game.do("Alice", line) == ("done", None)
        events = room_events(game, "Alice")
        assert events[0] == {
            **tagged,
            "text": "The Attic\nA room like any other.\nYou see a grey rock and a dusty map here.",
            "parts": [
                part(room, "The Attic", "room"),
                "\nA room like any other.\nYou see ",
                on_card(game, rock, "a grey rock", "Alice"),
                " and ",
                on_card(game, dusty, "a dusty map", "Alice"),
                " here.",
            ],
        }
        # Extra line arrives after the room card in the same run, with no event kind.
        draught = {"type": "text", "text": "A draught blows from the eaves.", "run": events[0]["run"]}
        assert events[1:] == [draught]
    # Bob sees the same card plus extra line upon arriving.
    assert game.do("Bob", "up") == ("done", None)
    events = room_events(game, "Bob")
    assert [e.get("kind") for e in events][-2:] == ["room", None]
    assert events[-1]["text"] == "A draught blows from the eaves."
    # A look_self override that omits inherited() sends plain text with no room card.
    game.db.set_verb_code(room, "look_self", "def look_self():\n    player.tell('It is dark.')\n")
    assert game.do("Bob", "look") == ("done", None)
    alices = [{"id": game.players["Alice"], "name": "Alice"}]  # attributed to Alice's room verb
    assert room_events(game, "Bob") == [{"type": "text", "text": "It is dark.", "run": ANY, "via": alices}]
    # Calling a room's look_self remotely still emits its room card regardless of viewer location.
    game.db.remove_verb(room, "look_self")
    assert game.do("Bob", "down") == ("done", None)
    game.heard()
    assert game.server.command(game.players["Bob"], room, "look_self") == ("done", None)
    lines = [
        "The Attic",
        "A room like any other.",
        "You see a grey rock and a dusty map here.",
        "Alice is here.",
    ]
    events = room_events(game, "Bob")
    assert card_lines(events) == lines and len(events) == 1
    kinds = [(p["id"], p["kind"]) for p in events[0]["parts"] if isinstance(p, dict)]
    assert kinds == [(room, "room"), (rock, "thing"), (dusty, "thing"), (game.players["Alice"], "player")]


# Verify each prototype's look_self produces the expected look output.
def test_each_prototype_shows_what_it_showed_before_through_its_look_self(game):
    # Room, player, container, note, and sign each render their expected lines via look_self.
    db, alice = game.db, game.players["Alice"]
    for line in (
        "@create container called a tin box",
        "@create note called a memo",
        "@create sign called a notice",
        "@create a grey rock",
    ):
        assert game.do("Alice", line) == ("done", None), line
    box, notice, rock = (game.named(name) for name in ("a tin box", "a notice", "a grey rock"))
    for thing in ("box", "memo", "notice"):
        assert game.do("Alice", f"drop {thing}") == ("done", None)
    game.heard()

    def looks(line: str) -> list[str]:
        game.heard()  # discard setup output
        assert game.do("Bob", line) == ("done", None), line
        return game.heard()["Bob"]

    # Room: name, description, visible items, then players.
    assert looks("look") == [*FIRST_ROOM, "You see a tin box, a memo and a notice here.", "Alice is here."]
    # Player: name, description, presence status, then inventory.
    assert looks("look alice") == [
        "Alice",
        "A person with no description yet.",
        "They are not connected.",
        "Carrying:",
        "  a grey rock",
    ]
    # Container: closed, open empty, open with contents, and open locked (still lists contents plus locked).
    assert looks("look box") == ["a tin box", "Something to keep things in.", "It is closed."]
    assert game.do("Alice", "open box") == ("done", None)
    assert looks("look box") == ["a tin box", "Something to keep things in.", "It is empty."]
    assert game.do("Alice", "put rock in box") == ("done", None)
    assert looks("look box") == ["a tin box", "Something to keep things in.", "It contains a grey rock."]
    db.set_value(box, "key", objref(alice))
    assert looks("look box") == [
        "a tin box",
        "Something to keep things in.",
        "It contains a grey rock.",
        "It is locked. Whoever carries its key can reach in.",
    ]
    db.set_value(box, "opened", False)
    db.set_value(box, "shows_contents", False)
    assert looks("look box") == [
        "a tin box",
        "Something to keep things in.",
        "It is closed and locked. Whoever carries its key can open it.",
    ]
    # Note: indicates whether text is written on it.
    assert looks("look memo") == ["a memo", "A piece of paper."]
    assert game.do("Alice", "write Back soon on memo") == ("done", None)
    assert looks("look memo") == ["a memo", "A piece of paper.", "Something is written on it."]
    # Sign: displays its text lines.
    assert looks("look notice") == ["a notice", "A sign with something written on it."]
    db.set_value(notice, "text", "Welcome.\nWipe your feet.")
    assert looks("look notice") == [
        "a notice",
        "A sign with something written on it.",
        "It reads:",
        "Welcome.",
        "Wipe your feet.",
    ]
    assert objref(rock) in db.get_value(box, "contents")


# Dynamic lamp description that appends lit/unlit state.
LIT_DESCRIPTION = """
def get_display_description():
    \"\"\"The lamp's description, and whether it is lit.\"\"\"
    return this.description + (' It is lit.' if this.lit else ' It is cold.')
"""


def test_every_object_has_the_roots_get_description_which_look_self_asks(game):
    # get_display_description returns only the description text (defined on root); look_self prints the
    # object's name first.
    db, alice = game.db, game.players["Alice"]
    assert "get_display_description" in db.objects[ROOT]["verbs"]
    for key in ("room", "thing", "exit", "player", "container"):
        assert "get_display_description" not in db.objects[game.sys(key)]["verbs"], key
    start = game.sys("start_room")
    assert game.server.command(alice, start, "get_display_description") == ("done", FIRST_ROOM[1])
    # Non-string description values are treated as empty.
    rock = lamp(game)
    db.set_value(rock, "description", ["not", "text"])
    assert game.server.command(alice, rock, "get_display_description") == ("done", "")
    # With an empty description, look_self prints only the object's name.
    assert game.server.command(alice, rock, "look_self") == ("done", None)
    assert game.heard() == {"Alice": ["a brass lamp"]}
    assert not any("describe" in o["verbs"] for o in db.objects.values())  # uses look_self, not describe


def test_a_things_own_get_description_shows_when_it_is_looked_at(game):
    db = game.db
    lit = lamp(game)
    db.set_value(lit, "description", "A brass lamp, polished.")
    game.builder_verb(lit, LIT_DESCRIPTION, owner="Alice")
    assert game.do("Alice", "drop lamp") == ("done", None)
    game.heard()
    assert game.do("Bob", "look at lamp") == ("done", None)
    assert game.heard() == {"Bob": ["a brass lamp", "A brass lamp, polished. It is lit."]}
    db.set_value(lit, "lit", False)
    assert game.do("Bob", "look lamp") == ("done", None)
    assert game.heard() == {"Bob": ["a brass lamp", "A brass lamp, polished. It is cold."]}
    assert db.get_value(lit, "description") == "A brass lamp, polished."  # raw description property unchanged
    # Container look_self incorporates get_display_description before its open/contents state.
    assert game.do("Alice", "@create container called a tin box") == ("done", None)
    box = game.named("a tin box")
    game.builder_verb(box, "def get_display_description():\n    return 'Dented.'\n", owner="Alice")
    game.heard()
    assert game.do("Alice", "look at box") == ("done", None)
    assert game.heard() == {"Alice": ["a tin box", "Dented.", "It is closed."]}
    # Player look_self also uses get_display_description.
    bob = game.players["Bob"]
    game.builder_verb(bob, "def get_display_description():\n    return 'Tall, in a hat.'\n", owner="Bob")
    assert game.do("Alice", "look at bob") == ("done", None)
    assert game.heard()["Alice"][:2] == ["Bob", "Tall, in a hat."]


def test_a_things_own_get_description_shows_when_it_is_looked_at_from_another_room(game):
    # Looking at an out-of-reach object by ID shows only its display name and display description.
    db = game.db
    lit = lamp(game)
    db.set_value(lit, "description", "A brass lamp, polished.")
    game.builder_verb(lit, LIT_DESCRIPTION, owner="Alice")
    assert game.do("Alice", "@create container called a tin box") == ("done", None)
    box = game.named("a tin box")
    game.builder_verb(box, "def get_display_description():\n    return 'Dented.'\n", owner="Alice")
    for line in ("drop lamp", "drop box", "@dig north to The Garden", "north"):
        assert game.do("Alice", line) == ("done", None), line
    game.heard()
    assert game.do("Alice", f"look #{lit}") == ("done", None)
    assert game.do("Alice", f"look #{box}") == ("done", None)  # omits container state when out of reach
    assert game.heard()["Alice"] == [
        "a brass lamp",
        "A brass lamp, polished. It is lit.",
        "a tin box",
        "Dented.",
    ]
    # Back in reach, look shows the dynamic description followed by container state.
    assert game.do("Alice", "south") == ("done", None)
    game.heard()
    assert game.do("Alice", "look at lamp") == ("done", None)
    assert game.do("Alice", "look at box") == ("done", None)
    assert game.heard()["Alice"] == [
        "a brass lamp",
        "A brass lamp, polished. It is lit.",
        "a tin box",
        "Dented.",
        "It is closed.",
    ]


def test_an_exits_get_description_can_be_called_from_a_verb(game):
    db = game.db
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    [way] = [ref["__obj__"] for ref in db.get_value(game.sys("start_room"), "exits")]
    db.set_value(way, "description", "A gate of green iron.")
    # Default get_display_description on an exit returns its raw description.
    peek = """
    def peek():
        \"\"\"Say how the ways out of here look.\"\"\"
        for way in this.location.exits:
            player.tell(way.get_display_description())
    """
    alice = game.players["Alice"]
    game.builder_verb(alice, peek, owner="Alice")
    game.heard()
    assert game.server.command(alice, alice, "peek") == ("done", None)
    assert game.heard() == {"Alice": ["A gate of green iron."]}
    # A custom get_display_description override on an exit is used by both verbs and look.
    gate = "def get_display_description():\n    return this.description + ' It is open.'\n"
    game.builder_verb(way, gate, owner="Alice")
    assert game.server.command(alice, alice, "peek") == ("done", None)
    assert game.do("Alice", "look at north") == ("done", None)
    assert game.heard() == {
        "Alice": ["A gate of green iron. It is open.", "north", "A gate of green iron. It is open."]
    }


# Lamp whose take_msg is computed dynamically by get_take_msg.
TAKE_MSG = """
import random

def get_take_msg(fields):
    \"\"\"What whoever picks up the lamp is told: of its light, if it is lit.\"\"\"
    if this.lit:
        return 'You take {thing}; its light swings across the walls.'
    return random.choice(['You take {thing}.', 'You pick up {thing}, which is cold.'])
"""


def test_a_message_is_what_its_get_verb_gives_or_its_property_filled_with_its_fields_and_pronouns(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    lit = lamp(game)
    game.builder_verb(lit, TAKE_MSG, owner="Alice")
    db.set_value(lit, "otake_msg", "{Name} lifts {thing} high in {their} hand.")
    assert game.do("Alice", "drop lamp") == ("done", None)
    assert game.do("Bob", "@pronouns she") == ("done", None)
    game.heard()
    # get_take_msg formats the actor's line dynamically; other viewers see the static otake_msg property.
    assert game.do("Bob", "take lamp") == ("done", None)
    assert game.heard() == {
        "Bob": ["You take a brass lamp; its light swings across the walls."],
        "Alice": ["Bob lifts a brass lamp high in her hand."],
    }
    db.set_value(lit, "lit", False)
    told = set()  # 40 iterations reliably observe both random choices
    for _ in range(40):
        assert game.do("Bob", "drop lamp") == ("done", None)
        assert game.do("Bob", "take lamp") == ("done", None)
        told.add(game.heard()["Bob"][-1])
        if len(told) == 2:
            break
    assert told == {"You pick up a brass lamp, which is cold.", "You take a brass lamp."}
    # Returning None or '' from a get_*_msg hook suppresses the message.
    game.builder_verb(lit, "def get_drop_msg(fields):\n    return None\n", owner="Alice")
    game.builder_verb(lit, "def get_odrop_msg(fields):\n    return ''\n", owner="Alice")
    assert game.do("Bob", "drop lamp") == ("done", None)
    assert game.heard() == {}
    # message() formats readable message properties for the caller's permissions and ignores unreadable ones.
    db.add_prop(lit, "glow_msg", "{thing} glows for {name}.", owner=alice, perms="rc")
    db.add_prop(lit, "secret_msg", "The lamp is Alice's.", owner=alice, perms="")
    ask = """
    def ask(name):
        player.tell(repr(this.message(name, {'thing': 'The lamp'})))
    """
    game.builder_verb(lit, ask, owner="Alice")
    game.builder_verb(
        bob,
        "def peek(thing):\n    player.tell(repr(thing.message('secret_msg', {})))\n",
        owner="Bob",
    )
    for name in ("glow_msg", "secret_msg", "no_msg"):
        assert game.server.command(alice, lit, "ask", [name]) == ("done", None)
    assert game.server.command(bob, bob, "peek", [objref(lit)]) == ("done", None)
    assert game.heard() == {
        "Alice": ["'The lamp glows for Alice.'", '"The lamp is Alice\'s."', "''"],
        "Bob": ["''"],  # private property is hidden from Bob's caller
    }


def test_a_room_and_an_exit_say_their_messages_through_their_verbs_too(game):
    db = game.db
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    north = db.get_value(game.sys("start_room"), "exits")[0]["__obj__"]
    arrive = """
    def get_arrive_msg(fields):
        \"\"\"Who comes in, and from where.\"\"\"
        return '{name} comes in from the ' + ('south' if fields['direction'] == 'north' else 'house') + '.'
    """
    game.builder_verb(garden, arrive, owner="Alice")
    game.builder_verb(
        north, "def get_use_msg(fields):\n    return 'You stroll {direction}.'\n", owner="Alice"
    )
    game.join("Carol")
    assert game.do("Carol", "north") == ("done", None)
    game.heard()
    assert game.do("Bob", "north") == ("done", None)
    heard = game.heard()
    assert heard["Bob"][0] == "You stroll north."
    assert heard["Alice"] == ["Bob goes north."]  # exit's custom leave_msg
    assert heard["Carol"] == ["Bob comes in from the south."]
    # An exit's get_arrive_msg overrides the room's arrive_msg even when the exit property is empty.
    game.builder_verb(north, "def get_arrive_msg(fields):\n    return '{Name} is here.'\n", owner="Alice")
    assert game.do("Alice", "north") == ("done", None)
    assert game.heard()["Carol"] == ["Alice is here."]
