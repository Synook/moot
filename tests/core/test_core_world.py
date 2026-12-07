"""Core world layout, looking, talking, building, and walking."""

import textwrap
from unittest.mock import ANY

import pytest
from core_helpers import (
    ASK_THE_OWNER,
    DESCRIBE_THE_WAY_OUT,
    FIRST_ROOM,
    ROOT,
    SYS,
    WIZARD,
    card_lines,
    exits_of,
    part,
    present,
    room_events,
)
from game import Game, new_game

from moot.core import build_world, make_player
from moot.runtime import Runtime, objref
from moot.world import DB, Store, permissions
from moot.world.commands import _params, _slot_type, parse_pattern


@pytest.fixture
def game(runtime):
    return new_game(runtime)


# -- the world --------------------------------------------------------------------


def test_build_world_lays_out_sys_the_root_the_prototypes_and_the_places(game):
    db = game.db
    assert db.owner(SYS) == db.owner(ROOT) == WIZARD
    assert db.is_wizard(WIZARD) and db.owner(WIZARD) == WIZARD
    # sys is a registry, not a parent; the root is the parent of everything else.
    assert db.obj(SYS)["parent"] is None and db.children(SYS) == []
    assert db.obj(ROOT)["parent"] is None
    assert all(ROOT in db.ancestors(oid) for oid in db.objects if oid != SYS)
    assert db.name(SYS) == "The System Object" and db.get_value(ROOT, "thing") is None
    # Core prototypes and default rooms are registered on sys right after SYS, ROOT, and WIZARD.
    keys = ["thing", "room", "exit", "player", "start_room", "nowhere"]
    oids = {key: game.sys(key) for key in keys}
    assert list(oids.values()) == [3, 4, 5, 6, 7, 8]
    assert all(db.owner(oid) == WIZARD for oid in oids.values())
    parent = {key: db.obj(oid)["parent"] for key, oid in oids.items()}
    assert parent["thing"] == parent["room"] == parent["exit"] == parent["player"] == ROOT
    assert parent["start_room"] == parent["nowhere"] == oids["room"]
    assert db.obj(WIZARD)["parent"] == oids["player"]
    assert game.where(WIZARD) == oids["nowhere"]
    # Thing, room, and exit are fertile; player is not.
    assert {key for key, oid in oids.items() if db.is_fertile(oid)} == {"thing", "room", "exit"}
    # Only prototypes with an own gallery property are offered in the gallery.
    offered = {key for key, oid in oids.items() if "gallery" in db.objects[oid]["props"]}
    assert offered == {"thing"} and db.objects[oids["thing"]]["props"]["gallery"]["value"] is True
    assert list(db.get_value(SYS, "kinds"))[:1] == ["thing"]
    # Bundled package prototypes inherit from core prototypes, are fertile, and appear in the gallery.
    packaged = {"container": "thing", "note": "thing", "sign": "thing", "locked_door": "exit"}
    packaged |= {"pose_feature": "thing", "chatterbox": "thing", "donation_box": "thing"}
    packaged["echoing_hall"] = "room"
    for key, made_from in packaged.items():
        oid = game.sys(key)
        assert oid > oids["nowhere"] and db.obj(oid)["parent"] == oids[made_from] and db.is_fertile(oid)
        assert db.owner(oid) == WIZARD and db.objects[oid]["props"]["gallery"]["value"] is True
    assert not db.is_fertile(ROOT) and not any("_new" in o["verbs"] for o in db.objects.values())
    # All core and bundled package verbs are wizard-owned with 'rx' permissions.
    records = [v for o in db.objects.values() for v in o["verbs"].values()]
    assert {(v["owner"], v["perms"]) for v in records} == {(WIZARD, "rx")}
    # Verify default prototype properties such as arrive_msg.
    assert db.get_value(oids["room"], "arrive_msg") == "{name} arrives."
    assert db.get_value(oids["exit"], "use_msg") == "You go {direction}."
    assert db.get_value(game.sys("container"), "opened") is False
    assert db.get_value(game.sys("note"), "text") == ""
    assert db.get_value(oids["player"], "home") is None
    with pytest.raises(ValueError, match="empty DB"):
        build_world(db)


