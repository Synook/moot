"""End-to-end HTTP tests for the object, verb, property, command, schedule, and admin API routes.

Runs against a real SQLite-backed WorldService, Monty pool, and Starlette gateway via test clients.
"""

from __future__ import annotations

import ast
from unittest.mock import ANY

from conftest import REPO_ROOT
from starlette.testclient import TestClient
from website import PASSWORD, ROOT, SYS, WIZARD, Browser, ref

import moot
from moot.core.sets import RESTRICTED
from moot.core.things import THING, THING_MESSAGES
from moot.gateway.admin import ONLY_ADMINS
from moot.gateway.app import SIGNUP_CLOSED
from moot.runtime import objref
from moot.runtime.prelude import BUILTIN_STUBS
from moot.world import Store, commands

RUB = "def rub():\n    notfy(player, 'The lamp glows.')\n"
# Uses player.tell() (wizard-owned) so output reaches any caller; notify() only reaches the owner.
RUB_FIXED = "def rub():\n    player.tell('The lamp glows.')\n"


# -- sessions -----------------------------------------------------------------------


def test_every_route_needs_a_session(site):
    client = TestClient(site.app)
    for method, path, body in [
        ("GET", "/api/objects?q=room", None),
        ("POST", "/api/objects", {"parent": 3, "name": "a rock"}),
        ("GET", "/api/gallery", None),
        ("GET", "/api/tasks", None),
        ("DELETE", "/api/tasks/schedule-3-tick", None),
        ("GET", "/api/objects/1", None),
        ("DELETE", "/api/objects/3", None),
        ("PATCH", "/api/objects/3", {"fertile": True}),
        ("GET", "/api/objects/1/verbs/tell", None),
        ("GET", "/api/objects/1/verbs/tell/history/1", None),
        ("PUT", "/api/objects/1/verbs/tell", {"source": "x"}),
        ("DELETE", "/api/objects/1/verbs/tell", None),
        ("PATCH", "/api/objects/1/verbs/tell", {"perms": "x"}),
        ("GET", "/api/objects/1/verbs/tell/schedule", None),
        ("PUT", "/api/objects/1/verbs/tell/schedule", {"every": 60}),
        ("DELETE", "/api/objects/1/verbs/tell/schedule", None),
        ("POST", "/api/check", {"object": 1, "verb": "tell", "source": "x"}),
        ("POST", "/api/format", {"source": "x"}),
        ("GET", "/api/objects/1/props/name", None),
        ("PUT", "/api/objects/1/props/name", {"value": "x"}),
        ("POST", "/api/objects/1/props", {"name": "x", "value": 1}),
        ("DELETE", "/api/objects/1/props/name", None),
        ("PUT", "/api/objects/1/owner", {"owner": 2}),
        ("GET", "/api/commands", None),
    ]:
        reply = client.request(method, path, json=body)
        assert (reply.status_code, reply.json()) == (401, {"error": "Not logged in."}), (method, path)
    assert site.world(lambda server: server.db.get_value(ROOT, "name")) == "generic object"


# -- finding and describing objects -----------------------------------------------------


def test_search_finds_objects_by_name_alias_or_number(site, alice, bob):
    lamp = site.thing(alice.player, "brass lamp")
    start = ref(site.sys("start_room"), "The First Room")
    alices = ref(alice.player, "Alice")
    assert bob.get("/api/objects", params={"q": "LAMP"}).json() == [
        {
            **ref(lamp, "brass lamp"),
            "location": alices,
            "owner": alices,
            "fertile": False,
            "can_create": False,  # owned by Alice, not fertile
            "children": 0,
        }
    ]
    found = bob.get("/api/objects", params={"q": "alice"}).json()
    assert found[0] == {  # exact name match ranks first
        **alices,
        "location": start,
        "owner": alices,
        "fertile": False,
        "can_create": False,
        "children": 0,
    }
    assert [o["name"] for o in found] == ["Alice"]
    assert bob.get("/api/objects", params={"q": f"#{lamp}"}).json()[0]["id"] == lamp
    assert bob.get("/api/objects", params={"q": "no such thing"}).json() == []
    assert len(bob.get("/api/objects").json()) == len(site.world(lambda server: server.db.objects))


def test_search_says_what_may_be_made_from_each_and_how_much_has_been(site, alice, bob):
    thing = site.sys("thing")
    made = site.world(lambda server: len(server.db.children(thing)))
    lamp = site.thing(alice.player, "brass lamp")
    [entry] = [e for e in bob.get("/api/objects", params={"q": "generic thing"}).json() if e["id"] == thing]
    assert (entry["fertile"], entry["can_create"], entry["children"]) == (True, True, made + 1)
    assert entry["owner"] == ref(WIZARD, "Wizard")
    # Owners can create children from non-fertile objects; other players cannot.
    [mine] = alice.get("/api/objects", params={"q": "brass lamp"}).json()
    assert (mine["fertile"], mine["can_create"]) == (False, True)
    [theirs] = bob.get("/api/objects", params={"q": "brass lamp"}).json()
    assert (theirs["fertile"], theirs["can_create"]) == (False, False)
    view = bob.get(f"/api/objects/{lamp}").json()
    assert (view["fertile"], view["can_create"]) == (False, False)
    assert alice.get(f"/api/objects/{lamp}").json()["can_create"] is True


def test_search_filters_what_the_actor_may_make_things_from_and_what_they_own(site, alice, bob):
    lamp = site.thing(alice.player, "brass lamp")
    box = site.thing(alice.player, "brass box")
    site.world(lambda server: server.db.set_fertile(box, True))

    def found(who, q="", *filters):
        params = [("q", q), *(("filter", f) for f in filters)]
        reply = who.get("/api/objects", params=params)
        assert reply.status_code == 200, reply.json()
        return [e["id"] for e in reply.json()]

    # Empty query returns all matching objects ordered by ID.
    mine = found(alice, "", "mine")
    assert mine == sorted(mine) and {alice.player, lamp, box} <= set(mine)
    assert all(e["owner"]["id"] == alice.player for e in alice.get("/api/objects?filter=mine").json())
    assert found(bob, "brass", "mine") == []
    assert found(alice, "brass", "mine") == [lamp, box]
    creatable = found(bob, "", "creatable")
    assert creatable == sorted(creatable)
    assert box in creatable and lamp not in creatable and site.sys("thing") in creatable
    assert all(e["can_create"] for e in bob.get("/api/objects?filter=creatable").json())
    assert found(bob, "brass", "creatable") == [box]
    assert found(alice, "brass", "creatable") == [lamp, box]  # owned items are creatable even if not fertile
    # Combining filters intersects them (owned AND creatable).
    assert found(alice, "brass", "creatable", "mine") == [lamp, box]
    assert found(bob, "brass", "creatable", "mine") == []
    # Direct #N lookup still respects active filters.
    assert found(bob, f"#{lamp}", "creatable") == []
    assert found(bob, f"#{box}", "creatable") == [box]
    reply = bob.get("/api/objects", params={"q": "", "filter": "everything"})
    assert reply.status_code == 400
    assert reply.json() == {"error": "there is no filter 'everything': the filters are creatable and mine"}


def test_search_keeps_what_is_made_from_an_object_or_all_else_with_the_other_filters(site, alice, bob):
    thing, exit_ = site.sys("thing"), site.sys("exit")
    lamp = site.thing(alice.player, "brass lamp")

    def made(parent: int, owner: int, name: str) -> int:
        def make(server) -> int:
            oid = server.db.create(parent, owner=owner)
            server.db.set_value(oid, "name", name)
            return oid

        return site.world(make)

    small = made(lamp, alice.player, "small brass lamp")
    tiny = made(small, bob.player, "tiny brass lamp")  # three levels below sys.thing
    door = made(exit_, bob.player, "brass door")
    objects = site.world(lambda server: {o: list(server.db.ancestors(o)) for o in server.db.objects})

    def found(who, q="", *params):
        reply = who.get("/api/objects", params=[("q", q), *params])
        assert reply.status_code == 200, reply.json()
        return [e["id"] for e in reply.json()]

    # Empty query returns up to 50 matching objects ordered by ID.
    assert len(objects) < 50
    things = found(bob, "", ("from", str(thing)))
    assert things == sorted(o for o, chain in objects.items() if thing in chain)
    assert {thing, lamp, small, tiny} <= set(things) and door not in things
    not_exits = found(bob, "", ("not_from", str(exit_)))
    assert not_exits == sorted(o for o, chain in objects.items() if exit_ not in chain)
    assert exit_ not in not_exits and door not in not_exits and tiny in not_exits
    assert found(bob, "", ("from", str(lamp)), ("not_from", str(tiny))) == [lamp, small]
    # Ancestor filter combines with text query, mine, and creatable filters.
    assert found(bob, "brass", ("from", str(thing))) == [lamp, small, tiny]
    assert found(bob, "brass", ("not_from", str(thing))) == [door]
    assert found(bob, "brass", ("filter", "mine"), ("from", str(thing))) == [tiny]
    assert found(bob, "brass", ("filter", "mine"), ("not_from", str(exit_))) == [tiny]
    assert found(alice, "brass", ("filter", "mine"), ("from", str(lamp))) == [lamp, small]
    assert found(alice, "brass", ("filter", "creatable"), ("from", str(thing))) == [lamp, small]  # Alice's
    mine = ("filter", "mine")
    assert found(bob, "brass", ("filter", "creatable"), mine, ("not_from", str(thing))) == [door]
    assert found(bob, f"#{small}", ("not_from", str(lamp))) == []
    # Unknown object IDs and non-integer filter parameters return 400.
    for key, value, error in [
        ("from", "999", "#999 is not a valid object"),
        ("not_from", "999", "#999 is not a valid object"),
        ("from", "#3", "Give 'from' as an object's number, such as from=12."),
        ("not_from", "exit", "Give 'not_from' as an object's number, such as not_from=12."),
        ("from", "", "Give 'from' as an object's number, such as from=12."),
        ("from", "-3", "Give 'from' as an object's number, such as from=12."),
    ]:
        reply = bob.get("/api/objects", params={"q": "", key: value})
        assert (reply.status_code, reply.json()) == (400, {"error": error}), (key, value)


