"""Tests for ``Re(r'...')`` regular-expression command slots, RE2 host matching, limits, and type checking."""

from __future__ import annotations

import pytest
from game import new_game

from moot.gateway.api import offered_commands
from moot.runtime import objref
from moot.world import editing, regex
from moot.world.commands import MAX_MATCHED, resolve, slot_kinds, slot_problems
from moot.world.db import INHERIT

# Feature dice verb recording the Re match dict it received.
ROLL = '''
def roll(dice: Re(r"(\\d+)d(\\d+)")):
    """Roll dice, such as roll 3d6."""
    this.got = dice
    count, sides = dice["groups"]
    player.tell("You roll " + count + " dice of " + sides + " sides.")
'''

# Fallback room roll verb accepting arbitrary text when the regex slot does not match.
ROOM_ROLL = '''
def roll(words: str):
    """Roll something else."""
    player.tell("You roll " + words + " across the floor.")
'''


# Legacy Annotated[dict, Re(...)] form used to test rejection and migration.
LONG = ROLL.replace('Re(r"(\\d+)d(\\d+)")', 'Annotated[dict, Re(r"(\\d+)d(\\d+)")]')


def roll_with(pattern: str, source: str = ROLL) -> str:
    """Substitute ``pattern`` as the ``Re(...)`` raw regex string in ``source``."""
    return source.replace('r"(\\d+)d(\\d+)"', "r'" + pattern + "'")


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.server.presence = lambda oid: (0.0, 0.0)
    game.heard()
    return game


def kit(game, source: str = ROLL, commands: list[str] | None = None) -> int:
    """Create a carried feature dice kit for Alice with ``source`` as its ``roll`` verb."""
    db, alice = game.db, game.players["Alice"]
    oid = db.create(game.sys("thing"), owner=alice)
    db.set_value(oid, "name", "a dice kit")
    db.set_value(oid, "location", objref(alice))
    db.set_value(alice, "contents", [*db.get_value(alice, "contents"), objref(oid)])
    db.set_value(alice, "features", [objref(oid)])
    db.add_prop(oid, "got", None, owner=alice, perms="rw")
    db.add_verb(oid, "roll", source.lstrip(), owner=alice, commands=commands or ["roll <dice>"])
    return oid


def test_words_that_fit_the_expression_pass_the_match_as_a_dict(game):
    dice = kit(game)
    assert game.do("Alice", "roll 3d6") == ("done", None)
    assert game.heard()["Alice"] == ["You roll 3 dice of 6 sides."]
    got = {"start": 0, "end": 4, "text": "12d6", "groups": ["12", "6"], "named": {}}
    assert game.do("Alice", "roll 12d6") == ("done", None)
    assert (
        game.db.get_value(dice, "got") == got == regex.fullmatch(r"(\d+)d(\d+)", "12d6", "dice's expression")
    )
    kind, lines = game.do("Alice", "@commands roll 3d6")
    assert lines[1].startswith(f"  chosen: #{dice}.roll 'roll <dice>' on a dice kit (#{dice})")
    assert (
        lines[2] == "    with dice={'start': 0, 'end': 3, 'text': '3d6', 'groups': ['3', '6'], 'named': {}}"
    )
    # help and /api/commands expose the slot as <dice> with slot type 'regex'.
    game.heard()
    assert game.do("Alice", "help roll") == ("done", None)
    assert game.heard()["Alice"] == ["Roll dice, such as roll 3d6.", "    roll <dice>"]
    listed = {c["pattern"]: c["slots"] for c in offered_commands(game.db, game.players["Alice"])}
    assert listed["roll <dice>"] == {"dice": "expression"}


def test_words_that_do_not_fit_go_on_to_the_next_command_or_are_a_near_miss(game):
    dice = kit(game)
    assert game.do("Alice", "roll fireball") == ("failed", "I don't understand that. Try: roll <dice>")
    assert game.do("Alice", "roll 3d6 twice") == ("failed", "I don't understand that. Try: roll <dice>")
    assert game.do("Alice", "roll 3D6") == ("failed", "I don't understand that. Try: roll <dice>")  # exact
    kind, lines = game.do("Alice", "@commands roll fireball")
    assert lines == [
        "Commands for 'roll fireball':",
        f"  no match: #{dice}.roll 'roll <dice>' on a dice kit (#{dice}): "
        "the words do not fit dice's expression",
        "Result: no command fits, so it runs #4.huh, which decides what the line means",
    ]
    # Non-matching input falls through from the feature's regex slot to the room's fallback roll.
    room = game.where(game.players["Alice"])
    game.db.add_verb(room, "roll", ROOM_ROLL.lstrip(), owner=game.players["Alice"], commands=["roll <words>"])
    game.heard()
    assert game.do("Alice", "roll fireball") == ("done", None)
    assert game.heard()["Alice"] == ["You roll fireball across the floor."]
    assert game.do("Alice", "roll 3d6") == ("done", None)
    assert game.heard()["Alice"] == ["You roll 3 dice of 6 sides."]
    # Inline RE2 flags like (?i) work in regex slots.
    kit(game, roll_with(r"(?i)(\d+)d(\d+)"))
    assert game.do("Alice", "roll 3D6") == ("done", None)