def test_no_name_of_the_cores_is_both_a_property_and_a_verb(game):
    # Verify no object has a property and verb with the same name (e.g. opened vs open, exits vs show_exits).
    db = game.db
    for oid in db.objects:
        chain = list(db.ancestors(oid))
        props = {name for a in chain for name in db.objects[a]["props"]}
        verbs = {name for a in chain for name in db.objects[a]["verbs"]}
        assert not props & verbs, f"#{oid} ({db.name(oid)}): {sorted(props & verbs)}"
    container, room = game.sys("container"), game.sys("room")
    assert "opened" in db.objects[container]["props"] and "open" in db.objects[container]["verbs"]
    assert "exits" in db.objects[room]["props"] and "exits" not in db.objects[room]["verbs"]
    assert db.objects[room]["verbs"]["show_exits"]["commands"] == ["@exits"]


def test_make_player_makes_a_player_who_owns_themself_and_has_no_home_yet(game):
    db, alice = game.db, game.players["Alice"]
    assert db.owner(alice) == alice and game.server.quota(alice)["objects"]["used"] == 0
    assert db.obj(alice)["parent"] == game.sys("player")
    assert game.where(alice) == game.sys("start_room")
    assert db.get_value(game.sys("start_room"), "contents") == [objref(alice), objref(game.players["Bob"])]
    # New players get wizard-owned home, quota, and grants properties.
    props = db.objects[alice]["props"]
    assert {name: (props[name]["value"], props[name]["owner"], props[name]["perms"]) for name in props} == {
        "name": ("Alice", WIZARD, "r"),
        "home": (None, WIZARD, "r"),
        "quota_objects": (None, WIZARD, "r"),
        "quota_schedules": (None, WIZARD, "r"),
        "grants": (["programmer"], WIZARD, "r"),  # fallback when default_grants is unset
        "location": (objref(game.sys("start_room")), WIZARD, "r"),
    }
    with pytest.raises(ValueError):
        make_player(DB(), "Carol")  # fails without installed core


def test_a_new_player_holds_the_grants_the_world_gives_by_default(game):
    db = game.db
    db.set_meta("default_grants", [])  # empty default_grants is allowed
    carol = make_player(db, "Carol")
    db.set_meta("default_grants", ["admin", "programmer", "wizard"])  # wizard cannot be a default grant
    dave = make_player(db, "Dave")
    db.set_meta("default_grants", "programmer")  # non-list falls back to default
    erin = make_player(db, "Erin")
    assert [permissions.grants(db, who) for who in (carol, dave, erin)] == [
        [],
        ["admin", "programmer"],
        ["programmer"],
    ]
    assert not db.is_wizard(dave) and not permissions.may_program(db, carol)
    assert permissions.grants(db, WIZARD) == ["wizard"] and permissions.has_grant(db, WIZARD, "programmer")


def test_every_write_reaches_the_change_log(tmp_path):
    # Replaying the change log into SQLite reproduces an identical world.
    db = DB()
    build_world(db)
    make_player(db, "Alice")
    with Store(tmp_path / "log.db") as store:
        store.apply(db.drain_changes())
        assert store.load().to_json() == db.to_json()


def test_every_command_pattern_fits_its_verb(game):
    for oid, o in game.db.objects.items():
        for name, record in o["verbs"].items():
            params = _params(record["code"], name)
            assert params is not None, f"#{oid}.{name} does not parse"
            for pattern in record["commands"]:
                for slot in parse_pattern(pattern).slots:
                    if slot.name != "this":
                        _slot_type(params, slot)  # raises if the verb cannot take it


# -- looking and talking ----------------------------------------------------------


