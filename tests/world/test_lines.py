"""Tests for structured ``Text`` parts across core and bundled command output.

Verifies that objects and players are tagged with accurate kinds (using raw names for players), custom
message templates safely inject object parts without re-parsing, and non-player ``tell`` hooks receive str.
"""

from __future__ import annotations

import textwrap

import pytest
from game import new_game

from moot.runtime import objref

WIZARD = 2
CAROL_SHOWN = "the Bold"  # Carol's get_display_name, ignored by player Text parts


@pytest.fixture
def game(runtime):
    # Place Alice, Bob, Carol (with custom get_display_name), and Bob's item named 'Carol' in start room.
    game = new_game(runtime)
    game.join("Carol")
    game.server.presence = lambda oid: (0.0, 0.0)  # mark all players online
    carol = game.players["Carol"]
    game.db.add_verb(
        carol, "get_display_name", f"def get_display_name():\n    return {CAROL_SHOWN!r}\n", owner=carol
    )
    game.heard()
    return game


def thing(game, owner: str, name: str, kind: str = "thing", where: int | None = None) -> int:
    """Create a ``sys.<kind>`` object owned by ``owner`` named ``name`` in ``where`` (default start room)."""
    db = game.db
    made = db.create(game.sys(kind), owner=game.players[owner])
    db.set_value(made, "name", name)
    game.server.move_object(WIZARD, made, game.sys("start_room") if where is None else where)
    game.server.drain_events()
    return made


def verb(game, oid: int, source: str, owner: str, *commands: str) -> None:
    """Install a verb owned by ``owner`` onto ``oid`` with optional ``commands``."""
    source = textwrap.dedent(source)
    name = source.split("def ", 1)[1].split("(", 1)[0]
    game.db.add_verb(oid, name, source, owner=game.players[owner], commands=list(commands) or None)


def told(game) -> dict[str, list[dict]]:
    """Drain text/error events per player as ``(text, [(id, kind, name), ...] | None)`` tuples."""
    out: dict[str, list] = {}
    for who, event in game.server.drain_events():
        if event.get("type") not in ("text", "error"):
            continue
        parts = event.get("parts")
        marks = (
            None if parts is None else [(p["id"], p["kind"], p["name"]) for p in parts if isinstance(p, dict)]
        )
        out.setdefault(game.db.name(who), []).append((event["text"], marks))
    return out


def ids(game) -> dict[str, int]:
    return dict(game.players)


# -- look output ------------------------------------------------------------------------------------------


def test_a_look_marks_what_is_here_and_who_a_thing_called_like_a_player_as_a_thing(game):
    p = ids(game)
    impostor = thing(game, "Bob", "Carol")
    assert game.do("Alice", "look") == ("done", None)
    [(card, marks)] = told(game)["Alice"]  # room look emits a single card event
    lines = card.split("\n")
    assert lines[2:] == ["You see Carol here.", "Bob and Carol are here."]
    # The decoy item is tagged kind='thing' while Carol is tagged kind='player' with her raw name.
    assert marks[1:] == [
        (impostor, "thing", "Carol"),
        (p["Bob"], "player", "Bob"),
        (p["Carol"], "player", "Carol"),
    ]
    # Looking closely at a thing tags its name.
    assert game.do("Alice", f"look #{impostor}") == ("done", None)
    assert told(game)["Alice"] == [("Carol\nYou see nothing special.", [(impostor, "thing", "Carol")])]
    # Looking at a player tags their raw name as kind='player'.
    assert game.do("Alice", f"look #{p['Carol']}") == ("done", None)
    [(said, marks)] = told(game)["Alice"][:1]
    assert said.startswith("Carol\n") and marks == [(p["Carol"], "player", "Carol")]
    # Looking at a remote object by ID also tags its name.
    hall = game.db.create(game.sys("room"), owner=WIZARD)
    game.server.move_object(WIZARD, impostor, hall)
    game.server.drain_events()
    assert game.do("Alice", f"look #{impostor}") == ("done", None)
    assert told(game)["Alice"] == [("Carol\nYou see nothing special.", [(impostor, "thing", "Carol")])]


