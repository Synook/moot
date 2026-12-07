"""End-to-end HTTP and WebSocket tests for ``/api/inbox`` routes, live inbox events, and message reports."""

from __future__ import annotations

from unittest.mock import ANY

from starlette.testclient import TestClient

from moot.runtime import objref
from moot.world.server import Sizes


def mine(text: str, number: int, *, new: bool = False, sent: bool = True) -> dict:
    return {"number": number, "mine": sent, "sent_at": ANY, "text": text, "new": new}


def theirs(text: str, number: int, *, new: bool = True) -> dict:
    return mine(text, number, new=new, sent=False)


def test_a_player_sends_lists_reads_and_deletes_their_messages_over_the_api(site, alice, bob):
    sent = alice.post(f"/api/inbox/{bob.player}", {"text": "hello\nthere "})
    assert (sent.status_code, sent.json()) == (201, mine("hello\nthere", 1))  # preserves newlines
    for n in range(2, 6):
        assert alice.post(f"/api/inbox/{bob.player}", {"text": f"m{n}"}).status_code == 201
    assert bob.post(f"/api/inbox/{alice.player}", {"text": "and back"}).status_code == 201
    assert bob.get("/api/inbox").json() == {
        "unread": 5,
        "conversations": [
            {
                "with": {"id": alice.player, "name": "Alice", "player": True},
                "count": 6,
                "unread": 5,
                "latest": mine("and back", 6),
            }
        ],
    }
    # Conversation pagination returns newest pages first (messages oldest-first) without marking read.
    page = bob.get(f"/api/inbox/{alice.player}?limit=2").json()
    assert page == {
        "with": {"id": alice.player, "name": "Alice", "player": True},
        "messages": [theirs("m5", 5), mine("and back", 6)],
        "more": True,
    }
    older = bob.get(f"/api/inbox/{alice.player}?limit=3&before=5").json()
    assert [m["number"] for m in older["messages"]] == [2, 3, 4] and older["more"] is True
    oldest = bob.get(f"/api/inbox/{alice.player}?before=2").json()
    assert (oldest["messages"], oldest["more"]) == ([theirs("hello\nthere", 1)], False)
    assert bob.get(f"/api/inbox/{alice.player}?limit=many").status_code == 400
    # Mark messages read (up to an ID or all) and delete individual or all thread messages.
    assert bob.post(f"/api/inbox/{alice.player}/read", {"through": 2}).json() == {"unread": 3}
    assert bob.post(f"/api/inbox/{alice.player}/read", {}).json() == {"unread": 0}
    assert bob.delete(f"/api/inbox/{alice.player}/1").status_code == 204
    assert bob.delete(f"/api/inbox/{alice.player}/1").json() == {
        "error": "There is no message 1 in your inbox."
    }
    assert bob.get(f"/api/inbox/{alice.player}?before=3").json()["messages"] == [theirs("m2", 2, new=False)]
    assert bob.delete(f"/api/inbox/{alice.player}").status_code == 204
    assert bob.get("/api/inbox").json() == {"unread": 0, "conversations": []}
    assert len(alice.get(f"/api/inbox/{bob.player}?limit=100").json()["messages"]) == 6  # Alice copy stays


def test_the_api_reaches_only_the_sessions_own_inbox_and_no_other(site, alice, bob, wizard):
    # Inbox routes are strictly scoped to the logged-in player; even wizards cannot read, delete, or
    # report other players' private messages.
    assert alice.post(f"/api/inbox/{bob.player}", {"text": "for Bob alone"}).status_code == 201
    assert wizard.get("/api/inbox").json() == {"unread": 0, "conversations": []}
    for other in (alice.player, bob.player):
        assert wizard.get(f"/api/inbox/{other}").json()["messages"] == []
        assert wizard.delete(f"/api/inbox/{other}/1").status_code == 404
        assert wizard.post(f"/api/inbox/{other}/1/report", {}).status_code == 404
        assert wizard.post(f"/api/inbox/{other}/read", {"through": 1}).json() == {"unread": 0}
    assert bob.get(f"/api/inbox/{alice.player}").json()["messages"] == [theirs("for Bob alone", 1)]
    # Reporting a message ID under the wrong sender thread returns 404.
    assert bob.post(f"/api/inbox/{wizard.player}/1/report", {}).status_code == 404
    # Unauthenticated requests, form posts (CSRF), and mismatched routes are rejected.
    stranger = TestClient(site.app)
    for method, path, body in (
        ("GET", "/api/inbox", None),
        ("GET", f"/api/inbox/{bob.player}", None),
        ("POST", f"/api/inbox/{bob.player}", {"text": "forged"}),
        ("POST", f"/api/inbox/{bob.player}/read", {}),
        ("DELETE", f"/api/inbox/{bob.player}", None),
        ("DELETE", f"/api/inbox/{bob.player}/1", None),
        ("POST", f"/api/inbox/{bob.player}/1/report", {}),
    ):
        assert stranger.request(method, path, json=body).status_code == 401, (method, path)
    assert alice.client.post(f"/api/inbox/{bob.player}", data={"text": "forged"}).status_code == 415
    assert (
        alice.client.post(
            f"/api/inbox/{bob.player}", content='{"text": "forged"}', headers={"content-type": "text/plain"}
        ).status_code
        == 415
    )
    named = alice.post(f"/api/inbox/{wizard.player}", {"text": "forged", "from": bob.player})
    assert named.status_code == 400
    assert bob.get(f"/api/inbox/{wizard.player}").json()["messages"] == []
    assert wizard.get("/api/inbox").json()["conversations"] == []


