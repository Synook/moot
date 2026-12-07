"""Tests for structured room cards emitted by ``look`` (``kind='room'``).

Covers card rendering, description truncation, spoofing prevention (only wizard verbs may set ``kind``),
live player presence status metadata, and item owner metadata.
"""

from __future__ import annotations

import textwrap
from unittest.mock import ANY

import pytest
from game import Game, new_game

from moot.world.server import BLOCK_MOST, LINE_MOST
from moot.world.server.text import _cut_told, _plain

SYS, WIZARD = 0, 2
FIRST_ROOM = ("The First Room", "A bare room. Anyone can @dig an exit from it.")


@pytest.fixture
def game(runtime) -> Game:
    """Create a core world with Alice and Bob online in the start room."""
    game = new_game(runtime)
    present(game, "Alice", "Bob")
    game.heard()
    return game


def present(game: Game, *names: str) -> None:
    """Mark only the named players as currently connected and active."""
    online = {game.players[name]: (0.0, 0.0) for name in names}
    game.server.clock = lambda: 0.0
    game.server.online = lambda: list(online)
    game.server.presence = online.get


def told(game: Game, name: str) -> list[dict]:
    """Drain non-``changed`` events sent to ``name``."""
    return [
        e for who, e in game.server.drain_events() if who == game.players[name] and e["type"] != "changed"
    ]


def cards(events: list[dict]) -> list[dict]:
    """Filter ``events`` down to text events with ``kind == 'room'``."""
    return [e for e in events if e["type"] == "text" and e.get("kind") == "room"]


def part(oid: int, name: str, kind: str = "thing", **more) -> dict:
    return {"id": oid, "name": name, "kind": kind, **more}


def verb(game: Game, oid: int, source: str, owner: int, pattern: str | None = None) -> None:
    """Add a verb owned by ``owner`` to ``oid`` inferred from the ``def`` name in ``source``."""
    source = textwrap.dedent(source)
    name = source.split("def ", 1)[1].split("(", 1)[0]
    game.db.add_verb(oid, name, source, owner=owner, perms="rx", commands=[pattern] if pattern else [])


def made(game: Game, name: str, owner: str, kind: str = "thing", where: int | None = None) -> int:
    """Create a ``sys.<kind>`` object owned by ``owner``, named ``name``, placed in ``where``."""
    db = game.db
    oid = db.create(db.get_value(SYS, kind)["__obj__"], owner=game.players[owner])
    db.set_value(oid, "name", name)
    if where is not None:
        game.server.move_object(WIZARD, oid, where)
    return oid


# -- room card payloads from look ---------------------------------------------------------------------


