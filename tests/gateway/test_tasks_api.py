"""End-to-end HTTP tests for ``/api/tasks`` and ``/api/admin/usage``."""

from __future__ import annotations

import time

from website import Browser, ref

from moot.gateway.admin import ONLY_ADMINS
from moot.world import Store

NAP = "def nap():\n    suspend(600)\n    player.tell('Awake.')\n"
TICK = "def tick():\n    pass\n"
WIND = (
    "def wind():\n"
    "    fork(300, this, 'tick')\n"
    "    schedule(this, 'tick', every=60)\n"
    "    player.tell('Wound.')\n"
)


def clock_of(site, browser, name: str) -> int:
    """Create an object owned by ``browser`` with suspend, fork, and schedule test commands."""
    clock = site.thing(browser.player, name)
    for verb, source, commands in [
        ("nap", NAP, ["nap <this>"]),
        ("tick", TICK, []),
        ("wind", WIND, ["wind <this>"]),
    ]:
        reply = browser.put(f"/api/objects/{clock}/verbs/{verb}", {"source": source, "commands": commands})
        assert reply.json()["diagnostics"] == []
    with browser.connected():
        browser.type(f"wind {name}")
        assert browser.event()["text"] == "Wound."
        browser.type(f"nap {name}")
        browser.type("look")  # sync after nap suspends
        browser.heard()
    return clock


def test_a_player_sees_their_suspended_and_forked_tasks_and_their_schedules(site, alice, bob):
    before = time.time()
    clock = clock_of(site, alice, "a brass clock")
    reply = alice.get("/api/tasks")
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    tasks = reply.json()
    assert [t["kind"] for t in tasks] == ["forked", "suspended", "schedule"]  # ordered soonest first
    forked, suspended, schedule = tasks
    the_clock, alice_ref = ref(clock, "a brass clock"), ref(alice.player, "Alice")
    for task in tasks:
        assert (task["object"], task["owner"]) == (the_clock, alice_ref)
    assert (forked["verb"], suspended["verb"], schedule["verb"]) == ("tick", "nap", "tick")
    assert before + 300 <= forked["resume_at"] <= time.time() + 300
    assert before + 600 <= suspended["resume_at"] <= time.time() + 600
    assert schedule == {
        "id": f"schedule-{clock}-tick",
        "kind": "schedule",
        "object": the_clock,
        "verb": "tick",
        "owner": alice_ref,
        "next_run": schedule["next_run"],
        "enabled": True,
        "failures": 0,
        "every": 60.0,
        "cron": None,
    }
    assert before + 60 <= schedule["next_run"] <= time.time() + 60
    assert set(forked) == set(suspended) == {"id", "kind", "object", "verb", "owner", "resume_at"}
    assert forked["id"] != suspended["id"] and len(forked["id"]) == 36  # distinct UUIDs
    # Regular players see only their own tasks.
    assert bob.get("/api/tasks").json() == []


def test_a_wizard_sees_everyones(site, alice, bob, wizard):
    clock_of(site, alice, "a brass clock")
    clock_of(site, bob, "a cuckoo clock")
    owners = [t["owner"]["name"] for t in wizard.get("/api/tasks").json()]
    assert sorted(owners) == ["Alice"] * 3 + ["Bob"] * 3
    assert [t["owner"]["name"] for t in bob.get("/api/tasks").json()] == ["Bob"] * 3


