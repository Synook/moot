"""End-to-end HTTP tests for player grants, admin/wizard promotion, programmer gates, and object fertility."""

from __future__ import annotations

from website import WIZARD, Browser

from moot.gateway.admin import ONLY_ADMINS, ONLY_WIZARDS_GRANT
from moot.world import Store

LOOK = "def look_closer():\n    player.tell(this.description)\n"


def grant(by: Browser, who: Browser | int, *grants: str):
    oid = who if isinstance(who, int) else who.player
    return by.put(f"/api/admin/players/{oid}", {"grants": list(grants)})


def row(by: Browser, login: str) -> dict:
    return {r["login"]: r for r in by.get("/api/admin/players").json()}[login]


def test_an_admin_runs_the_admin_api_but_gives_or_takes_neither_wizard_nor_admin(site, alice, bob, wizard):
    assert alice.get("/api/admin/players").json() == {"error": ONLY_ADMINS}
    reply = grant(wizard, alice, "admin", "programmer")
    assert reply.status_code == 200 and reply.json()["grants"] == ["admin", "programmer"]
    assert alice.get("/api/me").json()["grants"] == ["admin", "programmer"]
    # With the admin grant, Alice can view players and update quotas and settings.
    assert [r["login"] for r in alice.get("/api/admin/players").json()] == ["Merlin", "Alice", "Bob"]
    reply = alice.put(f"/api/admin/players/{bob.player}", {"quota": {"objects": 3}, "grants": []})
    assert (reply.status_code, reply.json()["quota"], reply.json()["grants"]) == (
        200,
        {"objects": 3, "schedules": None},
        [],
    )
    assert grant(alice, bob, "programmer").json()["grants"] == ["programmer"]
    reply = alice.put("/api/admin/settings", {"default_quota": 5, "signup": False})
    assert reply.json() == {
        "default_quota": 5,
        "default_schedules": 10,
        "signup": False,
        "default_grants": ["programmer"],
        "new_player_prototype": None,
        "new_player_features": [],
        "public_url": None,
        "world_name": "Moot",
        "terms": "",
        "min_age": 0,
        "motd": "",
        "password_min_length": 10,
        "password_classes": 0,
        "core_locked": True,  # visible to admins; only wizards can toggle
        "core_changes": [],
    }
    # Non-wizard admins cannot grant or revoke admin/wizard privileges or set admin as a default grant.
    for who, grants in [
        (bob, ["admin", "programmer"]),
        (bob, ["wizard", "programmer"]),
        (alice, ["programmer"]),  # cannot revoke own admin grant
        (WIZARD, ["admin"]),  # cannot demote a wizard
    ]:
        reply = grant(alice, who, *grants)
        assert (reply.status_code, reply.json()) == (403, {"error": ONLY_WIZARDS_GRANT}), grants
    reply = alice.put("/api/admin/settings", {"default_grants": ["admin", "programmer"], "signup": True})
    assert (reply.status_code, reply.json()) == (403, {"error": ONLY_WIZARDS_GRANT})
    assert alice.get("/api/admin/settings").json()["signup"] is False  # rejected update changes nothing
    assert row(wizard, "Bob")["grants"] == ["programmer"] and row(wizard, "Merlin")["grants"] == ["wizard"]
    # Revoking Alice's admin grant removes her access to admin routes.
    assert grant(wizard, alice, "programmer").json()["grants"] == ["programmer"]
    assert alice.get("/api/admin/settings").status_code == 403


def test_a_wizard_makes_and_unmakes_wizards_but_the_world_keeps_its_own(site, alice, wizard):
    reply = grant(wizard, alice, "wizard", "programmer")
    assert reply.status_code == 200
    assert (reply.json()["wizard"], reply.json()["grants"]) == (True, ["wizard", "programmer"])
    me = alice.get("/api/me").json()
    assert (me["wizard"], me["grants"], me["quota"]["objects"]["limit"]) == (
        True,
        ["wizard", "programmer"],
        None,
    )
    assert alice.get("/api/admin/players").status_code == 200  # wizard flag grants full admin access
    assert grant(alice, alice, "programmer").json()["wizard"] is False  # non-root wizard can demote self
    # The root wizard owning SYS cannot be demoted.
    reply = grant(wizard, WIZARD, "programmer")
    assert reply.status_code == 409
    assert reply.json() == {"error": f"#{WIZARD} owns sys, so it stays a wizard"}
    assert row(wizard, "Merlin")["wizard"] is True
    for grants in (["sorcerer"], "programmer", [1]):
        reply = wizard.put(f"/api/admin/players/{alice.player}", {"grants": grants})
        assert reply.status_code == 400, grants
    assert wizard.put(f"/api/admin/players/{alice.player}", {"grants": ["sorcerer"]}).json() == {
        "error": "There is no grant 'sorcerer': the grants are wizard, admin, programmer."
    }
    with Store(site.path) as other:  # persisted in SQLite
        db = other.load()
        record = db.objects[alice.player]["props"]["grants"]
        assert (record["value"], record["owner"], record["perms"]) == (["programmer"], WIZARD, "r")
        assert not db.is_wizard(alice.player)


