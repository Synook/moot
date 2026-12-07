"""End-to-end HTTP tests for moving objects, connecting exits, reparenting, chown, and exit updates."""

from __future__ import annotations

from unittest.mock import ANY

from core_helpers import ASK_THE_OWNER
from website import ref

from moot.runtime import objref

HEARS = """
def on_move(event):
    notify(owner(this), this.name + ' sees ' + event.subject.name + ' arrive, moved by ' + event.actor.name)
"""
# Custom exit set_up hook invoked once the exit is connected to a destination.
SET_UP = """
def set_up():
    player.tell(this.name[:1].upper() + this.name[1:] + ' leads to ' + this.destination.name + ' now.')
"""


def exits_of(site, room: int) -> list:
    return site.world(lambda server: server.db.get_value(room, "exits"))


def value(site, oid: int, name: str):
    return site.world(lambda server: server.db.get_value(oid, name))


# -- moving ----------------------------------------------------------------------------


def test_moving_an_object_of_ones_own_is_a_move_whose_events_are_heard(site, alice, bob):
    start = site.sys("start_room")
    lamp = site.thing(alice.player, "a brass lamp")
    parrot = site.thing(bob.player, "a parrot")
    site.put(parrot, start)
    bob.put(f"/api/objects/{parrot}/verbs/on_move", {"source": HEARS})
    with bob.connected():
        reply = alice.post(f"/api/objects/{lamp}/move", {"to": start})
        assert reply.status_code == 200, reply.json()
        assert bob.event() == {
            "type": "text",
            "text": "a parrot sees a brass lamp arrive, moved by Alice",
            "run": ANY,
            # Parrot reaction in Alice's move task carries via attribution to Alice.
            "via": [{"id": alice.player, "name": "Alice"}],
        }
    view = reply.json()
    assert (view["id"], view["location"]) == (lamp, ref(start, "The First Room"))
    assert ref(lamp, "a brass lamp") in alice.get(f"/api/objects/{start}").json()["contents"]
    # Move back into Alice's inventory and then to None (nowhere).
    assert alice.post(f"/api/objects/{lamp}/move", {"to": alice.player}).json()["location"] == ref(
        alice.player, "Alice"
    )
    reply = alice.post(f"/api/objects/{lamp}/move", {"to": None})
    assert (reply.status_code, reply.json()["location"]) == (200, None)
    assert ref(lamp, "a brass lamp") not in alice.get(f"/api/objects/{alice.player}").json()["contents"]


def test_what_may_not_be_moved_is_refused_with_why(site, alice, bob, wizard):
    start = site.sys("start_room")
    lamp = site.thing(alice.player, "a brass lamp")
    box = site.thing(alice.player, "a wooden box")
    site.put(lamp, box)
    room = site.room(bob.player, "Bob's Den")
    site.world(lambda server: server.db.set_value(room, "locked", True))
    for who, oid, body, status, error in [
        (bob, lamp, {"to": start}, 403, f"#{bob.player} may not move #{lamp}"),
        (alice, box, {"to": lamp}, 400, f"#{box} cannot be moved into #{lamp}, which is inside it"),
        (alice, lamp, {"to": 9999}, 404, "#9999 is not a valid object"),
        (alice, 9999, {"to": start}, 404, "#9999 is not a valid object"),
        (alice, alice.player, {"to": room}, 400, "cannot move themself"),
        (alice, lamp, {"to": f"#{start}"}, 400, "'to' has the wrong type."),
        (alice, lamp, {"where": start}, 400, 'Move an object with {"to": id}'),
        (alice, lamp, {"to": 0}, 400, "#0 has no contents, so nothing can be moved into it"),
        (alice, lamp, {"to": room}, 409, "Bob's Den is locked."),
    ]:
        reply = who.post(f"/api/objects/{oid}/move", body)
        assert reply.status_code == status, (body, reply.json())
        assert error in reply.json()["error"], (body, reply.json())
    assert value(site, lamp, "location") == objref(box)
    # Wizards can move any object, while locked rooms still enforce their before_move/accepts rules.
    assert wizard.post(f"/api/objects/{lamp}/move", {"to": room}).status_code == 409
    assert wizard.post(f"/api/objects/{lamp}/move", {"to": start}).status_code == 200
    assert value(site, lamp, "location") == objref(start)


