"""End-to-end HTTP tests for invite creation, listing, deletion, redemption, and public validation."""

from __future__ import annotations

import sqlite3

import pytest
from starlette.testclient import TestClient
from website import PASSWORD, WIZARD, Browser, running

from moot.gateway import Limits
from moot.gateway.admin import ONLY_ADMINS
from moot.gateway.app import SIGNUP_CLOSED
from moot.world import invites
from moot.world.invites import EXPIRED, SPENT, UNKNOWN

DAY = 24 * 60 * 60


@pytest.fixture
def closed(tmp_path, pool):
    """Site fixture with open signup disabled (invite-only)."""
    with running(tmp_path / "world.sqlite", pool, signup=False) as site:
        yield site


def sign_up(site, login: str, invite: str | None = None, client: TestClient | None = None):
    body = {"login": login, "password": PASSWORD} | ({} if invite is None else {"invite": invite})
    return (client or TestClient(site.app)).post("/api/signup", json=body)


def at(site, when: float) -> None:
    """Set the store clock used for invite creation and expiration."""
    site.world(lambda server: setattr(server.store, "clock", lambda: when))


def test_an_admin_makes_lists_and_deletes_invites(site, alice, wizard):
    at(site, 1000.0)
    reply = wizard.post("/api/admin/invites", {"uses": 1, "expires_in_days": 7, "note": "for Bob"})
    assert reply.status_code == 201
    made = reply.json()
    code = made["code"]
    assert len(code) == invites.CODE_LENGTH and invites.looks_like_code(code)
    assert made == {
        "id": made["id"],
        "code": code,
        "path": f"/?invite={code}",
        "url": None,  # unset until public_url is configured
        "uses_left": 1,
        "expires_at": 1000.0 + 7 * DAY,
        "note": "for Bob",
        "created_by": {"id": WIZARD, "name": "Wizard"},
        "created_at": 1000.0,
        "used_by": [],
        "valid": True,
    }
    # Defaults to single-use and no expiry; uses=null creates an unlimited-use invite.
    plain = wizard.post("/api/admin/invites", {}).json()
    assert (plain["uses_left"], plain["expires_at"], plain["note"]) == (1, None, "")
    group = wizard.post("/api/admin/invites", {"uses": None, "note": "  the group chat  "}).json()
    assert (group["uses_left"], group["expires_at"], group["note"]) == (None, None, "the group chat")
    assert plain["code"] != code
    listed = wizard.get("/api/admin/invites").json()
    assert [i["id"] for i in listed] == [group["id"], plain["id"], made["id"]]  # ordered newest first
    assert listed[-1] == made
    # Once public_url is set, each invite includes its full signup URL.
    reply = wizard.put("/api/admin/settings", {"public_url": "https://moot.example/"})
    assert reply.json()["public_url"] == "https://moot.example"
    assert wizard.get("/api/admin/invites").json()[-1]["url"] == f"https://moot.example/?invite={code}"
    assert wizard.delete(f"/api/admin/invites/{made['id']}").status_code == 204
    assert wizard.delete(f"/api/admin/invites/{made['id']}").status_code == 404
    assert [i["id"] for i in wizard.get("/api/admin/invites").json()] == [group["id"], plain["id"]]
    for url in ("ftp://moot.example", "moot.example", "https://moot.example/?x=1", "https://", 5):
        assert wizard.put("/api/admin/settings", {"public_url": url}).status_code == 400, url
    assert wizard.put("/api/admin/settings", {"public_url": None}).json()["public_url"] is None


def test_the_invite_routes_are_an_admins_and_what_will_not_do_is_a_400(site, alice, wizard):
    client = TestClient(site.app)
    for method, path, body in [
        ("GET", "/api/admin/invites", None),
        ("POST", "/api/admin/invites", {}),
        ("DELETE", "/api/admin/invites/1", None),
    ]:
        assert client.request(method, path, json=body).status_code == 401
        reply = alice.client.request(method, path, json=body)
        assert (reply.status_code, reply.json()) == (403, {"error": ONLY_ADMINS}), (method, path)
    assert wizard.get("/api/admin/invites").json() == []  # rejected request created no invite
    for body in (
        {"uses": 0},
        {"uses": 1001},
        {"uses": "2"},
        {"uses": True},
        {"expires_in_days": 0},
        {"expires_in_days": -1},
        {"expires_in_days": 3651},
        {"expires_in_days": "7"},
        {"note": "x" * 201},
        {"note": 5},
        {"colour": "red"},
    ):
        reply = wizard.post("/api/admin/invites", body)
        assert reply.status_code == 400 and isinstance(reply.json()["error"], str), body
    assert wizard.get("/api/admin/invites").json() == []
    # Non-wizard admins can also create invites.
    wizard.put(f"/api/admin/players/{alice.player}", {"grants": ["admin", "programmer"]})
    made = alice.post("/api/admin/invites", {"uses": 2}).json()
    assert made["created_by"] == {"id": alice.player, "name": "Alice"}