def test_only_a_programmer_saves_a_verb_through_the_api(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "brass lamp")
    path = f"/api/objects/{lamp}/verbs/look_closer"
    assert alice.put(path, {"source": LOOK}).status_code == 200  # default programmer grant
    assert grant(wizard, alice).json()["grants"] == []
    refused = f"#{alice.player} needs the programmer grant to add or change verbs"
    for reply in (
        alice.put(path, {"source": LOOK.replace("description", "name")}),
        alice.put(f"/api/objects/{lamp}/verbs/rub", {"source": "def rub():\n    pass\n"}),
        alice.patch(path, {"perms": "x"}),
    ):
        assert reply.status_code == 403 and reply.json()["error"].startswith(refused)
    assert alice.get(path).json()["editable"] is False and alice.get("/api/me").json()["grants"] == []
    package = alice.get(f"/api/objects/{lamp}/export").json()
    assert alice.post("/api/import", {"package": package}).status_code == 403  # blocked: package has verbs
    assert alice.delete(path).status_code == 204  # still allowed to delete own verbs
    assert grant(wizard, alice, "programmer").status_code == 200
    assert alice.put(path, {"source": LOOK}).json()["saved"] is True


def test_a_new_player_holds_the_worlds_default_grants(site, wizard):
    reply = wizard.put("/api/admin/settings", {"default_grants": []})
    assert reply.json()["default_grants"] == []
    carol = Browser(site, "Carol")
    assert carol.get("/api/me").json()["grants"] == []
    lamp = site.thing(carol.player, "a lamp")
    assert (
        carol.put(f"/api/objects/{lamp}/verbs/rub", {"source": "def rub():\n    pass\n"}).status_code == 403
    )
    assert wizard.put("/api/admin/settings", {"default_grants": ["programmer", "admin"]}).status_code == 200
    assert Browser(site, "Dave").get("/api/me").json()["grants"] == ["admin", "programmer"]
    with Store(site.path) as other:  # persisted in world metadata
        assert other.load().meta["default_grants"] == ["admin", "programmer"]
    for grants, error in [
        (["wizard"], "Wizard can't be a default grant."),
        (["bogus"], "There is no grant 'bogus': the grants are wizard, admin, programmer."),
        ("programmer", "Grants are a list of names."),
    ]:
        reply = wizard.put("/api/admin/settings", {"default_grants": grants})
        assert (reply.status_code, reply.json()) == (400, {"error": error})


# -- fertile ---------------------------------------------------------------------------------


def test_an_owner_makes_their_object_fertile_so_that_anyone_may_make_things_from_it(site, alice, bob, wizard):
    lamp = site.thing(alice.player, "generic lamp")
    path = f"/api/objects/{lamp}"
    assert bob.post("/api/objects", {"parent": lamp, "name": "my lamp"}).status_code == 403
    reply = bob.patch(path, {"fertile": True})
    assert reply.status_code == 403
    assert reply.json() == {
        "error": f"#{bob.player} may not change whether #{lamp} is fertile: it is #{alice.player}'s"
    }
    reply = alice.patch(path, {"fertile": True})
    assert reply.status_code == 200 and reply.json()["fertile"] is True and reply.json()["id"] == lamp
    assert bob.post("/api/objects", {"parent": lamp, "name": "my lamp"}).status_code == 201
    assert lamp not in [g["id"] for g in bob.get("/api/gallery").json()]  # fertile but gallery=False
    assert alice.put(f"{path}/props/gallery", {"value": True}).status_code == 200
    assert lamp in [g["id"] for g in bob.get("/api/gallery").json()]  # appears once gallery=True
    for body in ({"fertile": "yes"}, {"fertile": True, "name": "x"}, {}):
        assert alice.patch(path, body).status_code == 400, body
    assert wizard.patch(path, {"fertile": False}).json()["fertile"] is False  # wizard can toggle too
    assert lamp not in [g["id"] for g in bob.get("/api/gallery").json()]
    with Store(site.path) as other:
        assert other.load().is_fertile(lamp) is False
    assert alice.patch("/api/objects/9999", {"fertile": True}).status_code == 404