def test_sending_over_the_api_keeps_the_rules_of_send(site, alice, bob, wizard):
    site.world(lambda server: setattr(server, "sizes", Sizes(messages_per_hour=2, max_message=20)))
    assert alice.post(f"/api/inbox/{alice.player}", {"text": "hi"}).json() == {
        "error": "You can't send yourself a message."
    }
    room = site.sys("start_room")
    assert alice.post(f"/api/inbox/{room}", {"text": "hi"}).status_code == 404  # non-player target
    assert alice.post(f"/api/inbox/{bob.player}", {"text": "x" * 21}).json() == {
        "error": "A message is 20 characters at most, not 21."
    }
    assert alice.post(f"/api/inbox/{bob.player}", {"text": " "}).status_code == 400
    assert alice.post(f"/api/inbox/{bob.player}", {"text": 7}).status_code == 400
    # When Bob gags Alice, Alice gets a normal 201 response while Bob receives nothing.
    site.world(lambda server: server.db.set_value(bob.player, "gagged", [objref(alice.player)]))
    assert alice.post(f"/api/inbox/{bob.player}", {"text": "one"}).status_code == 201
    assert alice.post(f"/api/inbox/{bob.player}", {"text": "two"}).status_code == 201
    assert bob.get("/api/inbox").json() == {"unread": 0, "conversations": []}
    refused = alice.post(f"/api/inbox/{wizard.player}", {"text": "three"})
    assert refused.status_code == 429 and refused.json()["error"].startswith(
        "You can send 2 messages an hour."
    )


def test_a_connected_player_hears_a_message_at_once_and_their_count_as_it_changes_and_as_they_connect(
    site, alice, bob
):
    with bob.connected() as console:
        assert alice.post(f"/api/inbox/{bob.player}", {"text": "are you there?"}).status_code == 201
        line, count = console.event(), console.event()
        assert line == {
            "type": "text",
            "text": "Alice sends you a message: are you there?",
            "parts": [
                {"id": alice.player, "name": "Alice", "kind": "player"},
                " sends you a message: are you there?",
            ],
            "run": ANY,  # server assigns a run ID so clients display via attribution
            "via": [{"id": alice.player, "name": "Alice"}],
        }
        assert count == {"type": "inbox", "unread": 1}
        assert bob.post(f"/api/inbox/{alice.player}/read", {}).json() == {"unread": 0}
        assert console.event() == {"type": "inbox", "unread": 0}
        console.type("@inbox")
        card = console.event()
        assert card["kind"] == "inbox" and card["card"]["conversations"][0]["with"]["id"] == alice.player
        assert card["text"].startswith("Your conversations, the newest first:\nAlice, 1 message.")
    # Unread count is announced right after welcome when Bob connects.
    for words in ("one", "two"):
        assert alice.post(f"/api/inbox/{bob.player}", {"text": words}).status_code == 201
    with bob.connected() as console:
        told = [console.event(), console.event()]
        while told[-2:] != [
            {"type": "system", "text": "You have 2 new messages. Type @read to read them."},
            {"type": "inbox", "unread": 2},
        ]:
            told.append(console.event())
        console.type("@read")
        shown = console.event()
        assert shown["text"] == "Your new messages:\n2. Alice, just now: one\n3. Alice, just now: two"
        assert shown["kind"] == "letters" and [m["text"] for m in shown["card"]["messages"]] == ["one", "two"]
        assert console.event() == {"type": "inbox", "unread": 0}
    # No unread notice is printed when the inbox has zero unread messages.
    with bob.connected() as console:
        assert not any("new message" in text for text in console.heard())