def test_looking_at_a_player_shows_how_they_are_and_what_they_carry_as_look_self_does(game):
    alice = game.players["Alice"]
    server = game.server
    server.clock = lambda: 10_000.0
    seen = {alice: (9_000.0, 9_990.0)}  # (connected_at, last_active_at)
    server.presence = seen.get
    for line in ["@pronouns she", "@create a brass lamp", "@create a note"]:
        assert game.do("Alice", line) == ("done", None), line
    game.heard()
    lines = []

    def looks() -> list[str]:
        assert game.do("Bob", "look alice") == ("done", None)
        return game.heard()["Bob"]

    # Player look shows name, description, pronoun-matched status, and carried items.
    assert looks() == [
        "Alice",
        "A person with no description yet.",
        "She is online.",
        "Carrying:",
        "  a brass lamp",
        "  a note",
    ]
    seen[alice] = (1_000.0, 2_000.0)  # idle over 10 minutes
    lines.append(looks()[2])
    assert game.do("Alice", "@away back in a bit") == ("done", None)
    lines.append(looks()[2])
    assert game.do("Alice", "@away Gone fishing!") == ("done", None)
    lines.append(looks()[2])
    assert game.do("Alice", "@away") == ("done", None)
    lines.append(looks()[2])
    assert game.do("Alice", "@back") == ("done", None)
    server.graced = lambda oid: oid == alice  # disconnected within grace period
    lines.append(looks()[2])
    server.graced = lambda oid: False
    del seen[alice]
    lines.append(looks()[2])
    assert lines == [
        "She is idle.",
        "She is away: back in a bit.",
        "She is away: Gone fishing!",
        "She is away.",
        "She is away.",
        "She is not connected.",
    ]
    # Plural 'they' conjugates as 'They are', and empty inventory omits the Carrying line.
    assert game.do("Alice", "@pronouns they") == ("done", None)
    for thing in ("lamp", "note"):
        assert game.do("Alice", f"drop {thing}") == ("done", None)
    game.heard()
    assert looks() == ["Alice", "A person with no description yet.", "They are not connected."]
    # Players can filter visible inventory via get_display_contents and append lines via look_self overrides.
    for thing in ("lamp", "note"):
        assert game.do("Alice", f"get {thing}") == ("done", None)
    game.builder_verb(
        alice,
        "def get_display_contents():\n    return [t for t in this.contents if t.name != 'a note']\n",
        "Alice",
    )
    game.heard()
    assert looks()[-3:] == ["They are not connected.", "Carrying:", "  a brass lamp"]
    game.builder_verb(
        alice,
        """
        def look_self():
            inherited()
            player.tell('A lamp swings from her belt.')
        """,
        "Alice",
    )
    assert looks()[-3:] == ["Carrying:", "  a brass lamp", "A lamp swings from her belt."]
    # Pronouns appear in @examine, not in look.
    assert not any(line.startswith("Pronouns:") for line in looks())


# -- building and walking ---------------------------------------------------------


def test_dig_makes_a_room_and_an_exit_each_way_owned_by_the_digger(game):
    db, alice = game.db, game.players["Alice"]
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    dug = f"You dig north to The Garden (#{garden}), with an exit back south."
    assert game.heard() == {"Alice": [dug, DESCRIBE_THE_WAY_OUT]}
    [north] = db.get_value(start, "exits")
    [south] = db.get_value(garden, "exits")
    for oid, direction, source, destination in [
        (north, "north", start, garden),
        (south, "south", garden, start),
    ]:
        oid = oid["__obj__"]
        assert db.owner(oid) == alice
        assert db.obj(oid)["parent"] == game.sys("exit")
        assert db.get_value(oid, "direction") == direction
        assert db.get_value(oid, "aliases") == [direction[0]]
        assert (db.get_value(oid, "source"), db.get_value(oid, "destination")) == (
            objref(source),
            objref(destination),
        )
    assert db.owner(garden) == alice and db.obj(garden)["parent"] == game.sys("room")
    assert game.do("Alice", "look") == ("done", None)
    assert game.heard()["Alice"] == [*FIRST_ROOM, "Bob is here."]  # room look omits exits list
    assert game.do("Alice", "@exits") == ("done", None)
    assert game.heard()["Alice"] == ["Obvious exits:", f"    north to The Garden (#{garden})"]

    assert game.do("Bob", "@dig n to A Second Garden") == (
        "failed",
        "There is already an exit north from here.",
    )
    # Only the start room allows anyone to dig; Bob cannot dig from Alice's room.
    assert game.do("Bob", "north") == ("done", None)
    refused = f"You can't dig from The Garden. It isn't yours. {ASK_THE_OWNER}"
    owned = sorted(oid for oid in db.objects if db.owner(oid) == game.players["Bob"])
    assert game.do("Bob", "@dig east to The Shed") == ("failed", refused)
    # Failed @dig cleans up any temporary objects it created.
    assert sorted(oid for oid in db.objects if db.owner(oid) == game.players["Bob"]) == owned


