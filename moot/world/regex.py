"""Bounded RE2 regular-expression matching for command pattern slots (`Re(...)`).

Compiles and caches up to `CACHE_SIZE` RE2 patterns with strict pattern length,
compilation memory (`128 KiB`), input length, and match-size caps so command
parsing runs in guaranteed linear time without backtracking ReDoS.
"""

from __future__ import annotations

import functools
import re
from typing import Any

import re2

from moot.world.errors import InvalidArgument, InvalidValue

MAX_PATTERN = 1_000  # max characters in a regex pattern
MAX_TEXT = 16_384  # max characters in matched input text
MAX_MEM = 128 << 10  # RE2 memory cap per pattern (program + DFA states)
MAX_RESULT = 65_536  # max total characters across returned match groups
CACHE_SIZE = 256  # LRU cache size for compiled patterns

CLIP = 40  # max snippet length quoted in error messages
_RANGE = re.compile(r"\{(\d+),(\d+)\}")  # matches bounded repetition counts like {2,24}


# -- compilation and error translation ------------------------------------------


def _str(v: Any, what: str, limit: int) -> str:
    if not isinstance(v, str):
        raise InvalidArgument(f"{what} must be a str, not {type(v).__name__}")
    if len(v) > limit:  # check length before interpolating into any error message
        raise InvalidValue(f"{what} is {len(v)} characters long, and may be {limit} at most")
    return v


def _clip(text: str) -> str:
    return text if len(text) <= CLIP else text[:CLIP] + "..."


def _bytewise(pattern: str) -> bool:
    """Return whether ``pattern`` contains ``\\C`` outside a ``\\Q...\\E`` literal quote."""
    i = pattern.find("\\")
    while i != -1:
        after = pattern[i + 1 : i + 2]
        if after == "C":
            return True
        if after == "Q":
            i = pattern.find("\\E", i + 2)
            if i == -1:
                return False
        i = pattern.find("\\", i + 2)
    return False


_LOOKING = ("(?=", "(?!", "(?<=", "(?<!")  # lookaround prefixes as quoted in RE2 errors
_REFERS = "which RE2 can't do. Compare the groups in code instead."
_LOOKS = "which RE2 can't do. Match that text too, and use a group for the part you want."


def explain(error: str, pattern: str) -> str:
    """Translate an RE2 compilation error for ``pattern`` into a plain-English message."""
    what, _, part = error.partition(": ")
    part = _clip(part)
    if what == "invalid escape sequence":
        if part[1:2].isdigit() or part[1:2] in ("g", "k"):
            return f"the pattern refers back to a group with {part}, {_REFERS}"
        if part == "\\Z":
            return "the pattern ends the text with \\Z, which RE2 writes as \\z"
        return f"the pattern has {part}, which is no escape RE2 knows. Write \\\\ for a backslash."
    if what == "invalid perl operator":
        if part in _LOOKING:
            return f"the pattern looks ahead or behind with {part}, {_LOOKS}"
        if part == "(?P" and "(?P=" in pattern:
            return f"the pattern refers back to a group with (?P=, {_REFERS}"
        return f"the pattern has {part}, which RE2 can't do"
    if what == "missing )":
        return "the pattern opens a group with ( and never closes it"
    if what in ("unexpected )", "missing ("):
        return "the pattern closes a group with ) that it never opened"
    if what == "missing ]":
        return "the pattern opens a set with [ and never closes it"
    if what == "trailing \\":
        return "the pattern ends with a lone \\. Write \\\\ for a backslash."
    if what in ("no argument for repetition operator", "missing argument to repetition operator"):
        return f"the pattern has {part} with nothing before it to repeat"
    if what in ("bad repetition operator", "invalid nested repetition operator"):
        return f"the pattern repeats a repeat with {part}, which RE2 can't do"
    if what == "invalid repetition size":
        counts = _RANGE.fullmatch(part)
        if counts and int(counts[1]) > int(counts[2]):
            return f"the pattern repeats with {part}, whose smaller count must come first"
        return f"the pattern repeats with {part}, and RE2 repeats at most 1000 times in all"
    if what == "invalid character class range" and len(part) == 3 and part[1] == "-":
        return f"the range {part} runs backwards. Write the smaller character first."
    if what in ("invalid character class range", "invalid character class"):
        return f"the pattern has {part}, which is no class of characters RE2 knows"
    if what == "invalid named capture group":
        return f"the pattern names a group badly with {part}. A name is letters, digits and _."
    if what.startswith("pattern too large"):
        return (
            "the pattern is too large for RE2. A counted repeat copies what it repeats, "
            "so write \\pL+ for \\pL{2,24}."
        )
    return f"the pattern can't be read: {_clip(error)}"


@functools.lru_cache(maxsize=CACHE_SIZE)
def _compiled(pattern: str) -> Any:
    """Compile and LRU-cache ``pattern`` with RE2 under memory limits.

    Invalid patterns raise ``InvalidValue`` and are not cached.
    """
    if _bytewise(pattern):
        raise InvalidValue("the pattern has \\C, which matches part of a character. Write . for a character.")
    options = re2.Options()
    options.max_mem = MAX_MEM
    options.log_errors = False  # suppress C++ stderr logging; errors are returned to the editor
    try:
        return re2.compile(pattern, options)
    except re2.error as e:
        message = e.args[0] if e.args else ""
        message = message.decode("utf-8", "replace") if isinstance(message, bytes) else str(message)
        raise InvalidValue(explain(message, pattern)) from None
    finally:
        re2.purge()  # clear re2's internal 128-entry cache so our LRU cache is the single bound


# -- match extraction -----------------------------------------------------------


def _size(m: Any, group: int) -> int:
    """Return a group's character contribution toward ``MAX_RESULT`` (length + 1)."""
    start, end = m.span(group)
    return 1 if start < 0 else end - start + 1


def _match_value(name: str, regexp: Any, m: Any) -> dict:
    """Convert an RE2 match ``m`` into a bounded ``{'start', 'end', 'text', 'groups', 'named'}`` dict."""
    count, index = regexp.groups, regexp.groupindex
    size = sum(_size(m, g) for g in range(count + 1)) + sum(_size(m, g) for g in index.values())
    if size > MAX_RESULT:
        raise InvalidValue(
            f"{name} would give back more than {MAX_RESULT} characters, and may give {MAX_RESULT} at most"
        )
    groups = [m[g] for g in range(1, count + 1)]
    start, end = m.span()
    named = {key: groups[g - 1] for key, g in index.items()}
    return {"start": start, "end": end, "text": m[0], "groups": groups, "named": named}


def compiled(pattern: Any, what: str) -> Any:
    """Validate and compile a command-slot regex ``pattern``, labeling errors with ``what``."""
    return _compiled(_str(pattern, what, MAX_PATTERN))


def fullmatch(pattern: Any, text: Any, what: str) -> dict | None:
    """Match ``pattern`` against all of ``text``, returning a match dict or ``None``."""
    regexp = compiled(pattern, what)
    found = regexp.fullmatch(_str(text, "the line", MAX_TEXT))
    return None if found is None else _match_value(what, regexp, found)