def test_search_by_ancestry_shows_nobody_what_an_objects_view_does_not(site, alice, bob):
    # Ancestor filtering exposes only the same parent/child relationships already visible in object views.
    lamp = site.thing(alice.player, "brass lamp")

    def below(oid: int) -> set[int]:
        view = bob.get(f"/api/objects/{oid}").json()
        return {oid}.union(*(below(c["id"]) for c in view["children"]))

    thing = site.sys("thing")
    assert set(e["id"] for e in bob.get("/api/objects", params={"from": str(thing)}).json()) == below(thing)
    assert bob.get(f"/api/objects/{lamp}").json()["parent"]["id"] == thing


def test_an_objects_view_shows_its_family_properties_and_verbs(site, alice, bob):
    lamp = site.thing(alice.player, "brass lamp")
    thing = site.sys("thing")
    reply = bob.get(f"/api/objects/{lamp}")
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    view = reply.json()
    assert {k: view[k] for k in ("id", "name", "parent", "owner", "location", "contents", "children")} == {
        "id": lamp,
        "name": "brass lamp",
        "parent": ref(thing, "generic thing"),
        "owner": ref(alice.player, "Alice"),
        "location": ref(alice.player, "Alice"),
        "contents": [],
        "children": [],
    }
    assert (view["fertile"], view["wizard"]) == (False, False)
    props = {p["name"]: p for p in view["props"]}
    assert props["name"] == {
        "name": "name",
        "value": "brass lamp",
        "owner": ref(alice.player, "Alice"),
        "perms": "rc",
        "defined_on": ROOT,
        "readable": True,
        "writable": False,
        "locked": False,
        "declared": {"type": "str", "description": props["name"]["declared"]["description"]},
    }
    assert props["key"]["defined_on"] == thing and props["key"]["declared"] is None
    assert props["take_msg"]["declared"]["default"] == "You take {thing}."
    # Declared properties are returned in definition order.
    assert view["declared"] == [
        "name",
        "description",
        "aliases",
        *THING_MESSAGES,
        "feature",
        "shows_contents",
        "obvious",
    ]
    verbs = {v["name"]: v for v in view["verbs"]}
    assert verbs["tell"] == {
        "name": "tell",
        "owner": ref(WIZARD, "Wizard"),
        "perms": "rx",
        "commands": [],
        "inherits": False,
        "commands_from": None,
        "defined_on": ROOT,
        "readable": True,
        "editable": False,
    }
    assert bob.get(f"/api/objects/{alice.player}").json()["contents"] == [ref(lamp, "brass lamp")]
    assert bob.get("/api/objects/999").status_code == 404
    assert bob.get("/api/objects/x").status_code == 404


# -- verbs -------------------------------------------------------------------------------


def test_a_core_verb_is_readable_by_anyone_and_editable_by_no_player(site, bob):
    room = site.sys("room")
    reply = bob.get(f"/api/objects/{site.sys('start_room')}/verbs/look")
    assert reply.status_code == 200
    view = reply.json()
    assert view["source"].startswith("def look(thing=None):")
    assert (view["defined_on"], view["perms"], view["editable"]) == (room, "rx", False)
    assert view["owner"] == ref(WIZARD, "Wizard") and "l*ook [at|in|on] <thing>" in view["commands"]
    assert [(h["version"], h["author"]) for h in view["history"]] == [(1, None)]  # initial version, no author
    reply = bob.put(f"/api/objects/{room}/verbs/look", {"source": RUB})
    assert reply.status_code == 403
    assert bob.get(f"/api/objects/{bob.player}/verbs/nothing").status_code == 404


def test_a_player_edits_their_own_verb_and_sees_a_diagnostic_for_a_misspelled_builtin(site, alice, bob):
    lamp = site.thing(alice.player, "brass lamp")
    path = f"/api/objects/{lamp}/verbs/rub"
    reply = alice.put(path, {"source": RUB, "commands": ["rub <this>"]})
    assert reply.status_code == 200
    assert reply.json() == {
        "saved": True,
        "diagnostics": [
            {
                "line": 2,
                "col": 5,
                "end_line": 2,
                "end_col": 10,
                "message": "Name `notfy` used when not defined",
                "severity": "error",
                "code": "unresolved-reference",
            }
        ],
    }
    # Verb saves despite type diagnostics, recording Alice as owner and author.
    view = alice.get(path).json()
    assert (view["source"], view["commands"], view["perms"]) == (RUB, ["rub <this>"], "rx")
    assert view["owner"] == ref(alice.player, "Alice") and view["editable"] is True
    assert [(h["version"], h["author"]) for h in view["history"]] == [(1, ref(alice.player, "Alice"))]
    # Once fixed, the verb type-checks cleanly and executes for Bob.
    assert alice.put(path, {"source": RUB_FIXED}).json() == {"saved": True, "diagnostics": []}
    assert alice.get(path).json()["commands"] == ["rub <this>"]  # omitted commands remain unchanged
    site.put(lamp, site.sys("start_room"))
    with bob.connected():
        bob.type("rub brass lamp")
        # Text emitted by Alice's verb for Bob carries via attribution to Alice.
        via = [{"id": alice.player, "name": "Alice"}]
        assert bob.event() == {"type": "text", "text": "The lamp glows.", "run": ANY, "via": via}
    # Bob can read the rx verb, but cannot edit it or add verbs to Alice's lamp.
    assert bob.get(path).json()["editable"] is False
    for reply in [
        bob.put(path, {"source": RUB}),
        bob.put(f"/api/objects/{lamp}/verbs/polish", {"source": "def polish():\n    pass\n"}),
        bob.delete(path),
    ]:
        assert reply.status_code == 403
        assert reply.json()["error"].startswith(f"#{bob.player} may not")
    assert alice.get(path).json()["source"] == RUB_FIXED


def test_a_verb_without_r_is_read_by_its_owner_and_a_wizard_only(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "brass lamp")
    path = f"/api/objects/{lamp}/verbs/rub"
    alice.put(path, {"source": RUB_FIXED, "perms": "x"})
    reply = bob.get(path)
    assert (reply.status_code, reply.json()) == (
        403,
        {"error": f"#{lamp}.rub is not readable by #{bob.player}"},
    )
    assert bob.get(path + "/history/1").status_code == 403
    readable = {v["name"]: v["readable"] for v in bob.get(f"/api/objects/{lamp}").json()["verbs"]}
    assert readable["rub"] is False
    assert alice.get(path).status_code == wizard.get(path).status_code == 200


def test_a_wizard_edits_anyones_verb_and_the_history_says_who(site, alice, wizard):
    lamp = site.thing(alice.player, "brass lamp")
    path = f"/api/objects/{lamp}/verbs/rub"
    alice.put(path, {"source": RUB_FIXED})
    blessed = RUB_FIXED.replace("glows", "glows softly")
    assert wizard.put(path, {"source": blessed}).json() == {"saved": True, "diagnostics": []}
    view = alice.get(path).json()
    assert view["source"] == blessed and view["owner"] == ref(alice.player, "Alice")  # owner stays Alice
    assert [(h["version"], h["author"]) for h in view["history"]] == [
        (1, ref(alice.player, "Alice")),
        (2, ref(WIZARD, "Wizard")),
    ]
    first = alice.get(path + "/history/1").json()
    assert {k: first[k] for k in ("version", "source", "author")} == {
        "version": 1,
        "source": RUB_FIXED,
        "author": ref(alice.player, "Alice"),
    }
    assert isinstance(first["saved_at"], float)
    assert alice.get(path + "/history/2").json()["source"] == blessed
    assert alice.get(path + "/history/3").status_code == 404
    # Updating only command patterns does not create a new history version.
    alice.put(path, {"source": blessed, "commands": ["rub <this>"]})
    assert len(alice.get(path).json()["history"]) == 2
    # A wizard can add a verb to any object and becomes that verb's owner.
    wizard.put(f"/api/objects/{alice.player}/verbs/sparkle", {"source": "def sparkle():\n    pass\n"})
    assert alice.get(f"/api/objects/{alice.player}/verbs/sparkle").json()["owner"] == ref(WIZARD, "Wizard")


def test_saving_a_verb_an_object_inherits_makes_its_own(site, alice):
    # Saving a room verb override without explicit commands inherits the parent verb's command patterns.
    den = site.room(alice.player, "The Den")
    site.put(alice.player, den)
    source = "def look(thing=None):\n"
    source += "    player.tell('You see the den, looking.')\n"
    reply = alice.put(f"/api/objects/{den}/verbs/look", {"source": source, "commands": []})
    assert reply.json() == {"saved": True, "diagnostics": []}
    view = alice.get(f"/api/objects/{den}/verbs/look").json()
    room = site.sys("room")
    assert view["defined_on"] == den
    assert view["commands"] == alice.get(f"/api/objects/{room}/verbs/look").json()["commands"]
    assert alice.get(f"/api/objects/{room}/verbs/look").json()["source"] != source
    with alice.connected(welcome=False):
        assert alice.heard()[-1] == "You see the den, looking."  # welcome uses the room's look override
        alice.type("look")
        assert alice.event() == {"type": "text", "text": "You see the den, looking.", "run": ANY}