def test_a_wizard_may_dig_from_anywhere_by_the_flag_alone(game):
    db = game.db
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)
    # Setting a custom 'wizard' property does not grant wizard privileges; only the DB flag counts.
    assert "wizard" not in db.objects[1]["props"]
    db.add_prop(game.players["Bob"], "wizard", True, owner=game.players["Bob"])
    refused = f"You can't dig from The Garden. It isn't yours. {ASK_THE_OWNER}"
    assert game.do("Bob", "@dig east to The Shed") == ("failed", refused)
    game.players["Wizard"] = WIZARD
    assert game.do("Wizard", "home") == ("done", None)
    assert game.do("Wizard", "north") == ("done", None)
    assert game.do("Wizard", "@dig east to The Shed") == ("done", None)


def test_recycle_finds_an_exit_of_the_room_by_its_direction(game):
    db = game.db
    start = game.sys("start_room")
    assert game.do("Alice", "@dig down to The Cellar") == ("done", None)
    down = exits_of(game, start)["down"]
    game.heard()
    # @recycle resolves exit directions just like walking.
    assert game.do("Alice", "@recycle down").kind == "suspended"
    assert game.do("Alice", "yes") == ("done", None)
    assert game.heard()["Alice"][-1] == f"You recycle down (#{down})."
    assert not db.valid(down)


def test_a_players_rooms_list_is_private_to_them(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    assert db.objects[game.sys("player")]["props"]["rooms"]["perms"] == "c"  # private ('c' without 'r')
    assert game.do("Alice", "@addroom here") == ("done", None)  # bookmark start room
    # Other players' verbs cannot read a player's private rooms list.
    game.builder_verb(bob, "def peek(who):\n    return getprop(who, 'rooms')\n", "Bob")
    kind, text = game.server.command(bob, bob, "peek", [objref(alice)])
    assert kind == "error" and text.endswith(f"PermissionError: #{alice}.rooms is not readable by #{bob}")
    # Players can read their own bookmarked rooms via @rooms.
    assert game.do("Alice", "@rooms") == ("done", None)
    assert game.heard()["Alice"][-1].startswith("The First Room")


def test_what_rooms_and_exits_say_is_in_their_message_properties(game):
    # Set description directly in DB.
    db = game.db
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    north = db.get_value(game.sys("start_room"), "exits")[0]["__obj__"]
    db.set_value(north, "use_msg", "You push through the hedge.")
    db.set_value(north, "leave_msg", "{name} pushes through the hedge to the {direction}.")
    db.set_value(game.named("The Garden"), "arrive_msg", "{name} steps out of the hedge into {here}.")
    game.join("Carol")
    assert game.do("Carol", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "north") == ("done", None)
    heard = game.heard()
    assert heard["Alice"][0] == "You push through the hedge."
    assert heard["Bob"] == ["Alice pushes through the hedge to the north."]
    assert heard["Carol"] == ["Alice steps out of the hedge into The Garden."]


def test_exits_lists_the_obvious_ways_out_and_where_each_leads(game):
    db = game.db
    assert game.do("Alice", "@exits") == ("done", None)
    assert game.heard()["Alice"] == ["There are no obvious exits."]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "@dig east to The Shed") == ("done", None)
    garden, shed = game.named("The Garden"), game.named("The Shed")
    game.heard()
    assert game.do("Bob", "@exits") == ("done", None)
    assert game.heard()["Bob"] == [
        "Obvious exits:",
        f"    north to The Garden (#{garden})",
        f"    east to The Shed (#{shed})",
    ]
    # Non-obvious exits are hidden from @exits but remain traversable.
    east = db.get_value(game.sys("start_room"), "exits")[1]["__obj__"]
    assert db.get_value(east, "obvious") is True  # exits default to obvious=True
    assert game.do("Alice", f"@describe #{east} as A narrow gap in the hedge.") == ("done", None)
    game.builder_verb(east, "def hide():\n    this.obvious = False\n", owner="Alice")
    assert game.server.command(game.players["Alice"], east, "hide") == ("done", None)
    game.heard()
    assert game.do("Bob", "@exits") == ("done", None)
    assert game.heard()["Bob"] == ["Obvious exits:", f"    north to The Garden (#{garden})"]
    assert game.do("Bob", "east") == ("done", None)
    assert game.where(game.players["Bob"]) == shed
    # @exits notes when an exit has no destination.
    db.set_value(db.get_value(shed, "exits")[0]["__obj__"], "destination", None)
    game.heard()
    assert game.do("Bob", "@exits") == ("done", None)
    assert game.heard()["Bob"] == ["Obvious exits:", "    west to nowhere yet"]
    # Only '@exits' is a core command; bare 'exits' is left free for builders.
    assert game.do("Bob", "exits")[0] == "failed"
    assert game.heard()["Bob"] == ["I don't understand that."]