# -- connecting --------------------------------------------------------------------------


def make_exit(browser, site, name: str, direction: str, **props) -> int:
    """Create an unconnected exit via POST /api/objects and return its ID."""
    body = {
        "parent": site.sys("exit"),
        "name": name,
        "where": "nowhere",
        "props": {"direction": direction, **props},
    }
    reply = browser.post("/api/objects", body)
    assert reply.status_code == 201, reply.json()
    return reply.json()["id"]


def test_connecting_an_exit_makes_it_lead_from_a_room_to_another_and_walking_goes_there(site, alice):
    start = site.sys("start_room")
    garden = site.room(alice.player, "Alice's Garden")
    cellar = site.room(alice.player, "Alice's Cellar")
    hatch = make_exit(alice, site, "a hatch", "down")
    before = exits_of(site, start)
    # Connect exit from the buildable start room to Alice's garden.
    reply = alice.post(f"/api/objects/{hatch}/connect", {"from": start, "to": garden})
    assert reply.status_code == 200, reply.json()
    view = reply.json()
    assert view["kinds"] == ["exit"] and view["location"] is None
    props = {p["name"]: p["value"] for p in view["props"]}
    assert (props["source"], props["destination"]) == (objref(start), objref(garden))
    assert exits_of(site, start) == [*before, objref(hatch)]
    with alice.connected():
        alice.type("down")
        where = alice.event()  # arrival location event arrives before travel text
        assert (where["type"], where["id"], where["exits"]) == ("location", garden, [])
        assert alice.heard()[:2] == ["You go down.", "Alice's Garden\nA room like any other."]  # room card
    # Updating only 'to' leaves the exit's source room unchanged.
    assert alice.post(f"/api/objects/{hatch}/connect", {"to": cellar}).status_code == 200
    assert (value(site, hatch, "source"), value(site, hatch, "destination")) == (
        objref(start),
        objref(cellar),
    )
    # Changing 'from' detaches the exit from the previous source room.
    assert alice.post(f"/api/objects/{hatch}/connect", {"from": garden, "to": start}).status_code == 200
    assert exits_of(site, start) == before and exits_of(site, garden) == [objref(hatch)]


def test_connecting_an_exit_calls_its_own_set_up_once_it_leads_somewhere(site, alice):
    # Connecting a destination calls exit.set_up; setting only 'from' does not.
    start, garden = site.sys("start_room"), site.room(alice.player, "Alice's Garden")
    cellar = site.room(alice.player, "Alice's Cellar")
    hatch = make_exit(alice, site, "a hatch", "down")
    reply = alice.put(f"/api/objects/{hatch}/verbs/set_up", {"source": SET_UP})
    assert reply.status_code in (200, 201), reply.json()
    with alice.connected():
        alice.heard()
        assert alice.post(f"/api/objects/{hatch}/connect", {"from": start, "to": cellar}).status_code == 200
        assert alice.heard() == ["A hatch leads to Alice's Cellar now."]
        assert alice.post(f"/api/objects/{hatch}/connect", {"to": garden}).status_code == 200
        assert alice.heard() == ["A hatch leads to Alice's Garden now."]
        assert alice.post(f"/api/objects/{hatch}/connect", {"from": cellar}).status_code == 200
        assert alice.heard() == []


def test_a_locked_door_connected_leaves_the_room_it_leads_to_as_it_is(site, alice):
    # Connecting or editing a locked door never locks the destination room itself.
    start, cellar = site.sys("start_room"), site.room(alice.player, "Alice's Cellar")
    key = site.thing(alice.player, "an iron key")
    body = {"parent": site.sys("locked_door"), "name": "a trapdoor", "props": {"key": f"#{key}"}}
    door = alice.post("/api/objects", body)
    assert door.status_code == 201, door.json()
    trapdoor = door.json()["id"]
    with alice.connected():
        alice.heard()
        reply = alice.post(f"/api/objects/{trapdoor}/connect", {"from": start, "to": cellar})
        assert reply.status_code == 200, reply.json()
        assert alice.put(f"/api/objects/{trapdoor}/props/locked", {"value": True}).status_code == 200
        assert alice.heard() == []
    assert (value(site, cellar, "locked"), value(site, cellar, "key")) == (False, None)
    assert (value(site, trapdoor, "locked"), value(site, trapdoor, "key")) == (True, objref(key))