def test_override_gives_an_object_a_verb_that_passes_everything_on_to_the_one_it_inherits(site, alice, bob):
    # POST .../override generates a stub copying signature, docstring, commands, and perms, delegating via
    # inherited(), and reports override metadata in the verb view.
    den = site.room(alice.player, "The Den")
    room = site.sys("room")
    path = f"/api/objects/{den}/verbs/say"
    assert alice.post(f"{path}/override", {}).json() == {"saved": True, "diagnostics": []}
    view = alice.get(path).json()
    core = alice.get(f"/api/objects/{room}/verbs/say").json()
    assert (view["defined_on"], view["commands"], view["perms"]) == (den, core["commands"], core["perms"])
    assert view["source"].endswith("    return inherited(text, person)\n")
    overrides = {"object": ref(room, "generic room"), "readable": True, "pass_through": view["source"]}
    assert view["overrides"] == overrides
    assert core["overrides"] is None
    # Explicit commands passed to override replace inherited command patterns.
    alice.post(f"/api/objects/{den}/verbs/go/override", {"commands": ["leave <direction>"]})
    assert alice.get(f"/api/objects/{den}/verbs/go").json()["commands"] == ["leave <direction>"]
    # Error statuses: 409 if already defined, 404 if not inherited, 403 if unowned, 400 if malformed.
    for who, url, body, status in (
        (alice, f"{path}/override", {}, 409),
        (alice, f"/api/objects/{den}/verbs/hum/override", {}, 404),
        (bob, f"/api/objects/{den}/verbs/emote/override", {}, 403),
        (alice, f"/api/objects/{den}/verbs/emote/override", {"source": "x"}, 400),
    ):
        assert who.post(url, body).status_code == status, url


def test_what_will_not_do_is_a_400_with_why(site, alice):
    lamp = site.thing(alice.player, "brass lamp")
    path = f"/api/objects/{lamp}/verbs/rub"
    for body, error in [
        ({"source": RUB, "commands": ["<this> rub"]}, "must start with a command word"),
        (
            {"source": RUB, "commands": ["rub|polish <this>"]},
            "so write a pattern for each word, as take <this>",
        ),
        ({"source": RUB, "commands": ["rub <this> [with <cloth>]"]}, "square brackets hold one word"),
        ({"source": RUB, "commands": ["r*u*b <this>"]}, "a command word has one * at most"),
        ({"source": RUB, "commands": "rub <this>"}, "'commands' has the wrong type."),
        ({"source": RUB, "commands": [3]}, "'commands' is a list of str."),
        ({"source": RUB, "perms": "rwx"}, "a verb's perms are letters of 'rx'"),
        ({"commands": []}, "Give 'source'."),
        ({"source": 3}, "'source' has the wrong type."),
    ]:
        reply = alice.put(path, body)
        assert reply.status_code == 400, body
        assert error in reply.json()["error"], body
    assert alice.get(path).status_code == 404  # invalid verb was not persisted
    assert alice.put(f"/api/objects/{lamp}/verbs/no-good", {"source": RUB}).status_code == 400
    assert alice.put("/api/objects/999/verbs/rub", {"source": RUB}).status_code == 404
    bad = alice.client.put(path, content="{not json", headers={"content-type": "application/json"})
    assert bad.status_code == 400
    nan = alice.client.put(path, content='{"source": NaN}', headers={"content-type": "application/json"})
    assert (nan.status_code, nan.json()) == (400, {"error": "That is not JSON."})
    assert alice.client.put(path, data={"source": RUB}).status_code == 415
    big = alice.put(path, {"source": "#" * 300_000})
    assert big.status_code == 413


def test_a_verb_is_deleted_by_its_owner(site, alice, wizard):
    lamp = site.thing(alice.player, "brass lamp")
    path = f"/api/objects/{lamp}/verbs/rub"
    alice.put(path, {"source": RUB_FIXED})
    assert alice.get(path).json()["deletable"] is True
    reply = alice.delete(path)
    assert (reply.status_code, reply.content) == (204, b"")
    assert alice.get(path).status_code == 404
    assert alice.delete(path).status_code == 404
    # Inherited verbs cannot be deleted from a child object, even by a wizard.
    tell = f"/api/objects/{lamp}/verbs/tell"
    assert alice.get(tell).json()["deletable"] is wizard.get(tell).json()["deletable"] is False
    assert alice.delete(tell).status_code == wizard.delete(tell).status_code == 404
    alice.put(path, {"source": RUB_FIXED})
    assert wizard.get(path).json()["deletable"] is True
    assert wizard.delete(path).status_code == 204


def test_an_objects_owner_deletes_any_verb_on_it_as_in_lambdamoo(site, alice, bob, wizard):
    room = site.room(alice.player, "The Attic")
    path = f"/api/objects/{room}/verbs/creak"
    creak = "def creak():\n    player.tell('The floor creaks.')\n"
    # Object owners cannot edit a wizard's verb on their object, but can delete it even without programmer.
    assert wizard.put(path, {"source": creak}).json()["saved"] is True
    site.world(lambda server: server.db.set_value(alice.player, "grants", []))
    view = alice.get(path).json()
    assert view["owner"] == ref(WIZARD, "Wizard") and (view["editable"], view["deletable"]) == (False, True)
    assert alice.put(path, {"source": creak.replace("creaks", "groans")}).status_code == 403
    # Bob owns neither the room nor the verb, so he cannot delete it.
    assert bob.get(path).json()["deletable"] is False
    reply = bob.delete(path)
    refused = f"#{bob.player} may not delete #{room}.creak, since neither the verb nor #{room} is theirs"
    assert (reply.status_code, reply.json()) == (403, {"error": refused})
    assert alice.get(path).status_code == 200
    assert alice.delete(path).status_code == 204
    assert alice.get(path).status_code == 404
    # Either the verb owner or the object owner can delete a verb.
    for who in (bob, alice):
        site.world(lambda server: server.db.add_verb(room, "creak", creak, owner=bob.player, perms="rx"))
        assert who.get(path).json()["deletable"] is True
        assert who.delete(path).status_code == 204
    assert alice.get(path).status_code == 404


def test_a_verbs_perms_are_changed_alone_with_no_new_version(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "brass lamp")
    path = f"/api/objects/{lamp}/verbs/rub"
    alice.put(path, {"source": RUB})  # PATCH perms does not re-run type check
    reply = alice.patch(path, {"perms": "x"})
    assert reply.status_code == 200
    view = reply.json()
    assert (view["perms"], view["source"], len(view["history"])) == ("x", RUB, 1)
    assert bob.get(path).status_code == 403  # hidden from Bob after removing 'r'
    for who, body, status in [
        (bob, {"perms": "rx"}, 403),
        (alice, {"perms": "rwx"}, 400),
        (alice, {"perms": 7}, 400),
        (alice, {}, 400),
        (alice, {"perms": "rx", "source": RUB_FIXED}, 400),
    ]:
        assert who.patch(path, body).status_code == status, body
    assert alice.patch(f"/api/objects/{lamp}/verbs/tell", {"perms": ""}).status_code == 404  # inherited verb
    assert wizard.patch(path, {"perms": "rx"}).json()["perms"] == "rx"
    assert len(alice.get(path).json()["history"]) == 1
    with Store(site.path) as other:  # verify persistence via fresh store connection
        stored = other.load().obj(lamp)["verbs"]["rub"]
        assert [h["version"] for h in other.verb_history(lamp, "rub")] == [1]
    assert (stored["perms"], stored["code"], stored["owner"]) == ("rx", RUB, alice.player)


def test_a_verb_saved_with_this_owner_is_told_to_write_owner_this(site, alice):
    # Type diagnostics format object names and suggest builtins when attribute lookup matches a builtin.
    lamp = site.thing(alice.player, "brass lamp")
    source = "def rub():\n    player.tell(this.owner.name)\n"
    reply = alice.put(f"/api/objects/{lamp}/verbs/rub", {"source": source})
    [d] = reply.json()["diagnostics"]
    assert (d["code"], d["line"], d["col"], d["end_col"]) == ("unresolved-attribute", 2, 17, 27)
    assert (
        d["message"]
        == f"There is no property or verb `owner` on brass lamp #{lamp}. Write owner(this) instead."
    )


def test_a_verb_named_as_python_keeps_a_word_is_refused_saying_what_to_name_it(site, alice):
    lamp = site.thing(alice.player, "brass lamp")
    told = (
        "Python keeps break for itself, so a verb can't be named break. Name it break_it, and give it the "
        "command break <this>."
    )
    reply = alice.put(f"/api/objects/{lamp}/verbs/break", {"source": "def break():\n    pass\n"})
    assert (reply.status_code, reply.json()) == (400, {"error": told})
    check = {"object": lamp, "verb": "break", "source": "def break():\n    pass\n"}
    assert alice.post("/api/check", check).json() == {"error": told}
    assert alice.get(f"/api/objects/{lamp}/verbs/break").status_code == 404
    # Invalid Python identifiers are rejected with a clear message.
    reply = alice.put(f"/api/objects/{lamp}/verbs/rub-it", {"source": "def rub():\n    pass\n"})
    assert reply.json() == {
        "error": "A verb's name is one word of letters, digits and _, such as rub_it. 'rub-it' is not one."
    }
    # Using the suggested valid identifier with the command pattern saves cleanly.
    body = {"source": "def break_it():\n    pass\n", "commands": ["break <this>"]}
    assert alice.put(f"/api/objects/{lamp}/verbs/break_it", body).json() == {"saved": True, "diagnostics": []}