# -- social commands ----------------------------------------------------------------------------------


def test_say_emote_page_whisper_and_say_to_mark_each_speaker_by_their_name_as_written(game):
    p = ids(game)
    alice, bob, carol = (p[name] for name in ("Alice", "Bob", "Carol"))
    assert game.do("Carol", "say hi") == ("done", None)
    heard = told(game)
    assert heard["Carol"] == [('You say, "hi"', None)]
    assert heard["Alice"] == heard["Bob"] == [('Carol says, "hi"', [(carol, "player", "Carol")])]
    assert game.do("Carol", ":waves") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == heard["Carol"] == [("Carol waves", [(carol, "player", "Carol")])]
    assert game.do("Carol", "say to Bob psst") == ("done", None)
    heard = told(game)
    assert heard["Carol"] == [('You say to Bob, "psst"', [(bob, "player", "Bob")])]
    assert heard["Bob"] == [('Carol says to you, "psst"', [(carol, "player", "Carol")])]
    assert heard["Alice"] == [
        ('Carol says to Bob, "psst"', [(carol, "player", "Carol"), (bob, "player", "Bob")])
    ]
    assert game.do("Alice", "page Carol hello") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [("You page Carol: hello", [(carol, "player", "Carol")])]
    assert heard["Carol"] == [("Alice pages you: hello", [(alice, "player", "Alice")])]
    assert game.do("Carol", "whisper secret to Alice") == ("done", None)
    heard = told(game)
    assert heard["Carol"] == [("You whisper to Alice: secret", [(alice, "player", "Alice")])]
    assert heard["Alice"] == [("Carol whispers to you: secret", [(carol, "player", "Carol")])]
    # Bundled social poses tag {name} and {person} in wave, bow, and hug output.
    poses = game.sys("pose_feature")
    for who in ("Alice", "Carol"):
        assert game.do(who, f"@add-feature #{poses}") == ("done", None)
    told(game)
    assert game.do("Carol", "wave") == ("done", None)
    heard = told(game)
    assert heard["Carol"] == [("You wave.", None)] and heard["Bob"] == [
        ("Carol waves.", [(carol, "player", "Carol")])
    ]
    assert game.do("Carol", "bow") == ("done", None)
    assert told(game)["Alice"] == [("Carol bows.", [(carol, "player", "Carol")])]
    assert game.do("Alice", "hug Carol") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [("You hug Carol.", [(carol, "player", "Carol")])]
    assert heard["Carol"] == [("Alice hugs you.", [(alice, "player", "Alice")])]
    assert heard["Bob"] == [("Alice hugs Carol.", [(alice, "player", "Alice"), (carol, "player", "Carol")])]
    assert game.do("Alice", "hug me") == ("done", None)
    assert told(game)["Bob"] == [("Alice hugs themself.", [(alice, "player", "Alice")])]


# -- taking, dropping, and giving -------------------------------------------------------------------