# Custom get_display_description appending the room's obvious exits.
DOORS = """
def get_display_description():
    \"\"\"The hall's description, then its doors.\"\"\"
    doors = [way.direction for way in this.exits if way.obvious]
    if not doors:
        return this.description
    return this.description + ' Doors lead ' + english_list(doors) + '.'
"""


def test_a_rooms_own_get_description_is_what_look_and_the_card_show_while_a_room_shows_its_own_alone(game):
    # Rooms override get_display_description without mutating the description property; plain rooms show
    # only their raw description.
    db = game.db
    start = game.sys("start_room")
    assert game.do("Alice", "@dig west to The Hall") == ("done", None)
    hall = db.get_value(db.get_value(start, "exits")[0]["__obj__"], "destination")["__obj__"]
    game.builder_verb(hall, DOORS, owner="Alice")
    assert game.do("Alice", "west") == ("done", None)
    assert game.do("Alice", "@dig north to The Office") == ("done", None)
    assert game.do("Alice", "@describe here as A long hall with white walls.") == ("done", None)
    written = "A long hall with white walls."
    assert game.do("Bob", "west") == ("done", None)
    game.heard()  # clear arrival output
    assert game.do("Bob", "look") == ("done", None)
    shown = written + " Doors lead east and north."
    assert card_lines(room_events(game, "Bob"))[1] == shown  # card uses dynamic description
    assert db.get_value(hall, "description") == written  # raw property unchanged
    # Non-obvious exits are omitted from the dynamic description.
    east = exits_of(game, hall)["east"]
    db.set_value(east, "obvious", False)
    assert game.do("Bob", "look") == ("done", None)
    assert card_lines(room_events(game, "Bob"))[1] == written + " Doors lead north."
    # A standard room shows only its description without listing exits.
    assert game.do("Alice", "east") == ("done", None)
    db.set_value(db.get_value(start, "exits")[0]["__obj__"], "description", "a wide arch")
    game.heard()
    assert game.do("Alice", "look") == ("done", None)
    assert card_lines(room_events(game, "Alice"))[1] == FIRST_ROOM[1]