def test_no_verb_runs_while_a_line_is_read(game):
    kit(game)
    alice = game.players["Alice"]
    stats = game.server.runtime.stats
    frames = stats["frames"]
    assert game.do("Alice", "@commands roll 3d6")[0] == "done"
    assert stats["frames"] == frames  # parsing runs zero frames
    assert game.do("Alice", "roll 3d6") == ("done", None)
    assert stats["frames"] == frames + 2  # only roll and tell ran; zero frames for parsing
    found = resolve(game.db, alice, "roll 4d8")
    assert found.winner is not None and found.winner.kwargs["dice"]["groups"] == ["4", "8"]
    missed = resolve(game.db, alice, "roll fireball")  # non-match falls through to huh
    assert missed.winner is not None and missed.winner.scope == "huh"
    assert stats["frames"] == frames + 2


@pytest.mark.parametrize(
    ("pattern", "why"),
    [
        (r"(\d+d", "the pattern opens a group with ( and never closes it"),
        (r"(\d+)d\1", "the pattern refers back to a group with \\1, which RE2 can't do"),
        ("x" * 1001, "dice's expression is 1001 characters long, and may be 1000 at most"),
        (r"\pL{2,24}" * 3, "the pattern is too large for RE2"),
    ],
)
def test_an_expression_that_will_not_do_is_the_editors_error_and_the_parser_ignores_it(game, pattern, why):
    source = roll_with(pattern)
    [(text, said)] = slot_problems(source.lstrip(), "roll", ["roll <dice>"])
    assert text == "roll <dice>" and why in said
    dice = kit(game, source)
    [found] = game.server.check_verb(dice, "roll", source.lstrip())
    assert found["code"] == "command-slot" and found["severity"] == "error" and why in found["message"]
    assert found["message"].startswith("The command 'roll <dice>' cannot run: ")
    # Invalid regex patterns are skipped at dispatch and explained by @commands.
    kind, lines = game.do("Alice", "@commands roll 3d6")
    assert f"#{dice}.roll cannot take this pattern: " in lines[1] and why in lines[1]
    assert game.do("Alice", "roll 3d6") == ("failed", "I don't understand that.")


def test_the_annotation_takes_an_expression_written_out_and_the_match_as_a_dict(game):
    named = "PATTERN = 'x'\n" + ROLL.replace('Re(r"(\\d+)d(\\d+)")', "Re(PATTERN)").lstrip()
    [(_, said)] = slot_problems(named, "roll", ["roll <dice>"])
    assert said == "dice's Re() takes its expression written out as a string, as Re(r'\\d+')"
    [(_, said)] = slot_problems(ROLL.lstrip(), "roll", ["roll <dice...>"])
    assert (
        said == "<dice...> takes the rest of the line as text, but dice is annotated Re('(\\\\d+)d(\\\\d+)')"
    )
    # Type checker types Re(...) parameters as dict and validates that Re() receives a str.
    dice = kit(game)
    assert game.server.check_verb(dice, "roll", ROLL.lstrip()) == []
    wrong = ROLL.replace('Re(r"(\\d+)d(\\d+)")', "Re(3)").lstrip()
    assert "invalid-argument-type" in [d["code"] for d in game.server.check_verb(dice, "roll", wrong)]
    misread = ROLL.replace('dice["groups"]', "dice.groups").lstrip()
    assert "unresolved-attribute" in [d["code"] for d in game.server.check_verb(dice, "roll", misread)]
    # Generated override stubs preserve the Re(...) annotation and command behavior.
    alice = game.players["Alice"]
    child = game.db.create(dice, owner=alice)
    editing.override_verb(game.db, alice, child, "roll", INHERIT)
    assert "dice: Re('(\\\\d+)d(\\\\d+)')" in game.db.objects[child]["verbs"]["roll"]["code"]


# Multi-slot pattern used to test repeated split matching limits.
AT = """
def roll(dice: Re(r"\\d+"), target: str | None = None):
    \"\"\"Roll dice at something.\"\"\"
    pass
"""