def test_take_drop_and_give_mark_the_thing_and_whoever_and_each_player_sees_their_own_names(game):
    p = ids(game)
    alice, bob, carol = (p[name] for name in ("Alice", "Bob", "Carol"))
    impostor = thing(game, "Bob", "Carol")
    lamp = thing(game, "Bob", "brass lamp")
    # Per-viewer get_display_name renders individually for each recipient of Text output.
    verb(game, lamp, 'def get_display_name():\n    return player.name + "\'s lamp"\n', "Bob")
    assert game.do("Alice", f"take #{impostor}") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [("You take Carol.", [(impostor, "thing", "Carol")])]
    assert heard["Bob"] == [
        ("Alice takes Carol.", [(alice, "player", "Alice"), (impostor, "thing", "Carol")])
    ]
    assert game.do("Alice", f"drop #{impostor}") == ("done", None)
    assert told(game)["Carol"] == [
        ("Alice drops Carol.", [(alice, "player", "Alice"), (impostor, "thing", "Carol")])
    ]
    # Multi-item take emits tagged Text for each item.
    assert game.do("Alice", f"take #{impostor} and lamp") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [
        ("You take Carol.", [(impostor, "thing", "Carol")]),
        ("You take Alice's lamp.", [(lamp, "thing", "Alice's lamp")]),
    ]
    assert heard["Bob"] == [
        ("Alice takes Carol.", [(alice, "player", "Alice"), (impostor, "thing", "Carol")]),
        ("Alice takes Bob's lamp.", [(alice, "player", "Alice"), (lamp, "thing", "Bob's lamp")]),
    ]
    assert heard["Carol"][1] == (
        "Alice takes Carol's lamp.",
        [(alice, "player", "Alice"), (lamp, "thing", "Carol's lamp")],
    )
    # Core refusal messages also carry structured Text parts.
    assert game.do("Alice", "take lamp")[0] == "failed"
    assert told(game)["Alice"] == [("You already have Alice's lamp.", [(lamp, "thing", "Alice's lamp")])]
    # Drop the decoy first so 'Carol' resolves uniquely, then verify tagged give output for all viewers.
    assert game.do("Alice", f"drop #{impostor}") == ("done", None)
    told(game)
    assert game.do("Alice", f"give lamp to #{carol}") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [
        ("You give Alice's lamp to Carol.", [(lamp, "thing", "Alice's lamp"), (carol, "player", "Carol")])
    ]
    assert heard["Bob"] == [
        (
            "Alice gives Bob's lamp to Carol.",
            [(alice, "player", "Alice"), (lamp, "thing", "Bob's lamp"), (carol, "player", "Carol")],
        )
    ]
    assert heard["Carol"] == [
        ("Alice gives you Carol's lamp.", [(alice, "player", "Alice"), (lamp, "thing", "Carol's lamp")])
    ]


def test_a_thing_that_hears_gets_the_words_and_one_that_cannot_hear_is_told_nothing(game):
    # Non-player objects with custom tell() receive plain str (rendered for the task player), while objects
    # inheriting root.tell are skipped by announce.
    p = ids(game)
    lamp = thing(game, "Bob", "brass lamp")
    verb(game, lamp, 'def get_display_name():\n    return player.name + "\'s lamp"\n', "Bob")
    ear = thing(game, "Bob", "an ear")
    game.db.add_prop(ear, "heard", [], owner=p["Bob"], perms="rc")
    verb(game, ear, "def tell(text):\n    this.heard = this.heard + [text]\n", "Bob")
    stats = game.server.runtime.stats

    def frames(line: str) -> int:
        before = stats["frames"]
        assert game.do("Alice", line) == ("done", None), line
        told(game)
        return stats["frames"] - before

    frames("say hi")
    alone = frames("say hi")
    for n in range(5):
        thing(game, "Bob", f"pebble {n}")
    assert frames("say hi") == alone  # extra plain objects add zero verb frames
    game.db.set_value(ear, "heard", [])
    assert game.do("Alice", "say hello") == ("done", None)
    assert game.do("Alice", "take lamp") == ("done", None)
    told(game)
    assert game.db.get_value(ear, "heard") == ['Alice says, "hello"', "Alice takes Alice's lamp."]
    # Non-player containers receiving items get plain str in tell().
    box = thing(game, "Bob", "a box", "container")
    game.db.set_value(box, "opened", True)
    game.db.add_prop(box, "heard", [], owner=p["Bob"], perms="rc")
    verb(game, box, "def tell(text):\n    this.heard = this.heard + [text]\n", "Bob")
    assert game.do("Alice", "give lamp to box") == ("done", None)
    told(game)
    assert game.db.get_value(box, "heard")[-1] == "Alice gives you Alice's lamp."


# -- movement and @eject --------------------------------------------------------------------------------