def test_looking_around_sends_the_room_as_one_text_of_kind_room_its_name_marked_first(game):
    # Looking at a room emits a single 'room' text event containing the room name, description, items (with
    # owner metadata), and players (with presence status) as structured Text parts.
    db, bob = game.db, game.players["Bob"]
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "@dig east to The Shed") == ("done", None)
    north, east = (ref["__obj__"] for ref in db.get_value(start, "exits"))
    db.set_value(east, "obvious", False)
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    assert game.do("Alice", "drop rock") == ("done", None)
    rock = game.named("a grey rock")
    game.heard()
    assert game.do("Alice", "look") == ("done", None)
    room = {"type": "text", "kind": "room", "run": ANY}
    rock_part, bob_part = {"id": rock, "name": "a grey rock", "kind": "thing"}, part(bob, "Bob", "player")
    start_part = part(start, "The First Room", "room")
    lines = [*FIRST_ROOM, "You see a grey rock here.", "Bob is here."]  # plain-text lines match
    assert room_events(game, "Alice") == [
        {
            **room,
            "text": "\n".join(lines),
            "parts": [
                start_part,
                f"\n{FIRST_ROOM[1]}\nYou see ",
                {**rock_part, "owner": {"id": game.players["Alice"], "name": "Alice"}},  # item owner metadata
                " here.\n",
                {**bob_part, "status": "offline"},  # player status metadata
                " is here.",
            ],
        }
    ]
    assert north  # exits are sent via location events, not room cards
    # Looking at a non-room object sends a plain text event, not a room card.
    assert game.do("Alice", "look at rock") == ("done", None)
    seen = {"type": "text", "text": "a grey rock\nYou see nothing special.", "run": ANY}
    assert room_events(game, "Alice") == [{**seen, "parts": [rock_part, "\nYou see nothing special."]}]
    # Traversing an exit emits use_msg followed by the destination room card in the same run.
    assert game.do("Bob", "north") == ("done", None)
    garden = game.named("The Garden")
    events = room_events(game, "Bob")
    assert events == [
        {"type": "text", "text": "You go north.", "run": ANY},
        {
            **room,
            "text": "The Garden\nA room like any other.",
            "parts": [part(garden, "The Garden", "room"), "\nA room like any other."],
        },
    ]
    assert events[0]["run"] == events[1]["run"]


def test_only_a_wizards_verb_may_send_a_client_an_event_and_it_is_bounded(game):
    alice = game.players["Alice"]
    send = "def send(event):\n    notify_event(player, event)\n"
    game.builder_verb(alice, send, owner="Alice")
    kind, text = game.server.command(alice, alice, "send", [{"type": "room"}])
    assert (kind, text.split("\n")[-1]) == (
        "error",
        f"PermissionError: #{alice} may not send events to a client: only a wizard's verb may",
    )
    game.db.remove_verb(alice, "send")
    with game.db.writing_core():
        game.db.add_verb(game.sys("player"), "send", send, owner=WIZARD, perms="rx")
    game.heard()
    assert game.server.command(alice, alice, "send", [{"type": "map", "rooms": [1, 2]}]) == ("done", None)
    assert game.server.drain_events() == [(alice, {"type": "map", "rooms": [1, 2]})]
    for event, why in [
        ({"rooms": []}, "TypeError: an event's type must be a str, not NoneType"),
        ({"type": "system", "text": "The world is ending."}, "ValueError: an event's type cannot be"),
        ({"type": "error", "text": "Fake."}, "ValueError: an event's type cannot be"),
        ({"type": ""}, "ValueError: an event's type cannot be"),
        ({"type": "map", "rooms": ["x" * 20_000]}, "ValueError: that value is too large for an event"),
        ("room", "TypeError: an event is a dict, not str"),
    ]:
        kind, text = game.server.command(alice, alice, "send", [event])
        assert kind == "error" and text.split("\n")[-1].startswith(why), (event, text)


def events_by_kind(game: Game, kind: str) -> dict[int, list[dict]]:
    """Drain all pending events and return those of type ``kind`` grouped by recipient player ID."""
    out: dict[int, list[dict]] = {}
    for who, event in game.server.drain_events():
        if event.get("type") == kind:
            out.setdefault(who, []).append(event)
    return out


