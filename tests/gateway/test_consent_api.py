"""End-to-end HTTP and WebSocket tests for world terms, minimum age, and consent gating.

Covers admin configuration, public ``/terms`` rendering, signup consent checks, terms-change detection,
and command gating until updated terms are accepted.
"""

from __future__ import annotations

import hashlib

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from website import PASSWORD, Browser, closing

from moot.gateway.admin import ONLY_ADMINS
from moot.gateway.app import ELSEWHERE, REPLACED
from moot.world import Store


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sign_up(site, login: str, client: TestClient | None = None, **body):
    return (client or TestClient(site.app)).post(
        "/api/signup", json={"login": login, "password": PASSWORD, **body}
    )


def at(site, when: float) -> None:
    """Set the store clock used to timestamp consent acceptance."""
    site.world(lambda server: setattr(server.store, "clock", lambda: when))


def test_an_admin_sets_the_terms_and_an_age_floor_which_the_world_keeps(site, alice, wizard):
    terms = "# House rules\n\nBe kind."
    reply = wizard.put("/api/admin/settings", {"terms": terms, "min_age": 13})
    assert reply.status_code == 200
    assert (reply.json()["terms"], reply.json()["min_age"]) == (terms, 13)
    got = wizard.get("/api/admin/settings").json()
    assert (got["terms"], got["min_age"]) == (terms, 13)
    with Store(site.path) as other:
        assert (other.load().meta["terms"], other.load().meta["min_age"]) == (terms, 13)
    # Terms payloads allow large documents well above the standard 16 KiB body limit.
    assert wizard.put("/api/admin/settings", {"terms": "é" * 100_000}).json()["terms"] == "é" * 100_000
    for body, error in [
        ({"terms": "x" * 100_001}, "The terms are 100000 characters at most, not 100001."),
        ({"terms": None}, "The terms are markdown text, or '' for none."),
        ({"min_age": 22}, "The minimum age is a whole number of years from 0 to 21. Use 0 for none."),
        ({"min_age": -1}, "The minimum age is a whole number of years from 0 to 21. Use 0 for none."),
        ({"min_age": True}, "The minimum age is a whole number of years from 0 to 21. Use 0 for none."),
        ({"min_age": 13.0}, "The minimum age is a whole number of years from 0 to 21. Use 0 for none."),
        ({"min_age": "13"}, "The minimum age is a whole number of years from 0 to 21. Use 0 for none."),
    ]:
        reply = wizard.put("/api/admin/settings", body)
        assert (reply.status_code, reply.json()) == (400, {"error": error}), body
    reply = wizard.put("/api/admin/settings", {"terms": "  \n ", "min_age": 0})  # clears both settings
    assert (reply.json()["terms"], reply.json()["min_age"]) == ("", 0)
    assert TestClient(site.app).get("/api/auth").json()["consent"] is None
    reply = alice.put("/api/admin/settings", {"terms": "Mine."})
    assert (reply.status_code, reply.json()) == (403, {"error": ONLY_ADMINS})


def test_the_terms_are_a_page_and_text_for_anyone(site, wizard):
    client = TestClient(site.app)
    page = client.get("/terms")
    assert page.status_code == 404 and page.headers["content-type"].startswith("text/html")
    assert "This world has no terms." in page.text
    reply = client.get("/api/terms")
    assert (reply.status_code, reply.json()) == (404, {"error": "This world has no terms."})
    terms = "Be **kind**.\n\n<script>alert(1)</script>\n"
    wizard.put("/api/admin/settings", {"terms": terms})
    page = client.get("/terms")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "<title>Terms · Moot</title>" in page.text and "<h1>Terms</h1>" in page.text
    assert "<strong>kind</strong>" in page.text
    assert "<script>" not in page.text and "&lt;script&gt;" in page.text  # HTML is escaped
    assert '<link rel="stylesheet" href="/guide/guide.css">' in page.text
    assert client.get("/api/terms").json() == {"terms": terms, "hash": sha(terms)}
    assert client.get("/api/auth").json()["consent"] == {"min_age": 0, "terms": True}
    wizard.put("/api/admin/settings", {"terms": "# House rules\n\nBe kind.\n"})
    page = client.get("/terms").text
    assert "<h1>House rules</h1>" in page and "<h1>Terms</h1>" not in page  # uses markdown's h1