def test_check_says_what_is_wrong_and_saves_nothing(site, alice, bob):
    lamp = site.thing(alice.player, "brass lamp")
    source = "def rub():\n    player.tell(this.glow)\n"
    reply = bob.post("/api/check", {"object": lamp, "verb": "rub", "source": source})
    assert reply.status_code == 200
    [d] = reply.json()["diagnostics"]
    assert (d["code"], d["line"], d["col"], d["end_col"]) == ("unresolved-attribute", 2, 17, 26)
    assert d["message"] == f"There is no property or verb `glow` on brass lamp #{lamp}."
    assert bob.post("/api/check", {"object": lamp, "verb": "rub", "source": RUB_FIXED}).json() == {
        "diagnostics": []
    }
    assert alice.get(f"/api/objects/{lamp}/verbs/rub").status_code == 404
    # Mismatched command slots and function parameters are returned as diagnostics.
    body = {"object": lamp, "verb": "rub", "source": RUB_FIXED, "commands": ["rub <this> with <cloth>"]}
    [d] = bob.post("/api/check", body).json()["diagnostics"]
    assert d["code"] == "command-slot"
    assert bob.post("/api/check", {"object": 999, "verb": "rub", "source": RUB}).status_code == 404
    assert bob.post("/api/check", {"object": True, "verb": "rub", "source": RUB}).status_code == 400
    assert bob.post("/api/check", {"object": lamp, "verb": "a b", "source": RUB}).status_code == 400


# -- properties ----------------------------------------------------------------------------


def test_a_property_is_added_written_read_and_deleted(site, alice, bob):
    lamp = site.thing(alice.player, "brass lamp")
    reply = alice.post(f"/api/objects/{lamp}/props", {"name": "fuel", "value": 3, "perms": "r"})
    assert reply.status_code == 201
    view = {
        "name": "fuel",
        "value": 3,
        "owner": ref(alice.player, "Alice"),
        "perms": "r",
        "defined_on": lamp,
        "readable": True,
        "writable": True,
        "locked": False,
        "declared": None,
    }
    assert reply.json() == view
    path = f"/api/objects/{lamp}/props/fuel"
    assert bob.get(path).json() == {**view, "writable": False}
    assert alice.put(path, {"value": 2}).json() == {**view, "value": 2}
    assert site.world(lambda server: server.db.get_value(lamp, "fuel")) == 2
    # Bob can read the property, but cannot modify, add, or delete properties on Alice's lamp.
    assert bob.put(path, {"value": 99}).status_code == 403
    assert bob.post(f"/api/objects/{lamp}/props", {"name": "wick", "value": 1}).status_code == 403
    assert bob.delete(path).status_code == 403
    # New properties default to 'rc', so child instances own their own overridden value slots.
    wick = alice.post(f"/api/objects/{lamp}/props", {"name": "wick", "value": 1})
    assert (wick.status_code, wick.json()["perms"]) == (201, "rc")
    # Property values use JSON with {"__obj__": id} for object references.
    assert alice.put(path, {"value": {"__obj__": bob.player}}).json()["value"] == objref(bob.player)
    assert alice.put(path, {"value": {"__obj__": "Bob"}}).status_code == 400
    # Text values are validated strictly; custom kind/name fields are rejected.
    said = {"__text__": ["The ", {"obj": {"__obj__": lamp}, "capital": True}, " glows."]}
    assert alice.put(path, {"value": said}).json()["value"] == said
    forged = {"__text__": [{"obj": {"__obj__": lamp}, "kind": "player"}]}
    assert alice.put(path, {"value": forged}).status_code == 400
    assert alice.put(path, {}).status_code == 400
    assert alice.put(f"/api/objects/{lamp}/props/colour", {"value": "red"}).status_code == 404
    # Changing perms to 'rw' lets Bob write the property.
    assert bob.put(path, {"value": 9, "perms": "rw"}).status_code == 403
    assert alice.put(path, {"value": 2, "perms": "rw"}).json()["perms"] == "rw"
    assert bob.put(path, {"value": 9}).json()["value"] == 9
    assert alice.put(path, {"value": 2, "perms": "rwx"}).status_code == 400
    assert alice.put(path, {"value": 2, "perms": 3}).status_code == 400
    assert alice.put(f"/api/objects/{lamp}/props/name", {"value": "x", "perms": "r"}).status_code == 400
    assert alice.delete(path).status_code == 204
    assert alice.get(path).status_code == 404


def test_a_property_that_is_private_or_taken_is_refused(site, alice, bob):
    lamp = site.thing(alice.player, "brass lamp")
    alice.post(f"/api/objects/{lamp}/props", {"name": "secret", "value": "wick", "perms": ""})
    path = f"/api/objects/{lamp}/props/secret"
    assert bob.get(path).status_code == 403
    props = {p["name"]: p for p in bob.get(f"/api/objects/{lamp}").json()["props"]}
    assert "value" not in props["secret"] and props["secret"]["readable"] is False
    assert alice.get(path).json()["value"] == "wick"
    reply = alice.post(f"/api/objects/{lamp}/props", {"name": "location", "value": None})
    assert reply.status_code == 409 and "from #1" in reply.json()["error"]
    assert alice.post(f"/api/objects/{lamp}/props", {"name": "secret", "value": 1}).status_code == 409
    for body in [{"name": "two words", "value": 1}, {"name": "x", "value": 1, "perms": "q"}, {"name": "y"}]:
        assert alice.post(f"/api/objects/{lamp}/props", body).status_code == 400, body
    # Properties and verbs share a namespace on an object and cannot collide.
    both = "a name is a property or a verb, not both"
    reply = alice.post(f"/api/objects/{lamp}/props", {"name": "look_self", "value": "A lamp."})
    assert (reply.status_code, reply.json()) == (
        409,
        {"error": f"look_self is a verb of this object already, and {both}"},
    )
    reply = alice.put(f"/api/objects/{lamp}/verbs/secret", {"source": "def secret():\n    pass\n"})
    assert (reply.status_code, reply.json()) == (
        409,
        {"error": f"secret is a property of this object already, and {both}"},
    )
    assert "secret" not in [v["name"] for v in alice.get(f"/api/objects/{lamp}").json()["verbs"]]
    # Alice can override inherited 'rc' properties on her lamp, while non-'c' wizard properties stay locked.
    assert alice.put(f"/api/objects/{lamp}/props/name", {"value": "lamp"}).status_code == 200
    assert alice.put(f"/api/objects/{lamp}/props/location", {"value": None}).status_code == 403
    # Deleting a local override reveals the inherited property value again.
    alice.put(f"/api/objects/{lamp}/props/take_msg", {"value": "You lift {thing}."})
    assert alice.delete(f"/api/objects/{lamp}/props/take_msg").status_code == 204
    assert alice.get(f"/api/objects/{lamp}/props/take_msg").json()["value"] == "You take {thing}."
    assert alice.delete(f"/api/objects/{lamp}/props/take_msg").status_code == 400


def test_a_declared_property_is_written_with_a_value_of_its_type_or_refused_with_why(site, alice, bob):
    box = site.thing(alice.player, "a wooden box")
    site.world(lambda server: server.db.set_parent(box, server.db.get_value(SYS, "container")["__obj__"]))
    path = f"/api/objects/{box}/props/opened"
    assert alice.get(path).json()["declared"]["type"] == "bool"
    reply = alice.put(path, {"value": "yes"})
    assert (reply.status_code, reply.json()) == (400, {"error": "'opened' takes true or false, not a str"})
    assert alice.put(path, {"value": True}).json()["value"] is True
    # Object-typed properties accept '#N' strings and store them as object references.
    alice.put(
        f"/api/objects/{box}/props/declarations",
        {"value": {"maker": {"type": "obj", "description": "Who made it."}}},
    )
    alice.post(f"/api/objects/{box}/props", {"name": "maker", "value": None, "perms": "rc"})
    reply = alice.put(f"/api/objects/{box}/props/maker", {"value": f"#{bob.player}"})
    assert reply.json()["value"] == objref(bob.player)
    assert alice.put(f"/api/objects/{box}/props/maker", {"value": "#9999"}).status_code == 400
    bad = alice.put(f"/api/objects/{box}/props/declarations", {"value": {"maker": {"type": "person"}}})
    assert bad.status_code == 400 and "with a type, one of" in bad.json()["error"]


# -- command completions and /api/commands -------------------------------------------------------

POLISH = 'def rub():\n    """Rub the lamp, to see what comes of it.\n\n    And more besides."""\n    pass\n'


def _door(site, room: int) -> int:
    """Create a wizard-owned locked door leading out of ``room`` and return its ID."""

    def make(server) -> int:
        db = server.db
        oid = db.create(db.get_value(SYS, "locked_door")["__obj__"], owner=WIZARD)
        db.set_value(oid, "name", "an oak door")
        db.set_value(room, "exits", [*db.get_value(room, "exits"), objref(oid)])
        server.created(oid)
        return oid

    return site.world(make)