def test_what_may_not_be_connected_is_refused_with_why(site, alice, bob):
    start = site.sys("start_room")
    garden = site.room(alice.player, "Alice's Garden")
    den = site.room(bob.player, "Bob's Den")
    hatch = make_exit(alice, site, "a hatch", "down")
    lamp = site.thing(alice.player, "a brass lamp")
    for who, oid, body, status, error in [
        (
            bob,
            hatch,
            {"from": den, "to": garden},
            403,
            "You can't connect a hatch. It isn't yours.",
        ),
        (
            alice,
            hatch,
            {"from": den, "to": garden},
            403,
            f"You can't dig from Bob's Den. It isn't yours. {ASK_THE_OWNER}",
        ),
        (
            alice,
            hatch,
            {"from": garden, "to": lamp},
            400,
            "A brass lamp is not a room.",
        ),
        (
            alice,
            hatch,
            {"from": lamp, "to": garden},
            400,
            "A brass lamp is not a room.",
        ),
        (alice, lamp, {"from": garden, "to": start}, 400, f"#{lamp} is not an exit"),
        (alice, hatch, {"to": None}, 400, "'to' has the wrong type."),
        (alice, hatch, {"to": garden, "by": "air"}, 400, 'Connect an exit with {"from": id, "to": id}'),
        (alice, hatch, {}, 400, '{"from": null} alone makes it lead from no room'),
        (alice, hatch, {"from": None, "to": garden}, 400, 'Connect an exit with {"from": id, "to": id}'),
        (alice, hatch, {"from": 9999, "to": garden}, 404, "#9999 is not a valid object"),
    ]:
        reply = who.post(f"/api/objects/{oid}/connect", body)
        assert reply.status_code == status, (body, reply.json())
        assert error in reply.json()["error"], (body, reply.json())
    assert exits_of(site, garden) == [] and exits_of(site, den) == []
    assert (value(site, hatch, "source"), value(site, hatch, "destination")) == (None, None)


def test_an_exit_is_connected_from_a_room_alone_keeping_where_it_leads_by_the_rooms_add_exit(
    site, alice, bob, wizard
):
    start = site.sys("start_room")
    garden = site.room(alice.player, "Alice's Garden")
    cellar = site.room(alice.player, "Alice's Cellar")
    den = site.room(bob.player, "Bob's Den")
    hatch = make_exit(alice, site, "a hatch", "down", destination=f"#{cellar}")
    # Setting 'from' attaches the exit to Alice's garden, moves it out of inventory, and keeps destination.
    reply = alice.post(f"/api/objects/{hatch}/connect", {"from": garden})
    assert reply.status_code == 200, reply.json()
    props = {p["name"]: p["value"] for p in reply.json()["props"]}
    assert (props["source"], props["destination"]) == (objref(garden), objref(cellar))
    assert exits_of(site, garden) == [objref(hatch)]
    # Re-attaching 'from' to another owned room removes it from the previous room's exits.
    assert alice.post(f"/api/objects/{hatch}/connect", {"from": cellar}).status_code == 200
    assert exits_of(site, garden) == [] and exits_of(site, cellar) == [objref(hatch)]
    assert (value(site, hatch, "source"), value(site, hatch, "destination")) == (
        objref(cellar),
        objref(cellar),
    )
    # Connecting enforces room dig permissions, exit ownership, and unique exit directions per room.
    trapdoor = make_exit(alice, site, "a trapdoor", "down")
    lamp = site.thing(alice.player, "a brass lamp")
    bobs = make_exit(bob, site, "a chute", "west")  # unconnected exit owned by Bob
    for who, oid, body, status, error in [
        (
            alice,
            bobs,
            {"from": garden},
            403,
            "You can't add a chute to Alice's Garden.",
        ),
        (
            alice,
            hatch,
            {"from": den},
            403,
            f"You can't dig from Bob's Den. It isn't yours. {ASK_THE_OWNER}",
        ),
        (
            bob,
            hatch,
            {"from": den},
            403,
            "You can't add a hatch to Bob's Den. It isn't yours.",
        ),
        (
            alice,
            hatch,
            {"from": lamp},
            400,
            "A brass lamp is not a room.",
        ),
        (
            alice,
            trapdoor,
            {"from": cellar},
            400,
            "There is already an exit down from Alice's Cellar.",
        ),
        (alice, lamp, {"from": garden}, 400, f"#{lamp} is not an exit"),
        (alice, hatch, {"from": "#5"}, 400, "'from' has the wrong type."),
    ]:
        reply = who.post(f"/api/objects/{oid}/connect", body)
        assert reply.status_code == status, (body, reply.json())
        assert error in reply.json()["error"], (body, reply.json())
    assert exits_of(site, cellar) == [objref(hatch)] and exits_of(site, den) == []
    assert value(site, trapdoor, "source") is None
    # Anyone can connect their own exit from the start room.
    assert alice.post(f"/api/objects/{trapdoor}/connect", {"from": start}).status_code == 200
    assert value(site, trapdoor, "source") == objref(start) and objref(trapdoor) in exits_of(site, start)
    # Wizards can attach any exit to any room.
    assert wizard.post(f"/api/objects/{hatch}/connect", {"from": den}).status_code == 200
    assert exits_of(site, cellar) == [] and exits_of(site, den) == [objref(hatch)]
    assert value(site, hatch, "source") == objref(den)