def test_only_a_wizards_verb_may_tell_a_room_an_event(game):
    alice = game.players["Alice"]
    present(game, Alice=(0.0, 0.0))
    send = "def tell_room(event):\n    notify_room_event(player.location, event)\n"
    game.builder_verb(alice, send, owner="Alice")
    kind, text = game.server.command(alice, alice, "tell_room", [{"type": "exits"}])
    assert (kind, text.split("\n")[-1]) == (
        "error",
        f"PermissionError: #{alice} may not send events to a room: only a wizard's verb may",
    )
    game.db.remove_verb(alice, "tell_room")
    with game.db.writing_core():
        game.db.add_verb(game.sys("player"), "tell_room", send, owner=WIZARD, perms="rx")
    game.heard()
    assert game.server.command(alice, alice, "tell_room", [{"type": "map", "rooms": [1]}])[0] == "done"
    assert events_by_kind(game, "map") == {alice: [{"type": "map", "rooms": [1]}]}
    # Verbs cannot emit reserved server event types like 'changed'.
    kind, text = game.server.command(alice, alice, "tell_room", [{"type": "changed", "id": 1}])
    assert kind == "error" and text.split("\n")[-1].startswith("ValueError: an event's type cannot be")


def test_the_changed_event_refreshes_the_players_objects_pane_once_per_object(game):
    alice = game.players["Alice"]
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0))

    def changed() -> dict[int, list[int]]:
        return {who: [e["id"] for e in events] for who, events in events_by_kind(game, "changed").items()}

    # Evaluating a property mutation sends a single 'changed' event to the acting player only.
    assert game.do("Alice", "; me.pronouns = 'she'")[0] == "done"
    assert changed() == {alice: [alice]}
    # Read-only commands emit no 'changed' events.
    assert game.do("Alice", "look") == ("done", None)
    assert changed() == {}
    # Multiple property edits on the same object within one task emit a single deduplicated 'changed' event.
    source = "def tweak():\n    this.pronouns = 'he'\n    this.away_msg = 'out'\n"
    game.builder_verb(alice, source, "Alice")
    game.server.persist()  # flush setup verb without emitting changed
    assert game.server.command(alice, alice, "tweak", [])[0] == "done"
    assert changed() == {alice: [alice]}


class PeakParked(Runtime):
    """Runtime wrapper that counts parked frames and tracks peak concurrent parked frames."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.parks = self.peak = 0

    def park(self, task, frame):
        super().park(task, frame)
        self.parks += 1
        self.peak = max(self.peak, task.parked_bytes)


def test_a_walk_holds_a_tiny_part_of_the_parked_frame_cap(pool):
    runtime = PeakParked(pool)
    game = new_game(runtime)
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    runtime.parks = runtime.peak = 0
    held = runtime.stats["held_resumes"]
    assert game.do("Alice", "north") == ("done", None)
    # Keeping callers alive in worker sessions avoids parking most nested frames during @dig.
    assert runtime.parks > 2 and runtime.stats["held_resumes"] - held > 10
    assert 0 < runtime.peak < runtime.max_parked_bytes / 100


def test_a_command_that_parks_too_much_is_aborted_and_the_world_carries_on(game):
    alice = game.players["Alice"]
    hoard = """
    def hoard(depth=1):
        heap = ['x' * 1000 for i in range(4000)]
        return this.hoard(depth + 1) + len(heap)
    """
    game.db.add_verb(alice, "hoard", textwrap.dedent(hoard), owner=alice, commands=["hoard"])
    assert game.do("Alice", "hoard").kind == "error"
    told = game.heard()["Alice"]
    assert told[0].startswith(f"Task aborted in #{alice}.hoard (called from #{alice}.hoard x")
    assert told[-1].startswith("MemoryError: task parked frame limit of 64 MiB exceeded (")
    assert game.db.tasks == []
    assert game.do("Alice", "look") == ("done", None)
    assert game.heard()["Alice"][:2] == FIRST_ROOM