def test_commands_lists_what_the_player_may_type_where_they_are(site, alice):
    start = site.sys("start_room")
    lamp = site.thing(alice.player, "brass lamp")  # carried
    rock = site.thing(alice.player, "grey rock")  # owned by Alice so @lock is available
    site.put(rock, start)  # in the room
    poses = site.sys("pose_feature")
    featured = alice.put(f"/api/objects/{alice.player}/props/features", {"value": [objref(poses)]})
    assert featured.status_code == 200
    door = _door(site, start)
    # Carried items expose only <this> patterns; bare patterns require adding the object as a feature.
    rub = {"source": POLISH, "commands": ["rub <this>", "polish"]}
    assert alice.put(f"/api/objects/{lamp}/verbs/rub", rub).status_code == 200
    reply = alice.get("/api/commands")
    assert reply.status_code == 200
    body = reply.json()
    assert set(body) == {"commands", "builtins", "things", "possessives", "players"}
    listed = [(c["pattern"], c["object"]["id"], c["scope"]) for c in body["commands"]]
    by = {(c["pattern"], c["object"]["id"]): c for c in body["commands"]}

    # Each entry includes the defining object, scope, slot types, and docstring summary.
    assert by[("rub <this>", lamp)] == {
        "pattern": "rub <this>",
        "object": ref(lamp, "brass lamp"),
        "scope": "held",
        "description": "Rub the lamp, to see what comes of it.",
        "slots": {},  # slot types excluding <this>
    }
    assert ("polish", lamp) not in by
    examine = by[("@exam*ine <thing>", alice.player)]  # preserves abbreviation marker '*'
    assert (examine["object"], examine["scope"]) == (ref(alice.player, "Alice"), "player")
    assert examine["description"] == "Show what something is, whose it is and where."
    # @go, @join, and bookmarked room completions are included in /api/commands.
    going = by[("@go <place>", alice.player)]
    assert (going["scope"], going["description"]) == ("player", "Go to a room by its number or its name.")
    assert by[("@join <person>", alice.player)]["description"] == "Go to the room someone is in."
    # Slot types come from verb parameter annotations (e.g. 'person' for 'say to <person>').
    assert by[("say to <person> <text...>", start)]["slots"] == {"person": "person", "text": "text"}
    assert by[("take <things>", alice.player)]["slots"] == {"things": "things"}
    assert by[("@go <place>", alice.player)]["slots"] == {"place": "text"}
    assert by[("@commands <line>", SYS)]["slots"] == {"line": "text"}
    for pattern in ("@addroom", "@addroom <place>", "@rmroom <place>", "@rooms"):
        assert by[(pattern, alice.player)]["scope"] == "player", pattern
    assert by[("@rooms", alice.player)]["description"] == "List the rooms that @go can take you to by name."
    assert by[("@exits", start)]["scope"] == "room"  # room command
    assert by[("@lock <this> with <key>", rock)]["scope"] == "room"  # item in the room
    assert by[("@lock <this> with <key>", lamp)]["scope"] == "held"
    assert {by[("wave", poses)]["scope"], by[("hug <person>", poses)]["scope"]} == {"feature"}
    assert by[("lock <this>", door)]["scope"] == "exit"  # room exit
    assert by[("unlock <this> with <thing>", door)]["description"] != ""
    assert listed[-1] == ("@commands <line>", SYS, "sys")
    assert body["commands"][-1]["description"] == "Show what a line would run, and why."
    # Scopes appear in dispatch order: player, held, set, feature, room, exit, then sys.
    order = ["player", "held", "set", "feature", "room", "exit", "sys"]
    scopes = [scope for _, _, scope in listed]
    assert scopes == sorted(scopes, key=order.index)
    assert len(listed) == len(set(listed))
    # Out-of-reach features omit <this> patterns.
    assert not any(scope == "feature" and "<this>" in p for p, _, scope in listed)
    # Command listings from /api/commands match what help displays across player, sets, room, and objects.
    with alice.connected():
        alice.type("help")
        said = "\n".join(alice.heard())
        topics = said.split("More commands: ")[1].split(".\n")[0].split(", ")
        assert topics == ["help building", "help programming"]
        for topic in topics:
            alice.type(topic)
            said += "\n" + "\n".join(alice.heard())
    words = {word for line in said.split("\n") for word in line.strip().split(", ")}
    names = {alice.player: "me", start: "here"}
    shared = {p for v in THING.verbs if f"thing:{v.name}" not in RESTRICTED for p in v.commands}
    assert shared == set() and "Things:" not in said and "take brass lamp" not in said
    assert "take" in words and "take <things>" not in said
    for c in ("take <things>", "get <things>", "drop <things>", "give <things> to <person>"):
        assert by[(c, alice.player)]["scope"] == "player", c
    for c in body["commands"][:-1]:  # exclude server-only commands
        if c["scope"] == "player":
            assert c["pattern"].split()[0].replace("*", "") in words, c["pattern"]
            continue
        name = names.get(c["object"]["id"], c["object"]["name"])
        typed = " ".join(name if w == "<this>" else w for w in c["pattern"].split())
        assert typed in said, typed

    # /api/commands includes prelude builtins (functions and exceptions in order) with signatures and
    # docstring summaries for editor autocomplete.
    builtins = body["builtins"]
    names = [b["name"] for b in builtins]
    stubs = [
        node.name
        for node in ast.parse(BUILTIN_STUBS).body
        if isinstance(node, ast.FunctionDef) or (isinstance(node, ast.ClassDef) and node.bases)
    ]
    assert names == list(dict.fromkeys(stubs))  # matches BUILTIN_STUBS order
    assert {"ask", "notify", "move", "chparent", "PermissionError"} <= set(names)
    assert not {"Event", "Re", "Text", "player", "me", "here"} & set(names) and len(names) == len(set(names))
    for builtin in builtins:
        assert set(builtin) == {"name", "signature", "doc"}, builtin
        assert all(isinstance(builtin[key], str) and builtin[key] for key in builtin), builtin
        assert "\n" not in builtin["doc"] and "`" not in builtin["doc"], builtin
        assert not builtin["signature"].startswith(("def ", "async ")) and not builtin["signature"].endswith(
            ":"
        )
    by_name = {b["name"]: b for b in builtins}
    assert by_name["name_of"] == {
        "name": "name_of",
        "signature": "name_of(obj: Obj) -> str",
        "doc": (
            "Returns what the object's get_display_name returns, or its name if that verb raises an error "
            "or doesn't return a string."
        ),
    }
    assert by_name["Failure"]["signature"] == "class Failure(SystemExit)"
    assert by_name["fail"]["doc"] == "Stops the command here and tells the player why."


def test_commands_lists_the_things_a_command_could_name_as_the_resolver_sees_them(site, alice, bob):
    start = site.sys("start_room")
    lamp = site.thing(alice.player, "brass lamp")  # carried
    rock = site.thing(WIZARD, "grey rock")
    site.put(rock, start)
    door = _door(site, start)
    site.world(lambda server: server.db.set_value(lamp, "aliases", ["lantern", "light", ""]))
    site.world(lambda server: server.db.set_value(door, "aliases", ["north", "n"]))
    reply = alice.get("/api/commands")
    assert reply.status_code == 200
    things = reply.json()["things"]
    here = site.world(lambda server: [r["__obj__"] for r in server.db.get_value(start, "contents")])
    assert here[:2] == [alice.player, bob.player] and here[-1] == rock
    others = [oid for oid in here if oid not in (alice.player, bob.player, rock)]
    assert [(t["id"], t["where"]) for t in things] == [
        (alice.player, "player"),
        (lamp, "held"),
        (start, "here"),
        (bob.player, "player"),
        *((oid, "here") for oid in others),
        (rock, "here"),
        (door, "exit"),
    ]
    by = {t["id"]: t for t in things}
    assert by[lamp] == {"id": lamp, "name": "brass lamp", "aliases": ["lantern", "light"], "where": "held"}
    assert by[door] == {"id": door, "name": "an oak door", "aliases": ["north", "n"], "where": "exit"}
    # Objects indicate whether they accept orders (Bob does; the lamp's obey hook refuses).
    assert by[bob.player] == {
        "id": bob.player,
        "name": "Bob",
        "aliases": [],
        "where": "player",
        "orders": True,
    }
    assert by[start]["name"] == "The First Room"

    # Verify every offered name and alias resolves to the expected object via commands.resolve().
    def named(text: str) -> list[int]:
        return site.world(lambda server: commands.find_things(server.db, alice.player, text))

    for t in things:
        for name in [t["name"], *t["aliases"]]:
            assert t["id"] in named(name), (t, name)

    # Once a player sees an object's dynamic display name, /api/commands offers that seen name (with raw
    # name as first alias) for that player only, without invoking get_display_name during listing.
    hued = (
        "def get_display_name():\n    this.asked = this.asked + 1\n"
        "    return 'a red rock' if player == Obj(%d) else this.name\n"
    )

    def hue(server) -> None:
        server.db.add_prop(rock, "asked", 0, owner=WIZARD)
        server.db.add_verb(rock, "get_display_name", hued % alice.player, owner=WIZARD)

    def asked() -> int:
        return site.world(lambda server: server.db.get_value(rock, "asked"))

    site.world(hue)
    by = {t["id"]: t for t in alice.get("/api/commands").json()["things"]}
    assert by[rock]["name"] == "grey rock" and asked() == 0
    with alice.connected():  # welcome look populates Alice's seen name for the rock
        assert asked() == 1
        by = {t["id"]: t for t in alice.get("/api/commands").json()["things"]}
        assert by[rock] == {"id": rock, "name": "a red rock", "aliases": ["grey rock"], "where": "here"}
        assert by[lamp]["name"] == "brass lamp"
        by = {t["id"]: t for t in bob.get("/api/commands").json()["things"]}
        assert by[rock] == {"id": rock, "name": "grey rock", "aliases": [], "where": "here"}
        assert asked() == 1  # /api/commands did not invoke get_display_name
        assert site.world(lambda server: server.run_command(alice.player, "look at red rock")).kind == "done"
    site.world(lambda server: server.db.remove_verb(rock, "get_display_name"))

    # Completions cap objects in reach at 200 in priority order.
    def crowd(server) -> None:
        db = server.db
        for i in range(250):
            oid = db.create(db.get_value(SYS, "thing")["__obj__"], owner=WIZARD)
            db.set_value(oid, "name", f"pebble {i}")
            db.set_value(oid, "location", objref(start))
            db.set_value(start, "contents", [*db.get_value(start, "contents"), objref(oid)])

    site.world(crowd)
    crowded = alice.get("/api/commands").json()["things"]
    assert len(crowded) == 200 and [t["id"] for t in crowded[: len(things) - 1]] == [
        t["id"] for t in things[:-1]
    ]
    assert door not in [t["id"] for t in crowded]  # exits come last and are cut off past 200