def test_an_exit_is_made_to_lead_from_no_room_by_its_rooms_remove_exit(site, alice, bob, wizard):
    garden = site.room(alice.player, "Alice's Garden")
    cellar = site.room(alice.player, "Alice's Cellar")
    hatch = make_exit(alice, site, "a hatch", "down", destination=f"#{cellar}")
    assert alice.post(f"/api/objects/{hatch}/connect", {"from": garden}).status_code == 200
    # Non-owners cannot detach an exit from someone else's room.
    reply = bob.post(f"/api/objects/{hatch}/connect", {"from": None})
    assert reply.status_code == 403
    assert reply.json()["error"] == "You can't change the exits of Alice's Garden. It isn't yours."
    assert exits_of(site, garden) == [objref(hatch)]
    # Setting from=None detaches the exit from its source room while keeping its destination.
    reply = alice.post(f"/api/objects/{hatch}/connect", {"from": None})
    assert reply.status_code == 200, reply.json()
    props = {p["name"]: p["value"] for p in reply.json()["props"]}
    assert (props["source"], props["destination"]) == (None, objref(cellar))
    assert exits_of(site, garden) == []
    # Detaching an already detached exit is a no-op.
    assert alice.post(f"/api/objects/{hatch}/connect", {"from": None}).status_code == 200
    assert value(site, hatch, "source") is None
    # Detaching succeeds even if room.exits is out of sync with exit.source, and wizards can detach any exit.
    site.world(lambda server: server.db.set_value(hatch, "source", objref(garden)))
    assert wizard.post(f"/api/objects/{hatch}/connect", {"from": None}).status_code == 200
    assert value(site, hatch, "source") is None and exits_of(site, garden) == []