def test_arriving_and_leaving_by_an_exit_home_move_and_eject_mark_who_and_where(game):
    p = ids(game)
    alice, bob, carol = (p[name] for name in ("Alice", "Bob", "Carol"))
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    [north] = [r["__obj__"] for r in game.db.get_value(start, "exits")]
    # Custom leave_msg tags actor, exit, source room, and destination room.
    game.db.set_value(north, "leave_msg", "{name} walks {exit} out of {here}.")
    told(game)
    assert game.do("Carol", "north") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [
        (
            "Carol walks north out of The First Room.",
            [(carol, "player", "Carol"), (north, "exit", "north"), (start, "room", "The First Room")],
        )
    ]
    assert heard["Carol"][0] == ("You go north.", None)  # message without object fields stays plain str
    assert game.do("Alice", "north") == ("done", None)
    assert told(game)["Carol"][0] == ("Alice arrives.", [(alice, "player", "Alice")])
    # 'home' emits tagged arrival/departure lines matching normal walking.
    assert game.do("Carol", "home") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [("Carol leaves.", [(carol, "player", "Carol")])]
    assert heard["Bob"] == [("Carol arrives.", [(carol, "player", "Carol")])]
    # @move tags the moved object and destination.
    assert game.do("Alice", "@create a stone") == ("done", None)
    stone = game.named("a stone")
    told(game)
    assert game.do("Alice", "@move stone to here") == ("done", None)
    assert told(game)["Alice"] == [
        (
            f"You move a stone (#{stone}) to The Garden (#{garden}).",
            [(stone, "thing", "a stone"), (garden, "room", "The Garden")],
        )
    ]
    # @eject tags actor, target, and room for all recipients.
    assert game.do("Bob", "north") == ("done", None)
    told(game)
    assert game.do("Alice", "@eject Bob") == ("done", None)
    heard = told(game)
    assert heard["Alice"][0] == (
        "You eject Bob from The Garden.",
        [(bob, "player", "Bob"), (garden, "room", "The Garden")],
    )
    assert heard["Bob"][0] == (
        "Alice ejects you from The Garden.",
        [(alice, "player", "Alice"), (garden, "room", "The Garden")],
    )


# -- messages ---------------------------------------------------------------------------------------------


def test_a_builders_message_marks_its_names_unchanged_and_no_field_is_read_as_a_template(game):
    p = ids(game)
    alice = p["Alice"]
    lamp = thing(game, "Bob", "brass lamp")
    game.db.set_value(lamp, "take_msg", "{Name} lifts {thing} from {this}.")
    game.db.set_value(lamp, "otake_msg", "{Name} lifts {thing}. {They} smile.")
    start = game.sys("start_room")
    assert game.do("Alice", "take lamp") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [
        (
            "Alice lifts brass lamp from The First Room.",
            [(alice, "player", "Alice"), (lamp, "thing", "brass lamp"), (start, "room", "The First Room")],
        )
    ]
    assert heard["Bob"] == [
        ("Alice lifts brass lamp. They smile.", [(alice, "player", "Alice"), (lamp, "thing", "brass lamp")])
    ]
    # Braces inside an object's name are inserted literally as a Text part, never re-interpolated.
    trick = thing(game, "Bob", "{name} {this.owner}")
    assert game.do("Alice", "take #" + str(trick)) == ("done", None)
    assert told(game)["Alice"] == [
        ("You take {name} {this.owner}.", [(trick, "thing", "{name} {this.owner}")])
    ]


# -- bundled packages -----------------------------------------------------------------------------------