def test_the_size_limits_hold_for_the_words_and_for_the_match(game, monkeypatch):
    alice = game.players["Alice"]
    kit(game, roll_with(r"(\S+)(?: (\S+))*"))
    # Inputs longer than regex.MAX_TEXT are rejected without matching.
    long = "roll " + "d " * (regex.MAX_TEXT // 2 + 1)
    found = resolve(game.db, alice, long)
    assert found.winner is None or found.winner.scope == "huh"
    [c] = [c for c in found.candidates if c.verb == "roll" and c.status != "ignored"]
    assert c.status == "no match" and f"may match {MAX_MATCHED} characters in all" in c.reason
    assert MAX_MATCHED == regex.MAX_TEXT
    # Matches exceeding the group-value size budget are refused with a clear reason.
    kit(game, roll_with("(" * 6 + ".+" + ")" * 6))
    found = resolve(game.db, alice, "roll " + "x" * 12_000)
    [c] = [c for c in found.candidates if c.verb == "roll" and c.status != "ignored"]
    assert c.status == "no match" and "would give back more than 65536 characters" in c.reason
    # Total matched characters across all split attempts for a line are capped at MAX_MATCHED.
    kit(game, AT, ["roll <dice> at <target...>"])
    matched: list[int] = []
    fullmatch = regex.fullmatch

    def counted(pattern, text, what):
        matched.append(len(text))
        return fullmatch(pattern, text, what)

    monkeypatch.setattr(regex, "fullmatch", counted)
    line = "roll " + " at ".join(["y" * 200] * 120)
    found = resolve(game.db, alice, line)
    [c] = [c for c in found.candidates if c.verb == "roll" and c.status != "ignored"]
    assert c.status == "no match" and c.reason == "the words do not fit dice's expression"
    assert 0 < sum(matched) <= MAX_MATCHED < sum(matched) + len(matched) * 204


def test_the_slot_reads_runs_misses_and_says_what_it_takes(game):
    # Verify full-match dispatch, misses, @commands, help, and /api/commands metadata for Re slots.
    alice = game.players["Alice"]
    dice = kit(game)
    room = game.where(alice)
    game.db.add_verb(room, "roll", ROOM_ROLL.lstrip(), owner=alice, commands=["roll <words>"])
    lines = [
        "roll 3d6",
        "roll fireball",
        "roll 3D6",
        "@commands roll 3d6",
        "@commands roll fireball",
        "help roll",
    ]
    assert slot_problems(ROLL.lstrip(), "roll", ["roll <dice>"]) == []
    assert slot_kinds(ROLL.lstrip(), "roll", "roll <dice>") == {"dice": "expression"}
    listed = {c["pattern"]: c["slots"] for c in offered_commands(game.db, alice)}
    assert listed["roll <dice>"] == {"dice": "expression"}
    said = [(game.do("Alice", line), game.heard()) for line in lines]
    found = resolve(game.db, alice, "roll 12d6")
    assert found.winner.kwargs["dice"] == regex.fullmatch(r"(\d+)d(\d+)", "12d6", "dice's expression")
    # Verify match, fallback to room roll, case sensitivity, and @commands explanations.
    [fit, miss, case, chosen, unfit, helped] = said
    assert fit == (("done", None), {"Alice": ["You roll 3 dice of 6 sides."]})
    assert miss == (("done", None), {"Alice": ["You roll fireball across the floor."]})
    assert case[1] == {"Alice": ["You roll 3D6 across the floor."]}  # case-sensitive unless (?i) is set
    assert (
        chosen[0][1][2]
        == "    with dice={'start': 0, 'end': 3, 'text': '3d6', 'groups': ['3', '6'], 'named': {}}"
    )
    [missed] = [line for line in unfit[0][1] if line.startswith(f"  no match: #{dice}.roll")]
    assert missed.endswith("the words do not fit dice's expression")
    assert helped[1]["Alice"][:2] == ["Roll dice, such as roll 3d6.", "    roll <dice>"]
    # Without a fallback verb, a regex miss reports a near-miss Try hint.
    game.db.remove_verb(room, "roll")
    assert game.do("Alice", "roll fireball") == ("failed", "I don't understand that. Try: roll <dice>")
    # Monty does not evaluate annotations at runtime, so Re need not exist as a runtime builtin.
    assert game.do("Alice", "roll 4d8") == ("done", None)
    assert game.db.get_value(dice, "got")["groups"] == ["4", "8"]
    # Optional Re(...) | None passes None when omitted by an alternate pattern.
    maybe = ROLL.replace('Re(r"(\\d+)d(\\d+)")', 'Re(r"(\\d+)d(\\d+)") | None = None').replace(
        "    this.got = dice\n", "    this.got = dice\n    if dice is None:\n        return\n"
    )
    game.db.set_verb(dice, "roll", code=maybe.lstrip(), commands=["roll <dice>", "roll"])
    assert slot_problems(maybe.lstrip(), "roll", ["roll <dice>", "roll"]) == []
    game.db.set_value(dice, "got", None)  # reset to None so checker sees Any instead of dict
    assert game.server.check_verb(dice, "roll", maybe.lstrip()) == []
    assert game.do("Alice", "roll 2d4") == ("done", None)
    assert game.db.get_value(dice, "got")["groups"] == ["2", "4"]
    assert game.do("Alice", "roll") == ("done", None)
    assert game.db.get_value(dice, "got") is None


def test_the_long_form_is_refused_with_what_to_write(game):
    assert 'dice: Annotated[dict, Re(r"' in LONG
    expression = "Re('(\\\\d+)d(\\\\d+)')"
    said = f"dice is annotated Annotated[dict, {expression}]. Write dice: {expression} instead"
    assert slot_problems(LONG.lstrip(), "roll", ["roll <dice>"]) == [("roll <dice>", said)]
    dice = kit(game, LONG)
    [found] = game.server.check_verb(dice, "roll", LONG.lstrip())
    assert (found["code"], found["message"]) == (
        "command-slot",
        f"The command 'roll <dice>' cannot run: {said}.",
    )
    assert game.do("Alice", "roll 3d6") == ("failed", "I don't understand that.")


def test_the_type_checker_reads_the_slot_in_full_with_diagnostics_where_the_author_wrote_them(game):
    dice = kit(game)
    check = game.server.check_verb
    assert check(dice, "roll", ROLL.lstrip()) == []

    def at(source: str, text: str, line: int) -> tuple[int, int, int, int]:
        """Return 1-based ``(line, start_col, line, end_col)`` for ``text`` on ``line`` of ``source``."""
        col = source.split("\n")[line - 1].index(text) + 1
        return line, col, line, col + len(text)

    def where(found: dict) -> tuple[int, int, int, int]:
        return found["line"], found["col"], found["end_line"], found["end_col"]

    # Type-check diagnostics on Re(...) rewrite back to exact original source line and column positions.
    wrong = 'def roll(dice: Re(3), n: int = "x"):\n    """Roll."""\n    return dice.groups\n'
    found = {d["code"]: d for d in check(dice, "roll", wrong, ["roll <dice> <n>"])}
    assert where(found["invalid-argument-type"]) == at(wrong, "3", 1)
    assert found["invalid-argument-type"]["message"].startswith("Argument to `Re.__init__` is incorrect")
    assert where(found["invalid-parameter-default"]) == at(wrong, 'n: int = "x"', 1)
    assert where(found["unresolved-attribute"]) == at(wrong, "dice.groups", 3)
    assert found["command-slot"]["message"] == (
        "The command 'roll <dice> <n>' cannot run: dice's Re() takes its expression written out as a string, "
        "as Re(r'\\d+')."
    )
    # Multiline Re(...) annotations preserve accurate column offsets on every line.
    long = 'def roll(dice: Re(\n        3), n: int = "x"):\n    """Roll."""\n    pass\n'
    found = {d["code"]: d for d in check(dice, "roll", long, ["roll <dice> <n>"])}
    assert where(found["invalid-argument-type"]) == at(long, "3", 2)
    assert where(found["invalid-parameter-default"]) == at(long, 'n: int = "x"', 2)
    # Re() is rewritten only on entry verb parameters; using it on helper functions triggers a type error.
    helper = 'def _f(x: Re("a")):\n    return x\n\ndef roll(dice: Re("b")) -> Re("c"):\n    pass\n'
    found = check(dice, "roll", helper)
    assert [(d["code"], where(d)) for d in found] == [
        ("invalid-type-form", at(helper, 'Re("a")', 1)),
        ("invalid-type-form", at(helper, 'Re("c")', 4)),
    ]
    assert [d["message"] for d in found] == [
        "Function calls are not allowed in parameter annotations",
        "Function calls are not allowed in return type annotations",
    ]


def test_the_editors_override_keeps_the_slot_and_reads_the_same(game):
    alice = game.players["Alice"]
    dice = kit(game)
    child = game.db.create(dice, owner=alice)
    source = editing.override_verb(game.db, alice, child, "roll", INHERIT)
    assert "def roll(dice: Re('(\\\\d+)d(\\\\d+)')):" in source
    assert "Annotated" not in source and game.server.check_verb(child, "roll", source) == []
    assert slot_kinds(source, "roll", "roll <dice>") == {"dice": "expression"}
    game.db.set_value(child, "location", objref(alice))
    game.db.set_value(alice, "contents", [*game.db.get_value(alice, "contents"), objref(child)])
    game.db.set_value(alice, "features", [objref(child)])
    assert game.do("Alice", "roll 2d4") == ("done", None)
    assert game.heard()["Alice"] == ["You roll 2 dice of 4 sides."]
    kind, lines = game.do("Alice", "@commands roll 2d4")
    assert lines[1].startswith(f"  chosen: #{child}.roll 'roll <dice>' on")
