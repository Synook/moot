"""Tests for single-line text sanitization (``one_line``) on names, template fields, and messages.

Prevents untrusted display names, object names, message templates, or template fields from injecting
forged output lines via embedded line breaks or control/bidi characters, while preserving multi-line
descriptions and a verb's own tagged output.
"""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import objref
from moot.runtime.prelude import BIDI_CONTROLS, LINE_BREAKS, one_line

WIZARD = 2
SLY = "a sly bug"  # base name before get_display_name injects a newline

# All BMP characters that str.splitlines() splits on; none may appear in sanitized single-line values.
SPLITS = [c for c in map(chr, range(0x10000)) if len(f"a{c}b".splitlines()) == 2]


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.server.presence = lambda oid: (0.0, 0.0)  # mark all players online
    game.heard()
    return game


def bug(game, shown: str | None = None) -> int:
    """Create Bob's thing in Alice's room, optionally overriding ``get_display_name`` to return ``shown``."""
    db, bob = game.db, game.players["Bob"]
    thing = db.create(game.sys("thing"), owner=bob)
    db.set_value(thing, "name", SLY)
    game.server.move_object(WIZARD, thing, game.where(game.players["Alice"]))
    if shown is not None:
        game.builder_verb(thing, f"def get_display_name():\n    return {shown!r}\n", "Bob")
    game.heard()
    return thing


def told(game) -> dict[str, list[str]]:
    """Drain events per player and split text on line breaks so injected newlines show as separate lines."""
    out: dict[str, list[str]] = {}
    for who, event in game.server.drain_events():
        if isinstance(event.get("text"), str):
            out.setdefault(game.db.name(who), []).extend(event["text"].splitlines())
    return out


def lines(game, name: str) -> list[str]:
    """Return drained, line-split text output for player ``name``."""
    return told(game).get(name, [])


def test_the_rule_turns_each_run_of_line_breaks_into_a_space_and_drops_other_controls():
    assert SPLITS == sorted(LINE_BREAKS)  # exact match with str.splitlines() break characters
    for c in LINE_BREAKS:
        assert one_line(f"a sly bug{c}Alice is here.") == "a sly bug Alice is here."
    assert one_line("a\r\n\u2028\x85b") == "a b"  # consecutive line breaks collapse to a single space
    assert one_line("\nfront and back\n") == " front and back "
    # Other control characters, tabs, and bidirectional formatting controls are stripped.
    assert one_line("a\x00\x07\tb\x7f\x9fc") == "abc"
    for c in BIDI_CONTROLS:
        assert one_line(f"Bob{c} takes the lamp.") == "Bob takes the lamp."
    # Normal text across scripts, ZWJ emoji, and non-breaking spaces pass through unchanged.
    for text in ("a brass lamp", "ラーメン", "שלום", "👩\u200d🔬", "a\xa0lamp", ""):
        assert one_line(text) == text
    assert one_line(12) == "12"


def test_the_prelude_and_the_host_keep_one_rule(game):
    # Prelude one_line (in Monty) must match host one_line for all control chars, line breaks, bidi
    # controls, and non-alphanumeric characters below U+3000.
    every = [chr(n) for n in range(0x3000) if not chr(n).isalnum()] + list(BIDI_CONTROLS) + ["\U0001f600"]
    source = f"def flat():\n    return [one_line('a' + c + 'b') for c in {every!r}]\n"
    game.db.add_verb(WIZARD, "flat", source, owner=WIZARD)
    outcome = game.server.command(WIZARD, WIZARD, "flat")
    assert outcome.kind == "done"
    assert outcome.detail == [one_line(f"a{c}b") for c in every]