def test_the_terms_page_has_the_guides_nav_and_script_and_its_links_keep_the_worlds_window(site, wizard):
    # /terms shares the guide page layout and opener-hiding script so 'Open Moot' hides when opened from Moot.
    terms = (
        "Be kind. See [Playing](/guide/playing), [the law](https://example.org/law) "
        "and [elsewhere](//example.net/x).\n"
    )
    wizard.put("/api/admin/settings", {"terms": terms})
    client = TestClient(site.app)
    nav = '<nav><a href="/guide/">All guides</a><a class="world" href="/">Open Moot</a></nav>'
    for path in ("/terms", "/guide/playing"):  # shares nav and opener script
        page = client.get(path)
        assert page.status_code == 200, path
        assert nav in page.text and '<script src="/guide/guide.js" defer></script>' in page.text, path
    page = client.get("/terms").text
    # External links open in a new tab with rel='noopener noreferrer'; internal guide links stay in-tab.
    out = ' target="_blank" rel="noopener noreferrer"'
    assert f'<a{out} href="https://example.org/law">the law</a>' in page
    assert f'<a{out} href="//example.net/x">elsewhere</a>' in page
    assert '<a href="/guide/playing">Playing</a>' in page
    # Empty terms still render the styled placeholder page.
    wizard.put("/api/admin/settings", {"terms": ""})
    none = client.get("/terms")
    assert none.status_code == 404 and '<a class="world" href="/">Open Moot</a>' in none.text
    assert '<script src="/guide/guide.js" defer></script>' in none.text


def test_signing_up_takes_accept_where_the_world_asks_it_and_records_it(site, wizard):
    terms = "Be kind."
    for settings, error in [
        ({"min_age": 13}, "You must be at least 13 to sign up."),
        ({"min_age": 0, "terms": terms}, "You must accept the terms to sign up."),
        ({"min_age": 16}, "You must be at least 16 and accept the terms to sign up."),  # terms still set
    ]:
        assert wizard.put("/api/admin/settings", settings).status_code == 200
        for extra in ({}, {"accept": False}, {"accept": "yes"}, {"accept": 1}):
            reply = sign_up(site, "Carol", **extra)
            assert (reply.status_code, reply.json()) == (400, {"error": error}), extra
    assert TestClient(site.app).get("/api/auth").json()["consent"] == {"min_age": 16, "terms": True}
    assert site.world(lambda server: server.store.account_by_login("carol")) is None
    at(site, 2000.0)
    client = TestClient(site.app)
    reply = sign_up(site, "Carol", client, accept=True)
    assert reply.status_code == 201, reply.text
    account = site.world(lambda server: server.store.account_by_login("carol"))
    assert (account["accepted_at"], account["accepted_terms_hash"]) == (2000.0, sha(terms))
    assert client.get("/api/me").json()["consent"] == {"accepted_at": 2000.0, "terms_changed": False}
    # With only min_age set, signup does not record terms acceptance.
    wizard.put("/api/admin/settings", {"terms": ""})
    assert sign_up(site, "Dave", accept=True).status_code == 201
    dave = site.world(lambda server: server.store.account_by_login("dave"))
    assert (dave["accepted_at"], dave["accepted_terms_hash"]) == (2000.0, None)
    # With neither terms nor min_age configured, accepted_at stays None regardless of request flags.
    wizard.put("/api/admin/settings", {"min_age": 0})
    assert sign_up(site, "Erin", accept=True).status_code == 201
    assert site.world(lambda server: server.store.account_by_login("erin"))["accepted_at"] is None