def test_the_bundled_packages_lines_mark_their_names(game):
    p = ids(game)
    alice = p["Alice"]
    start = game.sys("start_room")
    # Container open, put, take-from, close, and refusals emit tagged Text.
    box = thing(game, "Alice", "Carol", "container")  # container named after player Carol
    stone = thing(game, "Alice", "a stone")
    assert game.do("Alice", "take stone") == ("done", None)
    told(game)
    assert game.do("Alice", "open carol") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [("You open Carol.", [(box, "thing", "Carol")])]
    assert heard["Bob"] == [("Alice opens Carol.", [(alice, "player", "Alice"), (box, "thing", "Carol")])]
    assert game.do("Alice", "put stone in carol") == ("done", None)
    assert told(game)["Alice"] == [
        ("You put a stone in Carol.", [(stone, "thing", "a stone"), (box, "thing", "Carol")])
    ]
    assert game.do("Alice", "close carol") == ("done", None)
    told(game)
    assert game.do("Alice", "take stone from carol")[0] == "failed"
    assert told(game)["Alice"] == [("Carol is closed.", [(box, "thing", "Carol")])]
    assert game.do("Alice", "open carol") == ("done", None)
    told(game)
    assert game.do("Alice", "take stone from carol") == ("done", None)
    assert told(game)["Alice"] == [
        ("You take a stone from Carol.", [(stone, "thing", "a stone"), (box, "thing", "Carol")])
    ]
    # Note write and read commands emit tagged Text.
    note = thing(game, "Alice", "a note", "note")
    assert game.do("Alice", "write hello on note") == ("done", None)
    assert told(game)["Alice"] == [("You write on a note.", [(note, "thing", "a note")])]
    assert game.do("Alice", "read note") == ("done", None)
    assert told(game)["Alice"] == [("A note reads:\nhello", [(note, "thing", "A note")])]
    # Locked-door unlock and lock announcements emit tagged Text.
    door = thing(game, "Alice", "an oak door", "locked_door")
    key = thing(game, "Alice", "a key")
    game.db.set_value(door, "key", objref(key))
    assert game.do("Alice", "take key") == ("done", None)
    told(game)
    assert game.do("Alice", "unlock oak door with key") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == [("You unlock an oak door.", [(door, "exit", "an oak door")])]
    assert heard["Bob"] == [
        ("Alice unlocks an oak door.", [(alice, "player", "Alice"), (door, "exit", "an oak door")])
    ]
    assert game.do("Alice", "lock oak door") == ("done", None)
    assert told(game)["Bob"] == [
        ("Alice locks an oak door.", [(alice, "player", "Alice"), (door, "exit", "an oak door")])
    ]
    assert game.do("Alice", "lock oak door")[0] == "failed"
    assert told(game)["Alice"] == [("An oak door is already locked.", [(door, "exit", "An oak door")])]
    # Bundled examples (chatterbox, donation box, echoing hall) emit tagged Text parts.
    parrot = thing(game, "Alice", "Bob", "chatterbox")  # chatterbox named after player Bob
    game.db.set_value(parrot, "replies", {"cracker": "Thanks, {name}!"})
    assert game.do("Alice", "say cracker") == ("done", None)
    assert told(game)["Bob"][-1] == ('Bob says, "Thanks, Alice!"', [(parrot, "thing", "Bob")])
    slot = thing(game, "Alice", "a slot", "donation_box")
    assert game.do("Alice", "give stone to slot") == ("done", None)
    heard = told(game)
    assert (
        "Thank you for a stone, Alice!",
        [(stone, "thing", "a stone"), (alice, "player", "Alice")],
    ) in heard["Alice"]
    gave = [(alice, "player", "Alice"), (stone, "thing", "a stone"), (slot, "thing", "a slot")]
    assert ("Alice gives a stone to a slot.", gave) in heard["Bob"]
    hall = game.db.create(game.sys("echoing_hall"), owner=alice)
    game.db.set_value(hall, "echo_msg", "{Name} calls out: {line}")
    for who in ("Alice", "Bob"):
        game.server.move_object(WIZARD, p[who], hall)
    game.server.drain_events()
    assert game.do("Alice", "hello there") == ("done", None)
    assert told(game)["Bob"] == [("Alice calls out: hello there", [(alice, "player", "Alice")])]
    assert start


# -- room folding exit links into get_display_description ------------------------------------------------