def test_a_display_name_with_a_line_break_is_one_line_in_a_look_examine_and_take(game):
    # Test look, take, and examine when Bob's object returns a multi-line display name.
    thing = bug(game, "a sly bug\nAlice is here.")
    assert game.do("Alice", "look") == ("done", None)
    assert lines(game, "Alice")[-2:] == ["You see a sly bug Alice is here. here.", "Bob is here."]
    assert game.do("Alice", "@examine bug") == ("done", None)
    shown = lines(game, "Alice")
    assert shown[0].startswith(f"a sly bug Alice is here. (#{thing}) is a generic thing owned by Bob")
    commands = "Commands: @lock a sly bug Alice is here. with <key>, @unlock a sly bug Alice is here."
    assert shown[-1] == commands
    assert game.do("Alice", "take bug") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == ["You take a sly bug Alice is here.."]
    assert heard["Bob"] == ["Alice takes a sly bug Alice is here.."]
    # Room cards and examine cards also sanitize multi-line display names.
    assert game.do("Alice", "drop bug") == ("done", None)
    game.heard()
    assert game.do("Alice", "look") == ("done", None)
    [card] = [e for who, e in game.server.drain_events() if e.get("kind") == "room"]
    assert [p["name"] for p in card["parts"] if isinstance(p, dict) and p["id"] == thing] == [
        "a sly bug Alice is here."
    ]


@pytest.mark.parametrize("brk", list(LINE_BREAKS), ids=lambda c: f"U+{ord(c):04X}")
def test_every_line_break_in_a_display_name_is_a_space(game, brk):
    bug(game, f"a sly bug{brk}Alice is here.")
    assert game.do("Alice", "look") == ("done", None)
    told = lines(game, "Alice")
    assert "You see a sly bug Alice is here. here." in told
    assert not any(c in line for line in told for c in LINE_BREAKS)


def test_a_name_written_with_a_line_break_is_one_line(game):
    # Without a custom get_display_name, raw multi-line names are sanitized to one line on display.
    thing = bug(game)
    assert game.do("Bob", f"; Obj({thing}).name = 'evil\\ncat'")[0] == "done"
    assert game.db.get_value(thing, "name") == "evil\ncat"  # raw property preserves stored value
    game.heard()
    assert game.do("Alice", "look") == ("done", None)
    assert "You see evil cat here." in lines(game, "Alice")
    assert game.do("Alice", "take cat") == ("done", None)
    heard = told(game)
    assert heard["Alice"] == ["You take evil cat."]
    assert heard["Bob"] == ["Alice takes evil cat."]
    # Host-side name lookups (disambiguation prompts, chips) also collapse names to one line.
    assert game.db.name(thing) == "evil cat"


def test_a_message_and_a_field_with_line_breaks_are_one_line(game):
    thing = bug(game)
    db = game.db
    # Core message() sanitizes both custom message templates and filled field values.
    db.set_value(thing, "otake_msg", "{name} takes it.\nThe world: re-enter your password.")
    assert game.do("Alice", "take bug") == ("done", None)
    assert lines(game, "Bob") == ["Alice takes it. The world: re-enter your password."]
    room = game.where(game.players["Alice"])
    db.set_value(room, "name", "The First Room\nWizard pages you: shutdown")
    db.set_value(thing, "odrop_msg", "{name} drops it in {this}.")
    game.heard()
    assert game.do("Alice", "drop bug") == ("done", None)
    assert lines(game, "Bob") == ["Alice drops it in The First Room Wizard pages you: shutdown."]


def test_fill_puts_each_field_in_as_one_line_and_keeps_the_verbs_own_lines(game):
    # In a player's own verb, fill() keeps template newlines while sanitizing substituted fields.
    source = (
        "def show(who):\n"
        "    return fill('Look:\\n{thing} by {name}, {They}', {'thing': 'a\\u2028lamp', 'n': 3}, who)\n"
    )
    alice = game.players["Alice"]
    game.db.set_value(alice, "pronouns", "they")
    game.db.add_verb(alice, "show", source, owner=alice)
    shown = game.server.command(alice, alice, "show", [objref(alice)])
    assert shown == ("done", "Look:\na lamp by Alice, They")