def test_commands_lists_last_what_each_other_person_here_carries_for_a_possessive(site, alice, bob):
    # Items carried by other players in the room appear at the end with carrier metadata for possessive
    # completions (e.g. "Bob's hat"), never including the viewer's own items.
    hat = site.thing(bob.player, "red hat")
    lamp = site.thing(alice.player, "brass lamp")
    things = alice.get("/api/commands").json()["things"]
    assert things[-1] == {"id": hat, "name": "red hat", "aliases": [], "where": "carried", "in": bob.player}
    assert [t["where"] for t in things].count("carried") == 1
    theirs = {t["id"]: t for t in bob.get("/api/commands").json()["things"]}
    assert theirs[hat]["where"] == "held" and "in" not in theirs[hat]
    assert theirs[lamp] == {
        "id": lamp,
        "name": "brass lamp",
        "aliases": [],
        "where": "carried",
        "in": alice.player,
    }
    # Verify possessive strings resolve to the carried items.
    found = site.world(lambda server: commands.resolve(server.db, alice.player, "look Bob's red hat"))
    assert found.winner is not None and found.winner.kwargs == {"thing": objref(hat)}


def test_commands_say_whom_his_her_and_their_name_for_the_player_and_for_nobody_else(site, alice, bob):
    # Possessive pronoun completions reflect each player's own recent pronoun referents in the current room.
    carol = Browser(site, "Carol")
    hat = site.thing(bob.player, "red hat")
    scarf = site.thing(carol.player, "blue scarf")

    def run(who: Browser, line: str) -> None:
        assert site.world(lambda server: server.run_command(who.player, line)).kind == "done", line

    def possessives(who: Browser) -> dict:
        reply = who.get("/api/commands")
        assert reply.status_code == 200
        return reply.json()["possessives"]

    run(bob, "@pronouns he")
    run(carol, "@pronouns she")
    assert possessives(alice) == {}
    run(alice, "look Bob")
    run(alice, "look Carol")
    assert possessives(alice) == {"his": bob.player, "her": carol.player}
    assert possessives(bob) == possessives(carol) == {}  # pronoun state is per player
    run(bob, "look Carol")
    assert possessives(bob) == {"her": carol.player} and possessives(alice)["her"] == carol.player
    # Possessive completions match items carried by the referenced player.
    things = {t["id"]: t for t in alice.get("/api/commands").json()["things"]}
    assert things[hat]["in"] == bob.player and things[scarf]["in"] == carol.player
    run(alice, "look his red hat")
    run(alice, "look her blue scarf")
    # Plural 'their' maps to a they/them player until plural/thing reference overwrites 'them'.
    run(carol, "@pronouns they")
    run(alice, "look Carol")
    assert possessives(alice) == {"his": bob.player, "her": carol.player, "their": carol.player}
    run(alice, "look his red hat")
    assert possessives(alice) == {"his": bob.player, "her": carol.player}
    # Players who leave the room are dropped from possessive pronoun completions.
    site.put(bob.player, site.room(WIZARD, "The Attic"))
    assert possessives(alice) == {"her": carol.player}


def test_commands_list_the_players_connected_whose_names_a_player_slot_takes(site, alice, bob):
    # Player-typed slots (like page <person>) advertise slot type 'player' and list only connected players.
    carol = Browser(site, "Carol")  # never connected
    body = alice.get("/api/commands").json()
    by = {c["pattern"]: c for c in body["commands"]}
    assert by["page <person> <text...>"]["slots"] == {"person": "player", "text": "text"}
    assert by["@gag <person>"]["slots"] == {"person": "player"}
    assert by["@join <person>"]["slots"] == {"person": "text"}  # text slot accepts prefixes too
    assert body["players"] == []
    with alice.connected(), bob.connected():
        listed = alice.get("/api/commands").json()["players"]
        assert listed == [{"id": alice.player, "name": "Alice"}, {"id": bob.player, "name": "Bob"}]
        assert carol.get("/api/commands").json()["players"] == listed  # identical online list for all
    assert alice.get("/api/commands").json()["players"] == []


def test_commands_has_no_docstring_of_a_verb_the_player_may_not_read(site, alice, wizard):
    start = site.sys("start_room")
    source = 'def secret():\n    """The wizard\'s secret."""\n    pass\n'
    saved = wizard.put(
        f"/api/objects/{start}/verbs/secret", {"source": source, "commands": ["@secret"], "perms": "x"}
    )
    assert saved.status_code == 200
    mine = {c["pattern"]: c for c in alice.get("/api/commands").json()["commands"]}
    assert mine["@secret"] == {
        "pattern": "@secret",
        "object": ref(start, "The First Room"),
        "scope": "room",
        "description": "",
        "slots": {},
    }
    site.put(WIZARD, start)
    theirs = {c["pattern"]: c for c in wizard.get("/api/commands").json()["commands"]}
    assert theirs["@secret"]["description"] == "The wizard's secret."


def test_commands_follow_the_player_from_room_to_room(site, alice):
    start = site.sys("start_room")
    attic = site.room(WIZARD, "The Attic")
    source = 'def creak():\n    """Make the boards creak."""\n    pass\n'
    site.world(
        lambda server: server.db.add_verb(
            attic, "creak", source, owner=WIZARD, perms="rx", commands=["creak"]
        )
    )

    def patterns() -> dict[str, int]:
        return {c["pattern"]: c["object"]["id"] for c in alice.get("/api/commands").json()["commands"]}

    assert "creak" not in patterns() and patterns()["@exits"] == start
    site.put(alice.player, attic)
    assert patterns()["creak"] == attic and patterns()["@exits"] == attic


def test_commands_leave_out_what_the_player_can_t_use_as_help_does(site, alice, wizard):
    # /api/commands filters out commands restricted by grant or ownership (from RESTRICTED).
    start = site.sys("start_room")
    site.world(lambda server: server.db.set_value(alice.player, "grants", []))
    site.put(WIZARD, start)

    def patterns(who) -> set[str]:
        return {c["pattern"] for c in who.get("/api/commands").json()["commands"]}

    wizards = {"@chown <thing> to <person>", "@wizard <person>", "@boot <person>", "@verb <what...>"}
    wizards |= {"@quota <person> is <n>", "@lock <this>"}
    plain = patterns(alice)
    assert "@quota <person>" in plain and "@exits" in plain and not plain & wizards
    assert wizards <= patterns(wizard)
    mine = site.room(alice.player, "Alice's Den")
    site.put(alice.player, mine)
    assert "@lock <this>" in patterns(alice)  # Alice owns this room


# -- runtime error delivery to the console -----------------------------------------------------


def test_a_property_value_is_held_to_the_worlds_size(site, alice):
    lamp = site.thing(alice.player, "brass lamp")
    reply = alice.put(f"/api/objects/{lamp}/props/description", {"value": "x" * 70_000})
    assert reply.status_code == 400
    assert reply.json()["error"].startswith(f"that value is too large for #{lamp}.description")
    reply = alice.post(f"/api/objects/{lamp}/props", {"name": "wick", "value": ["y" * 1000] * 70})
    assert reply.status_code == 400
    assert alice.put(f"/api/objects/{lamp}/props/description", {"value": "x" * 60_000}).status_code == 200


def test_a_traceback_event_names_the_object_verb_and_line_it_came_from(site, alice, bob):
    lamp = site.thing(alice.player, "brass lamp")
    site.put(lamp, site.sys("start_room"))
    source = "def rub():\n    x = 1\n    player.tell(this.glow)\n"
    [d] = alice.put(f"/api/objects/{lamp}/verbs/rub", {"source": source, "commands": ["rub <this>"]}).json()[
        "diagnostics"
    ]
    assert (d["code"], d["line"]) == ("unresolved-attribute", 3)  # reported by type checker
    origin = {"object": lamp, "verb": "rub", "line": 3}
    error = f"AttributeError: #{lamp} has no property 'glow'"
    with alice.connected(), bob.connected():
        assert alice.event()["text"] == "Bob has connected."  # Bob's came_online broadcast
        alice.type("rub lamp")
        event = alice.event()
        assert {k: event[k] for k in ("type", "object", "verb", "line")} == {"type": "error", **origin}
        lines = event["text"].split("\n")
        assert lines[0] == "Traceback (most recent call last):" and lines[-1] == error
        assert f'  File "#{lamp}.rub", line 3, in rub' in lines
        # When Bob triggers Alice's failing verb, Bob gets the summary and Alice gets the traceback.
        bob.type("rub lamp")
        assert bob.event() == {"type": "error", "text": error, **origin}
        assert alice.event() == event


def test_edits_are_in_the_store_as_soon_as_they_are_made(site, alice):
    lamp = site.thing(alice.player, "brass lamp")
    alice.put(f"/api/objects/{lamp}/verbs/rub", {"source": RUB_FIXED})
    alice.post(f"/api/objects/{lamp}/props", {"name": "fuel", "value": 3})
    with Store(site.path) as other:  # verify persisted state
        db = other.load()
        assert db.objects[lamp]["verbs"]["rub"]["code"] == RUB_FIXED
        assert db.get_value(lamp, "fuel") == 3
        assert [h["author"] for h in other.verb_history(lamp, "rub")] == [alice.player]


# -- verb scheduling API ----------------------------------------------------------------------

TICK = "def tick():\n    pass\n"
NO_SCHEDULE = {"every": None, "cron": None, "enabled": False, "next_run": None}


