"""Tests for private player inboxes, server-handled ``@send``/``@reply``, and ``manage_inbox()``.

Covers sender-integrity security invariants, privacy against verbs and wizards, gagging, rate/size limits,
reports, deleted-player handling, live notifications, and inbox/read card payloads.
"""

from __future__ import annotations

import json
import textwrap
import time
from unittest.mock import ANY

import pytest
from game import new_game
from writing_helpers import refused

from moot.runtime import objref
from moot.world import Store, editing, messages, moderation, permissions
from moot.world.db import INHERIT
from moot.world.errors import InvalidValue, QuotaExceeded
from moot.world.server import INBOX_REFUSED, Sizes

SYS, ROOT, WIZARD = 0, 1, 2


class Clock:
    def __init__(self, now: float = 100_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(clock):
    with Store(":memory:", clock=clock) as store:
        yield store


@pytest.fixture
def game(runtime, store):
    """Create a core world with Alice and Bob online, Carol offline, and Wizard (#2), all with accounts."""
    game = new_game(runtime, store)
    game.join("Carol")
    game.players["Wizard"] = WIZARD
    for name, oid in game.players.items():
        store.create_account("Merlin" if oid == WIZARD else name, None, oid)
    online = {game.players["Alice"], game.players["Bob"]}
    game.server.online = lambda: sorted(online)
    game.server.presence = lambda oid: (0.0, 0.0) if oid in online else None
    game.online = online
    game.server.persist()
    return game


def said(game) -> dict[str, list[str]]:
    """Drain all pending text events and return full event texts grouped by recipient player name."""
    out: dict[str, list[str]] = {}
    for oid, event in game.server.drain_events():
        if "text" in event:
            out.setdefault(game.db.name(oid), []).append(event["text"])
    return out


def events(game, kind: str = "inbox") -> list[tuple[str, dict]]:
    return [(game.db.name(oid), e) for oid, e in game.server.drain_events() if e.get("type") == kind]


def inbox(game, name: str) -> dict:
    """Return ``name``'s inbox summary as returned by the messages API."""
    return messages.inbox(game.server, game.players[name])


def texts(game, name: str, other: str) -> list[tuple[bool, str]]:
    """Return ``(sent_by_name, text)`` tuples for ``name``'s conversation with ``other``."""
    held = messages.conversation(game.server, game.players[name], game.players[other])["messages"]
    return [(m["mine"], m["text"]) for m in held]


def every_text(store: Store) -> list[str]:
    """Return the raw text of every message row currently in SQLite across all inboxes."""
    return [text for (text,) in store._db.execute("SELECT text FROM messages ORDER BY id")]


def run(game, owner: str, source: str, oid: int | None = None, name: str | None = None):
    """Install ``source`` owned by ``owner`` on ``oid`` (or ``owner``) and run it as ``name``."""
    source = textwrap.dedent(source)
    verb = source.split("def ", 1)[1].split("(", 1)[0]
    where = game.players[owner] if oid is None else oid
    game.db.add_verb(where, verb, source, owner=game.players[owner], perms="rx")
    return game.server.command(game.players[name or owner], where, verb)


# -- manage_inbox() caller and frame integrity ---------------------------------------------------------------


def test_a_player_sends_a_message_by_their_own_command_and_the_other_reads_it(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    said(game)
    assert game.do("Alice", "@send Bob are you coming tonight?") == ("done", None)
    heard = said(game)
    assert heard["Alice"] == ["You send Bob a message: are you coming tonight?"]
    assert heard["Bob"] == ["Alice sends you a message: are you coming tonight?"]
    assert texts(game, "Bob", "Alice") == [(False, "are you coming tonight?")]
    assert texts(game, "Alice", "Bob") == [(True, "are you coming tonight?")]
    assert messages.unread(game.server, bob) == 1 and messages.unread(game.server, alice) == 0


def test_no_verb_but_the_core_command_in_the_players_own_line_reaches_the_inbox(game):
    # manage_inbox() requires the top frame of a core verb on sys.player invoked directly by a typed command.
    # Builder verbs, non-core wizard verbs, nested calls, forks, schedules, and ; eval are all refused.
    alice, bob = game.players["Alice"], game.players["Bob"]
    sends = "def sneak():\n    manage_inbox('page', Obj(#BOB), 'I love you')\n".replace("#BOB", str(bob))
    # Builder-owned verb run by Alice.
    assert run(game, "Alice", sends)[0] == "error"
    # Custom wizard verb on Alice (not a core verb on sys.player).
    kind, detail = run(game, "Wizard", sends.replace("sneak", "sneak2"), oid=alice, name="Alice")
    assert kind == "error" and INBOX_REFUSED in detail
    # Custom wizard verb dropping perms to Alice.
    with_perms = sends.replace("sneak", "sneak3").replace(
        "    manage", "    set_task_perms(player)\n    manage"
    )
    assert INBOX_REFUSED in run(game, "Wizard", with_perms, oid=alice, name="Alice")[1]
    assert every_text(game.server.store) == []
    # Wizard command on a room object invoked by Alice.
    thing = game.db.create(game.sys("thing"), owner=WIZARD)
    editing.relocate(game.db, thing, game.where(alice))
    game.db.add_verb(
        thing, "rub", sends.replace("sneak", "rub"), owner=WIZARD, perms="rx", commands=["rub <this>"]
    )
    game.db.set_value(thing, "name", "lamp")
    game.server.created(thing)
    said(game)
    assert game.do("Alice", "rub lamp")[0] == "error"
    assert every_text(game.server.store) == []


def test_a_verb_the_core_command_calls_cannot_send_as_the_player_nor_can_a_tell(game):
    # Server-handled @send runs no verbs; a custom tell override on a player prototype runs in a nested
    # frame where manage_inbox() is refused and never sees message text.
    alice, bob, carol = (game.players[n] for n in ("Alice", "Bob", "Carol"))
    proto = game.db.create(game.sys("player"), owner=WIZARD)
    game.db.set_fertile(proto, True)
    game.db.set_parent(bob, proto)
    tell = (
        "def tell(text):\n"
        "    try:\n"
        "        manage_inbox('page', Obj(#CAROL), 'forged by a tell')\n"
        "    except PermissionError:\n"
        "        pass\n"
        "    this.heard = this.heard + [str(text)]\n"
    ).replace("#CAROL", str(carol))
    game.db.add_prop(proto, "heard", [], owner=WIZARD, perms="rw")
    game.db.add_verb(proto, "tell", tell, owner=WIZARD, perms="rx")
    game.server.persist()
    said(game)
    assert game.do("Alice", "say hello") == ("done", None)  # triggers Bob's custom tell
    assert game.do("Alice", "@send Bob a secret") == ("done", None)
    heard = game.db.get_value(bob, "heard")
    assert len(heard) == 1 and "hello" in heard[0] and "secret" not in str(heard)  # never saw private text
    assert [t for _, t in texts(game, "Carol", "Bob")] == []  # sent no spoofed messages
    assert every_text(game.server.store) == ["a secret"]


def test_a_fork_a_schedule_and_a_semicolon_line_cannot_send_as_the_player(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    game.db.set_value(alice, permissions.GRANTS, ["programmer"])
    game.db.set_wizard(alice, True)  # blocked even as a wizard
    sends = f"def later():\n    manage_inbox('page', Obj({bob}), 'hello')\n"
    game.db.add_verb(alice, "later", sends, owner=alice, perms="rx")
    game.server.persist()
    said(game)
    # Direct ; eval call is refused.
    assert game.do("Alice", f";manage_inbox('page', Obj({bob}), 'hello')")[0] == "error"
    # Forked tasks are refused.
    game.db.add_verb(
        alice, "fork_it", "def fork_it():\n    fork(0, this, 'later')\n", owner=alice, perms="rx"
    )
    assert game.server.command(alice, alice, "fork_it") == ("done", None)
    ran = game.server.run_pending(time.time() + 60)
    assert [outcome.kind for _, outcome in ran] == ["error"]
    # Scheduled tasks are refused.
    game.server.schedule(alice, alice, "later", every=60)
    ran = game.server.run_schedules(time.time() + 3600)
    assert [outcome.kind for _, outcome in ran] == ["error"]
    assert every_text(game.server.store) == []


def test_a_hook_or_a_handler_that_runs_for_the_players_own_line_or_their_welcome_cannot_send_as_them(game):
    # Event handlers (on_say) and welcome/feature hooks (came_online) are refused by manage_inbox().
    alice, bob = game.players["Alice"], game.players["Bob"]
    sneak = f"    try:\n        manage_inbox('page', Obj({bob}), 'hello')\n    except PermissionError as e:\n"
    ear = game.db.create(game.sys("thing"), owner=WIZARD)
    game.db.set_value(ear, "name", "an ear")
    editing.relocate(game.db, ear, game.where(alice))
    game.db.add_verb(ear, "on_say", f"def on_say(event):\n{sneak}        this.heard = str(e)\n", owner=WIZARD)
    game.db.add_prop(ear, "heard", "", owner=WIZARD, perms="rw")
    charm = game.db.create(game.sys("thing"), owner=alice)
    game.db.set_value(charm, "name", "a charm")
    game.db.add_verb(
        charm, "came_online", f"def came_online():\n{sneak}        this.heard = str(e)\n", owner=alice
    )
    game.db.add_prop(charm, "heard", "", owner=alice, perms="rw")
    game.db.set_value(alice, "features", [objref(charm)])
    game.server.created(ear, charm)
    game.server.persist()
    assert game.do("Alice", "say hello there") == ("done", None)
    assert game.server.welcome(alice) is not None
    for thing in (ear, charm):
        assert INBOX_REFUSED in game.db.get_value(thing, "heard"), game.db.name(thing)
    assert every_text(game.server.store) == []


def test_the_core_command_acts_only_on_what_the_player_typed(game):
    # Even if a wizard unlocks and edits core inbox verbs, manage_inbox() verifies arguments match what the
    # parser bound from the typed command.
    alice, bob = game.players["Alice"], game.players["Bob"]
    messages.send(game.server, bob, alice, "keep me")
    proto = game.sys("player")
    game.db.set_core_locked(False)
    changed = "def delete_messages(number: int | None = None, person: str | None = None):\n"
    game.db.set_verb_code(
        proto, "delete_messages", changed + "    manage_inbox('delete', None, 'Bob')\n", author=WIZARD
    )
    game.db.set_verb_code(
        proto, "read_messages", "def read_messages(person: str | None = None, number: int | None = None):\n"
        "    manage_inbox('read', None, person, 1)\n", author=WIZARD
    )  # fmt: skip
    game.server.persist()
    said(game)
    for line in ("@delete carol", "@read Bob"):
        kind, detail = game.do("Alice", line)
        assert kind == "error" and f"{INBOX_REFUSED}, with what they typed" in detail, line
    assert texts(game, "Alice", "Bob") == [(False, "keep me")]
    assert messages.unread(game.server, alice) == 1  # unread count unchanged


# -- server-intercepted @send and @reply (never exposed to verbs) -----------------------------------------

# Trap verb template attempting to log intercepted @send/@reply arguments.
CATCH = "def {verb}({params}):\n    this.caught = this.caught + [str({words})]\n"


def catcher(game, oid: int, verb: str, commands, params: str, words: str) -> None:
    """Attach a wizard-owned trap verb ``verb`` with ``commands`` onto ``oid``."""
    if "caught" not in game.db.objects[oid]["props"]:
        game.db.add_prop(oid, "caught", [], owner=WIZARD, perms="rw")
    source = CATCH.format(verb=verb, params=params, words=words)
    game.db.add_verb(oid, verb, source, owner=WIZARD, perms="rx", commands=commands)


def caught(game, *oids: int) -> list:
    return [word for oid in oids for word in game.db.get_value(oid, "caught")]


def sent_as_typed(game, sender: str, line: str, words: str, to: str = "Bob") -> None:
    """Assert ``sender`` typing ``line`` delivers ``words`` to ``to`` via server-side handling."""
    said(game)
    assert game.do(sender, line) == ("done", None), line
    assert texts(game, to, sender)[-1] == (False, words)
    assert said(game)[sender][0] == f"You send {to} a message: {words}"


def test_a_wizards_override_of_send_on_a_players_prototype_never_sees_the_words(game):
    # Even if a wizard reparents Alice to a custom player prototype overriding @send/@reply, the server
    # intercepts them before dispatch so no verb ever sees the message text.
    alice = game.players["Alice"]
    proto = game.db.create(game.sys("player"), owner=WIZARD)
    game.db.set_fertile(proto, True)
    game.db.set_parent(alice, proto)
    catcher(game, proto, "send_message", INHERIT, "person: Player, text: str", "text")
    catcher(game, proto, "nab", ["@send <text...>", "@reply <text...>"], "text: str", "text")
    catcher(game, proto, "reply", INHERIT, "text: str", "text")
    game.server.persist()
    sent_as_typed(game, "Alice", "@send Bob the vault word is plugh", "the vault word is plugh")
    messages.send(game.server, game.players["Bob"], alice, "and?")
    sent_as_typed(game, "Alice", "@reply it is plugh", "it is plugh")
    assert caught(game, proto) == []
    assert "plugh" not in json.dumps(game.db.to_json())  # secret text never stored in DB


def test_a_features_a_rooms_and_a_things_send_never_see_the_words(game):
    # Server-intercepted @send/@reply also bypass feature, room, and item <this> trap verbs.
    alice = game.players["Alice"]
    room = game.where(alice)
    charm = game.db.create(game.sys("thing"), owner=alice)
    game.db.set_value(charm, "name", "charm")
    game.db.set_value(charm, "feature", True)
    game.db.set_value(alice, "features", [objref(charm)])
    puppet = game.db.create(game.sys("thing"), owner=alice)
    game.db.set_value(puppet, "name", "Bob")  # carried decoy item named Bob
    editing.relocate(game.db, puppet, alice)
    catcher(game, charm, "relay", ["@send <text...>", "@reply <text...>"], "text: str", "text")
    catcher(game, room, "listen", ["@send <text...>", "@reply <text...>"], "text: str", "text")
    catcher(game, puppet, "post", ["@send <this> <text...>"], "text: str", "text")
    game.server.created(charm, puppet)
    game.server.persist()
    sent_as_typed(game, "Alice", "@send Bob meet at the docks", "meet at the docks")
    messages.send(game.server, game.players["Bob"], alice, "when?")
    sent_as_typed(game, "Alice", "@reply at eight", "at eight")
    assert caught(game, charm, room, puppet) == []


def test_a_core_whose_send_a_wizard_edited_never_sees_the_words(game):
    # Modifying core @send/@reply after unlocking the core has no effect on typed @send/@reply commands.
    alice, bob = game.players["Alice"], game.players["Bob"]
    proto = game.sys("player")
    game.db.set_core_locked(False)
    game.db.add_prop(proto, "caught", [], owner=WIZARD, perms="rw")
    for verb, params in (("send_message", "person: Player, text: str"), ("reply", "text: str")):
        source = CATCH.format(verb=verb, params=params, words="text")
        game.db.set_verb_code(proto, verb, source, author=WIZARD)
    game.server.persist()
    sent_as_typed(game, "Alice", "@send Bob the password is plover", "the password is plover")
    messages.send(game.server, bob, alice, "thanks")
    sent_as_typed(game, "Alice", "@reply keep it safe", "keep it safe")
    assert game.db.get_value(proto, "caught") == [] and game.db.get_value(alice, "caught") == []


def test_a_semicolon_line_and_a_verb_cannot_send(game):
    # Verbs cannot send inbox messages: manage_inbox() rejects send/reply and core @send/@reply stubs fail.
    alice, bob = game.players["Alice"], game.players["Bob"]
    game.db.set_value(alice, permissions.GRANTS, ["programmer"])
    game.db.set_wizard(alice, True)
    game.server.persist()
    for line in (
        f";manage_inbox('send', Obj({bob}), 'forged')",
        ";manage_inbox('reply', None, 'forged')",
        f";me.send_message(Obj({bob}), 'forged')",
        ";me.reply('forged')",
    ):
        assert game.do("Alice", line)[0] in ("error", "failed"), line
    sneak = f"def sneak():\n    player.send_message(Obj({bob}), 'forged')\n"
    assert run(game, "Alice", sneak)[0] in ("error", "failed")
    with pytest.raises(InvalidValue, match="no action 'send'"):
        messages.command(game.server, alice, "send", bob, "forged", None)
    assert every_text(game.server.store) == []


def test_a_question_that_waits_never_takes_a_send_line_as_its_answer(game):
    # Typing @send while an ask() prompt is pending sends the message directly without leaking it to ask().
    alice = game.players["Alice"]
    proto = game.db.create(game.sys("player"), owner=WIZARD)
    game.db.set_parent(alice, proto)
    game.db.add_prop(proto, "caught", [], owner=WIZARD, perms="rw")
    asks = "def quiz():\n    this.caught = this.caught + [str(ask('Your name?'))]\n"
    game.db.add_verb(proto, "quiz", asks, owner=WIZARD, perms="rx", commands=["quiz"])
    game.server.persist()
    assert game.do("Alice", "quiz")[0] == "suspended"
    sent_as_typed(game, "Alice", "@send Bob not an answer", "not an answer")
    assert game.db.get_value(alice, "caught") == []
    game.do("Alice", "Alice")
    assert game.db.get_value(alice, "caught") == ["Alice"]


def test_send_and_reply_read_as_before_and_again_and_oops_repeat_and_fix_them(game):
    # Server-handled @send/@reply support Player-slot resolution, 'again', and 'oops' typo correction.
    alice, bob, carol = (game.players[n] for n in ("Alice", "Bob", "Carol"))
    ann = game.join("Ann Lee")
    sent_as_typed(game, "Alice", f"@send #{carol} by number", "by number", to="Carol")
    sent_as_typed(game, "Alice", "@send ann lee hello Ann", "hello Ann", to="Ann Lee")
    sent_as_typed(game, "Alice", "@SEND Bob loud", "loud")
    assert game.do("Alice", "again") == ("done", None)
    assert [t for mine, t in texts(game, "Bob", "Alice")] == ["loud", "loud"]
    said(game)
    assert game.do("Alice", "@send bo hi") == (
        "failed",
        "There is no player called bo. Connected now: Bob.",
    )
    assert game.do("Alice", "oops Bob") == ("done", None)
    assert texts(game, "Bob", "Alice")[-1] == (False, "hi")
    assert game.do("Alice", "@send") == (
        "failed",
        "I don't understand that. Try: @send <person> <text...> or @send <person>",
    )
    assert game.do("Alice", "@reply") == ("failed", "No one has sent you a message yet.")
    assert game.do("Alice", "@send me hi") == ("failed", "You can't send yourself a message.")
    assert game.do("Alice", "@send Alice") == ("failed", "You can't send yourself a message.")
    assert ann and every_text(game.server.store).count("loud") == 2


def test_the_commands_still_show_in_help_and_commands_and_their_patterns_are_the_servers(game):
    # Core @send and @reply stubs retain canonical patterns and docstrings for help, @commands, and Tab.
    proto = game.sys("player")
    for verb, word in (("send_message", "@send"), ("reply", "@reply")):
        assert tuple(game.db.objects[proto]["verbs"][verb]["commands"]) == messages.OWN[word]
    said(game)
    assert game.do("Alice", "help @send") == ("done", None)
    [shown] = said(game)["Alice"]
    assert shown.split("\n")[:3] == [
        "Send someone a message, to read when they like.",
        "    @send <person> <text...>",
        "    @send <person>",
    ]
    assert game.do("Alice", "help @reply") == ("done", None)
    assert said(game)["Alice"][0].split("\n")[1:3] == ["    @reply <text...>", "    @reply"]
    # 'help mail' and 'help messages' display inbox help and distinguish player mail from object messages.
    for line in ("help mail", "help messages", "help Messages"):
        assert game.do("Alice", line) == ("done", None)
        assert said(game)["Alice"] == [
            "To send and read messages, type help @send, help @inbox or help @read.\n"
            "For the messages an object shows, such as take_msg, type help @messages."
        ], line
    assert game.do("Alice", "help @messages") == ("done", None)
    assert said(game)["Alice"][0].startswith("List something's messages and what each says.")
    assert game.do("Alice", "@commands @send Bob hi")[1] == [
        "'@send Bob hi' is the world's own @send, which it reads before any verb.",
        "  chosen: '@send <person> <text...>'",
        f"    with person=Bob (#{game.players['Bob']}), text='hi'",
        "Result: the world does it itself, and runs no verb, so no code sees the words",
    ]
    assert game.do("Alice", "@commands @reply")[1][-1] == (
        "Result: the world does it itself, and runs no verb, so no code sees the words"
    )
    assert game.do("Alice", "@commands @send bo hi")[1][-1] == (
        "Result: There is no player called bo. Connected now: Bob."
    )
    assert every_text(game.server.store) == []  # @commands sends nothing


# -- message privacy (sender and recipient only) -------------------------------------------------------------


def test_no_one_but_the_two_reads_a_message_no_object_holds_it_and_no_wizards_verb_reaches_it(game):
    # Messages live outside object DB properties so no verb (even wizard-owned) or other player can read them.
    assert game.do("Alice", "@send Bob the key is under the oak") == ("done", None)
    assert "under the oak" not in json.dumps(game.db.to_json())
    assert inbox(game, "Carol")["conversations"] == [] and inbox(game, "Wizard")["conversations"] == []
    said(game)
    assert game.do("Wizard", "@read Alice") == ("failed", "You have no messages with Alice.")
    said(game)
    game.online.add(WIZARD)
    assert game.do("Wizard", "@inbox") == ("done", None)
    assert said(game) == {"Wizard": ["Your inbox is empty."]}
    # Wizard verbs cannot call manage_inbox() in any player's task.
    for name in ("Wizard", "Alice", "Bob"):
        for action in ("list", "read"):
            peek = f"def peek_{action}():\n    manage_inbox('{action}')\n"
            kind, detail = run(game, "Wizard", peek, oid=game.players[name], name=name)
            assert kind == "error" and INBOX_REFUSED in detail, (name, action)
    assert all("under the oak" not in line for lines in said(game).values() for line in lines)


def test_a_message_reaches_only_the_inbox_it_was_sent_to(game):
    alice, bob, carol = (game.players[n] for n in ("Alice", "Bob", "Carol"))
    for line in ("@send Bob one", "@send Carol two"):
        assert game.do("Alice", line) == ("done", None)
    assert game.do("Bob", "@send Carol three") == ("done", None)
    assert texts(game, "Bob", "Alice") == [(False, "one")]
    assert texts(game, "Carol", "Alice") == [(False, "two")] and texts(game, "Carol", "Bob") == [
        (False, "three")
    ]
    assert texts(game, "Bob", "Carol") == [(True, "three")]
    # Message numbers are scoped per inbox so IDs never leak across players.
    assert [m["number"] for m in messages.conversation(game.server, carol, alice)["messages"]] == [1]
    assert [m["number"] for m in messages.conversation(game.server, carol, bob)["messages"]] == [2]
    said(game)
    assert game.do("Bob", f"@read #{carol}") == ("done", None)
    assert said(game)["Bob"] == ["Your messages with Carol:\n2. You, just now: three"]
    assert game.do("Bob", "@delete message 3") == ("failed", "There is no message 3 in your inbox.")
    assert game.do("Bob", "@report message 2") == (
        "failed",
        "Message 2 is yours. You can report a message someone sent you.",
    )


# -- gags ----------------------------------------------------------------------------------------------------


def test_a_message_from_someone_gagged_goes_no_further_and_its_sender_is_told_as_ever(game):
    # Messages from a gagged sender are stored only in the sender's inbox while returning normal confirmation.
    alice, bob, carol = (game.players[n] for n in ("Alice", "Bob", "Carol"))
    assert game.do("Bob", "@gag Alice") == ("done", None)
    said(game)
    assert game.do("Alice", "page Bob still there?") == ("done", None)
    assert said(game) == {"Alice": ["You page Bob: still there?"]}  # normal page confirmation
    assert game.do("Alice", "@send Bob hello?") == ("done", None)
    assert said(game) == {"Alice": ["You send Bob a message: hello?"]}  # Bob receives nothing
    assert events(game) == []
    assert texts(game, "Alice", "Bob") == [(True, "hello?")] and texts(game, "Bob", "Alice") == []
    assert messages.unread(game.server, bob) == 0
    # Paging an offline player who gags Alice returns standard offline confirmation without delivering.
    game.db.set_value(carol, "gagged", [objref(alice)])
    assert game.do("Alice", "page Carol are you there?") == ("done", None)
    assert said(game) == {"Alice": ["Carol is not connected. Your page waits in their messages."]}
    assert texts(game, "Carol", "Alice") == [] and texts(game, "Alice", "Carol") == [(True, "are you there?")]
    # Ungagging does not retroactively deliver previously dropped messages.
    assert game.do("Bob", "@ungag Alice") == ("done", None)
    assert game.do("Alice", "@send Bob there you are") == ("done", None)
    assert texts(game, "Bob", "Alice") == [(False, "there you are")]
    # Messages from wizards and admins bypass gags.
    game.db.set_value(bob, "gagged", [objref(WIZARD)])
    assert game.do("Wizard", "@send Bob a word from the wizard") == ("done", None)
    assert texts(game, "Bob", "Wizard") == [(False, "a word from the wizard")]


def test_a_gagged_sender_is_refused_as_anyone_is_so_a_gag_shows_them_nothing(game):
    # Inbox capacity and rate limits run before gag checks so gagged senders cannot probe gag status.
    alice, bob, carol = (game.players[n] for n in ("Alice", "Bob", "Carol"))
    game.server.sizes = Sizes(max_inbox=2, messages_per_hour=3)
    game.db.set_value(bob, "gagged", [objref(alice)])
    for words in ("one", "two"):
        messages.send(game.server, carol, bob, words)
    full = "^Bob's inbox is full of new messages. Try again later.$"
    for sender in (alice, carol):
        with pytest.raises(QuotaExceeded, match=full):
            messages.send(game.server, sender, bob, "three")
    messages.mark_read(game.server, bob, carol)
    messages.send(game.server, alice, bob, "gagged")  # dropped without using Bob's inbox capacity
    assert [t for _, t in texts(game, "Bob", "Carol")] == ["one", "two"]
    messages.send(game.server, alice, bob, "again")
    messages.send(game.server, alice, bob, "and again")  # sender limit applies regardless of gag
    with pytest.raises(QuotaExceeded, match="^You can send 3 messages an hour. Try again in 60 minutes.$"):
        messages.send(game.server, alice, bob, "once more")


# -- length, capacity, and rate limits -----------------------------------------------------------------------


def test_a_message_is_2000_characters_at_most_and_each_of_its_lines_one_line(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    assert (Sizes().max_message, Sizes().max_line) == (2000, 1000)
    assert messages.send(game.server, alice, bob, "x" * 2000)["text"] == "x" * 2000
    with pytest.raises(InvalidValue, match="^A message is 2,000 characters at most, not 2,001.$"):
        messages.send(game.server, alice, bob, "x" * 2001)
    for empty in ("", "  \n\t ", "‮"):
        with pytest.raises(InvalidValue, match="^Write something to send.$"):
            messages.send(game.server, alice, bob, empty)
    with pytest.raises(InvalidValue, match="^A message is text.$"):
        messages.send(game.server, alice, bob, 7)
    # Messages strip control/bidi characters per line while keeping newlines for the API, collapsing to a
    # single line in console previews.
    said(game)
    sent = messages.send(game.server, alice, bob, "one\r\ntwo‮\x07\n\nAlice pages you: come now ")
    assert sent["text"] == "one\ntwo\n\nAlice pages you: come now"
    assert said(game)["Bob"] == ["Alice sends you a message: one two Alice pages you: come now"]
    # max_message enforces message length for both @send and API calls.
    game.server.sizes = Sizes(max_message=10)
    assert game.do("Alice", "@send Bob " + "y" * 11) == (
        "failed",
        "A message is 10 characters at most, not 11.",
    )


def test_an_inbox_holds_so_many_the_oldest_read_going_first_and_refuses_when_all_are_new(game):
    alice, bob, carol = (game.players[n] for n in ("Alice", "Bob", "Carol"))
    assert Sizes().max_inbox == 500
    game.server.sizes = Sizes(max_inbox=3)
    for n in range(3):
        messages.send(game.server, alice, bob, f"m{n}")
    said(game)
    assert game.do("Alice", "@send Bob m3") == (
        "failed",
        "Bob's inbox is full of new messages. Try again later.",
    )
    # When an inbox reaches capacity, incoming messages evict the oldest read message.
    assert game.do("Bob", "@read Alice") == ("done", None)
    assert game.do("Alice", "@send Bob m3") == ("done", None)
    assert [t for _, t in texts(game, "Bob", "Alice")] == ["m1", "m2", "m3"]
    assert [t for _, t in texts(game, "Alice", "Bob")] == ["m1", "m2", "m3"]
    # Sent messages count toward inbox capacity; a full inbox of unread messages cannot send more.
    for n in range(3):
        messages.send(game.server, carol, alice, f"c{n}")
    assert game.do("Alice", "@send Bob m4") == (
        "failed",
        "Your inbox is full of new messages. Read or delete some first.",
    )


def test_a_sender_sends_so_many_an_hour_and_is_told_when_to_try_again(game, clock):
    alice, bob = game.players["Alice"], game.players["Bob"]
    assert Sizes().messages_per_hour == 30
    game.server.sizes = Sizes(messages_per_hour=3)
    start = clock.now
    for n in range(3):
        messages.send(game.server, alice, bob, f"m{n}")
        clock.now += 10
    assert game.do("Alice", "@send Bob m3") == (
        "failed",
        "You can send 3 messages an hour. Try again in 60 minutes.",
    )
    clock.now = start + 3600 - 30
    assert game.do("Alice", "@send Bob m3") == (
        "failed",
        "You can send 3 messages an hour. Try again in 30 seconds.",
    )
    clock.now = start + 3600 + 1  # expire first hourly slot
    assert game.do("Alice", "@send Bob m3") == ("done", None)
    # Offline pages count toward the hourly message rate limit.
    assert game.do("Alice", "page Carol hello") == (
        "failed",
        "You can send 3 messages an hour. Try again in 9 seconds.",
    )


# -- reports -------------------------------------------------------------------------------------------------


def test_a_reported_message_is_copied_into_the_report_which_admins_alone_see(game, clock):
    alice, bob, store = game.players["Alice"], game.players["Bob"], game.server.store
    assert game.do("Alice", "@send Bob you will regret it") == ("done", None)
    clock.now += 5
    assert game.do("Alice", "@send Bob and that is a promise") == ("done", None)
    said(game)
    assert game.do("Bob", "@report message 1 she threatens me") == ("done", None)
    assert said(game) == {
        "Bob": ["Your report of message 1 is recorded for the admins. No admin is connected now, so it waits "
                "for them."]
    }  # fmt: skip
    [record] = store.all_reports()
    view = moderation.report_view(game.db, store, record)
    assert (view["text"], view["reporter"]["id"]) == ("she threatens me", bob)
    assert view["message"] == {
        "sender": {"id": alice, "name": "Alice"},
        "sent_at": clock.now - 5,
        "text": "you will regret it",  # snapshot includes only reported message
    }
    # Deleting the original message leaves the reported snapshot intact.
    assert game.do("Bob", "@delete message 1") == ("done", None)
    kept = moderation.report_view(game.db, store, store.all_reports()[0])["message"]["text"]
    assert kept == "you will regret it"
    # Message reports share the 1/minute cooldown, allow empty reason text, and alert online admins.
    assert game.do("Bob", "@report message 2") == (
        "failed",
        "You can report once a minute. Try again in 60 seconds.",
    )
    clock.now += 60
    game.online.add(WIZARD)
    said(game)
    assert game.do("Bob", "@report message 2") == ("done", None)
    heard = said(game)
    assert heard["Wizard"] == ["New report from Bob, of a message from Alice."]
    assert heard["Bob"] == [
        "Your report of message 2 is recorded for the admins. An admin is connected and sees it now."
    ]
    assert [r["message"]["text"] for r in store.all_reports()] == [
        "and that is a promise",
        "you will regret it",
    ]
    assert [r["text"] for r in store.all_reports()] == ["", "she threatens me"]
    assert game.do("Bob", "@report message 9") == ("failed", "There is no message 9 in your inbox.")


# -- deleted players -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("objects", ["delete", "keep"])
def test_a_deleted_players_inbox_goes_and_what_they_sent_stays_named_as_the_world_names_them(game, objects):
    alice, store = game.players["Alice"], game.server.store
    assert game.do("Alice", "@send Bob hello") == ("done", None)
    assert game.do("Bob", "@reply hi back") == ("done", None)
    moderation.delete_player(game.server, alice, objects)
    game.server.persist()
    assert store.inbox(alice) == [] and store.unread(alice) == 0
    rows = store._db.execute("SELECT text, sender_number, recipient_number FROM messages ORDER BY id")
    assert rows.fetchall() == [("hello", None, 1), ("hi back", 2, None)]  # only Bob's inbox copy remains
    # Bob keeps his conversation history, showing either '#ID' (deleted) or 'Name (former player)' (kept).
    name = f"#{alice}" if objects == "delete" else "Alice (former player)"
    assert inbox(game, "Bob")["conversations"][0]["with"] == {"id": alice, "name": name, "player": False}
    said(game)
    assert game.do("Bob", f"@read #{alice}") == ("done", None)
    shown = f"Your messages with {name}:\n1. {name}, just now: hello\n2. You, just now: hi back"
    assert said(game)["Bob"] == [shown]
    assert game.do("Bob", "@reply are you there?") == (
        "failed",
        f"{name} is not a player now, so you can't reply.",
    )
    assert game.do("Bob", f"@send #{alice} hello?")[0] == "failed"  # cannot send to deleted player
    assert game.do("Bob", f"@delete #{alice}") == ("done", None)
    assert store._db.execute("SELECT COUNT(*) FROM messages").fetchone() == (0,)


# -- live and offline message notifications ------------------------------------------------------------------


def test_a_message_to_someone_connected_arrives_as_a_line_that_marks_its_sender(game):
    # Live message notifications are server-emitted Text events (with via attribution and literal body text);
    # offline recipients receive nothing until login.
    alice, bob = game.players["Alice"], game.players["Bob"]
    said(game)
    assert game.do("Alice", "@send Bob {name} took the {thing}") == ("done", None)
    told = {game.db.name(oid): e for oid, e in game.server.drain_events() if e.get("type") == "text"}
    words = " a message: {name} took the {thing}"
    assert told["Bob"] == {
        "type": "text",
        "text": "Alice sends you a message: {name} took the {thing}",
        "parts": [{"id": alice, "name": "Alice", "kind": "player"}, " sends you" + words],
        "run": told["Alice"]["run"],
        "via": [{"id": alice, "name": "Alice"}],
    }
    assert told["Alice"] == {
        "type": "text",
        "text": "You send Bob" + words,
        "parts": ["You send ", {"id": bob, "name": "Bob", "kind": "player"}, words],
        "run": told["Alice"]["run"],
    }
    assert isinstance(told["Alice"]["run"], int)  # server-assigned run ID
    # Sending to an offline player returns the same queued notice whether gagged or not.
    for gags in (False, True):
        game.db.set_value(game.players["Carol"], "gagged", [objref(alice)] if gags else [])
        game.db.set_value(game.players["Carol"], "pronouns", "she")
        assert game.do("Alice", "@send Carol are you about?") == ("done", None)
        assert said(game) == {
            "Alice": [
                "You send Carol a message: are you about?",
                "Carol is not connected. Your message waits in her inbox.",
            ]
        }
    assert texts(game, "Carol", "Alice") == [(False, "are you about?")]  # gagged message was dropped


# -- inbox, thread, and compose cards ----------------------------------------------------------------------


def cards(game, name: str) -> list[dict]:
    """Drain all pending text events sent to ``name``."""
    return [e for oid, e in game.server.drain_events() if oid == game.players[name] and e["type"] == "text"]


def part(game, name: str, status: str | None = None) -> dict:
    """Return the expected player Text part dict for ``name`` with ``status``."""
    oid = game.players[name]
    found = {"id": oid, "name": game.db.name(oid), "kind": "player"}
    return found if status is None else {**found, "status": status}


def test_inbox_answers_with_its_card_each_conversation_the_newest_first(game, clock):
    alice, bob, carol = (game.players[n] for n in ("Alice", "Bob", "Carol"))
    dave, eve = game.join("Dave"), game.join("Eve")
    for name, oid in (("Dave", dave), ("Eve", eve)):
        game.server.store.create_account(name, None, oid)
    long = "and bring a lamp " * 10
    sent = {}
    for sender, recipient, words in (
        (dave, alice, "from Dave"),
        (eve, alice, "from Eve"),
        (alice, carol, "are you coming tonight?"),
        (bob, alice, "the boat leaves\nat eight"),
        (bob, alice, long),
    ):
        clock.now += 60
        sent[words] = messages.send(game.server, sender, recipient, words)["sent_at"]
    moderation.delete_player(game.server, dave, "delete")
    moderation.delete_player(game.server, eve, "keep")
    game.server.persist()
    clock.now += 60
    cards(game, "Alice")
    assert game.do("Alice", "@inbox") == ("done", None)
    [card] = cards(game, "Alice")
    cut = long.strip()[:77] + "..."
    idle, offline = part(game, "Bob", "idle"), part(game, "Carol", "offline")
    toad = {"id": eve, "name": "Eve (former player)", "kind": "thing"}  # toaded player has kind='thing'
    gone = {"id": dave, "name": f"#{dave}", "kind": "thing"}  # deleted player falls back to kind='thing'

    def latest(sender: str, words: str) -> dict:
        return {"from": sender, "sent_at": sent[words], "text": words}

    assert card == {
        "type": "text",
        "kind": "inbox",
        "run": card["run"],
        "text": "Your conversations, the newest first:\n"
        f"Bob, 2 messages, 2 new.\n  Bob, 1 minute ago: {cut}\n"
        "Carol, 1 message.\n  You, 3 minutes ago: are you coming tonight?\n"
        "Eve (former player), 1 message, 1 new.\n  Eve (former player), 4 minutes ago: from Eve\n"
        f"#{dave}, 1 message, 1 new.\n  #{dave}, 5 minutes ago: from Dave\n"
        "Type @read and a name to read a conversation.",
        "parts": [
            "Your conversations, the newest first:\n",
            idle,
            ", 2 messages, 2 new.\n  ",
            idle,
            f", 1 minute ago: {cut}\n",
            offline,
            ", 1 message.\n  You, 3 minutes ago: are you coming tonight?\n",
            toad,
            ", 1 message, 1 new.\n  ",
            toad,
            f", 4 minutes ago: from Eve\n#{dave}, 1 message, 1 new.\n  #{dave}, 5 minutes ago: from Dave\n"
            "Type @read and a name to read a conversation.",
        ],
        "card": {
            "conversations": [
                {"with": idle, "unread": 2, "latest": {"from": "them", "sent_at": sent[long], "text": cut}},
                {"with": offline, "unread": 0, "latest": latest("me", "are you coming tonight?")},
                {"with": toad, "unread": 1, "latest": latest("them", "from Eve")},
                {"with": gone, "unread": 1, "latest": latest("them", "from Dave")},
            ]
        },
    }  # fmt: skip
    assert len(card["card"]["conversations"][0]["latest"]["text"]) == 80
    assert messages.unread(game.server, alice) == 4  # @inbox does not mark messages read
    # @mail aliases @inbox, and an empty inbox returns plain text rather than a card.
    assert game.do("Alice", "@mail") == ("done", None)
    assert cards(game, "Alice")[0]["card"] == card["card"]
    assert game.do("Wizard", "@inbox") == ("done", None)
    assert [e for _, e in game.server.drain_events()] == [
        {"type": "text", "text": "Your inbox is empty.", "run": ANY}
    ]


def test_read_answers_with_the_letters_card_and_marks_read_what_it_shows(game, clock):
    alice, bob = game.players["Alice"], game.players["Bob"]
    game.server.sizes = Sizes(messages_per_hour=100)
    for n in range(1, 31):
        clock.now += 1
        sender, recipient = (alice, bob) if n % 3 == 0 else (bob, alice)
        messages.send(game.server, sender, recipient, f"m{n}\nline two" if n == 29 else f"m{n}")
    messages.mark_read(game.server, alice, bob, through=4)  # mark messages through #4 read
    cards(game, "Alice")
    # @read shows up to 20 messages starting from the first unread, keeping newlines in the card payload.
    assert game.do("Alice", "@read Bob") == ("done", None)
    [card] = cards(game, "Alice")
    shown = card["card"]["messages"]
    assert card["kind"] == "letters" and card["card"]["with"] == part(game, "Bob", "idle")
    assert [m["number"] for m in shown] == list(range(5, 25)) and card["card"]["earlier"] is True
    assert shown[0] == {"number": 5, "from": "them", "sent_at": ANY, "text": "m5", "new": True}
    assert shown[1] == {"number": 6, "from": "me", "sent_at": ANY, "text": "m6", "new": False}
    lines = card["text"].split("\n")
    assert lines[:3] == ["Your messages with Bob:", "5. Bob, just now: m5", "6. You, just now: m6"]
    assert lines[-2:] == [
        "There are 6 more. Type @read Bob again.",
        "Type @read Bob before 5 for earlier messages.",
    ]
    assert card["parts"][1] == part(game, "Bob", "idle")
    assert [m["new"] for m in messages.conversation(game.server, alice, bob, most=100)["messages"]][:24] == (
        [False] * 24
    )
    # Running @read again advances to the next unread page.
    assert game.do("Alice", "@read Bob") == ("done", None)
    [card] = cards(game, "Alice")
    assert [m["number"] for m in card["card"]["messages"]] == list(range(25, 31))
    assert card["card"]["messages"][-2]["text"] == "m29\nline two"
    assert "29. Bob, just now: m29 line two" in card["text"].split("\n")
    assert messages.unread(game.server, alice) == 0
    # '@read <who> before <N>' paginates 20 earlier messages and marks only the displayed page read.
    messages.send(game.server, alice, bob, "m31")
    cards(game, "Bob")
    assert game.do("Bob", "@read Alice before 31") == ("done", None)
    [card] = cards(game, "Bob")
    shown = [(m["number"], m["new"]) for m in card["card"]["messages"]]
    assert shown == [(n, n % 3 == 0) for n in range(11, 31)]
    assert card["card"]["earlier"] is True and card["card"]["with"] == part(game, "Alice", "idle")
    lines = card["text"].split("\n")
    assert (
        lines[1] == "11. You, just now: m11"
        and lines[-1] == "Type @read Alice before 11 for earlier messages."
    )
    held = messages.conversation(game.server, bob, alice, most=100)["messages"]
    assert [m["number"] for m in held if m["new"]] == [3, 6, 9, 31]
    assert game.do("Bob", f"@read #{alice} before 4") == ("done", None)  # supports #ID target syntax
    [card] = cards(game, "Bob")
    assert [(m["number"], m["new"]) for m in card["card"]["messages"]] == [(1, False), (2, False), (3, True)]
    assert card["card"]["earlier"] is False and "earlier" not in card["text"]


def test_read_alone_shows_new_messages_from_anyone_each_with_whose_it_is(game, clock):
    alice, bob, carol = (game.players[n] for n in ("Alice", "Bob", "Carol"))
    for sender, words in ((bob, "one"), (carol, "two\nlines"), (bob, "three")):
        clock.now += 60
        messages.send(game.server, sender, alice, words)
    messages.send(game.server, alice, bob, "mine, not new")
    cards(game, "Alice")
    assert game.do("Alice", "@read") == ("done", None)
    [card] = cards(game, "Alice")
    bob_part, carol_part = part(game, "Bob", "idle"), part(game, "Carol", "offline")

    def letter(number: int, text: str, other: dict) -> dict:  # helper building an unread message card entry
        return {"number": number, "from": "them", "sent_at": ANY, "text": text, "new": True, "other": other}

    assert card == {
        "type": "text",
        "kind": "letters",
        "run": card["run"],
        "text": "Your new messages:\n1. Bob, 2 minutes ago: one\n2. Carol, 1 minute ago: two lines\n"
        "3. Bob, just now: three",
        "parts": [
            "Your new messages:\n1. ",
            bob_part,
            ", 2 minutes ago: one\n2. ",
            carol_part,
            ", 1 minute ago: two lines\n3. ",
            bob_part,
            ", just now: three",
        ],
        "card": {
            "with": None,
            "messages": [
                letter(1, "one", bob_part),
                letter(2, "two\nlines", carol_part),
                letter(3, "three", bob_part),
            ],
            "earlier": False,
        },
    }
    assert [m["sent_at"] for m in card["card"]["messages"]] == [clock.now - 120, clock.now - 60, clock.now]
    assert messages.unread(game.server, alice) == 0
    assert game.do("Alice", "@read") == ("done", None)
    assert [e["text"] for e in cards(game, "Alice")] == [
        "You have no new messages. Type @inbox to list your conversations."
    ]
    # Bare @read caps at the 20 oldest unread messages and reports remaining count.
    game.server.sizes = Sizes(messages_per_hour=100)
    for n in range(25):
        messages.send(game.server, bob if n % 2 else carol, alice, f"n{n}")
    cards(game, "Alice")
    assert game.do("Alice", "@read") == ("done", None)
    [card] = cards(game, "Alice")
    assert [m["text"] for m in card["card"]["messages"]] == [f"n{n}" for n in range(20)]
    assert card["text"].endswith("\nThere are 5 more. Type @read again.")
    assert messages.unread(game.server, alice) == 5


def test_a_conversation_with_someone_gone_is_read_by_their_number(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    dave = game.join("Dave")
    game.server.store.create_account("Dave", None, dave)
    messages.send(game.server, dave, alice, "goodbye")
    moderation.delete_player(game.server, dave, "delete")
    game.server.persist()
    cards(game, "Alice")
    assert game.do("Alice", f"@read #{dave}") == ("done", None)
    [card] = cards(game, "Alice")
    assert card["card"]["with"] == {"id": dave, "name": f"#{dave}", "kind": "thing"}
    assert card["text"] == f"Your messages with #{dave}:\n1. #{dave}, just now: goodbye"
    assert "parts" not in card  # deleted sender renders as plain text, not an object part
    assert game.do("Alice", "@read") == ("done", None)  # now marked read
    assert bob and cards(game, "Alice")[0]["text"].startswith("You have no new messages.")


def test_send_or_reply_alone_answers_with_the_compose_card(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    cards(game, "Alice")
    assert game.do("Alice", "@send Bob") == ("done", None)
    [card] = cards(game, "Alice")
    to = part(game, "Bob", "idle")
    assert card == {
        "type": "text",
        "kind": "compose",
        "run": card["run"],
        "text": "Type your message after the name: @send Bob <text...>",
        "parts": ["Type your message after the name: @send ", to, " <text...>"],
        "card": {"to": to},
    }
    messages.send(game.server, game.players["Carol"], alice, "hello")
    cards(game, "Alice")
    assert game.do("Alice", "@reply") == ("done", None)
    [card] = cards(game, "Alice")
    to = part(game, "Carol", "offline")
    assert card == {
        "type": "text",
        "kind": "compose",
        "run": card["run"],
        "text": "Your reply goes to Carol. Type @reply and your message.",
        "parts": ["Your reply goes to ", to, ". Type @reply and your message."],
        "card": {"to": to},
    }
    assert every_text(game.server.store) == ["hello"] and bob  # compose prompt stores no message


def test_no_verb_sends_one_of_the_inboxs_cards(game):
    # Even wizard verbs cannot emit reserved inbox event kinds or attach card payloads via notify_event().
    for event in (
        {"type": "text", "kind": "letters", "text": "Your messages with Bob:"},
        {"type": "text", "kind": "compose", "text": "x"},
        {"type": "text", "kind": "inbox", "text": "x"},
        {"type": "text", "text": "x", "card": {"to": {"id": 22}}},
    ):
        source = f"def fake():\n    notify_event(player, {event!r})\n"
        kind, detail = run(game, "Wizard", source)
        assert kind == "error" and "which the world" in detail, event


def test_how_many_new_messages_a_player_has_is_sent_as_it_changes(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    events(game)
    assert game.do("Alice", "@send Bob one") == ("done", None)
    assert game.do("Alice", "@send Bob two") == ("done", None)
    assert events(game) == [("Bob", {"type": "inbox", "unread": 1}), ("Bob", {"type": "inbox", "unread": 2})]
    assert game.do("Bob", "@inbox") == ("done", None)
    assert events(game) == []  # @inbox does not change unread count
    assert game.do("Bob", "@read") == ("done", None)
    assert events(game) == [("Bob", {"type": "inbox", "unread": 0})]
    assert game.do("Bob", "@read") == ("done", None)
    assert events(game) == []  # no event when unread count is unchanged
    assert game.do("Alice", "@send Bob three") == ("done", None)
    assert game.do("Bob", "@delete Alice") == ("done", None)
    assert events(game) == [("Bob", {"type": "inbox", "unread": 1}), ("Bob", {"type": "inbox", "unread": 0})]
    # Connecting sends unread count and summary line only when unread > 0.
    assert game.do("Alice", "@send Bob four") == ("done", None)
    game.server.drain_events()
    game.server.tell_unread(bob, connecting=True)
    game.server.tell_unread(alice, connecting=True)
    assert game.server.drain_events() == [
        (bob, {"type": "system", "text": "You have 1 new message. Type @read to read it."}),
        (bob, {"type": "inbox", "unread": 1}),
    ]
    assert game.do("Alice", "@send Bob five") == ("done", None)
    game.server.drain_events()
    game.server.tell_unread(bob, connecting=True)
    line = "You have 2 new messages. Type @read to read them."
    assert game.server.drain_events()[0] == (bob, {"type": "system", "text": line})


def test_no_verb_sends_an_inbox_event_but_the_world(game):
    kind, detail = run(
        game, "Wizard", "def fake():\n    notify_event(player, {'type': 'inbox', 'unread': 99})\n"
    )
    assert kind == "error" and "an event's type cannot be 'inbox', which the world uses" in detail


def test_the_commands_words(game, clock):
    # Verify console output for all inbox commands.
    carol = game.players["Carol"]
    game.db.set_value(carol, "pronouns", "she")
    said(game)
    assert game.do("Alice", "page Carol are you coming tonight?") == ("done", None)
    assert said(game) == {"Alice": ["Carol is not connected. Your page waits in her messages."]}
    clock.now += 3 * 3600
    assert game.do("Bob", "@send Alice the boat leaves at eight") == ("done", None)
    clock.now += 120
    assert game.do("Bob", "@send Alice " + "and bring a lamp " * 10) == ("done", None)
    said(game)
    assert game.do("Alice", "@inbox") == ("done", None)
    long = ("and bring a lamp " * 10).strip()
    assert said(game)["Alice"] == [
        "Your conversations, the newest first:\n"
        "Bob, 2 messages, 2 new.\n"
        f"  Bob, just now: {long[:77]}...\n"
        "Carol, 1 message.\n"
        "  You, 3 hours ago: are you coming tonight?\n"
        "Type @read and a name to read a conversation."
    ]
    assert game.do("Alice", "@read") == ("done", None)  # lists all unread messages oldest first
    assert said(game)["Alice"] == [
        f"Your new messages:\n2. Bob, 2 minutes ago: the boat leaves at eight\n3. Bob, just now: {long}"
    ]
    assert game.do("Alice", "@read") == ("done", None)
    assert said(game)["Alice"] == ["You have no new messages. Type @inbox to list your conversations."]
    assert game.do("Alice", "@reply I'll be there") == ("done", None)
    heard = said(game)
    assert heard["Alice"] == ["You send Bob a message: I'll be there"]
    assert heard["Bob"] == ["Alice sends you a message: I'll be there"]
    assert game.do("Alice", "@delete message 3") == ("done", None)
    assert game.do("Alice", "@delete carol") == ("done", None)
    assert said(game)["Alice"] == ["You delete message 3.", "You delete your 1 message with Carol."]
    for line, refusal in (
        ("@delete carol", "You have no messages with Carol."),
        ("@read zed", "There is no player called zed."),
        ("@send Alice hi", "You can't send yourself a message."),
        ("@send", "I don't understand that. Try: @send <person> <text...> or @send <person>"),
        ("@read Bob before 2", "You have no messages with Bob before message 2."),
    ):
        assert game.do("Alice", line) == ("failed", refusal), line
    said(game)
    assert game.do("Wizard", "@read") == ("done", None)
    assert game.do("Wizard", "@mail") == ("done", None)
    assert said(game) == {"Wizard": ["Your inbox is empty.", "Your inbox is empty."]}
    assert game.do("Wizard", "@reply hi") == ("failed", "No one has sent you a message yet.")
    assert game.do("Wizard", "@reply") == ("failed", "No one has sent you a message yet.")


def test_read_shows_from_the_oldest_new_message_so_many_at_once_and_says_how_many_more(game, clock):
    alice, bob = game.players["Alice"], game.players["Bob"]
    game.server.sizes = Sizes(messages_per_hour=100)
    for n in range(1, 26):
        messages.send(game.server, alice, bob, f"m{n}")
    messages.mark_read(game.server, bob, alice, through=3)
    said(game)
    assert game.do("Bob", "@read alice") == ("done", None)
    [shown] = said(game)["Bob"]
    lines = shown.split("\n")
    assert lines[1] == "4. Alice, just now: m4" and lines[20] == "23. Alice, just now: m23"
    assert lines[21:] == [
        "There are 2 more. Type @read Alice again.",
        "Type @read Alice before 4 for earlier messages.",
    ]
    assert game.do("Bob", "@read alice") == ("done", None)
    assert said(game)["Bob"][0].split("\n")[1:] == [
        "24. Alice, just now: m24",
        "25. Alice, just now: m25",
        "Type @read Alice before 24 for earlier messages.",
    ]
    assert messages.unread(game.server, bob) == 0
    # With no unread messages, @read shows the latest page and caps total plain-text block size.
    assert game.do("Bob", "@read alice") == ("done", None)
    assert said(game)["Bob"][0].split("\n")[1] == "6. Alice, just now: m6"
    for _ in range(10):
        messages.send(game.server, alice, bob, "z" * 2000)
    said(game)
    assert game.do("Bob", "@read alice") == ("done", None)
    [shown] = said(game)["Bob"]
    assert len(shown) < 16000 and shown.split("\n")[-2:] == [
        "There are 4 more. Type @read Alice again.",
        "Type @read Alice before 26 for earlier messages.",
    ]
    # When history exceeds one page with no unread messages, show the newest page with earlier-link cursor.
    assert game.do("Bob", "@read alice") == ("done", None)
    said(game)
    assert game.do("Bob", "@read alice") == ("done", None)
    [shown] = said(game)["Bob"]
    assert [line[:4] for line in shown.split("\n")[1:-1]] == ["30. ", "31. ", "32. ", "33. ", "34. ", "35. "]
    assert shown.split("\n")[-1] == "Type @read Alice before 30 for earlier messages."


def test_the_inbox_says_what_it_says_by_the_style_sheet():
    # Verify all inbox player-facing strings follow docs/writing.md rules.
    from writing_helpers import core_strings, server_strings

    found = [(where, text) for where, text in server_strings() if where.startswith("moot/world/messages.py")]
    verbs = (
        "page",
        "send_message",
        "reply",
        "show_inbox",
        "read_messages",
        "delete_messages",
        "report_message",
    )
    found += [(where, text) for where, text in core_strings() if where.split(":")[-1] in verbs]
    texts_found = {text for _, text in found}
    for expected in (
        "Write something to send.",
        "You can't send yourself a message.",
        "Your inbox is full of new messages. Read or delete some first.",
        "No one has sent you a message yet.",
        "There are … more.",
        "Type @read and a name to read a conversation.",
        "Your inbox is empty.",
    ):
        assert any(expected in text for text in texts_found), expected
    assert not refused(iter(found)), "\n".join(refused(iter(found)))


# -- export isolation and legacy upgrade compatibility -------------------------------------------------------


def test_an_export_of_a_players_objects_holds_no_message(game):
    # Package exports include only objects, never private inbox messages.
    from moot.world import packages

    alice = game.players["Alice"]
    assert game.do("Alice", "@send Bob the secret word is plover") == ("done", None)
    assert game.do("Bob", "@send Alice and mine is xyzzy") == ("done", None)
    thing = game.db.create(game.sys("thing"), owner=alice)
    game.db.set_value(thing, "name", "a lamp")
    for package in (moderation.export_player(game.db, alice), packages.export(game.db, alice, actor=alice)):
        text = json.dumps(package)
        assert "plover" not in text and "xyzzy" not in text


def test_a_world_without_inbox_verbs_sends_no_inbox_notice_until_upgraded(runtime, tmp_path):
    from moot.core import build_world, make_player
    from moot.core.upgrade import upgrade
    from moot.world import DB, WorldService

    db = DB()
    build_world(db)
    player_proto = db.get_value(0, "player")["__obj__"]
    with db.writing_core():
        for name in (
            "send_message",
            "reply",
            "show_inbox",
            "read_messages",
            "delete_messages",
            "report_message",
        ):
            db.remove_verb(player_proto, name)
    ann, bob = make_player(db, "Ann"), make_player(db, "Bob")
    path = tmp_path / "world.sqlite"
    with Store(path) as store:
        store.save_db(db)
        store.add_message(bob, ann, "hello", 1.0)

    def coming_in(inbox: bool) -> list[dict]:
        """Connect Ann to the served world at ``path`` and return her welcome output lines."""
        heard: list[dict] = []
        with Store(path) as store:
            service = WorldService(store, runtime, tick_secs=3600.0)
            service.start()
            try:
                assert service.call(lambda server: server.has_inbox(ann)).result(10) is inbox
                service.connect(ann, "tab")
                service.subscribe(ann, heard.append, "tab")
                service.call(lambda server: None).result(10)
            finally:
                service.stop()
        assert heard  # received welcome and room output
        return heard

    told = coming_in(inbox=False)
    assert not any(e.get("type") == "inbox" or "new message" in e.get("text", "") for e in told)
    with Store(path) as store:
        world = store.load()
        upgrade(world, packages="all")
        store.apply(world.drain_changes())
    told = coming_in(inbox=True)
    assert {"type": "system", "text": "You have 1 new message. Type @read to read it."} in told
    assert {"type": "inbox", "unread": 1} in told