def test_a_send_from_the_api_tells_both_pages_what_a_typed_send_does(site, alice, bob):
    # Sending via POST /api/inbox emits matching console lines to sender and recipient (with via metadata).
    def without_run(event: dict) -> dict:
        assert isinstance(event.pop("run"), int)
        return event

    with alice.connected() as mine, bob.connected() as theirs:
        mine.heard(), theirs.heard()  # clear connection announcements
        assert alice.post(f"/api/inbox/{bob.player}", {"text": "by the box\ntwo lines"}).status_code == 201
        boxed = (without_run(mine.event()), without_run(theirs.event()))
        assert theirs.event() == {"type": "inbox", "unread": 1}
        mine.type("@send Bob by the box two lines")
        typed = (without_run(mine.event()), without_run(theirs.event()))
        assert boxed == typed
        assert boxed[0]["text"] == "You send Bob a message: by the box two lines"
        assert boxed[1]["via"] == [{"id": alice.player, "name": "Alice"}]
    # Sending to an offline recipient confirms delivery identically whether gagged or not.
    with alice.connected() as mine:
        for gagged in ([], [objref(alice.player)]):
            site.world(lambda server, g=gagged: server.db.set_value(bob.player, "gagged", g))
            assert alice.post(f"/api/inbox/{bob.player}", {"text": "later"}).status_code == 201
            assert [mine.event()["text"], mine.event()["text"]] == [
                "You send Bob a message: later",
                "Bob is not connected. Your message waits in their inbox.",
            ]
            mine.type("@send Bob later")
            assert mine.heard() == [
                "You send Bob a message: later",
                "Bob is not connected. Your message waits in their inbox.",
            ]


def test_the_commands_list_keeps_send_and_reply_for_tab_and_the_reminder(site, alice):
    # /api/commands exposes @send, @reply, @mail, and @read with their slot metadata for autocomplete.
    by = {(c["pattern"], c["object"]["id"]): c for c in alice.get("/api/commands").json()["commands"]}
    me = alice.player
    assert by[("@send <person> <text...>", me)]["slots"] == {"person": "player", "text": "text"}
    assert by[("@send <person>", me)]["slots"] == {"person": "player"}
    assert by[("@send <person>", me)]["description"] == "Send someone a message, to read when they like."
    assert by[("@reply <text...>", me)]["slots"] == {"text": "text"}
    assert by[("@reply", me)]["description"] == "Send a message to whoever sent you the latest one."
    assert by[("@mail", me)]["description"] == by[("@inbox", me)]["description"]
    assert by[("@read <person> before <number>", me)]["slots"] == {"person": "text", "number": "number"}


def test_a_reported_message_shows_in_the_admin_apis_reports_with_its_copy(site, alice, bob, wizard):
    assert alice.post(f"/api/inbox/{bob.player}", {"text": "you'll regret it"}).status_code == 201
    assert alice.post(f"/api/inbox/{bob.player}", {"text": "a second"}).status_code == 201
    made = bob.post(f"/api/inbox/{alice.player}/1/report", {"text": "a threat"})
    assert made.status_code == 201
    assert bob.post(f"/api/inbox/{alice.player}/2/report", {}).status_code == 429  # rate-limited to 1/min
    assert alice.post(f"/api/inbox/{bob.player}/1/report", {}).json() == {
        "error": "Message 1 is yours. You can report a message someone sent you."
    }
    [report] = wizard.get("/api/admin/reports").json()
    assert report == {
        "id": made.json()["report"],
        "reporter": {"id": bob.player, "name": "Bob", "login": "Bob"},
        "text": "a threat",
        "where": "The First Room",
        "created_at": ANY,
        "resolved": False,
        "resolved_at": None,
        "message": {
            "sender": {"id": alice.player, "name": "Alice"},
            "sent_at": ANY,
            "text": "you'll regret it",
        },
        "resolved_by": None,
        "note": "",
    }
    assert alice.get("/api/admin/reports").status_code == 403  # admin-only endpoint
    assert bob.delete(f"/api/inbox/{alice.player}").status_code == 204
    assert wizard.get("/api/admin/reports").json()[0]["message"]["text"] == "you'll regret it"  # preserved


def test_a_page_to_someone_not_connected_waits_in_their_messages(site, alice, bob):
    with alice.connected() as console:
        console.type("page Bob are you coming?")
        assert console.heard() == ["Bob is not connected. Your page waits in their messages."]
    assert bob.get("/api/inbox").json()["conversations"][0]["latest"] == theirs("are you coming?", 1)


def test_a_browser_that_takes_the_player_is_told_their_new_messages(site, alice, bob):
    assert alice.post(f"/api/inbox/{bob.player}", {"text": "hello"}).status_code == 201
    with bob.connected(leave=False):
        pass
    bob.new_page()  # new page taking over during grace receives unread snapshot
    with bob.connected(welcome=False) as console:
        told = []
        while {"type": "inbox", "unread": 1} not in told:
            told.append(console.event())
        assert {"type": "system", "text": "You have 1 new message. Type @read to read it."} in told


def test_no_download_of_an_account_holds_a_message(site, alice, bob, wizard):
    # Account and admin data exports contain only objects, never private inbox messages.
    assert alice.post(f"/api/inbox/{bob.player}", {"text": "the word is plover"}).status_code == 201
    assert bob.post(f"/api/inbox/{alice.player}", {"text": "and mine is xyzzy"}).status_code == 201
    for got in (
        alice.get("/api/account/export"),
        wizard.get(f"/api/admin/players/{alice.player}/export"),
        wizard.get(f"/api/admin/players/{bob.player}/export"),
    ):
        assert got.status_code == 200
        assert "plover" not in got.text and "xyzzy" not in got.text