def test_an_account_is_told_the_terms_changed_until_it_accepts_them_again(site, alice, wizard):
    assert alice.get("/api/me").json()["consent"] == {"accepted_at": None, "terms_changed": False}
    wizard.put("/api/admin/settings", {"min_age": 16})
    assert alice.get("/api/me").json()["consent"]["terms_changed"] is False  # no terms configured
    wizard.put("/api/admin/settings", {"terms": "First."})
    assert alice.get("/api/me").json()["consent"] == {"accepted_at": None, "terms_changed": True}
    at(site, 3000.0)
    reply = alice.post("/api/account/accept", {})
    assert reply.status_code == 204
    assert alice.get("/api/me").json()["consent"] == {"accepted_at": 3000.0, "terms_changed": False}
    wizard.put("/api/admin/settings", {"terms": "Second."})
    assert alice.get("/api/me").json()["consent"]["terms_changed"] is True
    at(site, 3100.0)
    assert alice.post("/api/account/accept", {}).status_code == 204
    account = site.world(lambda server: server.store.account_for(alice.player))
    assert (account["accepted_at"], account["accepted_terms_hash"]) == (3100.0, sha("Second."))
    assert alice.get("/api/me").json()["consent"]["terms_changed"] is False
    wizard.put("/api/admin/settings", {"terms": ""})
    assert alice.get("/api/me").json()["consent"] == {"accepted_at": 3100.0, "terms_changed": False}
    assert TestClient(site.app).post("/api/account/accept", json={}).status_code == 401
    assert alice.client.post("/api/account/accept", data={"accept": "1"}).status_code == 415  # form rejected
    # HTTP API endpoints remain accessible while gated; only console commands are gated.
    wizard.put("/api/admin/settings", {"terms": "Third."})
    assert alice.get("/api/me").status_code == 200
    assert alice.get(f"/api/objects/{alice.player}").status_code == 200


GATE = {
    "type": "system",
    "kind": "accept_terms",
    "text": "The terms have changed. Read and accept them to go on.",
}


def test_changed_terms_refuse_every_line_until_they_are_accepted_and_gate_a_window_that_takes_the_player(
    site, alice, bob, wizard
):
    with alice.connected() as console:
        assert GATE not in console.welcome  # no gate without terms
        console.type("look")
        assert any(t.startswith("The First Room\n") for t in console.heard())
    assert wizard.put("/api/admin/settings", {"terms": "Be kind.", "motd": "Hello."}).status_code == 200
    # Adding terms gates existing accounts that have never accepted them, right after the MOTD.
    again = Browser(site, "alice", sign_up=False)  # second browser session for Alice
    with alice.connected() as first:
        assert first.welcome[:2] == [{"type": "system", "kind": "motd", "text": "Hello."}, GATE]
        # Regular commands and ; eval lines are blocked while gated.
        for line in ("look", "say hello", "; 1 + 1", "@commands look"):
            first.type(line)
            assert first.event() == GATE, line
        assert first.heard() == []
        # help remains allowed while gated.
        first.type("help")
        assert first.heard()[0].startswith("What you can type here")
        # A takeover session is also gated immediately after the MOTD.
        with again.connected() as second:
            assert second.welcome[:2] == [first.welcome[0], GATE]
            assert closing(first) == ([{"type": "system", "text": ELSEWHERE}], REPLACED)
            for line in ("look", "; 1 + 1"):
                second.type(line)
                assert second.event() == GATE, line
            # Accepting via POST /api/account/accept lifts the gate immediately.
            assert alice.post("/api/account/accept", {}).status_code == 204
            second.type("look")
            assert any(t.startswith("The First Room\n") for t in second.heard())
            second.type("; 1 + 1")
            assert second.heard() == ["=> 2"]
            # Updating terms re-gates connected players and notifies their open WebSockets.
            assert wizard.put("/api/admin/settings", {"terms": "Be kinder."}).status_code == 200
            assert second.event() == GATE
            second.type("look")
            assert second.event() == GATE
            # Clearing terms lifts the gate silently for everyone.
            assert wizard.put("/api/admin/settings", {"terms": ""}).status_code == 200
            second.type("look")
            assert any(t.startswith("The First Room\n") for t in second.heard())
    # Blocked commands never ran, so Bob heard nothing.
    wizard.put("/api/admin/settings", {"terms": "Be kindest."})
    with bob.connected() as console:
        assert GATE in console.welcome
        assert not any("hello" in event.get("text", "") for event in console.welcome)
        assert console.heard() == []
    # @quit disconnects even while gated.
    texts = []
    with pytest.raises(WebSocketDisconnect) as closed:
        with bob.client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "command", "line": "@quit"})
            while True:
                texts.append(ws.receive_json().get("text"))
    assert closed.value.code == 4000 and GATE["text"] in texts and texts[-1] == "Goodbye."