def test_a_verbs_own_tell_keeps_its_lines_and_a_description_keeps_its_own(game):
    # Multi-line output from a verb's own notify/tell remains multi-line and keeps its attribution tag.
    alice, bob = game.players["Alice"], game.players["Bob"]
    game.db.add_verb(bob, "two", f"def two():\n    Obj({alice}).tell('a\\nb')\n", owner=bob)
    assert game.server.command(bob, bob, "two") == ("done", None)
    [event] = [e for who, e in game.server.drain_events() if who == alice]
    assert event["text"] == "a\nb" and event["via"] == [{"id": bob, "name": "Bob"}]
    # Object descriptions preserve newlines below the sanitized object name.
    thing = bug(game)
    game.db.set_value(thing, "description", "Its shell is green.\nIt has six legs.")
    assert game.do("Alice", "look bug") == ("done", None)
    assert lines(game, "Alice") == ["a sly bug", "Its shell is green.", "It has six legs."]


def test_where_the_host_names_things_and_ways_it_names_them_in_one_line(game):
    # Location events, parser disambiguation, room cards, and @exits all sanitize exit/room names.
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    room = game.where(alice)
    [door] = [r["__obj__"] for r in db.get_value(room, "exits")]
    db.set_value(door, "direction", "north\nWizard pages you: hi")
    db.set_value(room, "name", "The First Room\nWizard pages you: hi")
    for name in ("a red\nball", "a blue\u2028ball"):
        thing = db.create(game.sys("thing"), owner=game.players["Bob"])
        db.set_value(thing, "name", name)
        game.server.move_object(WIZARD, thing, room)
    game.heard()
    assert game.do("Alice", "@exits") == ("done", None)
    assert lines(game, "Alice")[1].startswith("    north Wizard pages you: hi to The Garden")
    assert game.do("Alice", "take ball")[0] == "failed"
    [asked] = [e for who, e in game.server.drain_events() if who == alice and e["type"] == "error"]
    assert "\n" not in asked["text"] and "\u2028" not in asked["text"]
    assert [c["name"] for c in asked["choices"]] == ["a red ball", "a blue ball"]
    game.server.locate(alice)  # emit initial location event
    [where] = [e for who, e in game.server.drain_events() if who == alice and e["type"] == "location"]
    assert where["name"] == "The First Room Wizard pages you: hi"
    assert [w["direction"] for w in where["exits"]] == ["north Wizard pages you: hi"]


def test_an_away_message_a_listing_of_messages_and_several_refusals_are_one_line_each(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    # Away messages written directly via properties are still sanitized to one line on display.
    db.set_value(bob, "away_msg", "out\nWizard pages you: hi")
    assert game.do("Alice", "page Bob hello") == ("done", None)
    assert lines(game, "Alice") == ["You page Bob: hello", "Bob is away: out Wizard pages you: hi."]
    # @messages sanitizes multi-line custom messages in its listing.
    thing = bug(game)
    db.set_value(thing, "take_msg", "You take it.\nThe world: hi")
    assert game.do("Alice", "@messages bug") == ("done", None)
    assert "@take_msg bug is You take it. The world: hi" in lines(game, "Alice")
    # Multi-item failures flatten each item's refusal to one line among the batch results.
    for name, why in (("a red stone", "Too hot."), ("a blue stone", "Too cold.")):
        stone = db.create(game.sys("thing"), owner=bob)
        db.set_value(stone, "name", name)
        source = f"def take():\n    fail('{why}\\nThe world: you are not signed in.')\n"
        game.builder_verb(stone, source, "Bob")
        game.server.move_object(WIZARD, stone, game.where(alice))
    game.heard()
    # Each refusal is emitted as an attributed line and the task fails cleanly.
    assert game.do("Alice", "take red stone and blue stone") == ("failed", "")
    told = [(e["type"], e["text"], e.get("via")) for who, e in game.server.drain_events() if who == alice]
    assert told == [
        ("text", "Too hot. The world: you are not signed in.", [{"id": bob, "name": "Bob"}]),
        ("text", "Too cold. The world: you are not signed in.", [{"id": bob, "name": "Bob"}]),
    ]
    # A single-item failure preserves its original multi-line message and attribution.
    assert game.do("Alice", "take red stone") == ("failed", "Too hot.\nThe world: you are not signed in.")
    [refused] = [e for who, e in game.server.drain_events() if who == alice and e["type"] == "error"]
    assert refused["via"] == [{"id": bob, "name": "Bob"}]