def test_a_rooms_exits_are_not_written_but_changed_by_connecting_exits_and_the_refusal_says_so(
    site, alice, bob, wizard
):
    start = site.sys("start_room")
    garden = site.room(alice.player, "Alice's Garden")
    hatch = make_exit(alice, site, "a hatch", "down")
    assert alice.post(f"/api/objects/{hatch}/connect", {"from": garden, "to": start}).status_code == 200
    view = alice.get(f"/api/objects/{garden}").json()
    [prop] = [p for p in view["props"] if p["name"] == "exits"]
    assert (prop["owner"], prop["perms"], prop["writable"]) == (ref(2, "Wizard"), "r", False)
    told = (
        f"You can't write the exits of Alice's Garden (#{garden}). Use its add_exit "
        "and remove_exit, or an exit's From in the client."
    )
    path = f"/api/objects/{garden}/props/exits"
    for reply in (alice.put(path, {"value": []}), alice.delete(path), bob.put(path, {"value": []})):
        assert (reply.status_code, reply.json()) == (403, {"error": told})
    assert exits_of(site, garden) == [objref(hatch)] and value(site, hatch, "source") == objref(garden)
    # Non-wizard verbs also cannot write room.exits directly.
    source = "def clear():\n    this.exits = []\n"
    assert alice.put(f"/api/objects/{garden}/verbs/clear", {"source": source}).status_code == 200
    with alice.connected():
        alice.type(f";Obj({garden}).clear()")
        assert told in alice.heard()[-1]
    assert exits_of(site, garden) == [objref(hatch)]
    # Other non-writable properties return the standard permission error.
    reply = alice.put(f"/api/objects/{start}/props/buildable", {"value": False})
    assert reply.json()["error"] == f"#{start}.buildable is not writable by #{alice.player}"
    # Wizards can write room.exits directly via the API.
    assert wizard.put(path, {"value": [objref(hatch)]}).status_code == 200


def test_an_exits_destination_is_a_declared_object_its_owner_writes(site, alice, bob):
    garden = site.room(alice.player, "Alice's Garden")
    cellar = site.room(alice.player, "Alice's Cellar")
    # Gallery creation form accepts '#N' destination strings.
    hatch = make_exit(alice, site, "a hatch", "down", destination=f"#{garden}")
    assert value(site, hatch, "destination") == objref(garden)
    view = alice.get(f"/api/objects/{hatch}").json()
    assert view["declared"][:2] == ["direction", "destination"]
    [prop] = [p for p in view["props"] if p["name"] == "destination"]
    assert prop["declared"]["type"] == "obj" and prop["owner"] == ref(alice.player, "Alice")
    assert prop["writable"] is True and prop["perms"] == "rc"
    path = f"/api/objects/{hatch}/props/destination"
    reply = alice.put(path, {"value": f"#{cellar}"})
    assert (reply.status_code, reply.json()["value"]) == (200, objref(cellar))
    assert bob.put(path, {"value": None}).status_code == 403
    assert alice.put(path, {"value": "the cellar"}).status_code == 400
    assert alice.put(path, {"value": None}).json()["value"] is None
    # exit.source is wizard-owned and can only be updated through .../connect.
    assert alice.put(f"/api/objects/{hatch}/props/source", {"value": f"#{garden}"}).status_code == 403


# -- reparenting (chparent) -------------------------------------------------------------------