def test_sign_up_closed_admits_whoever_has_an_invite_with_a_use_left(closed):
    wizard = Browser(closed, "merlin", sign_up=False)
    reply = sign_up(closed, "Carol")
    assert (reply.status_code, reply.json()) == (403, {"error": SIGNUP_CLOSED})
    invite = wizard.post("/api/admin/invites", {"uses": 2, "note": "for Carol and Dave"}).json()
    carol = TestClient(closed.app)
    reply = sign_up(closed, "Carol", invite["code"], carol)
    assert reply.status_code == 201 and reply.json()["name"] == "Carol"
    assert carol.get("/api/me").json()["grants"] == ["programmer"]  # signup creates an active session
    assert sign_up(closed, "Dave", invite["code"]).status_code == 201
    reply = sign_up(closed, "Erin", invite["code"])
    assert (reply.status_code, reply.json()) == (403, {"error": SPENT})
    [listed] = wizard.get("/api/admin/invites").json()
    assert (listed["uses_left"], listed["used_by"], listed["valid"]) == (0, ["Carol", "Dave"], False)
    for code, error in [("not-a-code", UNKNOWN), ("", SIGNUP_CLOSED), ("a b", UNKNOWN)]:
        reply = sign_up(closed, "Erin", code)
        assert (reply.status_code, reply.json()) == (403, {"error": error}), code
    reply = TestClient(closed.app).post(
        "/api/signup", json={"login": "Erin", "password": PASSWORD, "invite": 5}
    )
    assert reply.status_code == 400
    logins = [r["login"] for r in wizard.get("/api/admin/players").json()]
    assert logins == ["Merlin", "Carol", "Dave"]  # Erin's signup was rejected


def test_an_invite_admits_no_one_once_it_has_expired_or_been_deleted(closed):
    wizard = Browser(closed, "merlin", sign_up=False)
    at(closed, 1000.0)
    week = wizard.post("/api/admin/invites", {"uses": 5, "expires_in_days": 7}).json()
    deleted = wizard.post("/api/admin/invites", {"uses": 5}).json()
    at(closed, 1000.0 + 7 * DAY - 1)
    assert sign_up(closed, "Carol", week["code"]).status_code == 201
    at(closed, 1000.0 + 7 * DAY)
    reply = sign_up(closed, "Dave", week["code"])
    assert (reply.status_code, reply.json()) == (403, {"error": EXPIRED})
    assert wizard.delete(f"/api/admin/invites/{deleted['id']}").status_code == 204
    reply = sign_up(closed, "Dave", deleted["code"])
    assert (reply.status_code, reply.json()) == (403, {"error": UNKNOWN})
    listed = wizard.get("/api/admin/invites").json()
    assert [(i["uses_left"], i["used_by"], i["valid"]) for i in listed] == [(4, ["Carol"], False)]


def test_an_unlimited_invite_is_never_spent_but_expires_and_may_be_deleted(closed):
    wizard = Browser(closed, "merlin", sign_up=False)
    at(closed, 1000.0)
    group = wizard.post("/api/admin/invites", {"uses": None, "expires_in_days": 30}).json()
    forever = wizard.post("/api/admin/invites", {"uses": None}).json()
    assert (group["uses_left"], forever["uses_left"], forever["expires_at"]) == (None, None, None)
    people = ["Carol", "Dave", "Erin", "Frank"]
    for login in people:
        assert sign_up(closed, login, group["code"]).status_code == 201, login
    listed = {i["id"]: i for i in wizard.get("/api/admin/invites").json()}
    assert (listed[group["id"]]["uses_left"], listed[group["id"]]["used_by"]) == (None, people)
    assert listed[group["id"]]["valid"] is True
    at(closed, 1000.0 + 30 * DAY)
    reply = sign_up(closed, "Grace", group["code"])
    assert (reply.status_code, reply.json()) == (403, {"error": EXPIRED})
    assert sign_up(closed, "Grace", forever["code"]).status_code == 201  # no expiry set
    assert wizard.delete(f"/api/admin/invites/{forever['id']}").status_code == 204
    reply = sign_up(closed, "Heidi", forever["code"])
    assert (reply.status_code, reply.json()) == (403, {"error": UNKNOWN})


