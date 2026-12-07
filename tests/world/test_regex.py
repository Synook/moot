"""Tests for host-side RE2 regular expressions used by command ``Re(...)`` slots (``moot.world.regex``).

Covers match dict format, compile/match error messages, size and complexity limits, and caching. End-to-end
slot matching is in ``commands/test_regex_slot.py``; sandbox ``re`` is in ``test_host_ops.py``.
"""

import re
import time

import pytest
import re2

from moot.runtime import prelude
from moot.world import regex
from moot.world.errors import InvalidArgument, InvalidValue

WHAT = "dice's expression"  # label used in compile/match error messages


def matched(pattern: str, text: str) -> dict | None:
    return regex.fullmatch(pattern, text, WHAT)


# -- match results --------------------------------------------------------------------------------


def test_a_match_is_a_plain_dict_of_where_it_lies_its_text_its_groups_and_its_named_groups():
    dice = r"(?P<count>\d*)d(?P<sides>\d+)(?P<bonus>[+-]\d+)?"
    assert matched(r"(\d+)d(\d+)", "3d6") == {
        "start": 0,
        "end": 3,
        "text": "3d6",
        "groups": ["3", "6"],
        "named": {},
    }
    assert matched(dice, "d20") == {
        "start": 0,
        "end": 3,
        "text": "d20",
        "groups": ["", "20", None],  # unmatched optional group is None
        "named": {"count": "", "sides": "20", "bonus": None},
    }
    assert matched(dice, "d20 ") is None  # fullmatch only; trailing space fails
    assert matched(r"(a)|(b)", "b")["groups"] == [None, "b"]
    assert matched("", "") == {"start": 0, "end": 0, "text": "", "groups": [], "named": {}}
    # Offsets are character indices so text[start:end] slices the matched substring.
    assert matched(r"(?i)señor ödön", "Señor ÖDÖN")["end"] == 10
    assert matched(r"\pL+ (\pL+)", "日本語 café")["groups"] == ["café"]
    assert matched(r"\w+", "café") is None  # RE2 \w matches ASCII characters only
    assert matched(r"\Q\C\E", "\\C")["text"] == "\\C"  # \C inside \Q...\E is literal


# Patterns where RE2 and Python's re produce identical fullmatch results.
ALIKE = [
    (r"(\d+)d(\d+)", "3d6"),
    (r"(\w)(\d)?", "a"),
    (r"x*", "xxx"),
    (r"(?P<k>\w+)=(?P<v>\w*)", "a="),
    (r"(a)|(b)", "b"),
    (r"(?i)É", "é"),
    (r"(?s)a.c", "a\nc"),
    (r"日本(語)?", "日本語"),
    (r"😀+", "😀😀"),
]


@pytest.mark.parametrize("pattern, text", ALIKE)
def test_the_match_holds_what_pythons_match_gives(pattern, text):
    found = re.fullmatch(pattern, text)
    assert matched(pattern, text) == {
        "start": found.start(),
        "end": found.end(),
        "text": found.group(),
        "groups": list(found.groups()),
        "named": found.groupdict(),
    }


# -- linear-time guarantee -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pattern, text",
    [
        (r"^(a+)+$", "a" * 10_000 + "b"),  # catastrophic backtracking pattern in NFA engines
        (r"(a|aa)+$", "a" * 10_000 + "b"),
        (r"(a|a)*b", "a" * 10_000),
        (r"^(\w+\s?)*$", "word " * 2_000 + "!"),
        (r"(x+x+)+y", "x" * 10_000),
        (r"(.*a){12}", "a" * 10_000 + "b"),
        (r"^(([a-z])+.)+[A-Z]([a-z])+$", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" * 240 + "!"),
    ],
)
def test_catastrophic_patterns_run_in_linear_time(pattern, text):
    # Backtracking engines take exponential time on these patterns (Python's re takes ~600 ms at length 25),
    # whereas RE2 stays linear in input length.
    start = time.perf_counter()
    assert matched(pattern, text) is None
    assert time.perf_counter() - start < 1.0, pattern  # completes in a few milliseconds under RE2


# -- rejected patterns and limits -----------------------------------------------------------------


REFERS = "which RE2 can't do. Compare the groups in code instead."
LOOKS = "which RE2 can't do. Match that text too, and use a group for the part you want."