def test_an_object_of_ones_own_is_made_from_another_parent_keeping_what_it_had(site, alice, bob, wizard):
    thing, container = site.sys("thing"), site.sys("container")
    box = site.thing(alice.player, "a wooden box")
    reply = alice.post(f"/api/objects/{box}/chparent", {"parent": container})
    assert reply.status_code == 200, reply.json()
    view = reply.json()
    assert (view["parent"], view["kinds"]) == (ref(container, "generic container"), ["container", "thing"])
    assert value(site, box, "opened") is False  # inherited from container
    alice.put(f"/api/objects/{box}/props/opened", {"value": True})
    # Reparenting back to thing preserves overridden property values locally.
    view = alice.post(f"/api/objects/{box}/chparent", {"parent": thing}).json()
    assert view["parent"] == ref(thing, "generic thing")
    kept = {p["name"]: p for p in view["props"] if p["defined_on"] == box}
    defined = site.world(
        lambda server: [
            n for n in server.db.objects[container]["props"] if not server.db.inherits(container, n)
        ]
    )
    # Retained properties match the container-only definitions.
    assert set(kept) == set(defined) and kept["opened"]["value"] is True
    for who, body, status, error in [
        (
            bob,
            {"parent": container},
            403,
            f"#{bob.player} may not change the parent of #{box}, which is #{alice.player}'s",
        ),
        (alice, {"parent": site.sys("player")}, 403, "which is not fertile"),
        (
            alice,
            {"parent": box},
            400,
            f"#{box} is #{box} or made from it, so it cannot be the parent of #{box}",
        ),
        (alice, {"parent": None}, 403, "only a wizard may"),
        (alice, {"parent": 99999}, 404, "#99999 is not a valid object"),
        (alice, {"to": thing}, 400, "Give an object a parent"),
        (alice, {"parent": "#3"}, 400, "'parent' has the wrong type."),
    ]:
        reply = who.post(f"/api/objects/{box}/chparent", body)
        assert reply.status_code == status and error in reply.json()["error"], (body, reply.json())
    # Rejects reparenting when an own property would collide with an inherited verb name.
    lid = site.thing(alice.player, "a lid")
    alice.put(f"/api/objects/{lid}/verbs/opened", {"source": "def opened():\n    pass\n"})
    reply = alice.post(f"/api/objects/{box}/chparent", {"parent": lid})
    assert reply.status_code == 409, reply.json()
    assert reply.json()["error"].endswith(
        f": opened would be a property of #{box} (a wooden box) and a verb of #{lid} (a lid), "
        "and a name is a property or a verb, not both"
    )
    # Only wizards can reparent objects with children or reparent players.
    kid = site.world(lambda server: server.db.create(box, owner=bob.player))
    reply = alice.post(f"/api/objects/{box}/chparent", {"parent": container})
    assert (reply.status_code, reply.json()) == (
        409,
        {"error": f"#{box} is the parent of 1 object, so only a wizard may change its parent"},
    )
    assert wizard.post(f"/api/objects/{box}/chparent", {"parent": container}).status_code == 200
    assert site.world(lambda server: server.db.obj(kid)["parent"]) == box
    reply = alice.post(f"/api/objects/{alice.player}/chparent", {"parent": thing})
    assert (reply.status_code, reply.json()) == (
        403,
        {"error": f"#{alice.player} is a player, so only a wizard may make it from what is no player"},
    )
    # Non-wizards cannot reparent players because sys.player is not fertile.
    reply = alice.post(f"/api/objects/{alice.player}/chparent", {"parent": site.sys("player")})
    assert reply.status_code == 403 and "which is not fertile" in reply.json()["error"]
    path = f"/api/objects/{alice.player}/chparent"
    assert wizard.post(path, {"parent": site.sys("player")}).status_code == 200


# -- changing owners -------------------------------------------------------------------


def test_a_wizard_gives_an_object_to_another_owner_with_what_it_holds_if_asked(site, alice, bob, wizard):
    box = site.thing(alice.player, "a wooden box")
    gem = site.thing(alice.player, "a green gem")
    site.put(gem, box)
    alice.put(f"/api/objects/{box}/props/description", {"value": "Oak."})
    owner = f"/api/objects/{box}/owner"
    reply = wizard.put(owner, {"owner": bob.player})
    assert reply.status_code == 200, reply.json()
    view = reply.json()
    assert view["owner"] == ref(bob.player, "Bob") and view["id"] == box
    assert {p["name"]: p["owner"] for p in view["props"]}["description"] == ref(bob.player, "Bob")
    assert site.world(lambda server: server.db.owner(gem)) == alice.player  # contents keep original owner
    # contents=True recursively transfers contained objects along with the container.
    assert wizard.put(owner, {"owner": alice.player, "contents": True}).json()["owner"]["id"] == alice.player
    assert wizard.put(owner, {"owner": bob.player, "contents": True}).status_code == 200
    assert site.world(lambda server: server.db.owner(gem)) == bob.player
    for who, body, status, error in [
        (alice, {"owner": alice.player}, 403, f"#{alice.player} may not change who owns #{box}"),
        (bob, {"owner": bob.player}, 403, "only a wizard's verb may"),
        (wizard, {"owner": 99999}, 404, "#99999 is not a valid object"),
        (wizard, {"owner": "#3"}, 400, "'owner' has the wrong type."),
        (wizard, {"owner": alice.player, "contents": "yes"}, 400, "'contents' has the wrong type."),
        (wizard, {"to": alice.player}, 400, "Give an object an owner"),
        (wizard, {"owner": alice.player, "with": True}, 400, "Give an object an owner"),
    ]:
        reply = who.put(owner, body)
        assert reply.status_code == status and error in reply.json()["error"], (body, reply.json())
    reply = wizard.put(f"/api/objects/{alice.player}/owner", {"owner": bob.player})
    assert (reply.status_code, reply.json()) == (
        409,
        {"error": f"#{alice.player} is a player, who owns themself"},
    )
    reply = wizard.put("/api/objects/0/owner", {"owner": bob.player})
    assert reply.status_code == 409 and "system object" in reply.json()["error"]
    assert wizard.put("/api/objects/99999/owner", {"owner": bob.player}).status_code == 404
    # Ownership transfer enforces the recipient's quota atomically (wizards are exempt).
    site.world(lambda server: server.db.set_value(alice.player, "quota_objects", 0))
    reply = wizard.put(owner, {"owner": alice.player, "contents": True})
    assert (reply.status_code, reply.json()) == (
        429,
        {"error": f"#{alice.player} may own no objects until a wizard grants them a quota"},
    )
    assert site.world(lambda server: (server.db.owner(box), server.db.owner(gem))) == (bob.player, bob.player)
    assert wizard.put(owner, {"owner": wizard.player, "contents": True}).status_code == 200
    assert site.world(lambda server: (server.db.owner(box), server.db.owner(gem))) == (wizard.player,) * 2