def test_with_sign_up_open_an_invite_is_still_recorded_and_one_that_will_not_do_refused(site, wizard):
    invite = wizard.post("/api/admin/invites", {"uses": 1}).json()
    assert sign_up(site, "Carol").status_code == 201  # open signup works without invite
    assert sign_up(site, "Dave", invite["code"]).status_code == 201
    reply = sign_up(site, "Erin", invite["code"])  # exhausted invite still fails on open signup
    assert (reply.status_code, reply.json()) == (403, {"error": SPENT})
    [listed] = wizard.get("/api/admin/invites").json()
    assert listed["used_by"] == ["Dave"]


def test_a_sign_up_that_fails_takes_no_use_and_a_use_is_kept_with_its_account(closed):
    wizard = Browser(closed, "merlin", sign_up=False)
    invite = wizard.post("/api/admin/invites", {"uses": 1}).json()
    for login, status in [("merlin", 409), ("root", 400), ("x", 400)]:  # duplicate, reserved, short
        assert sign_up(closed, login, invite["code"]).status_code == status, login
    assert wizard.get("/api/admin/invites").json()[0]["uses_left"] == 1
    assert sign_up(closed, "Carol", invite["code"]).status_code == 201
    conn = sqlite3.connect(closed.path)  # verify account and invite use persisted together
    try:
        [(account,)] = conn.execute("SELECT id FROM accounts WHERE login = 'Carol'")
        assert conn.execute("SELECT invite, account FROM invite_uses").fetchall() == [(invite["id"], account)]
        assert conn.execute("SELECT uses_left FROM invites").fetchall() == [(0,)]
    finally:
        conn.close()


def test_the_sign_up_page_asks_whether_an_invite_admits_anyone(closed):
    wizard = Browser(closed, "merlin", sign_up=False)
    at(closed, 1000.0)
    invite = wizard.post("/api/admin/invites", {"uses": 1, "expires_in_days": 1, "note": "for Bob"}).json()
    stranger = TestClient(closed.app)  # unauthenticated client
    reply = stranger.get(f"/api/invite/{invite['code']}")
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    assert reply.json() == {"valid": True, "note": "for Bob", "world": "Moot"}  # default world name
    for code in ("nothing-like-it", "%20", "x" * 100):
        assert stranger.get(f"/api/invite/{code}").json() == {"valid": False}, code
    at(closed, 1000.0 + DAY)
    assert stranger.get(f"/api/invite/{invite['code']}").json() == {"valid": False}  # expired
    at(closed, 1000.0)
    assert sign_up(closed, "Bob", invite["code"]).status_code == 201
    assert stranger.get(f"/api/invite/{invite['code']}").json() == {"valid": False}  # exhausted
    group = wizard.post("/api/admin/invites", {"uses": None}).json()
    assert wizard.put("/api/admin/settings", {"world_name": "The Porch"}).status_code == 200
    assert stranger.get(f"/api/invite/{group['code']}").json() == {
        "valid": True,
        "note": "",
        "world": "The Porch",
    }


def test_probing_and_signing_up_with_invites_are_limited_as_logins_are(tmp_path, pool):
    with running(tmp_path / "world.sqlite", pool, signup=False, limits=Limits(attempts_per_minute=3)) as site:
        wizard = Browser(site, "merlin", sign_up=False)  # consumes one login attempt
        invite = wizard.post("/api/admin/invites", {"uses": None}).json()
        stranger = TestClient(site.app)
        assert stranger.get("/api/invite/guess-one").json() == {"valid": False}
        assert sign_up(site, "Carol", "guess-two", stranger).status_code == 403
        reply = stranger.get(f"/api/invite/{invite['code']}")
        assert reply.status_code == 429 and reply.headers["retry-after"] == "20"
        assert sign_up(site, "Carol", invite["code"], stranger).status_code == 429
        # Closed-signup rejection without an invite happens before consuming rate-limit budget.
        assert sign_up(site, "Carol", None, stranger).status_code == 403
