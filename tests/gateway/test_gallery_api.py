"""End-to-end HTTP tests for the prototype gallery, form-based object creation, quotas, and recycling."""

from __future__ import annotations

from unittest.mock import ANY

import pytest
from website import SYS, WIZARD, Browser, ref, running

from moot.bundled.containers import CONTAINER_MESSAGES
from moot.core.things import THING_MESSAGES
from moot.runtime import objref
from moot.world import Store

TICK = "def tick():\n    pass\n"

# Default gallery prototypes: core thing first, followed by bundled prototypes in installation order.
KINDS = [
    "generic thing",
    "generic container",
    "generic note",
    "generic sign",
    "generic locked door",
    "social poses",
    "generic chatterbox",
    "generic donation box",
    "generic echoing hall",
    "generic detailed room",
]
# Properties declared on sys.thing, including its message properties.
THING = ["name", "description", "aliases", *THING_MESSAGES, "feature", "shows_contents", "obvious"]


def make_child(site, parent: int, owner: int, name: str) -> int:
    def make(server) -> int:
        oid = server.db.create(parent, owner=owner)
        server.db.set_value(oid, "name", name)
        server.created(oid)
        return oid

    return site.world(make)


def names(gallery: list[dict]) -> list[str]:
    return [entry["name"] for entry in gallery]


def make(browser: Browser, parent: int, name: str, **body):
    return browser.post("/api/objects", {"parent": parent, "name": name, **body})


# -- the gallery ------------------------------------------------------------------------


def test_the_gallery_offers_the_core_kinds_with_what_each_declares(site, alice):
    reply = alice.get("/api/gallery")
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    gallery = reply.json()
    assert names(gallery) == KINDS  # excludes root, sys, rooms, exits, and players
    thing = gallery[0]
    assert {k: thing[k] for k in ("id", "name", "description", "owner")} == {
        "id": site.sys("thing"),
        "name": "generic thing",
        "description": "You see nothing special.",
        "owner": ref(WIZARD, "Wizard"),
    }
    assert [(d["name"], d["type"]) for d in thing["declared"]] == [
        ("name", "str"),
        ("description", "text"),
        ("aliases", "list"),
        *[(name, "str") for name in THING_MESSAGES],  # message properties exposed in forms
        ("feature", "bool"),
        ("shows_contents", "bool"),  # whether contents can be targeted by name
        ("obvious", "bool"),  # whether shown in room look
    ]
    assert thing["declared"][2] == {
        "name": "aliases",
        "type": "list",
        "description": "Other words for it, such as lamp for a brass lamp.",
        "default": [],
    }
    container = gallery[1]
    assert container["declared"][len(THING)] == {
        "name": "opened",
        "type": "bool",
        "description": "Whether it is open, so that things can go in and out.",
        "default": False,
    }


def test_a_builder_offers_their_own_prototype_to_those_who_may_make_its_children(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "generic lamp")
    assert alice.put(f"/api/objects/{lamp}/props/gallery", {"value": True}).status_code == 200
    alice.put(
        f"/api/objects/{lamp}/props/declarations",
        {"value": {"description": {"type": "text", "description": "How it looks, lit."}}},
    )
    # Visible to its owner and wizards immediately, and to Bob only after being marked fertile.
    assert names(alice.get("/api/gallery").json()) == [*KINDS, "generic lamp"]
    assert names(wizard.get("/api/gallery").json()) == [*KINDS, "generic lamp"]
    assert names(bob.get("/api/gallery").json()) == KINDS
    site.world(lambda server: server.db.set_fertile(lamp, True))
    [entry] = [e for e in bob.get("/api/gallery").json() if e["id"] == lamp]
    assert entry["owner"] == ref(alice.player, "Alice")
    assert entry["declared"][1] == {
        "name": "description",
        "type": "text",
        "description": "How it looks, lit.",
    }
    # Children do not appear in the gallery unless they define gallery=True directly.
    reply = make(bob, lamp, "a brass lamp")
    assert reply.status_code == 201
    # Prototypes with children rank ahead of unused prototypes.
    assert names(bob.get("/api/gallery").json()) == [*KINDS[:1], "generic lamp", *KINDS[1:]]
    assert bob.get(f"/api/objects/{reply.json()['id']}/props/gallery").json()["value"] is True  # inherited

    # Non-fertile objects owned by others never appear in the gallery even with gallery=True.
    def offer_players(server):
        with server.db.writing_core():
            server.db.set_value(site.sys("player"), "gallery", True)

    site.world(offer_players)
    assert "generic player" not in names(bob.get("/api/gallery").json())
    assert "generic player" in names(wizard.get("/api/gallery").json())