def test_a_verb_is_scheduled_from_the_editor_as_schedule_would_schedule_it(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "brass lamp")
    alice.put(f"/api/objects/{lamp}/verbs/tick", {"source": TICK})
    route = f"/api/objects/{lamp}/verbs/tick/schedule"
    assert alice.get(route).json() == NO_SCHEDULE  # unscheduled verb
    reply = alice.put(route, {"every": 60})
    assert reply.status_code == 200
    view = reply.json()
    assert {k: view[k] for k in ("every", "cron", "enabled")} == {"every": 60, "cron": None, "enabled": True}
    assert view["next_run"] > 0 and alice.get(route).json() == view
    [task] = alice.get("/api/tasks").json()
    assert (task["id"], task["every"]) == (f"schedule-{lamp}-tick", 60)
    reply = alice.put(route, {"cron": "*/5 * * * *"})  # replaces previous schedule
    assert {k: reply.json()[k] for k in ("every", "cron", "enabled")} == {
        "every": None,
        "cron": "*/5 * * * *",
        "enabled": True,
    }
    # Schedule validation enforces interval/cron constraints and rejects invalid payloads.
    for body, status in [
        ({"every": 1}, 400),  # minimum interval is 10 seconds
        ({"cron": "every so often"}, 400),
        ({"every": 60, "cron": "* * * * *"}, 400),
        ({"every": "60"}, 400),
        ({"every": True}, 400),
        ({"at": 5}, 400),
    ]:
        assert alice.put(route, body).status_code == status, body
    assert bob.get(route).status_code == 403  # Bob owns neither verb nor schedule
    assert bob.put(route, {"every": 60}).status_code == 403
    assert bob.delete(route).status_code == 403
    assert wizard.get(route).json()["cron"] == "*/5 * * * *"
    assert alice.get(f"/api/objects/{lamp}/verbs/nothing/schedule").status_code == 404
    # Disabled schedules report next_run=None.
    site.world(lambda server: server.schedules[(lamp, "tick")].update(enabled=False))
    assert alice.get(route).json() == {
        "every": None,
        "cron": "*/5 * * * *",
        "enabled": False,
        "next_run": None,
    }
    assert alice.delete(route).status_code == 204
    assert alice.get(route).json() == NO_SCHEDULE and alice.get("/api/tasks").json() == []
    assert alice.delete(route).status_code == 204  # idempotent when unscheduled
    with Store(site.path) as other:  # deleted from SQLite
        assert other.all_schedules() == []


def test_a_verb_a_thing_inherits_is_scheduled_on_it_from_the_editor_by_whoever_controls_it(site, alice, bob):
    # Bob can schedule an inherited 'x' verb on his child lamp, not on Alice's prototype or without 'x'.
    generic = site.thing(alice.player, "generic lamp")
    alice.put(f"/api/objects/{generic}/verbs/tick", {"source": TICK})
    lamp = site.world(lambda server: server.db.create(generic, owner=bob.player))
    route, hers = f"/api/objects/{lamp}/verbs/tick/schedule", f"/api/objects/{generic}/verbs/tick/schedule"
    assert bob.get(route).json() == NO_SCHEDULE
    reply = bob.put(route, {"every": 60})
    assert reply.status_code == 200 and reply.json()["every"] == 60
    [task] = bob.get("/api/tasks").json()
    assert (task["id"], task["owner"]["id"], task["object"]["id"]) == (
        f"schedule-{lamp}-tick",
        bob.player,
        lamp,
    )
    assert alice.get(route).json()["every"] == 60 and alice.get("/api/tasks").json() == []  # Bob's task
    assert alice.get(hers).json() == NO_SCHEDULE  # prototype itself stays unscheduled
    for refused in (bob.get(hers), bob.put(hers, {"every": 60}), bob.delete(hers)):
        assert refused.status_code == 403
    assert bob.delete(route).status_code == 204
    assert bob.get(route).json() == NO_SCHEDULE and bob.get("/api/tasks").json() == []
    assert alice.patch(f"/api/objects/{generic}/verbs/tick", {"perms": "r"}).status_code == 200
    for refused in (bob.get(route), bob.put(route, {"every": 60}), bob.delete(route)):
        assert refused.status_code == 403


def test_an_owner_may_schedule_as_many_verbs_from_the_editor_as_schedule_allows(site, alice):
    lamp = site.thing(alice.player, "brass lamp")
    for n in range(11):
        alice.put(f"/api/objects/{lamp}/verbs/tick{n}", {"source": TICK.replace("tick", f"tick{n}")})
    for n in range(10):
        assert alice.put(f"/api/objects/{lamp}/verbs/tick{n}/schedule", {"every": 60}).status_code == 200
    reply = alice.put(f"/api/objects/{lamp}/verbs/tick10/schedule", {"every": 60})
    assert (reply.status_code, reply.json()) == (
        429,
        {"error": f"#{alice.player} already has 10 schedules, the most allowed"},
    )


# -- admin API ----------------------------------------------------------------------------------

ADMIN_ROUTES = [
    ("GET", "/api/admin/players", None),
    ("PUT", "/api/admin/players/3", {"quota": {"objects": 5}}),
    ("GET", "/api/admin/settings", None),
    ("PUT", "/api/admin/settings", {"signup": False}),
    ("GET", "/api/admin/players/3/export", None),
    ("DELETE", "/api/admin/players/3", {"objects": "keep"}),
    ("POST", "/api/admin/players/3/boot", None),
    ("GET", "/api/admin/reports", None),
    ("POST", "/api/admin/reports/1/resolve", None),
    ("DELETE", "/api/admin/reports/1", None),
]


SETTINGS = {
    "default_quota": 100,
    "default_schedules": 10,  # fallback default when unset
    "signup": True,
    "default_grants": ["programmer"],
    "new_player_prototype": None,  # defaults to sys.player
    "new_player_features": [],
    "public_url": None,
    "world_name": "Moot",  # default world name
    "terms": "",  # empty until configured
    "min_age": 0,  # no minimum age
    "motd": "",  # no message of the day
    "password_min_length": 10,  # default min password length
    "password_classes": 0,  # no character class requirement
    "core_locked": True,  # core starts locked
    "core_changes": [],  # no lock toggles recorded yet
}


def test_the_admin_routes_are_an_admins_alone(site, alice, wizard):
    client = TestClient(site.app)
    for method, path, body in ADMIN_ROUTES:
        assert client.request(method, path, json=body).status_code == 401, (method, path)
        reply = alice.client.request(method, path, json=body)
        assert (reply.status_code, reply.json()) == (403, {"error": ONLY_ADMINS}), path
    assert site.world(lambda server: server.db.get_value(alice.player, "quota_objects")) is None
    assert wizard.get("/api/admin/settings").json()["signup"] is True  # rejected request made no change
    assert wizard.get("/api/admin/players").status_code == 200


def test_a_wizard_lists_the_players_and_gives_one_a_quota(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "brass lamp")
    rows = {row["login"]: row for row in wizard.get("/api/admin/players").json()}
    assert list(rows) == ["Merlin", "Alice", "Bob"]  # ordered oldest first
    row = rows["Alice"]
    assert row == {
        "id": alice.player,
        "name": "Alice",
        "login": "Alice",
        "created_at": row["created_at"],
        "last_seen": None,  # never connected
        "wizard": False,
        "grants": ["programmer"],
        "objects": site.world(lambda server: server.quota(alice.player)["objects"]["used"]),
        "schedules": 0,  # zero schedules
        "quota": {"objects": None, "schedules": None},  # inherits world defaults
        "identity": None,  # password account (no OIDC identity)
        "disabled": False,
        "disabled_reason": None,
        "status": "offline",  # not connected
        "former_names": [],  # no previous names
    }
    assert isinstance(row["created_at"], float)
    assert (rows["Merlin"]["id"], rows["Merlin"]["wizard"], rows["Merlin"]["grants"]) == (
        WIZARD,
        True,
        ["wizard"],
    )
    with alice.connected():
        pass
    seen = {r["login"]: r for r in wizard.get("/api/admin/players").json()}["Alice"]["last_seen"]
    assert seen >= row["created_at"]
    # Per-player quota overrides the default; setting null restores the world default.
    reply = wizard.put(f"/api/admin/players/{alice.player}", {"quota": {"objects": 1}})
    assert reply.status_code == 200
    assert reply.json() == {**row, "last_seen": seen, "quota": {"objects": 1, "schedules": None}}
    assert alice.get("/api/me").json()["quota"]["objects"]["limit"] == 1
    assert bob.get("/api/me").json()["quota"]["objects"]["limit"] == 100
    assert alice.post("/api/objects", {"parent": site.sys("thing"), "name": "a rock"}).status_code == 429
    with Store(site.path) as other:  # persisted in SQLite
        record = other.load().objects[alice.player]["props"]["quota_objects"]
        assert (record["value"], record["owner"], record["perms"]) == (1, WIZARD, "r")
    assert wizard.put(f"/api/admin/players/{alice.player}", {"quota": {"objects": None}}).status_code == 200
    assert alice.get("/api/me").json()["quota"]["objects"]["limit"] == 100
    for body in ({"quota": {"objects": -1}}, {"quota": {"objects": "5"}}, {"quota": 5}, {"objects": 5}, {}):
        assert wizard.put(f"/api/admin/players/{alice.player}", body).status_code == 400, body
    assert wizard.put(f"/api/admin/players/{lamp}", {"quota": {"objects": 5}}).status_code == 404
    assert wizard.put("/api/admin/players/999", {"quota": {"objects": 5}}).status_code == 404