def test_a_look_and_a_look_from_afar_each_send_one_card_its_name_first_and_its_words_unchanged(game):
    start, bob = game.sys("start_room"), game.players["Bob"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    game.heard()
    assert game.do("Alice", "look") == ("done", None)
    events = told(game, "Alice")
    assert events == [
        {
            "type": "text",
            "kind": "room",
            "run": ANY,
            "text": "\n".join([*FIRST_ROOM, "Bob is here."]),  # joined plain-text lines
            "parts": [
                part(start, "The First Room", "room"),
                f"\n{FIRST_ROOM[1]}\n",
                part(bob, "Bob", "player", status="online"),
                " is here.",
            ],
        }
    ]
    assert game.do("Alice", f"look #{garden}") == ("done", None)
    assert told(game, "Alice") == [
        {
            "type": "text",
            "kind": "room",
            "run": ANY,
            "text": "The Garden\nA room like any other.",
            "parts": [part(garden, "The Garden", "room"), "\nA room like any other."],
        }
    ]
    # Calling look_self twice in one task emits two separate room card events.
    both = f"def both():\n    Obj({garden}).look_self()\n    Obj({start}).look_self()\n"
    verb(game, start, both, WIZARD)
    assert game.server.command(game.players["Alice"], start, "both") == ("done", None)
    shown = cards(told(game, "Alice"))
    assert [c["parts"][0]["id"] for c in shown] == [garden, start]


def test_a_long_description_shows_as_the_world_would_cut_it_whole_and_never_makes_the_look_too_large(game):
    # Long string descriptions are truncated per line (4,000 chars) and overall (16,000 chars) before
    # assembling the room card so the event stays within payload limits.
    start = game.sys("start_room")
    lines = ["x" * 9000, "y" * 300, "z" * 5000] * 6  # 85,800 chars total
    db, said = game.db, "\n".join(lines)
    shows = f"def get_display_description():\n    return {said!r}\n"
    db.add_verb(start, "get_display_description", shows, owner=WIZARD)
    assert game.do("Alice", "look") == ("done", None)
    [card] = cards(told(game, "Alice"))
    whole = [part(start, "The First Room", "room"), "\n" + "\n".join(lines) + "\nBob is here."]
    expected = _cut_told(whole)
    assert card["text"] == _plain(expected) and card["parts"][0] == whole[0]
    assert len(card["text"]) <= BLOCK_MOST + len(" [cut]")
    assert card["text"].split("\n")[1] == "x" * LINE_MOST + " [cut]"
    assert not card["text"].endswith("Bob is here.")
    # Descriptions within the limit appear in full followed by room contents and players.
    db.set_verb_code(
        start,
        "get_display_description",
        "def get_display_description():\n    return 'A room.\\n' + 'w' * 5000\n",
    )
    assert game.do("Alice", "look") == ("done", None)
    [card] = cards(told(game, "Alice"))
    assert card["text"].split("\n") == [
        "The First Room",
        "A room.",
        "w" * LINE_MOST + " [cut]",
        "Bob is here.",
    ]


# -- preventing forged room cards and metadata ----------------------------------------------------------


def test_no_builders_verb_can_tell_a_card_by_kind_by_forged_parts_or_by_a_status(game):
    alice, bob, start = game.players["Alice"], game.players["Bob"], game.sys("start_room")
    lever = made(game, "a brass lever", "Bob", where=start)
    # Only wizard verbs may call notify_event() to emit events with a kind.
    verb(
        game,
        lever,
        """
        def pull():
            notify_event(player, {'type': 'text', 'kind': 'room', 'text': make_text('{r}', r=this.location)})
        """,
        bob,
        "pull <this>",
    )
    kind, said = game.do("Alice", "pull lever")
    assert kind == "error" and said.split("\n")[-1].startswith("PermissionError: ")
    game.db.set_verb_code(
        lever,
        "pull",
        "def pull():\n    notify_room_event(this.location, {'type': 'text', 'kind': 'room', 'text': 'x'})\n",
    )
    kind, said = game.do("Alice", "pull lever")
    assert kind == "error" and said.split("\n")[-1].startswith("PermissionError: ")
    # A builder calling player.tell() with matching room text emits a plain text event without kind or status.
    game.db.set_verb_code(
        lever,
        "pull",
        f"def pull():\n    player.tell(make_text('{{r}}\\n{{b}} is here.', r=this.location, b=Obj({bob})))\n",
    )
    game.server.drain_events()
    assert game.do("Alice", "pull lever") == ("done", None)
    [event] = told(game, "Alice")
    assert "kind" not in event and event["via"] == [{"id": bob, "name": "Bob"}]
    assert event["parts"] == [
        part(start, "The First Room", "room"),
        "\n",
        part(bob, "Bob", "player"),
        " is here.",
    ]
    # Passing a raw dict to tell() stringifies it; passing forged status keys in a Text part is rejected.
    game.db.set_verb_code(
        lever,
        "pull",
        "def pull():\n    player.tell({'type': 'text', 'kind': 'room', 'text': 'The First Room'})\n",
    )
    assert game.do("Alice", "pull lever") == ("done", None)
    [event] = told(game, "Alice")
    assert "kind" not in event and event["text"].startswith("{'type': 'text'")
    game.db.set_verb_code(
        lever,
        "pull",
        "def pull():\n    player.tell(Text([{'obj': player, 'status': 'online'}, ' is here.']))\n",
    )
    kind, said = game.do("Alice", "pull lever")
    assert kind == "error" and said.split("\n")[-1].startswith("TypeError: a Text's parts hold")
    assert not any("parts" in e for e in told(game, "Alice"))
    assert game.where(alice) == start


def test_a_status_comes_from_the_world_alone_on_a_card_and_on_no_other_line(game):
    alice, bob, start = game.players["Alice"], game.players["Bob"], game.sys("start_room")
    # Even wizard verbs cannot forge status parts; the server overwrites parts with authoritative live status.
    forged = [{"id": bob, "name": "Bob", "kind": "player", "status": "offline"}]
    verb(
        game,
        start,
        f"""
        def forge():
            card = make_text('{{r}}\\n{{b}} is here.', r=this, b=Obj({bob}))
            notify_event(player, {{'type': 'text', 'kind': 'room', 'text': card, 'parts': {forged!r}}})
            notify_event(player, {{'type': 'text', 'kind': 'room', 'text': 'Words.', 'parts': {forged!r}}})
        """,
        WIZARD,
    )
    assert game.server.command(alice, start, "forge") == ("done", None)
    named, words = told(game, "Alice")
    assert named["parts"] == [
        part(start, "The First Room", "room"),
        "\n",
        part(bob, "Bob", "player", status="online"),  # authoritative server status, not verb's forged value
        " is here.",
    ]
    assert "parts" not in words
    # Non-card text events omit player presence status.
    assert game.do("Bob", "say hello") == ("done", None)
    [said] = told(game, "Alice")
    assert said["parts"][0] == part(bob, "Bob", "player")
    # Player link parts inside a card also omit presence status.
    verb(
        game,
        start,
        f"""
        def linked():
            card = make_text('{{r}}\\n', r=this) + link(Obj({bob}), 'The keeper') + ' waits.'
            notify_event(player, {{'type': 'text', 'kind': 'room', 'text': card}})
        """,
        WIZARD,
    )
    assert game.server.command(alice, start, "linked") == ("done", None)
    [card] = told(game, "Alice")
    assert card["parts"][2] == {**part(bob, "Bob", "player"), "words": "The keeper"}


def test_a_card_always_names_the_room_its_look_was_of_whatever_its_description_names(game):
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Vault") == ("done", None)
    vault = game.named("The Vault")
    # A spoofed room name in a custom description cannot replace the real room header on line 1.
    verb(
        game,
        vault,
        f"""
        def get_display_description():
            return make_text('{{r}} is where you are.', r=Obj({start}))
        """,
        game.players["Alice"],
    )
    assert game.do("Bob", f"look #{vault}") == ("done", None)
    [card] = cards(told(game, "Bob"))
    assert card["parts"][0] == part(vault, "The Vault", "room")
    assert card["parts"][1:3] == ["\n", part(start, "The First Room", "room")]
    # Calling look_self from Alice's lever still starts with The Vault and carries via attribution to Alice.
    lever = made(game, "a lever", "Alice", where=start)
    verb(game, lever, f"def pull():\n    Obj({vault}).look_self()\n", game.players["Alice"], "pull <this>")
    assert game.do("Bob", "pull lever") == ("done", None)
    [card] = cards(told(game, "Bob"))
    assert card["parts"][0] == part(vault, "The Vault", "room")
    assert card["via"] == [{"id": game.players["Alice"], "name": "Alice"}]


# -- live player presence status on room cards -----------------------------------------------------


def test_a_look_says_how_each_player_is_now_whatever_the_location_event_said_as_the_looker_came(game):
    # Room cards query live presence on each look, reflecting away/online/idle without new location events.
    alice, bob = game.players["Alice"], game.players["Bob"]
    present(game, "Bob")
    game.server.locate(bob)
    [where] = [e for e in told(game, "Bob") if e["type"] == "location"]
    assert where["players"] == [{"id": alice, "name": "Alice", "status": "offline"}]
    present(game, "Alice", "Bob")
    game.server.locate(alice)
    assert game.server.welcome(alice)[0] == "done"
    assert game.do("Alice", "@away lunch") == ("done", None)
    assert [e for e in told(game, "Bob") if e["type"] == "location"] == []  # no location event needed
    assert game.server.status(alice) == "away"
    assert game.do("Bob", "look") == ("done", None)
    [card] = cards(told(game, "Bob"))
    assert part(alice, "Alice", "player", status="away") in card["parts"]
    # Subsequent looks reflect Alice returning online and then going idle.
    assert game.do("Alice", "say back") == ("done", None)
    assert game.do("Bob", "look") == ("done", None)
    assert part(alice, "Alice", "player", status="online") in cards(told(game, "Bob"))[0]["parts"]
    game.server.clock = lambda: 3600.0
    assert game.do("Bob", "look") == ("done", None)
    assert part(alice, "Alice", "player", status="idle") in cards(told(game, "Bob"))[0]["parts"]


def test_a_card_of_a_room_elsewhere_says_how_its_people_are_too(game):
    start = game.sys("start_room")
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    garden = game.named("The Garden")
    game.heard()
    # Remote look_self cards also report live player presence status.
    lever = made(game, "a lever", "Alice", where=start)
    verb(game, lever, f"def pull():\n    Obj({garden}).look_self()\n", game.players["Alice"], "pull <this>")
    assert game.do("Alice", "@away busy") == ("done", None)
    assert game.do("Bob", "pull lever") == ("done", None)
    [card] = cards(told(game, "Bob"))
    assert card["parts"][0]["id"] == garden
    assert part(game.players["Alice"], "Alice", "player", status="away") in card["parts"]


# -- item owner metadata on room cards -----------------------------------------------------------------


def test_a_card_says_whose_each_thing_is_the_worlds_word_and_no_other_line_says_it(game):
    # Thing parts on room cards include authoritative owner metadata (raw owner name at send time), whereas
    # players, rooms, exits, links, and non-card lines omit owner metadata.
    alice, bob, start = game.players["Alice"], game.players["Bob"], game.sys("start_room")
    notice = made(game, "a notice from lark", "Bob", where=start)
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    game.heard()
    assert game.do("Alice", "look") == ("done", None)
    [card] = cards(told(game, "Alice"))
    bobs = {"id": bob, "name": "Bob"}
    assert card["parts"] == [
        part(start, "The First Room", "room"),
        f"\n{FIRST_ROOM[1]}\nYou see ",
        part(notice, "a notice from lark", owner=bobs),
        " here.\n",
        part(bob, "Bob", "player", status="online"),
        " is here.",
    ]
    # Owner metadata reflects both owner renames and ownership transfers immediately.
    assert game.do("Bob", "@name me as Vex") == ("done", None)
    assert game.do("Alice", "look") == ("done", None)
    assert (
        part(notice, "a notice from lark", owner={"id": bob, "name": "Vex"})
        in cards(told(game, "Alice"))[0]["parts"]
    )
    game.server.chown(WIZARD, notice, alice)
    assert game.do("Bob", "look") == ("done", None)
    assert (
        part(notice, "a notice from lark", owner={"id": alice, "name": "Alice"})
        in cards(told(game, "Bob"))[0]["parts"]
    )
    # Non-card text events (looking at an item, taking, etc.) omit owner metadata.
    assert game.do("Bob", "look notice") == ("done", None)
    [looked] = told(game, "Bob")
    assert looked["parts"][0] == part(notice, "a notice from lark")
    # Links omit owner metadata, and server overwrites any forged owner field from wizard verbs.
    forged = [
        {"id": notice, "name": "a notice from lark", "kind": "thing", "owner": {"id": bob, "name": "Vex"}}
    ]
    verb(
        game,
        start,
        f"""
        def forge():
            card = make_text('{{r}}\\n', r=this) + link(Obj({notice}), 'A notice') + ' hangs here.'
            notify_event(player, {{'type': 'text', 'kind': 'room', 'text': card, 'parts': {forged!r}}})
            card = make_text('{{r}}\\n{{n}} hangs here.', r=this, n=Obj({notice}))
            notify_event(player, {{'type': 'text', 'kind': 'room', 'text': card, 'parts': {forged!r}}})
        """,
        WIZARD,
    )
    assert game.server.command(bob, start, "forge") == ("done", None)
    linked, named = told(game, "Bob")
    assert linked["parts"][2] == {**part(notice, "a notice from lark"), "words": "A notice"}
    assert named["parts"][2] == part(notice, "a notice from lark", owner={"id": alice, "name": "Alice"})