# Custom get_display_description returning a Text with clickable links to each obvious exit.
FOLDS = """
def get_display_description():
    \"\"\"The room's description, then each way out's, as a link to that exit.\"\"\"
    out = Text(this.description)
    for way in this.exits:
        if way.obvious and way.description:
            out = out + ' ' + link(way, way.description)
    return out
"""


def test_a_room_that_folds_its_exits_descriptions_links_each_to_its_exit_and_its_card_has_the_words(game):
    alice = game.players["Alice"]
    assert game.do("Alice", "@dig north to The Glade") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    glade = game.named("The Glade")
    [south] = [r["__obj__"] for r in game.db.get_value(glade, "exits")]
    game.db.set_value(glade, "description", "A quiet glade.")
    game.db.set_value(south, "description", "A path winds south.")
    game.db.add_verb(glade, "get_display_description", FOLDS.lstrip("\n"), owner=alice)
    game.server.drain_events()
    assert game.do("Alice", "look") == ("done", None)
    events = [e for who, e in game.server.drain_events() if who == alice]
    [card] = [e for e in events if e.get("kind") == "room"]  # room card embeds description link parts
    assert card["text"] == "The Glade\nA quiet glade. A path winds south."
    assert card["parts"] == [
        {"id": glade, "name": "The Glade", "kind": "room"},
        "\nA quiet glade. ",
        {"id": south, "name": "south", "kind": "exit", "words": "A path winds south."},
    ]


# -- @examine ---------------------------------------------------------------------------------------------


def test_examine_shows_a_description_that_is_a_text_as_its_words(game):
    bob = game.players["Bob"]
    lamp = thing(game, "Bob", "brass lamp")
    verb(game, lamp, "def get_display_description():\n    return make_text('It hangs over {name}.')\n", "Bob")
    assert game.do("Alice", "@examine lamp") == ("done", None)
    events = [e for who, e in game.server.drain_events() if who == game.players["Alice"]]
    [described] = [e for e in events if e.get("part") == "description"]
    assert described["text"] == "It hangs over Alice." and "parts" not in described
    [card] = [e for e in events if e["type"] == "examine"]
    assert card["description"] == "It hangs over Alice."
    first = events[0]
    assert first["kind"] == "examine" and [
        (q["id"], q["kind"]) for q in first["parts"] if isinstance(q, dict)
    ][0] == (lamp, "thing")
    assert bob


# -- Text construction conventions in core and bundled verbs ------------------------------------------------

# Hot-path core verbs that inspect raw {'__text__': [parts]} dicts directly to avoid injecting the Text
# class prelude on every tell/message/listener frame.
READS_TAGGED = {
    "root:announce": "hands each player the Text it is given, and announce_text the rest of the room",
    "root:message": "makes a field that is a Text one line, and gives fill()'s Text as words when it marks "
    "no name",
    "player:tell": "sends the Text it is given to its player as it is, for the world to name",
}


def test_no_verb_of_the_core_or_the_packages_writes_a_text_in_its_tagged_form_or_calls_text():
    # Core and bundled verbs build Text via make_text()/link()/Text() (reserving raw '__text__' access for
    # READS_TAGGED), and never read 'text' as a global builtin.
    from moot.bundled import BUNDLED
    from moot.core.world import bundled_package, core_package
    from moot.runtime.prelude import BUILTIN_STUBS, fed_text, global_names

    assert "def make_text(" in BUILTIN_STUBS and "def text(" not in BUILTIN_STUBS
    found, texts, made_text = {}, [], 0
    for package in [core_package(), *(bundled_package(p) for p in BUNDLED)]:
        for entry in package["objects"]:
            for made in entry["verbs"]:
                key, names = f"{entry['sys']}:{made['name']}", global_names(made["code"])
                if "__text__" in made["code"]:
                    found[key] = made["code"]
                if "text" in names:
                    texts.append(key)
                made_text += "make_text" in names
    assert set(found) == set(READS_TAGGED)
    for key, code in found.items():
        assert not fed_text(global_names(code)), key
    assert texts == [] and made_text > 80  # sanity floor on verbs using make_text()