def test_a_player_kills_their_own_tasks_and_removes_their_schedules(site, alice, bob):
    clock_of(site, alice, "a brass clock")
    forked, suspended, schedule = alice.get("/api/tasks").json()
    # Regular players cannot kill another player's tasks or schedules.
    for task in (forked, suspended, schedule):
        reply = bob.delete(f"/api/tasks/{task['id']}")
        assert reply.status_code == 403 and reply.json()["error"].startswith(f"#{bob.player} may not")
    assert len(alice.get("/api/tasks").json()) == 3
    for task in (forked, schedule):
        reply = alice.delete(f"/api/tasks/{task['id']}")
        assert (reply.status_code, reply.content) == (204, b"")
    assert alice.get("/api/tasks").json() == [suspended]
    assert site.world(lambda server: server.schedules) == {}
    with Store(site.path) as other:  # deleted from SQLite
        assert [t["id"] for t in other.all_tasks()] == [suspended["id"]]
        assert other.all_schedules() == []
    for missing in (forked["id"], schedule["id"], "no such task", "schedule-x-tick", "schedule-99-two words"):
        assert alice.delete(f"/api/tasks/{missing}").status_code == 404, missing
    assert alice.delete(f"/api/tasks/{suspended['id']}").status_code == 204
    assert alice.get("/api/tasks").json() == []


def test_a_wizard_kills_anyones(site, alice, wizard):
    clock_of(site, alice, "a brass clock")
    for task in alice.get("/api/tasks").json():
        assert wizard.delete(f"/api/tasks/{task['id']}").status_code == 204
    assert alice.get("/api/tasks").json() == wizard.get("/api/tasks").json() == []


def grant(by: Browser, who: Browser, *grants: str) -> None:
    assert by.put(f"/api/admin/players/{who.player}", {"grants": list(grants)}).status_code == 200


def test_an_admin_sees_and_stops_what_players_have_waiting_but_not_wizards_or_admins(
    site, alice, bob, wizard
):
    carol = Browser(site, "Carol")
    clock_of(site, alice, "a brass clock")
    clock_of(site, bob, "a cuckoo clock")
    clock_of(site, wizard, "a grandfather clock")
    grant(wizard, carol, "admin")

    def owners(browser: Browser) -> list[str]:
        return sorted(t["owner"]["name"] for t in browser.get("/api/tasks").json())

    merlin = wizard.get("/api/me").json()["name"]
    assert owners(wizard) == sorted(["Alice"] * 3 + ["Bob"] * 3 + [merlin] * 3)
    assert owners(carol) == ["Alice"] * 3 + ["Bob"] * 3  # admins see regular players' tasks, not wizards'
    assert owners(alice) == ["Alice"] * 3  # regular players still see only their own
    merlins = [t for t in wizard.get("/api/tasks").json() if t["owner"]["id"] == wizard.player]
    for task in merlins:
        reply = carol.delete(f"/api/tasks/{task['id']}")
        assert reply.status_code == 403 and reply.json()["error"].startswith(f"#{carol.player} may not")
    # Non-wizard admins cannot view or kill another admin's tasks.
    grant(wizard, bob, "admin", "programmer")
    assert owners(carol) == ["Alice"] * 3
    bobs = [t for t in bob.get("/api/tasks").json() if t["owner"]["id"] == bob.player]  # Bob sees Alice's too
    assert [carol.delete(f"/api/tasks/{t['id']}").status_code for t in bobs] == [403] * 3
    grant(wizard, bob, "programmer")
    # Admin Carol can kill Alice's forked, suspended, and scheduled tasks.
    for task in alice.get("/api/tasks").json():
        assert carol.delete(f"/api/tasks/{task['id']}").status_code == 204
    assert alice.get("/api/tasks").json() == []
    assert owners(carol) == ["Bob"] * 3
    assert len(wizard.get("/api/tasks").json()) == 6


def test_an_admin_sees_what_each_player_connected_uses(site, alice, bob, wizard):
    clock_of(site, alice, "a brass clock")  # creates 1 object, 2 pending tasks, and 1 schedule
    reply = alice.get("/api/admin/usage")
    assert reply.status_code == 403 and reply.json() == {"error": ONLY_ADMINS}
    with alice.connected():
        usage = wizard.get("/api/admin/usage").json()
        mine = alice.get("/api/me").json()["quota"]
    assert usage == [{"id": alice.player, "name": "Alice", "status": "online", "quota": mine}]
    assert mine["tasks"]["used"] == 2 and mine["schedules"]["used"] == 1 and mine["objects"]["used"] == 1
    assert wizard.get("/api/admin/usage").json() == []  # usage lists only currently connected players
