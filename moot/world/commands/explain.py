"""Human-readable ``@commands`` resolution reports and diagnostic formatting."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from moot.world.commands.binding import _split_list
from moot.world.commands.matching import _nth, _thing, location
from moot.world.commands.models import (
    _ORDER,
    Candidate,
    How,
    Resolution,
    _english,
    _ref,
    is_person,
)
from moot.world.commands.patterns import ALL, NO_MATCH, NO_NAMES, parse_pattern, split_line

if TYPE_CHECKING:
    from moot.world.db import DB

# -- diagnostic formatting ----------------------------------------------------


def _value(db: DB, value: Any, shown: Mapping[int, str] = NO_NAMES) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_value(db, v, shown) for v in value) + "]"
    oid = _ref(db, value)
    return _thing(db, oid, shown) if oid is not None else repr(value)


def describe(db: DB, c: Candidate, shown: Mapping[int, str] = NO_NAMES) -> str:
    """Format a candidate as a single line showing its verb, pattern, and target/definer object."""
    if c.scope in ("huh", "order") and c.this is not None:
        return f"{c.label} on {_thing(db, c.this, shown)}"
    if c.this is not None and c.scope != "elsewhere":
        where = f"on {_thing(db, c.this, shown)}"
    else:
        where = f"defined on {_thing(db, c.definer, shown)}"
    return f"{c.label} {c.pattern!r} {where}"


# Display label overrides for candidate statuses in @commands output.
LABELS = {"won": "chosen"}


@dataclass(frozen=True)
class WayOut:
    """Exit matched by a room's ``find_exit`` hook, with display names for ``@commands`` reports."""

    exit: int
    name: str
    destination: int | None
    destination_name: str


def report(db: DB, res: Resolution, way: WayOut | None = None) -> list[str]:
    """Format ``@commands`` diagnostic lines explaining every candidate and the final resolution.

    Includes ``way`` if the line matched a room exit when no regular command matched. Uses display
    names from ``res.shown``, explains display-name-only matches, abbreviations, optional words,
    list bindings, and non-trivial slot matches (via ``told``), and lists missing command-set
    candidates as ignored.
    """
    shown = res.shown
    commands = [c for c in res.candidates if c.scope != "huh"]
    # Regular in-scope candidates, excluding ungranted command sets and fallback orders.
    near = [c for c in commands if c.lacks is None and c.scope != "order"]
    line = res.line.strip()
    if way is not None and not near:
        lines = [f"{line!r} is an exit here. {_leads(way)}"]
    elif not near:
        word = split_line(res.line)[0]
        lines = [f"Nothing in reach has a command {word!r}."]
    else:
        lines = [f"Commands for {line!r}:"]
    for c in sorted(commands, key=lambda c: _ORDER[c.status]):
        lines.append(f"  {LABELS.get(c.status, c.status)}: {describe(db, c, shown)}: {c.reason}")
        if c.status == "won" and c.kwargs:
            lines.append("    with " + ", ".join(f"{k}={_value(db, v, shown)}" for k, v in c.kwargs.items()))
        for _slot, words, oid in c.by_shown if c.status == "won" else ():
            named = (
                f"{' '.join(words.split())!r} names {_thing(db, oid, shown)} by the name it last showed you."
            )
            lines.append(f"    {named} Its name is {db.name(oid)}.")
        if c.status == "won":
            lines += [f"    {said}" for said in _how_read(db, res, c)]
    winner = res.winner
    if winner is not None and winner.scope == "huh":
        if way is not None and near:
            lines.append(f"{line!r} is an exit here. {_leads(way)}")
        lines.append(f"Result: no command fits, so it runs {winner.label}, which decides what the line means")
    elif winner is not None and winner.this is not None:
        lines.append(f"Result: runs {winner.label} on {_thing(db, winner.this, shown)}")
    else:
        first_line = (res.message or "").splitlines()[0] if res.message else ""
        lines.append(f"Result: {first_line}")
    return lines


def report_own(db: DB, res: Resolution) -> list[str]:
    """Format ``@commands`` output for a built-in server command resolved via ``resolve_own``."""
    word = split_line(res.line)[0].lower()
    lines = [f"{res.line.strip()!r} is the world's own {word}, which it reads before any verb."]
    winner = res.winner
    if winner is None:
        lines.append(f"Result: {(res.message or NO_MATCH).splitlines()[0]}")
        return lines
    lines.append(f"  {LABELS['won']}: {winner.pattern!r}")
    if winner.kwargs:
        lines.append("    with " + ", ".join(f"{k}={_value(db, v)}" for k, v in winner.kwargs.items()))
    lines.append("Result: the world does it itself, and runs no verb, so no code sees the words")
    return lines


def _how_read(db: DB, res: Resolution, c: Candidate) -> list[str]:
    """Format diagnostic detail lines for how ``res.line`` matched winning candidate ``c``."""
    out = []
    if c.inherited is not None:
        out.append(f"{c.label} inherits the pattern from #{c.inherited}.{c.verb}.")
    if c.short:
        out.append(f"{split_line(res.line)[0].lower()!r} is short for {parse_pattern(c.pattern).word}.")
    out += [f"The line has the optional word {word!r}." for word in c.optional]
    for _slot, words, things in c.lists:  # Skip single plain-name list slots, which behave like Obj slots.
        low = words.lower().split()
        if len(things) == 1 and low[0] != ALL and len(_split_list(words)) == 1:
            continue
        named = _english([_thing(db, t, res.shown) for t in things]) if things else "nothing"
        out.append(f"{' '.join(words.split())!r} names {named}.")
    out += [told(db, words, oid, how, res.shown) for _slot, words, oid, how in c.how]
    return out


def told(db: DB, words: str, oid: int, how: How, shown: Mapping[int, str] = NO_NAMES) -> str:
    """Format a sentence explaining how ``words`` resolved to ``oid`` via ``how``."""
    said, thing = repr(" ".join(words.split())), _thing(db, oid, shown)
    if how.chosen:
        return f"{said} names the one you chose: {thing}."
    if how.pronoun and is_person(db, oid):
        return f"{said} names the last player you named who goes by {how.pronoun}: {thing}."
    if how.pronoun:
        return f"{said} names what you last named: {thing}."
    if how.within:
        holder = location(db, oid)
        where = f" {how.within} {_thing(db, holder, shown)}" if holder is not None else ""
        return f"{said} names what {how.rest!r} names{where}: {thing}."
    if how.owned:
        holder = location(db, oid)
        who = _thing(db, holder, shown) if holder is not None else "someone"
        if how.nth:
            nth = _nth(how.nth)
            return f"{said} names the {nth} of the things {who} carries that {how.rest!r} names: {thing}."
        return f"{said} names what {how.rest!r} names among what {who} carries: {thing}."
    if how.nth:
        whose = " you carry" if how.mine else ""
        return f"{said} names the {_nth(how.nth)} of the things{whose} that {how.rest!r} names: {thing}."
    if how.mine:
        return f"{said} names a thing you carry: {thing}."
    return f"{said} names what {how.rest!r} names: {thing}."


def _leads(way: WayOut) -> str:
    """Format a sentence stating where ``way`` leads."""
    if way.destination is None:
        return "It leads nowhere yet."
    return f"It leads to {way.destination_name} (#{way.destination})."