def test_backreferences_look_around_and_malformed_patterns_are_refused_in_plain_words():
    refusals = {
        r"(\w)\1": rf"the pattern refers back to a group with \1, {REFERS}",
        r"(?P<x>\w)(?P=x)": f"the pattern refers back to a group with (?P=, {REFERS}",
        r"(?<x>a)\k<x>": rf"the pattern refers back to a group with \k, {REFERS}",
        r"foo(?=bar)": f"the pattern looks ahead or behind with (?=, {LOOKS}",
        r"(?<!no )thanks": f"the pattern looks ahead or behind with (?<!, {LOOKS}",
        r"(?>atomic)": "the pattern has (?>, which RE2 can't do",
        r"(abc": "the pattern opens a group with ( and never closes it",
        r"abc)": "the pattern closes a group with ) that it never opened",
        r"[abc": "the pattern opens a set with [ and never closes it",
        "abc\\": r"the pattern ends with a lone \. Write \\ for a backslash.",
        r"*a": "the pattern has * with nothing before it to repeat",
        r"a**": "the pattern repeats a repeat with **, which RE2 can't do",
        r"a{1001}": "the pattern repeats with {1001}, and RE2 repeats at most 1000 times in all",
        r"(a{100}){100}": "the pattern repeats with {100}, and RE2 repeats at most 1000 times in all",
        r"a{3,2}": "the pattern repeats with {3,2}, whose smaller count must come first",
        r"[z-a]": "the range z-a runs backwards. Write the smaller character first.",
        r"\p{Elvish}": r"the pattern has \p{Elvish}, which is no class of characters RE2 knows",
        r"[[:vowel:]]": "the pattern has [:vowel:], which is no class of characters RE2 knows",
        r"\Z": r"the pattern ends the text with \Z, which RE2 writes as \z",
        r"\q": r"the pattern has \q, which is no escape RE2 knows. Write \\ for a backslash.",
        r"(?P<a-b>x)": "the pattern names a group badly with (?P<a-b>. A name is letters, digits and _.",
        r"x\C": r"the pattern has \C, which matches part of a character. Write . for a character.",
        r"\pL{2,24}": r"the pattern is too large for RE2. A counted repeat copies what it repeats, "
        r"so write \pL+ for \pL{2,24}.",
    }
    for pattern, message in refusals.items():
        with pytest.raises(InvalidValue) as refused:
            regex.compiled(pattern, WHAT)
        assert refused.value.message == message, pattern
        with pytest.raises(InvalidValue):  # match also fails during compilation
            matched(pattern, "abc")


def test_each_limit_is_held_and_named_as_the_slot_names_its_pattern():
    assert (regex.MAX_PATTERN, regex.MAX_TEXT, regex.MAX_RESULT) == (1_000, 16_384, 65_536)
    assert matched("a" * 1000, "a" * 1000)["end"] == 1000
    with pytest.raises(
        InvalidValue, match="dice's expression is 1001 characters long, and may be 1000 at most"
    ):
        matched("a" * 1001, "a")
    assert matched("a*", "a" * 16_384)["end"] == 16_384
    with pytest.raises(InvalidValue, match="the line is 16385 characters long, and may be 16384 at most"):
        matched("a*", "a" * 16_385)
    # Output size limit: 65,536 chars across match and groups (plus 1 per string/None entry).
    assert len(matched("((((.*))))", "a" * 13_106)["groups"]) == 4
    with pytest.raises(InvalidValue, match="dice's expression would give back more than 65536 characters"):
        matched("(((((.*)))))", "a" * 16_384)
    for pattern, text in ((5, "a"), ("a", None)):
        with pytest.raises(InvalidArgument):
            matched(pattern, text)


# -- caching --------------------------------------------------------------------------------------


def test_the_cache_stays_bounded_however_many_patterns_are_compiled():
    regex._compiled.cache_clear()
    n = regex.CACHE_SIZE + 100
    for i in range(n):
        assert (matched("x" + str(i), "x1") is None) == (i != 1)
    info = regex._compiled.cache_info()
    assert (info.currsize, info.maxsize) == (regex.CACHE_SIZE, regex.CACHE_SIZE)
    assert re2._Regexp._make.cache_info().currsize == 0  # RE2's internal cache is bypassed
    # Invalid patterns are not cached and raise on every attempt.
    for _ in range(2):
        with pytest.raises(InvalidValue, match="the pattern opens a group with"):
            regex.compiled("(", WHAT)
    assert regex._compiled.cache_info().currsize == regex.CACHE_SIZE


def test_no_verb_has_a_regular_expression_builtin_or_host_call_since_core_18():
    # Verbs use Python's re inside Monty rather than host functions; verify the prelude exposes no re_
    # builtin.
    names = {line.split("(")[0][4:] for line in prelude.PRELUDE.split("\n") if line.startswith("def ")}
    assert not {name for name in names if name.startswith("re_")}
    assert not {name for name in prelude.HOST_FUNCTIONS if name.startswith("_re_")}
    assert "def re_" not in prelude.BUILTIN_STUBS