def test_the_gallery_lists_first_what_most_has_been_made_from(site, alice, bob):
    gallery = alice.get("/api/gallery").json()
    # Ordered by child count descending (sys.thing first), then by object ID.
    assert names(gallery) == KINDS
    assert [e["children"] for e in gallery] == [6, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    assert all((e["fertile"], e["can_create"]) == (True, True) for e in gallery)
    note, chatterbox = site.sys("note"), site.sys("chatterbox")
    for i in range(2):
        assert make(bob, chatterbox, f"a parrot {i}").status_code == 201
    assert make(alice, note, "a list").status_code == 201
    gallery = alice.get("/api/gallery").json()
    assert names(gallery) == [
        "generic thing",
        "generic chatterbox",
        "generic note",
        "generic container",
        "generic sign",
        "generic locked door",
        "social poses",
        "generic donation box",
        "generic echoing hall",
        "generic detailed room",
    ]
    assert [e["children"] for e in gallery] == [6, 2, 1, 0, 0, 0, 0, 0, 0, 0]
    # Equal child counts break ties by object ID.
    assert make(alice, note, "a letter").status_code == 201
    assert names(alice.get("/api/gallery").json())[1:3] == ["generic note", "generic chatterbox"]


# -- creating objects from the gallery ----------------------------------------------------

HEARS = """
def on_move(event):
    notify(owner(this), this.name + ' sees ' + event.subject.name + ' arrive, moved by ' + event.actor.name)
"""

ON_CREATE = """
def on_create(event):
    player.tell('A new ' + parent(this).name + ' is made, called ' + this.name + ' for now.')
"""


def test_a_player_makes_a_thing_from_the_gallery_with_its_declared_properties_here(site, alice, bob):
    container = site.sys("container")
    parrot = site.thing(bob.player, "a parrot")
    site.put(parrot, site.sys("start_room"))
    bob.put(f"/api/objects/{parrot}/verbs/on_move", {"source": HEARS})
    with bob.connected():
        reply = make(
            alice,
            container,
            "  a wooden box ",
            where="here",
            props={"opened": True, "description": "Oak, with brass hinges.", "aliases": ["box", "crate"]},
        )
        assert reply.status_code == 201, reply.json()
        view = reply.json()
        box = view["id"]
        # Initial placement via create(parent, location=here) is not a move, so arrival hooks do not fire.
        assert bob.heard() == []
    assert {k: view[k] for k in ("name", "parent", "owner", "location")} == {
        "name": "a wooden box",
        "parent": ref(container, "generic container"),
        "owner": ref(alice.player, "Alice"),
        "location": ref(site.sys("start_room"), "The First Room"),
    }
    assert view["declared"] == [*THING, "opened", "transparent", *CONTAINER_MESSAGES]
    props = {p["name"]: p for p in view["props"]}
    assert (props["opened"]["value"], props["opened"]["owner"]) == (True, ref(alice.player, "Alice"))
    assert props["aliases"]["value"] == ["box", "crate"]
    assert ref(box, "a wooden box") in bob.get(f"/api/objects/{site.sys('start_room')}").json()["contents"]
    with Store(site.path) as other:  # persisted immediately to SQLite
        assert other.load().get_value(box, "description") == "Oak, with brass hinges."
    # Created container behaves normally for other players.
    coin = site.thing(bob.player, "a gold coin")
    with bob.connected():
        bob.type("put coin in box")
        assert bob.event()["text"] == "You put a gold coin in a wooden box."
    assert bob.get(f"/api/objects/{coin}").json()["location"] == ref(box, "a wooden box")


def test_a_locked_door_from_the_gallery_locks_only_its_doorway_and_offers_no_lock_for_the_room(site, alice):
    # Locked-door forms expose door lock properties (locked, key, locked_msg) without affecting room locks.
    door = site.sys("locked_door")
    [entry] = [e for e in alice.get("/api/gallery").json() if e["id"] == door]
    assert [d["name"] for d in entry["declared"]][-3:] == ["locked", "key", "locked_msg"]
    vault = site.room(alice.player, "The Vault")
    key = site.thing(alice.player, "an iron key")

    def lock_of(room: int) -> tuple:
        return site.world(
            lambda server: (server.db.get_value(room, "locked"), server.db.get_value(room, "key"))
        )

    with alice.connected():
        alice.heard()
        reply = make(alice, door, "an oak door", props={"key": f"#{key}", "destination": f"#{vault}"})
        assert reply.status_code == 201, reply.json()
        assert alice.heard() == [] and lock_of(vault) == (False, None)
        props = {p["name"]: p["value"] for p in reply.json()["props"]}
        assert (props["locked"], props["key"]) == (True, objref(key)) and "lock_destination" not in props
        reply = make(alice, door, "a gate", props={"destination": f"#{vault}", "lock_destination": True})
        assert reply.status_code == 400, reply.json()
        assert "'lock_destination' is not a property" in reply.json()["error"]
        assert alice.heard() == [] and lock_of(vault) == (False, None)


def test_a_container_made_open_shows_what_it_holds_and_nobody_else_sets_it_up(site, alice, bob):
    # Container set_up runs after form values are applied, syncing shows_contents with opened.
    box = site.sys("container")
    made = {}
    for name, props in (("an open box", {"opened": True}), ("a closed box", {"opened": False})):
        reply = make(alice, box, name, props=props)
        assert reply.status_code == 201, reply.json()
        made[name] = reply.json()["id"]

    def shows(server):
        return {name: server.db.get_value(oid, "shows_contents") for name, oid in made.items()}

    assert site.world(shows) == {"an open box": True, "a closed box": False}
    # Other players cannot call set_up on Alice's container to override its shows_contents.
    site.world(lambda server: server.db.set_value(made["an open box"], "shows_contents", False))
    stick = site.thing(bob.player, "a stick")
    poke = "def poke(box):\n    box.set_up()\n"
    bob.put(f"/api/objects/{stick}/verbs/poke", {"source": poke})
    opened = objref(made["an open box"])
    kind, text = site.world(lambda server: server.command(bob.player, stick, "poke", [opened]))
    assert kind == "error" and text.endswith("PermissionError: You can't set up an open box. It isn't yours.")
    assert site.world(shows)["an open box"] is False


def test_what_is_made_nowhere_is_not_moved_and_has_no_location(site, alice, bob):
    exit_proto = site.sys("exit")
    parrot = site.thing(bob.player, "a parrot")
    site.put(parrot, site.sys("start_room"))
    bob.put(f"/api/objects/{parrot}/verbs/on_move", {"source": HEARS})
    with bob.connected():
        reply = make(alice, exit_proto, "a trapdoor", where="nowhere")
        assert reply.status_code == 201, reply.json()
        assert bob.heard() == []  # creation triggers no move event
    assert reply.json()["location"] is None
    assert reply.json()["owner"] == ref(alice.player, "Alice")


def test_what_is_made_goes_to_the_inventory_without_where_and_its_create_event_is_heard(site, alice):
    widget = site.thing(alice.player, "generic widget")
    alice.put(f"/api/objects/{widget}/verbs/on_create", {"source": ON_CREATE})
    with alice.connected():
        reply = make(alice, widget, "a blue widget")
        assert reply.status_code == 201
        # on_create sees the prototype's default name before form properties are applied.
        made = "A new generic widget is made, called generic widget for now."
        assert alice.event() == {"type": "text", "text": made, "run": ANY}
    assert reply.json()["location"] == ref(alice.player, "Alice")
    contents = alice.get(f"/api/objects/{alice.player}").json()["contents"]
    assert contents == [ref(widget, "generic widget"), ref(reply.json()["id"], "a blue widget")]


def test_what_the_api_makes_and_recycles_sends_the_console_its_quota_as_it_is_written(site, alice):
    with alice.connected():
        reply = make(alice, site.sys("thing"), "a pebble")
        assert reply.status_code == 201
        made = alice.get("/api/me").json()["quota"]
        assert alice.event() == {"type": "quota", "quota": made}  # single quota event matching /api/me
        assert alice.delete(f"/api/objects/{reply.json()['id']}").status_code == 204
        event = alice.event()
        assert event["type"] == "quota" and event["quota"]["objects"]["used"] == made["objects"]["used"] - 1
        assert alice.heard() == []


def test_a_note_made_with_text_is_read_as_it_was_written(site, alice):
    reply = make(alice, site.sys("note"), "a scrap of paper", props={"text": "Meet me\nat noon."})
    assert reply.status_code == 201
    with alice.connected():
        alice.type("read scrap")
        assert alice.heard() == ["A scrap of paper reads:\nMeet me\nat noon."]  # multiline note in one block


def test_what_cannot_be_made_is_refused_with_why_and_nothing_is_made(site, alice, bob, wizard):
    thing, note = site.sys("thing"), site.sys("note")
    bobs = site.thing(bob.player, "Bob's own")
    before = site.world(lambda server: server.db.next_id)
    for body, status, error in [
        ({"parent": site.sys("player"), "name": "a clone"}, 403, "which is not fertile"),
        ({"parent": bobs, "name": "a copy"}, 403, f"may not create children of #{bobs}"),
        ({"parent": 9999, "name": "a ghost"}, 404, "#9999 is not a valid object"),
        ({"parent": thing}, 400, "Give 'name'."),
        ({"parent": thing, "name": "   "}, 400, "a new object needs a name"),
        ({"parent": "#4", "name": "a rock"}, 400, "'parent' has the wrong type."),
        ({"parent": thing, "name": "a rock", "where": "there"}, 400, "'inventory', 'here' or 'nowhere'"),
        ({"parent": thing, "name": "a rock", "props": ["name"]}, 400, "'props' has the wrong type."),
        ({"parent": thing, "name": "a rock", "props": {"key": "#4"}}, 400, "is not a property"),
        ({"parent": thing, "name": "a rock", "props": {"colour": "red"}}, 400, "is not a property"),
        (
            {"parent": note, "name": "a note", "props": {"text": 5}},
            400,
            "'text' takes text, a str, not an int",
        ),
        ({"parent": thing, "name": "a rock", "props": {"aliases": "rock"}}, 400, "'aliases' takes a list"),
    ]:
        reply = alice.post("/api/objects", body)
        assert reply.status_code == status, body
        assert error in reply.json()["error"], (body, reply.json())
    assert site.world(lambda server: server.db.next_id) == before
    # Non-rc wizard-owned declared properties cannot be set via the creation form.
    gadget = make_child(site, thing, WIZARD, "generic gadget")

    def declare_a_secret(server) -> None:
        server.db.add_prop(gadget, "serial", "", owner=WIZARD, perms="r")
        server.db.set_value(gadget, "declarations", {"serial": {"type": "str", "description": "Its number."}})
        server.db.set_fertile(gadget, True)

    site.world(declare_a_secret)
    reply = make(alice, gadget, "a gadget", props={"serial": "A-1"})
    assert reply.status_code == 403 and "may not set 'serial'" in reply.json()["error"]
    assert make(wizard, gadget, "a gadget", props={"serial": "A-1"}).status_code == 201


def test_what_is_made_here_is_born_there_and_a_failure_of_its_making_leaves_nothing(site, alice):
    home = site.room(alice.player, "Alice's Room")
    site.put(alice.player, home)
    tidy = (
        "def before_move(event):\n"
        "    if event.destination == this and event.subject != player:\n"
        "        fail('Nothing more comes in here.')\n"
    )
    alice.put(f"/api/objects/{home}/verbs/before_move", {"source": tidy})
    # Creating directly in the current room does not trigger move hooks.
    reply = make(alice, site.sys("thing"), "a vase", where="here")
    assert reply.status_code == 201, reply.json()
    assert reply.json()["location"] == ref(home, "Alice's Room")
    # If a creation hook fails, object creation aborts cleanly with no leftover object.
    widget = site.thing(alice.player, "generic widget")
    alice.put(f"/api/objects/{widget}/verbs/on_create", {"source": REFUSED})
    used = alice.get("/api/me").json()["quota"]["objects"]["used"]
    reply = make(alice, widget, "a blue widget", where="here")
    assert (reply.status_code, reply.json()) == (409, {"error": "No widgets today."})
    made = site.world(lambda server: server.db.next_id) - 1
    assert alice.get(f"/api/objects/{made}").status_code == 404
    assert alice.get("/api/me").json()["quota"]["objects"]["used"] == used


def test_what_is_made_here_in_a_room_not_ones_own_asks_the_room_which_may_refuse_it(site, alice, bob):
    # Creating with where='here' checks the room's accepts() hook first and refuses before allocating.
    den = site.room(bob.player, "Bob's Den")
    mine = (
        "def before_move(event):\n"
        "    if event.destination == this and owner(event.subject) not in (owner(this), event.subject):\n"
        "        fail('Only what is Bob\\'s comes in here.')\n"
    )
    bob.put(f"/api/objects/{den}/verbs/before_move", {"source": mine})
    site.put(alice.player, den)
    used = alice.get("/api/me").json()["quota"]["objects"]["used"]
    first = site.world(lambda server: server.db.next_id)
    reply = make(alice, site.sys("thing"), "a vase", where="here")
    assert (reply.status_code, reply.json()) == (409, {"error": "Only what is Bob's comes in here."})
    assert alice.get(f"/api/objects/{first}").status_code == 404
    assert alice.get("/api/me").json()["quota"]["objects"]["used"] == used
    contents = site.world(lambda server: server.db.get_value(den, "contents"))
    assert contents == [objref(alice.player)]
    site.put(alice.player, site.sys("start_room"))
    reply = make(alice, site.sys("thing"), "a vase", where="here")
    assert reply.status_code == 201 and reply.json()["location"]["id"] == site.sys("start_room")


REFUSED = """
def on_create(event):
    fail('No widgets today.')
"""


@pytest.fixture
def small(tmp_path, pool):
    """Site fixture configured with a default object quota of 3."""
    with running(tmp_path / "world.sqlite", pool, default_quota=3) as site:
        yield site


def test_making_an_object_over_quota_is_refused_with_429(small):
    alice = Browser(small, "Alice")  # starts with 0 owned objects
    thing = small.sys("thing")
    first = make(alice, thing, "a rock").json()["id"]
    assert make(alice, thing, "a stone").status_code == 201
    assert make(alice, thing, "a shell").status_code == 201
    reply = make(alice, thing, "a pebble")
    assert (reply.status_code, reply.json()) == (
        429,
        {"error": f"#{alice.player} already owns 3 objects, and may own at most 3"},
    )
    assert alice.get("/api/me").json()["quota"]["objects"] == {"used": 3, "limit": 3}
    # Recycling frees quota for creating another object.
    assert alice.delete(f"/api/objects/{first}").status_code == 204
    assert make(alice, thing, "a pebble").status_code == 201
    # @create and @dig also enforce the quota with tailored error messages.
    with alice.connected():
        alice.type("@create a boulder")
        full = "You own 3 objects, which is your quota. A wizard can give you more."
        assert alice.event() == {"type": "error", "text": full}


# -- recycling --------------------------------------------------------------------------


def test_an_owner_recycles_their_object_and_what_it_held_is_put_where_it_was(site, alice, bob, wizard):
    box = site.thing(alice.player, "a wooden box")  # held by Alice
    coin = site.thing(bob.player, "a gold coin")
    site.put(coin, box)  # Bob's coin inside Alice's box
    assert bob.delete(f"/api/objects/{box}").status_code == 403
    reply = alice.delete(f"/api/objects/{box}")
    assert (reply.status_code, reply.content) == (204, b"")
    assert alice.get(f"/api/objects/{box}").status_code == 404
    assert alice.delete(f"/api/objects/{box}").status_code == 404
    assert alice.get(f"/api/objects/{alice.player}").json()["contents"] == [ref(coin, "a gold coin")]
    assert bob.get(f"/api/objects/{coin}").json()["location"] == ref(alice.player, "Alice")
    with Store(site.path) as other:  # deleted from SQLite along with its properties
        db = other.load()
        assert box not in db.objects and db.get_value(coin, "location") == objref(alice.player)
    # Wizards can recycle objects owned by any player.
    assert wizard.delete(f"/api/objects/{coin}").status_code == 204
    assert alice.get(f"/api/objects/{alice.player}").json()["contents"] == []


def test_what_others_are_made_from_and_what_the_world_needs_cannot_be_recycled(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "generic lamp")
    kid = make_child(site, lamp, bob.player, "Bob's lamp")
    for who, oid, status, error in [
        (alice, lamp, 409, f"#{lamp} is the parent of 1 object, so it cannot be recycled"),
        (wizard, site.sys("thing"), 409, "so it cannot be recycled"),
        (alice, alice.player, 409, f"#{alice.player} is a player with an account"),
        (wizard, alice.player, 409, f"#{alice.player} is a player with an account"),
        (wizard, WIZARD, 409, f"#{WIZARD} is a player with an account"),
        # Player-protection error takes precedence over ownership check.
        (bob, alice.player, 409, f"#{alice.player} is a player with an account, so it can't be recycled"),
        (bob, lamp, 403, f"#{bob.player} may not recycle #{lamp}, which is #{alice.player}'s"),
        (wizard, SYS, 409, "#0 is the system object"),
        (alice, 9999, 404, "#9999 is not a valid object"),
    ]:
        reply = who.delete(f"/api/objects/{oid}")
        assert reply.status_code == status, (oid, reply.json())
        assert error in reply.json()["error"], (oid, reply.json())
    # Once all children are recycled, the parent can be recycled.
    assert bob.delete(f"/api/objects/{kid}").status_code == 204
    assert alice.delete(f"/api/objects/{lamp}").status_code == 204


def test_recycling_an_object_stops_the_schedules_of_its_verbs(site, alice):
    clock = site.thing(alice.player, "a brass clock")
    alice.put(f"/api/objects/{clock}/verbs/tick", {"source": TICK})
    plan = "def plan():\n    schedule(this, 'tick', every=60)\n"
    alice.put(f"/api/objects/{clock}/verbs/plan", {"source": plan, "commands": ["wind <this>"]})
    with alice.connected():
        alice.type("wind clock")
        alice.heard()
    assert site.world(lambda server: list(server.schedules)) == [(clock, "tick")]
    assert alice.delete(f"/api/objects/{clock}").status_code == 204
    assert site.world(lambda server: server.schedules) == {}
    with Store(site.path) as other:
        assert other.all_schedules() == []


def test_a_players_home_may_be_recycled_and_they_have_none(site, alice):
    home = site.room(alice.player, "Alice's Room", home=True)
    assert alice.get(f"/api/objects/{alice.player}/props/home").json()["value"] == objref(home)
    assert alice.delete(f"/api/objects/{home}").status_code == 204
    with alice.connected():
        alice.type("home")
        text = "You have no home yet. To make one, @dig a room and type @sethome there."
        assert alice.event() == {"type": "text", "text": text, "run": ANY}