def test_the_players_listing_says_how_many_schedules_each_has_as_their_quota_counts_them(
    site, alice, bob, wizard
):
    lamp = site.thing(alice.player, "brass lamp")
    for n in range(2):
        alice.put(f"/api/objects/{lamp}/verbs/tick{n}", {"source": TICK.replace("tick", f"tick{n}")})
        assert alice.put(f"/api/objects/{lamp}/verbs/tick{n}/schedule", {"every": 60}).status_code == 200
    site.world(lambda server: server.schedules[(lamp, "tick1")].update(enabled=False))  # paused still counts
    rows = {r["login"]: r for r in wizard.get("/api/admin/players").json()}
    assert (rows["Alice"]["schedules"], rows["Bob"]["schedules"], rows["Merlin"]["schedules"]) == (2, 0, 0)
    used = site.world(lambda server: server.quota(alice.player)["schedules"]["used"])
    assert rows["Alice"]["schedules"] == used == 2
    assert alice.delete(f"/api/objects/{lamp}/verbs/tick0/schedule").status_code == 204
    assert {r["login"]: r for r in wizard.get("/api/admin/players").json()}["Alice"]["schedules"] == 1


def test_an_admin_gives_a_player_a_quota_of_schedules_and_the_world_a_default(site, alice, bob, wizard):
    path = f"/api/admin/players/{alice.player}"
    me = alice.get("/api/me").json()["quota"]["schedules"]
    assert me == {"used": 0, "limit": 10}  # falls back to Quotas.max_schedules
    reply = wizard.put(path, {"quota": {"schedules": 2}})
    assert (reply.status_code, reply.json()["quota"]) == (200, {"objects": None, "schedules": 2})
    assert alice.get("/api/me").json()["quota"]["schedules"]["limit"] == 2
    reply = wizard.put(path, {"quota": {"objects": 4, "schedules": 3}})  # update both quotas together
    assert reply.json()["quota"] == {"objects": 4, "schedules": 3}
    reply = wizard.put(path, {"quota": {"objects": None}})  # partial update preserves the other
    assert reply.json()["quota"] == {"objects": None, "schedules": 3}
    with Store(site.path) as other:  # persisted in SQLite
        record = other.load().objects[alice.player]["props"]["quota_schedules"]
        assert (record["value"], record["owner"], record["perms"]) == (3, WIZARD, "r")
    for body in (
        {"quota": {"schedules": -1}},
        {"quota": {"schedules": 1.5}},
        {"quota": {"schedules": True}},
        {"quota": {"tasks": 5}},
        {"quota": {}},
        {"quota": {"objects": 1, "schedules": "3"}},  # atomic: rejects entire payload on error
    ):
        reply = wizard.put(path, body)
        assert reply.status_code == 400, body
    assert wizard.put(path, {"quota": {"schedules": 1.5}}).json() == {
        "error": "A quota is a whole number of schedules, from 0 to 1000000, or null."
    }
    assert {r["login"]: r for r in wizard.get("/api/admin/players").json()}["Alice"]["quota"] == {
        "objects": None,
        "schedules": 3,
    }
    # World default quotas apply to players without explicit overrides.
    reply = wizard.put("/api/admin/settings", {"default_schedules": 1})
    assert reply.json()["default_schedules"] == 1
    assert bob.get("/api/me").json()["quota"]["schedules"]["limit"] == 1
    assert alice.get("/api/me").json()["quota"]["schedules"]["limit"] == 3
    with Store(site.path) as other:
        assert other.load().meta["default_schedules"] == 1
    for value in (-1, True, "2", 10**7, None):
        reply = wizard.put("/api/admin/settings", {"default_schedules": value, "default_quota": 7})
        assert reply.status_code == 400, value
    settings = wizard.get("/api/admin/settings").json()
    assert (settings["default_schedules"], settings["default_quota"]) == (1, 100)  # unchanged on error
    assert wizard.put(path, {"quota": {"schedules": None}}).json()["quota"]["schedules"] is None
    assert alice.get("/api/me").json()["quota"]["schedules"]["limit"] == 1


def test_a_wizard_changes_the_default_quota_and_closes_and_opens_signup_as_the_world_runs(site, wizard):
    assert wizard.get("/api/admin/settings").json() == {**SETTINGS, "default_quota": 100, "signup": True}
    reply = wizard.put("/api/admin/settings", {"signup": False})
    assert reply.json() == {**SETTINGS, "default_quota": 100, "signup": False}
    with Store(site.path) as other:  # persisted in world metadata
        assert other.load().meta["signup"] is False
    stranger = TestClient(site.app)
    refused = stranger.post("/api/signup", json={"login": "Carol", "password": PASSWORD})
    assert (refused.status_code, refused.json()["error"]) == (403, SIGNUP_CLOSED)
    reply = wizard.put("/api/admin/settings", {"signup": True, "default_quota": 0})
    assert reply.json() == {**SETTINGS, "default_quota": 0, "signup": True}
    carol = Browser(site, "Carol")  # signup re-enabled
    assert carol.get("/api/me").json()["quota"]["objects"]["limit"] == 0
    with Store(site.path) as other:  # persisted in world metadata
        assert other.load().meta["default_quota"] == 0
    for body in ({"default_quota": -1}, {"default_quota": True}, {"signup": "yes"}, {"colour": 1}, {}):
        assert wizard.put("/api/admin/settings", body).status_code == 400, body
    assert wizard.get("/api/admin/settings").json() == {**SETTINGS, "default_quota": 0, "signup": True}


def test_auth_says_which_moot_this_is_from_the_environment_or_the_package(site, monkeypatch):
    anyone = TestClient(site.app)  # unauthenticated client
    monkeypatch.delenv("MOOT_VERSION", raising=False)
    assert anyone.get("/api/auth").json()["version"] == moot.__version__
    monkeypatch.setenv("MOOT_VERSION", "v0.1.4")  # container build sets MOOT_VERSION from git tag
    assert anyone.get("/api/auth").json()["version"] == "v0.1.4"
    monkeypatch.setenv("MOOT_VERSION", "")  # empty env falls back to package version
    assert anyone.get("/api/auth").json()["version"] == moot.__version__


def test_the_image_takes_its_version_from_the_tag_it_is_built_from():
    # Dockerfile passes MOOT_VERSION from build ARG into ENV for GET /api/auth.
    root = REPO_ROOT
    lines = [line.strip() for line in (root / "Dockerfile").read_text().splitlines()]
    final = lines[max(i for i, line in enumerate(lines) if line.startswith("FROM ")) :]  # final build stage
    assert "ARG MOOT_VERSION=dev" in final
    arg = final.index("ARG MOOT_VERSION=dev")
    assert any(line.rstrip(" \\") == "MOOT_VERSION=$MOOT_VERSION" for line in final[arg:])
    workflow = (root / ".github" / "workflows" / "release.yml").read_text()
    assert "build-args: |\n            MOOT_VERSION=${{ steps.tag.outputs.tag }}\n" in workflow


def test_a_wizard_names_the_world(site, wizard, alice):
    reply = wizard.put("/api/admin/settings", {"world_name": "  Moot   for\tFriends "})
    assert (reply.status_code, reply.json()["world_name"]) == (200, "Moot for Friends")
    with Store(site.path) as other:  # persisted in metadata
        assert other.load().meta["world_name"] == "Moot for Friends"
    assert TestClient(site.app).get("/api/auth").json()["world"] == "Moot for Friends"  # visible publicly
    for name in ("", "   ", "x" * 61, None, 7, ["Moot"], "Moot\x07"):
        reply = wizard.put("/api/admin/settings", {"world_name": name})
        assert reply.status_code == 400, name
        assert reply.json() == {"error": "A world's name is 1 to 60 characters, with no control characters."}
    assert wizard.put("/api/admin/settings", {"world_name": "x" * 60}).json()["world_name"] == "x" * 60
    assert alice.put("/api/admin/settings", {"world_name": "Mine"}).status_code == 403


def test_an_admin_sets_what_a_new_password_needs(site, wizard):
    reply = wizard.put("/api/admin/settings", {"password_min_length": 12, "password_classes": 3})
    assert reply.status_code == 200
    assert (reply.json()["password_min_length"], reply.json()["password_classes"]) == (12, 3)
    with Store(site.path) as other:  # persisted in metadata
        meta = other.load().meta
        assert (meta["password_min_length"], meta["password_classes"]) == (12, 3)
    anyone = TestClient(site.app)
    assert anyone.get("/api/auth").json()["password_rules"] == {"min_length": 12, "classes": 3}
    reply = anyone.post("/api/signup", json={"login": "Carol", "password": PASSWORD})
    rule = "At least 12 characters, with 3 of: lowercase, uppercase, digits, symbols."
    assert (reply.status_code, reply.json()) == (400, {"error": rule})
    assert anyone.post("/api/signup", json={"login": "Carol", "password": "Correct horse"}).status_code == 201
    for body, error in [
        ({"password_min_length": 7}, "from 8 to 128"),
        ({"password_min_length": 129}, "from 8 to 128"),
        ({"password_min_length": "12"}, "from 8 to 128"),
        ({"password_classes": 5}, "from 0 to 4"),
        ({"password_classes": True}, "from 0 to 4"),
        ({"password_classes": 2, "password_min_length": 3}, "from 8 to 128"),  # atomic validation
    ]:
        reply = wizard.put("/api/admin/settings", body)
        assert reply.status_code == 400 and error in reply.json()["error"], body
    settings = wizard.get("/api/admin/settings").json()
    assert (settings["password_min_length"], settings["password_classes"]) == (12, 3)
    reply = wizard.put("/api/admin/settings", {"password_min_length": 8, "password_classes": 0})
    assert (reply.json()["password_min_length"], reply.json()["password_classes"]) == (8, 0)
