"""Fallback command resolution: oops typo fixes, near-miss hints, feature/set hints, and ``huh``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from moot.world.commands.binding import _bind, _Players
from moot.world.commands.matching import (
    _NOTHING_KNOWN,
    _contents,
    _Known,
    _names,
    _object_number,
    _ordinal,
    _possessive,
    location,
    may_feature,
    nested_reach,
    shown_name,
)
from moot.world.commands.models import (
    _WIZARD,
    SYS,
    Candidate,
    Resolution,
    _verbs,
    is_person,
)
from moot.world.commands.patterns import (
    _WORD,
    ALL,
    AND,
    ARTICLES,
    BUT,
    HUH,
    MINE,
    NESTING,
    NO_FIT,
    NO_MATCH,
    ORDINALS,
    PRONOUN_POSSESSIVES,
    PRONOUNS,
    THIS,
    PatternError,
    _patterns,
    parse_pattern,
    split_line,
)
from moot.world.errors import InvalidObject, VerbNotFound

if TYPE_CHECKING:
    from moot.world.db import DB

# -- oops word detection ------------------------------------------------------


def _fix(
    db: DB, res: Resolution, player: int, things: list[int], known: _Known, everyone: _Players | None = None
) -> tuple[int, int] | None:
    """Return the ``(start, end)`` span in ``res.line`` for the word ``oops`` should replace, or ``None``.

    Targets either the unknown word inside an unmatched slot (when a command matched structurally
    but failed object/player lookup) or the command word itself (when no in-scope command shares
    that command word). Returns ``None`` for matched commands, disambiguation prompts, near misses,
    and other failure types.
    """
    if res.question is not None or (res.winner is not None and res.winner.scope != "huh"):
        return None
    line = res.line
    lead = len(line) - len(line.lstrip())
    if res.winner is None and res.failed is not None:
        if res.failed.blank is None:
            return None
        at = lead + len(line.strip()) - len(split_line(line)[1])  # Offset of args after command word.
        start, end = res.failed.blank
        players = everyone if res.failed.blank_player else None
        return _unknown_word(db, player, line, at + start, at + end, things, known, players)
    if any(c.status != "ignored" for c in res.candidates if c.scope != "huh"):
        return None  # An in-scope command matched the command word, so this is a near miss.
    word = split_line(line)[0]
    return (lead, lead + len(word)) if word else None


# Parser keywords skipped when picking which word in an unmatched slot is likely misspelled.
_SLOT_WORDS = frozenset(
    (*ARTICLES, MINE, *ORDINALS, *PRONOUNS, *PRONOUN_POSSESSIVES, *NESTING, ALL, *BUT, AND, "me", "here")
)


def _unknown_word(
    db: DB,
    player: int,
    line: str,
    start: int,
    end: int,
    things: list[int],
    known: _Known,
    players: _Players | None = None,
) -> tuple[int, int]:
    """Find the most likely misspelled word span inside ``line[start:end]`` for ``oops``.

    Picks the first token that is neither a parser keyword/ordinal/object ID nor a prefix of any
    candidate name (all player names when ``players`` is given, otherwise names/aliases of objects
    in reach, nested containers, or carried by nearby players). Falls back to the last token.
    """
    if players is not None:
        names = {word for name in players.names() for word in name.split()}
    else:
        near = [*things, *(t for t, _holder in nested_reach(db, player, things))]
        near += [t for person in things if is_person(db, person) for t in _contents(db, person)]
        names = {word for t in near for name in _names(db, t, known.shown) for word in name}
    found = [(start + m.start(), start + m.end()) for m in _WORD.finditer(line[start:end])]
    for a, b in found:
        word = line[a:b].lower()
        if word in _SLOT_WORDS or _ordinal(word) is not None or _object_number(word) is not None:
            continue
        stem = _possessive(word) or word
        if any(name.startswith(stem) for name in names):
            continue
        return a, b
    return found[-1]


def _near_miss(db: DB, player: int, res: Resolution) -> None:
    """Attach a ``Try: ...`` hint when the command word matched in-scope patterns that did not fit.

    Includes patterns whose words did not match the template as well as regex-slot mismatches
    (``unfit``). Appends the hint to ``res.message`` directly when there is no ``huh`` fallback, or
    stores it in ``res.hint`` so ``Server.run_command`` appends it only if ``huh`` fails.
    """
    if res.winner is not None and res.winner.scope != "huh":
        return
    if res.winner is None and res.message != NO_MATCH:
        return  # Keep specific slot or ambiguity errors instead of overwriting with a syntax hint.
    room = location(db, player)
    shown: list[str] = []
    for c in res.candidates:
        if c.status != "no match" or (c.reason != NO_FIT and not c.unfit):
            continue
        text = c.pattern
        if len(c.fillers) == 1:
            this = c.fillers[0]
            name = "me" if this == player else "here" if this == room else shown_name(db, this, res.shown)
            text = " ".join(name if word == f"<{THIS}>" else word for word in text.split())
        if text not in shown:
            shown.append(text)
    if not shown:
        return
    hint = "Try: " + (shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " or " + shown[-1])
    if res.winner is None:
        res.message = f"{NO_MATCH} {hint}"
    else:
        res.hint = hint


# Hint template shown when an unadded carried object provides a matching feature command.
FEATURE_HINT = "Your {thing} has {a} {word} command. Add it as a feature to use it: @add-feature {thing}."


def _feature_hint(
    db: DB,
    player: int,
    res: Resolution,
    things: list[int],
    extra: list[int],
    known: _Known = _NOTHING_KNOWN,
    matched: list[int] | None = None,
    everyone: _Players | None = None,
) -> None:
    """Suggest ``@add-feature`` when an unmatched line fits a non-``<this>`` command on a carried item.

    Only inspects objects in ``player``'s inventory that are eligible features (``may_feature``) and
    not already in ``extra``. Replaces any generic ``Try:`` near-miss hint.
    """
    if res.winner is not None and res.winner.scope != "huh":
        return
    if res.winner is None and not (res.message or "").startswith(NO_MATCH):
        return
    word = split_line(res.line)[0].lower()
    for thing in _contents(db, player):
        if thing in extra or thing == player or not may_feature(db, player, thing):
            continue
        for definer, verb, record in _verbs(db, thing):
            for text in _patterns(db, definer, verb, record):
                try:
                    pattern = parse_pattern(text)
                except PatternError:
                    continue
                if word not in pattern.spellings or pattern.has_this:
                    continue
                c = Candidate(text, definer, verb, "feature", thing, pattern.literals)
                _bind(db, c, res.line, player, things, known, matched, everyone)
                if c.status != "matched" and c.message is None:  # Pattern structure did not fit the line.
                    continue
                words = shown_name(db, thing, res.shown).split()
                name = " ".join(words[1:] if len(words) > 1 and words[0].lower() in ARTICLES else words)
                a = "an" if pattern.word[:1] in "aeiou" else "a"
                hint = FEATURE_HINT.format(thing=name, a=a, word=pattern.word)
                if res.winner is None:
                    res.message = f"{NO_MATCH} {hint}"
                else:
                    res.hint = hint
                return


# Hint templates shown when a player invokes a command from a command set they lack a grant for.
SET_HINT = "{word} is {a} {kind} command. It takes the {grant} grant."
WIZARD_HINT = "{word} is {a} {kind} command. Only a wizard can use it."


def _set_hint(res: Resolution) -> None:
    """Attach a grant/wizard hint when no command matched and the word belongs to an ungranted set.

    Applies only when no more specific error or hint is already present. Does not execute any verbs.
    """
    if res.winner is not None and (res.winner.scope != "huh" or res.hint is not None):
        return
    if res.winner is None and res.message != NO_MATCH:
        return  # Keep existing slot, ambiguity, or near-miss messages.
    lacked = next((c for c in res.candidates if c.lacks is not None), None)
    if lacked is None or lacked.lacks is None:
        return
    key, need = lacked.lacks
    a = "an" if key[:1] in "aeiou" else "a"
    template = WIZARD_HINT if need == _WIZARD else SET_HINT
    hint = template.format(word=parse_pattern(lacked.pattern).word, a=a, kind=key, grant=need)
    if res.winner is None:
        res.message = f"{NO_MATCH} {hint}"
    else:
        res.hint = hint


def _fall_back_to_huh(db: DB, res: Resolution, player: int, room: int | None) -> None:
    """Select a fallback ``huh`` verb (room's own, then player's own, then ``#0``'s) when nothing matched."""
    asked = [
        (oid, whose, _own_huh(db, oid)) for oid, whose in ((room, "the room's "), (player, "the player's "))
    ]
    found = next(((oid, whose, definer) for oid, whose, definer in asked if definer is not None), None)
    if found is None:
        try:
            found = (SYS, "", db.find_verb(SYS, HUH)[0])
        except (VerbNotFound, InvalidObject):
            return
    this, whose, definer = found
    reason = f"no command fits, so {whose}#{definer}.{HUH} decides what the line means"
    huh = Candidate("", definer, HUH, "huh", this, status="won", reason=reason, kwargs={"line": res.line})
    res.candidates.append(huh)
    res.winner, res.message = huh, None


def _own_huh(db: DB, oid: int | None) -> int | None:
    """Return the definer of ``oid``'s ``huh`` verb if defined below the root prototype, else ``None``."""
    if oid is None or not db.valid(oid):
        return None
    try:
        definer, _record = db.find_verb(oid, HUH)
    except VerbNotFound:
        return None
    return None if db.obj(definer)["parent"] is None else definer
