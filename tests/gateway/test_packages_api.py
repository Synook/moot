"""End-to-end HTTP tests for exporting and importing object packages."""

from __future__ import annotations

from unittest.mock import ANY

import pytest
from website import WIZARD, Browser, ref, running

from moot.runtime import objref
from moot.world import Store

RUB = "def rub():\n    player.tell('You rub ' + this.name + '.')\n"
SECRET = "def secret():\n    pass\n"


def lamp_of(site, browser: Browser) -> int:
    """Create a generic lamp owned by ``browser`` with a verb, a property, and a contained wick."""
    lamp = site.thing(browser.player, "generic lamp")
    rub = {"source": RUB, "commands": ["rub <this>"]}
    assert browser.put(f"/api/objects/{lamp}/verbs/rub", rub).is_success
    assert browser.put(f"/api/objects/{lamp}/verbs/secret", {"source": SECRET, "perms": "x"}).is_success
    lit = {"name": "lit", "value": False, "perms": "rc"}
    assert browser.post(f"/api/objects/{lamp}/props", lit).is_success
    wick = site.thing(browser.player, "a wick")
    site.put(wick, lamp)
    return lamp


def test_an_owner_exports_their_object_and_whoever_else_may_not(site, alice, bob, wizard):
    lamp = lamp_of(site, alice)
    reply = alice.get(f"/api/objects/{lamp}/export")
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    package = reply.json()
    assert (package["moot_package"], package["name"]) == (2, "generic lamp")
    [entry] = package["objects"]  # omits contained wick without ?contents
    assert entry["parent"] == {"sys": "thing"} and [v["name"] for v in entry["verbs"]] == ["rub", "secret"]
    assert [p["name"] for p in entry["props"]] == ["lit"]
    with_contents = alice.get(f"/api/objects/{lamp}/export?contents=1").json()
    assert [(e["name"], e.get("location")) for e in with_contents["objects"]] == [
        ("generic lamp", None),
        ("a wick", "p:1"),
    ]
    reply = bob.get(f"/api/objects/{lamp}/export")
    assert (reply.status_code, reply.json()) == (
        403,
        {
            "error": f"#{bob.player} may not export #{lamp}, which is #{alice.player}'s. "
            f"Ask #{alice.player} or a wizard to export it."
        },
    )
    assert wizard.get(f"/api/objects/{lamp}/export").status_code == 200
    assert alice.get("/api/objects/9999/export").status_code == 404


def test_a_player_imports_a_package_and_owns_what_it_makes(site, alice, bob):
    package = alice.get(f"/api/objects/{lamp_of(site, alice)}/export?contents=1").json()
    reply = bob.post("/api/import", {"package": package})
    assert reply.status_code == 201, reply.json()
    view = reply.json()
    lamp = view["id"]
    assert {k: view[k] for k in ("name", "parent", "owner", "location", "warnings")} == {
        "name": "generic lamp",
        "parent": ref(site.sys("thing"), "generic thing"),
        "owner": ref(bob.player, "Bob"),
        "location": ref(bob.player, "Bob"),
        "warnings": [],
    }
    [wick] = view["contents"]
    assert (
        wick["name"] == "a wick" and bob.get(f"/api/objects/{wick['id']}").json()["owner"]["id"] == bob.player
    )
    assert {v["name"]: v["owner"]["id"] for v in view["verbs"] if v["defined_on"] == lamp} == {
        "rub": bob.player,
        "secret": bob.player,
    }
    with Store(site.path) as other:  # persisted immediately to SQLite
        db = other.load()
        assert db.get_value(wick["id"], "location") == objref(lamp)
        assert db.objects[lamp]["props"]["lit"]["owner"] == bob.player
    with bob.connected():
        bob.type("rub lamp")
        assert bob.event() == {"type": "text", "text": "You rub generic lamp.", "run": ANY}


def test_an_export_leaves_out_what_the_actor_may_not_read_and_an_import_may_go_here(site, alice, bob):
    lamp = lamp_of(site, alice)
    site.world(lambda server: server.db.set_fertile(lamp, True))
    kid = bob.post("/api/objects", {"parent": lamp, "name": "Bob's lamp"}).json()["id"]
    assert bob.put(f"/api/objects/{kid}/verbs/secret", {"source": SECRET, "perms": "x"}).is_success
    # Exporting Alice's lamp includes Bob's child but omits Bob's unreadable verb.
    package = alice.get(f"/api/objects/{lamp}/export").json()
    assert [(e["name"], [v["name"] for v in e["verbs"]]) for e in package["objects"]] == [
        ("generic lamp", ["rub", "secret"]),
        ("Bob's lamp", []),
    ]
    assert package["warnings"] == [
        f"p:2 (Bob's lamp).secret is not readable by #{alice.player}, and is left out"
    ]
    # Exporting only Bob's child fails to resolve its non-sys parent on import.
    mine = bob.get(f"/api/objects/{kid}/export").json()
    assert mine["objects"][0]["parent"] == {"sys": "thing"}
    assert mine["warnings"][0].startswith(f"p:1 (Bob's lamp) is made from #{lamp} (generic lamp), which is")
    # Importing with where='here' places the object in the player's current room.
    home = site.room(bob.player, "Bob's Room", home=True)
    site.put(alice.player, home)
    reply = alice.post("/api/import", {"package": mine, "where": "here"})
    assert reply.status_code == 201 and reply.json()["location"] == ref(home, "Bob's Room")
    assert ref(reply.json()["id"], "Bob's lamp") in bob.get(f"/api/objects/{home}").json()["contents"]
    assert reply.json()["owner"] == ref(alice.player, "Alice")


