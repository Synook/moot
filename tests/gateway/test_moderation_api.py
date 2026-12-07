"""End-to-end HTTP and WebSocket tests for account export/delete, disabling, booting, renames, and reports."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient
from website import PASSWORD, WIZARD, Browser, closing, running

from moot.gateway import Limits
from moot.gateway.admin import ONLY_ADMINS
from moot.runtime import objref
from moot.world import Store

GONE = "Your account is deleted."
OFF = "Your account is disabled."
RUB = "def rub():\n    player.tell('The lamp shines.')\n"


def delete(browser: Browser, path: str, body: dict | None = None):
    return browser.client.request("DELETE", path, json=body)


def grant(by: Browser, who: Browser, *grants: str) -> None:
    assert by.put(f"/api/admin/players/{who.player}", {"grants": list(grants)}).status_code == 200


def rows(by: Browser) -> dict[str, dict]:
    return {r["login"]: r for r in by.get("/api/admin/players").json()}


def log_in(site, login: str, password: str = PASSWORD):
    return TestClient(site.app).post("/api/login", json={"login": login, "password": password})


# -- account export -------------------------------------------------------------------


def test_a_player_downloads_all_their_account_holds(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "a brass lamp")
    site.thing(bob.player, "a rock")
    path = f"/api/objects/{lamp}/verbs/rub"
    assert alice.put(path, {"source": "def rub():\n    player.tell('Ow.')\n"}).status_code == 200
    reply = alice.get("/api/account/export")
    assert reply.status_code == 200 and reply.headers["content-type"].startswith("application/json")
    assert reply.headers["content-disposition"] == 'attachment; filename="moot-Alice.json"'
    assert reply.headers["cache-control"] == "no-store"
    data = reply.json()
    assert set(data) == {"account", "player", "objects"}
    account = data["account"]
    assert account == {
        "login": "Alice",
        "created_at": account["created_at"],
        "identity": None,
        "accepted_at": None,
        "passkeys": [],  # no passkeys registered
    }
    assert isinstance(account["created_at"], float)
    assert data["player"] == {"id": alice.player, "name": "Alice"}
    package = data["objects"]
    assert package["moot_package"] == 2 and package["name"] == "Alice's objects"
    assert [(e["name"], [v["name"] for v in e["verbs"]]) for e in package["objects"]] == [
        ("a brass lamp", ["rub"])
    ]
    # Admins can export any player's account data; non-admins cannot.
    reply = wizard.get(f"/api/admin/players/{bob.player}/export")
    assert reply.headers["content-disposition"] == 'attachment; filename="moot-Bob.json"'
    assert [e["name"] for e in reply.json()["objects"]["objects"]] == ["a rock"]
    assert reply.json()["player"] == {"id": bob.player, "name": "Bob"}
    assert wizard.get(f"/api/admin/players/{lamp}/export").status_code == 404  # non-player has no account
    assert alice.get(f"/api/admin/players/{bob.player}/export").json() == {"error": ONLY_ADMINS}
    assert TestClient(site.app).get("/api/account/export").status_code == 401


# -- self account deletion ------------------------------------------------------------


@pytest.fixture
def carol(site) -> Browser:
    return Browser(site, "Carol")


def test_deleting_ones_account_with_its_things(site, alice, bob, carol, wizard):
    start = site.sys("start_room")
    hut = site.room(bob.player, "Bob's Hut", home=True)
    den = site.room(alice.player, "Alice's Den")
    box = site.thing(alice.player, "a box")
    site.put(box, den)
    lamp = site.thing(alice.player, "a lamp")
    pebble, feather = site.thing(bob.player, "a pebble"), site.thing(carol.player, "a feather")
    site.put(pebble, alice.player)
    site.put(feather, alice.player)
    with alice.connected() as console:
        for body, status, error in [
            ({"objects": "delete", "password": PASSWORD}, 400, "Type Alice to confirm."),
            (
                {"confirm": "Bob", "objects": "delete", "password": PASSWORD},
                400,
                "Type Alice to confirm.",
            ),
            ({"confirm": "alice", "password": PASSWORD}, 400, None),
            ({"confirm": "alice", "objects": "burn", "password": PASSWORD}, 400, None),
            ({"confirm": "alice", "objects": "delete"}, 400, "Enter your password too."),
            (
                {"confirm": "alice", "objects": "delete", "password": "wrong"},
                403,
                "That password is wrong.",
            ),
            ({"confirm": "alice", "objects": "delete", "password": PASSWORD, "why": "x"}, 400, None),
        ]:
            reply = delete(alice, "/api/account", body)
            assert reply.status_code == status, body
            if error is not None:
                assert reply.json() == {"error": error}
        assert site.world(lambda server: server.db.valid(alice.player))
        reply = delete(
            alice, "/api/account", {"confirm": " ALICE ", "objects": "delete", "password": PASSWORD}
        )
        assert reply.status_code == 204
        events, code = closing(console)
        assert events[-1] == {"type": "system", "text": GONE} and code == 4000
    assert alice.get("/api/me").status_code == 401
    assert log_in(site, "alice").status_code == 401
    assert list(rows(wizard)) == ["Merlin", "Bob", "Carol"]

    def state(server):
        db = server.db
        return {
            "gone": [oid for oid in (alice.player, den, box, lamp) if db.valid(oid)],
            "pebble": db.get_value(pebble, "location"),
            "feather": db.get_value(feather, "location"),
            "in the hut": objref(pebble) in db.get_value(hut, "contents"),
        }

    assert site.world(state) == {
        "gone": [],
        "pebble": objref(hut),  # Bob's item returns to his home
        "feather": objref(start),  # Carol has no home; returns to start room
        "in the hut": True,
    }
    with Store(site.path) as other:  # verify persisted deletion in SQLite
        world = other.load()
        assert not any(world.valid(oid) for oid in (alice.player, den, box, lamp))
        assert world.get_value(pebble, "location") == objref(hut)
        assert other.account_by_login("alice") is None


def test_deleting_ones_account_keeping_its_things_leaves_a_toad_that_keeps_them(site, alice, bob, wizard):
    start = site.sys("start_room")
    den = site.room(alice.player, "Alice's Den")
    lamp = site.thing(alice.player, "a lamp")
    pebble = site.thing(bob.player, "a pebble")
    site.put(pebble, alice.player)
    body = {"source": RUB, "commands": ["rub <this>"]}
    assert alice.put(f"/api/objects/{lamp}/verbs/rub", body).status_code == 200
    reply = delete(alice, "/api/account", {"confirm": "Alice", "objects": "keep", "password": PASSWORD})
    assert reply.status_code == 204
    toad = alice.player

    def state(server):
        db = server.db
        return {
            "toad": (db.name(toad), db.obj(toad)["parent"], db.get_value(toad, "location")),
            "owners": (db.owner(den), db.owner(lamp), db.objects[lamp]["verbs"]["rub"]["owner"]),
            "lamp": db.get_value(lamp, "location"),
            "pebble": db.get_value(pebble, "location"),
        }

    assert site.world(state) == {
        "toad": ("Alice (former player)", site.sys("thing"), None),  # toaded player is a thing at None
        "owners": (toad, toad, toad),  # owned objects and verbs stay on the toad
        "lamp": objref(start),  # dropped in start room
        "pebble": objref(start),  # Bob has no home; dropped in start room
    }
    assert "Alice" not in rows(wizard) and log_in(site, "alice").status_code == 401
    assert wizard.get(f"/api/admin/players/{toad}/export").status_code == 404  # toad has no account
    # Kept objects and verbs owned by the former player still run.
    with bob.connected() as console:
        console.type("rub lamp")
        assert console.heard() == ["The lamp shines."]
    with Store(site.path) as other:
        world = other.load()
        assert world.owner(den) == toad and world.name(toad) == "Alice (former player)"
        assert other.account_by_login("alice") is None


def test_the_owner_of_sys_may_not_delete_their_own_account(site, wizard):
    reply = delete(wizard, "/api/account", {"confirm": "Merlin", "objects": "keep", "password": PASSWORD})
    assert reply.status_code == 409
    assert reply.json() == {"error": "Wizard owns the core and can't be deleted."}
    assert wizard.get("/api/me").status_code == 200


def test_deleting_ones_account_counts_as_an_attempt(tmp_path, pool):
    with running(tmp_path / "world.sqlite", pool, limits=Limits(attempts_per_minute=3)) as site:
        alice = Browser(site, "Alice")  # consumes one rate-limit attempt
        body = {"confirm": "Alice", "objects": "keep", "password": "wrong"}
        assert [delete(alice, "/api/account", body).status_code for _ in range(3)] == [403, 403, 429]
        assert alice.get("/api/me").status_code == 200


# -- admin player deletion --------------------------------------------------------------


def test_an_admin_deletes_players_and_a_wizard_anyone_but_whom_the_world_keeps(
    site, alice, bob, carol, wizard
):
    grant(wizard, alice, "admin", "programmer")
    grant(wizard, carol, "admin")
    rock = site.thing(bob.player, "a rock")
    with bob.connected() as console:
        reply = delete(alice, f"/api/admin/players/{bob.player}", {"objects": "keep"})
        assert reply.status_code == 200
        assert reply.json() == {
            "recycled": 0,
            "kept": 1,
            "returned": 0,
            "toad": {"id": bob.player, "name": "Bob (former player)"},  # rock stays owned by the toad
        }
        events, code = closing(console)
        assert events[-1] == {"type": "system", "text": GONE} and code == 4000
    assert bob.get("/api/me").status_code == 401
    assert "Bob" not in rows(wizard)  # removed from player list once account is deleted
    assert site.world(lambda server: server.db.owner(rock)) == bob.player
    for who, error in [
        (carol.player, "Carol is an admin. Only a wizard can delete them."),
        (WIZARD, "Wizard is a wizard. Only a wizard can delete them."),
        (alice.player, "Alice is an admin. Only a wizard can delete them."),
    ]:
        reply = delete(alice, f"/api/admin/players/{who}", {"objects": "keep"})
        assert (reply.status_code, reply.json()) == (403, {"error": error})
    reply = delete(wizard, f"/api/admin/players/{WIZARD}", {"objects": "keep"})
    assert (reply.status_code, reply.json()) == (409, {"error": "You can't delete yourself."})
    grant(wizard, carol, "wizard")  # second wizard still cannot delete SYS owner
    reply = delete(carol, f"/api/admin/players/{WIZARD}", {"objects": "keep"})
    assert reply.status_code == 409 and reply.json()["error"].endswith("owns the core and can't be deleted.")
    for body in ({}, {"objects": "burn"}, {"objects": "keep", "why": "x"}):
        assert delete(wizard, f"/api/admin/players/{alice.player}", body).status_code == 400, body
    assert delete(wizard, "/api/admin/players/99999", {"objects": "keep"}).status_code == 404
    reply = delete(wizard, f"/api/admin/players/{alice.player}", {"objects": "delete"})
    assert reply.json() == {"recycled": 0, "kept": 0, "returned": 0, "toad": None}
    assert site.world(lambda server: server.db.valid(alice.player)) is False  # player object also recycled
    assert list(rows(wizard)) == ["Merlin", "Carol"]


# -- disabling --------------------------------------------------------------------------


def test_disabling_an_account_ends_its_sessions_and_refuses_its_logins(site, alice, bob, wizard):
    with bob.connected() as console:
        reply = wizard.put(
            f"/api/admin/players/{bob.player}", {"disabled": True, "disabled_reason": " spam "}
        )
        assert reply.status_code == 200
        assert (reply.json()["disabled"], reply.json()["disabled_reason"]) == (True, "spam")
        events, code = closing(console)
        assert events[-1] == {"type": "system", "text": OFF} and code == 4000
    assert bob.get("/api/me").status_code == 401  # session invalidated
    reply = log_in(site, "bob")
    assert (reply.status_code, reply.json()) == (403, {"error": "This account is disabled."})
    assert log_in(site, "bob", "wrong password").status_code == 401  # does not leak disabled status
    row = rows(wizard)["Bob"]
    assert (row["disabled"], row["disabled_reason"]) == (True, "spam")
    # Disabling again without a reason preserves the existing disabled_reason.
    assert (
        wizard.put(f"/api/admin/players/{bob.player}", {"disabled": True}).json()["disabled_reason"] == "spam"
    )
    reply = wizard.put(f"/api/admin/players/{bob.player}", {"disabled": False})
    assert (reply.json()["disabled"], reply.json()["disabled_reason"]) == (False, None)
    assert log_in(site, "bob").status_code == 200
    reply = wizard.put(f"/api/admin/players/{bob.player}", {"disabled": True})
    assert (reply.json()["disabled"], reply.json()["disabled_reason"]) == (True, "")  # empty reason
    wizard.put(f"/api/admin/players/{bob.player}", {"disabled": False})
    for body in (
        {"disabled": "yes"},
        {"disabled_reason": "spam"},
        {"disabled": False, "disabled_reason": "spam"},
        {"disabled": True, "disabled_reason": "x" * 201},
        {"disabled": True, "disabled_reason": 5},
    ):
        assert wizard.put(f"/api/admin/players/{bob.player}", body).status_code == 400, body
    # Admins can disable non-admin players; wizards can disable anyone except themselves.
    grant(wizard, alice, "admin")
    assert alice.put(f"/api/admin/players/{bob.player}", {"disabled": True}).status_code == 200
    assert alice.put(f"/api/admin/players/{bob.player}", {"disabled": False}).status_code == 200
    reply = alice.put(f"/api/admin/players/{WIZARD}", {"disabled": True})
    assert (reply.status_code, reply.json()) == (
        403,
        {"error": "Wizard is a wizard. Only a wizard can disable them."},
    )
    reply = wizard.put(f"/api/admin/players/{WIZARD}", {"disabled": True})
    assert (reply.status_code, reply.json()) == (409, {"error": "You can't disable yourself."})
    # Multi-field admin player updates are atomic when any field is forbidden.
    reply = alice.put(f"/api/admin/players/{WIZARD}", {"quota": {"objects": 5}, "disabled": True})
    assert reply.status_code == 403 and rows(wizard)["Merlin"]["quota"] == {
        "objects": None,
        "schedules": None,
    }
    assert not rows(wizard)["Merlin"]["disabled"]


# -- booting ----------------------------------------------------------------------------


def test_booting_closes_the_players_connection_and_says_who_did_it(site, alice, bob, wizard):
    again = Browser(site, "alice", sign_up=False)  # second browser session for Alice
    with alice.connected():
        pass  # active socket moves to the second session
    with again.connected() as console:
        assert wizard.post(f"/api/admin/players/{alice.player}/boot", {}).status_code == 204
        events, code = closing(console)
        assert events[-1] == {"type": "system", "text": "Wizard disconnected you."} and code == 4002
    assert alice.get("/api/me").status_code == 200  # booting leaves HTTP sessions intact
    assert again.get("/api/me").status_code == 200
    with alice.connected():
        pass
    assert bob.post(f"/api/admin/players/{alice.player}/boot", {}).json() == {"error": ONLY_ADMINS}
    grant(wizard, bob, "admin")
    reply = bob.post(f"/api/admin/players/{WIZARD}/boot", {})
    assert (reply.status_code, reply.json()) == (
        403,
        {"error": "Wizard is a wizard. Only a wizard can boot them."},
    )
    assert wizard.post("/api/admin/players/99999/boot", {}).status_code == 404


# -- names ------------------------------------------------------------------------------


def test_a_rename_is_said_to_the_room_and_the_admins_see_the_names_a_player_had(site, alice, bob, wizard):
    # Renaming announces to the room and records former_names newest-first in the admin players list.
    assert rows(wizard)["Alice"]["former_names"] == []
    with bob.connected() as room, alice.connected() as console:
        room.heard()
        console.type("@name me as vexdecoy")
        assert console.heard() == ["You rename Alice to vexdecoy."]
        assert room.heard() == ["Alice is now called vexdecoy."]
        console.type("@name me as Bob_")
        assert console.heard() == ["Bob_ looks like Bob, another player. Choose another name."]
        assert room.heard() == []
        console.type("@name me as Ann")
        assert room.heard() == ["vexdecoy is now called Ann."]
    former = rows(wizard)["Alice"]["former_names"]
    assert [f["name"] for f in former] == ["vexdecoy", "Alice"]
    assert former[0]["until"] >= former[1]["until"]
    assert rows(wizard)["Bob"]["former_names"] == []


# -- reports ----------------------------------------------------------------------------


def test_a_report_reaches_the_admins_connected_at_once_and_waits_for_the_rest(site, alice, bob, wizard):
    with wizard.connected() as admin, bob.connected() as player, alice.connected() as reporter:
        reporter.type("@report Bob keeps shouting")
        assert reporter.heard() == [
            "Your report is recorded for the admins. An admin is connected and sees it now. Thank you."
        ]
        assert admin.heard() == ["New report from Alice: Bob keeps shouting"]
        assert player.heard() == ["Alice has connected."]  # connect line only; no report leak
        reporter.type("@report and again")
        assert reporter.heard() == ["You can report once a minute. Try again in 60 seconds."]
    assert wizard.get("/api/me").json()["open_reports"] == 1
    assert "open_reports" not in alice.get("/api/me").json()
    [report] = wizard.get("/api/admin/reports").json()
    assert report == {
        "id": report["id"],
        "reporter": {"id": alice.player, "name": "Alice", "login": "Alice"},
        "text": "Bob keeps shouting",
        "where": "The First Room",  # plain room name string
        "created_at": report["created_at"],
        "resolved": False,
        "resolved_at": None,
        "message": None,  # non-message report (inbox reports set this)
        "resolved_by": None,
        "note": "",
    }
    site.world(lambda server: setattr(server.store, "clock", lambda: report["created_at"] + 61))
    with bob.connected() as player:
        player.type("@report Alice reports everyone")
        waits = "No admin is connected now, so it waits for them."  # queued for admins to review
        assert player.heard() == [f"Your report is recorded for the admins. {waits} Thank you."]
    listed = wizard.get("/api/admin/reports").json()
    assert [r["text"] for r in listed] == ["Alice reports everyone", "Bob keeps shouting"]  # newest first
    assert wizard.get("/api/me").json()["open_reports"] == 2
    # Resolving accepts a single-line admin note of at most 500 characters.
    path = f"/api/admin/reports/{report['id']}/resolve"
    for body, error in [
        ({"note": "x" * 501}, "A note is 500 characters at most, not 501."),
        ({"note": 5}, "A note is text."),
        ({"why": "x"}, 'Send {"note"}, what you did, or nothing.'),
    ]:
        reply = wizard.post(path, body)
        assert (reply.status_code, reply.json()) == (400, {"error": error})
    assert wizard.post(path, {"note": "  Asked Bob\nto stop.  "}).status_code == 204
    resolved = wizard.get("/api/admin/reports").json()[-1]
    assert (resolved["resolved"], resolved["resolved_at"]) == (True, report["created_at"] + 61)
    assert resolved["resolved_by"] == {"id": WIZARD, "name": "Wizard"}
    assert resolved["note"] == "Asked Bob to stop."
    assert wizard.post(path, {"note": "Again."}).status_code == 204  # first resolution is idempotent
    assert wizard.get("/api/admin/reports").json()[-1]["note"] == "Asked Bob to stop."
    assert wizard.get("/api/me").json()["open_reports"] == 1
    # Resolving with an empty body succeeds with no note.
    assert wizard.client.post(f"/api/admin/reports/{listed[0]['id']}/resolve").status_code == 204
    latest = wizard.get("/api/admin/reports").json()[0]
    assert (latest["resolved_by"], latest["note"]) == ({"id": WIZARD, "name": "Wizard"}, "")
    assert wizard.get("/api/me").json()["open_reports"] == 0
    assert delete(wizard, f"/api/admin/reports/{listed[0]['id']}").status_code == 204
    assert [r["id"] for r in wizard.get("/api/admin/reports").json()] == [report["id"]]
    for method, path in [("POST", "/api/admin/reports/999/resolve"), ("DELETE", "/api/admin/reports/999")]:
        assert wizard.client.request(method, path).status_code == 404
    # Reports survive deletion of the reporter's account with reporter cleared.
    delete(alice, "/api/account", {"confirm": "Alice", "objects": "keep", "password": PASSWORD})
    assert wizard.get("/api/admin/reports").json()[0]["reporter"] is None


def counted(browser: Browser, quiet: float = 0.3) -> list[int]:
    """Drain pending ``reports`` WebSocket events from ``browser`` and return their open counts."""
    found = []
    while True:
        try:
            event = browser.event(quiet)
        except TimeoutError:
            return found
        if event["type"] == "reports":
            assert set(event) == {"type", "open"}, event
            found.append(event["open"])


def test_each_admin_connected_is_told_how_many_reports_wait_as_they_come_and_go(
    site, alice, bob, carol, wizard
):
    grant(wizard, carol, "admin")
    with wizard.connected() as merlin, carol.connected() as admin, bob.connected() as player:
        with alice.connected() as reporter:
            reporter.type("@report Bob keeps shouting")
            assert counted(merlin) == [1]
            assert counted(admin) == [1]
            assert counted(player) == counted(reporter) == []  # non-admins receive no report count events
        [report] = wizard.get("/api/admin/reports").json()
        assert wizard.post(f"/api/admin/reports/{report['id']}/resolve", {}).status_code == 204
        assert counted(merlin) == counted(admin) == [0]
        assert delete(carol, f"/api/admin/reports/{report['id']}").status_code == 204
        assert counted(merlin) == counted(admin) == [0]
        assert counted(player) == []
        assert delete(carol, f"/api/admin/reports/{report['id']}").status_code == 404  # missing report
        assert counted(merlin) == []


# -- console moderation commands ----------------------------------------------------------


def test_boot_disable_and_toad_at_the_console_close_their_connections(site, alice, bob, wizard):
    with wizard.connected() as admin:
        with alice.connected() as console:
            admin.type("@boot Alice")
            events, code = closing(console)
            assert events[-1] == {"type": "system", "text": "Wizard disconnected you."}
            assert code == 4002
        assert admin.heard() == ["You disconnect Alice."]
        admin.type("@boot Alice")
        assert admin.heard() == ["Alice is not connected."]
        with alice.connected() as console:
            admin.type("@disable Alice for spamming the room")
            events, code = closing(console)
            assert events[-1] == {"type": "system", "text": OFF} and code == 4000
        assert admin.heard() == [
            "You disable the account of Alice for spamming the room. "
            "They can't log in until you @enable Alice."
        ]
        assert rows(wizard)["Alice"]["disabled_reason"] == "spamming the room"
        assert log_in(site, "alice").status_code == 403 and alice.get("/api/me").status_code == 401
        admin.type("@enable Alice")
        assert admin.heard() == ["You enable the account of Alice. They can log in again."]
        assert log_in(site, "alice").status_code == 200
        rock = site.thing(bob.player, "a rock")
        with bob.connected() as console:
            admin.type("@toad Bob")
            events, code = closing(console)
            assert events[-1] == {"type": "system", "text": GONE} and code == 4000
        assert admin.heard() == [
            "You toad Bob. Their account is gone. "
            f"The toad Bob (former player) (#{bob.player}) keeps their 1 object."
        ]
    assert bob.get("/api/me").status_code == 401 and "Bob" not in rows(wizard)
    assert site.world(lambda server: server.db.owner(rock)) == bob.player
    with Store(site.path) as other:
        assert other.account_by_login("bob") is None
        assert other.load().name(bob.player) == "Bob (former player)"
    assert Browser(site, "Bob").player != bob.player  # deleted login can be reused for a new player