# -- live location updates when exits change via the editor ---------------------------------------------


def located(browser) -> dict:
    """Read WebSocket events from ``browser`` until the next ``location`` event and return it."""
    while (event := browser.event())["type"] != "location":
        pass
    return event


def ways(event: dict) -> list[tuple[str, int | None]]:
    return [(way["direction"], way["id"]) for way in event["exits"]]


def welcomed(browser) -> dict:
    """Return the initial ``location`` event received during ``browser``'s welcome."""
    [where] = [event for event in browser.welcome if event["type"] == "location"]
    return where


# Custom get_display_exits appending a virtual 'up' ladder exit.
LADDER = "def get_display_exits():\n    return inherited() + [{'direction': 'up'}]\n"


def test_an_exit_changed_in_the_editor_tells_everyone_in_its_room_where_they_are(site, alice, bob):
    # Editing an exit's name/obvious or a room's get_display_exits pushes updated location events to players
    # in that room, suppressing duplicate no-op events.
    start = site.sys("start_room")
    garden = site.room(alice.player, "Alice's Garden")
    cellar = site.room(alice.player, "Alice's Cellar")
    hatch = make_exit(alice, site, "a hatch", "down")
    assert alice.post(f"/api/objects/{hatch}/connect", {"from": start, "to": garden}).status_code == 200
    with bob.connected():
        assert ways(welcomed(bob)) == [("down", hatch)]  # initial exits on connect
        assert alice.put(f"/api/objects/{hatch}/props/obvious", {"value": False}).status_code == 200
        assert ways(located(bob)) == []
        cleared = alice.delete(f"/api/objects/{hatch}/props/obvious")  # inherits obvious=True again
        assert cleared.status_code in (200, 204)
        assert ways(located(bob)) == [("down", hatch)]
        assert alice.put(f"/api/objects/{hatch}/props/direction", {"value": "below"}).status_code == 200
        assert ways(located(bob)) == [("below", hatch)]
        # Changing destination does not alter displayed exit labels, so no duplicate location event is sent.
        assert (
            alice.put(f"/api/objects/{hatch}/props/destination", {"value": objref(cellar)}).status_code == 200
        )
        assert bob.heard() == []
        # Saving get_display_exits on a room pushes refreshed exits to players inside.
        site.put(bob.player, garden)  # direct DB placement; location refreshes on verb save
        assert located(bob)["id"] == garden
        assert alice.put(
            f"/api/objects/{garden}/verbs/get_display_exits", {"source": LADDER}
        ).status_code in (
            200,
            201,
        )
        assert ways(located(bob)) == [("up", None)]


def test_recycling_a_room_tells_each_player_in_it_that_they_are_nowhere(site, alice, bob):
    # Recycling an occupied room moves players to None and pushes updated location events.
    den = site.room(alice.player, "Alice's Den")
    site.put(bob.player, den)
    with bob.connected():
        assert welcomed(bob)["id"] == den
        assert alice.delete(f"/api/objects/{den}").status_code in (200, 204)
        assert located(bob) == {"type": "location", "id": None, "name": "", "exits": [], "players": []}
    assert value(site, bob.player, "location") is None