def test_an_import_that_will_not_do_is_refused_with_why(site, alice, bob, wizard):
    before = site.world(lambda server: server.db.next_id)
    clone = {
        "moot_package": 2,
        "objects": [
            {
                "ref": "p:1",
                "name": "a clone",
                "parent": {"sys": "player"},
                "fertile": False,
                "props": [],
                "verbs": [],
            }
        ],
    }
    for who, body, status, error in [
        (alice, {"package": clone}, 403, "may not create children of"),
        (alice, {"package": {"moot_package": 9}}, 400, "this Moot reads version 2"),
        (alice, {"package": "a lamp"}, 400, "'package' has the wrong type."),
        (alice, {}, 400, "Give 'package'."),
        (alice, {"package": clone, "where": "there"}, 400, "the 'inventory' or 'here'"),
        (
            alice,
            {"package": clone, "owner": bob.player},
            403,
            f"#{alice.player} may not make objects for #{bob.player}",
        ),
        (alice, {"package": clone, "owner": 9999}, 404, "#9999 is not a valid object"),
    ]:
        reply = who.post("/api/import", body)
        assert reply.status_code == status, (body, reply.json())
        assert error in reply.json()["error"], (body, reply.json())
    assert site.world(lambda server: server.db.next_id) == before
    # Wizards can import children of non-fertile objects and assign ownership to another player.
    reply = wizard.post("/api/import", {"package": clone, "owner": bob.player})
    assert reply.status_code == 201
    assert (reply.json()["owner"], reply.json()["location"]) == (
        ref(bob.player, "Bob"),
        ref(bob.player, "Bob"),
    )
    assert reply.json()["parent"] == ref(site.sys("player"), "generic player")
    assert wizard.get(f"/api/objects/{WIZARD}").json()["contents"] == []


@pytest.fixture
def small(tmp_path, pool):
    """Site fixture configured with a default object quota of 3."""
    with running(tmp_path / "world.sqlite", pool, default_quota=3) as site:
        yield site


def test_an_import_over_quota_is_refused_with_429(small):
    alice = Browser(small, "Alice")  # starts with 0 owned objects
    small.thing(alice.player, "a pebble")
    thing = {
        "ref": "p:1",
        "name": "a rock",
        "parent": {"sys": "thing"},
        "fertile": False,
        "props": [],
        "verbs": [],
    }
    two = {"moot_package": 2, "objects": [thing, {**thing, "ref": "p:2", "location": "p:1"}]}
    assert alice.post("/api/import", {"package": two}).status_code == 201
    reply = alice.post("/api/import", {"package": two})
    over = f"#{alice.player} owns 3 objects, and may own at most 3: the package's 2 would take them over"
    assert (reply.status_code, reply.json()) == (429, {"error": over})


def test_only_a_wizard_imports_an_object_with_no_parent(site, alice, wizard):
    # Non-wizards cannot import rootless (parent=None) objects.
    entry = {"ref": "p:1", "name": "an orphan", "parent": None, "fertile": False, "props": [], "verbs": []}
    orphan = {"moot_package": 2, "objects": [entry]}
    before = site.world(lambda server: server.db.next_id)
    reply = alice.post("/api/import", {"package": orphan})
    assert (reply.status_code, reply.json()) == (
        403,
        {"error": f"#{alice.player} may not make p:1, an object with no parent: only a wizard may"},
    )
    assert site.world(lambda server: server.db.next_id) == before
    reply = wizard.post("/api/import", {"package": orphan})
    assert reply.status_code == 201 and reply.json()["parent"] is None


def test_an_import_made_from_a_bundled_prototype_the_world_lacks_names_the_package_that_has_it(site, alice):
    # Missing bundled prototype reports which package needs to be installed.
    def forget(server) -> None:
        with server.db.writing_core():  # bypass core lock on SYS
            server.db.remove_prop(0, "container")

    site.world(forget)
    entry = {"ref": "p:1", "name": "a crate", "parent": {"sys": "container"}, "fertile": False}
    crate = {"moot_package": 2, "objects": [{**entry, "props": [], "verbs": []}]}
    reply = alice.post("/api/import", {"package": crate})
    assert (reply.status_code, reply.json()) == (
        400,
        {
            "error": "p:1's parent is sys.container, which this world lacks. It is in the containers "
            "package. A wizard installs it with python -m moot upgrade --packages containers."
        },
    )
