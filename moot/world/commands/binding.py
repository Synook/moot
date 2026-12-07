"""Slot binding for things, people, players, regex expressions, lists, and ``<this>``."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from moot.runtime.values import objref
from moot.world import regex
from moot.world.commands.matching import (
    _NOTHING_KNOWN,
    _by_shown,
    _contents,
    _find,
    _Known,
    _names,
    _number,
    _object_number,
    _which,
    location,
    quoted,
    reach,
    shows_contents,
)
from moot.world.commands.models import (
    PLAYER,
    SYS,
    Candidate,
    How,
    _english,
    _key,
    _ref,
    is_person,
)
from moot.world.commands.patterns import (
    _INT,
    _LIST,
    _OBJ,
    _OBJ_OR_STR,
    _PERSON,
    _PLAYER,
    ALL,
    AND,
    BUT,
    MAX_LIST,
    MAX_MATCHED,
    NESTING,
    NO_FIT,
    THIS,
    TOO_MANY,
    Expression,
    Pattern,
    PatternError,
    Word,
    _fit,
    _params,
    _Reading,
    _slot_type,
    parse_pattern,
)
from moot.world.errors import WorldError

if TYPE_CHECKING:
    from moot.world.db import DB


def _bind(
    db: DB,
    c: Candidate,
    line: str,
    player: int,
    things: list[int],
    known: _Known = _NOTHING_KNOWN,
    matched: list[int] | None = None,
    everyone: _Players | None = None,
    types: Mapping[str, Any] | None = None,
) -> None:
    """Try binding ``line`` to candidate ``c``'s pattern and slot types.

    Sets ``c.status = "matched"`` and populates ``c.kwargs``, ``c.this``, and diagnostic metadata
    on the first reading where every slot binds. Otherwise records the best failure, ambiguity,
    absent-player match, or unmatched-person status on ``c`` for ranking and error reporting.

    ``matched`` holds the remaining character budget shared across all regex slots on the line
    (``MAX_MATCHED``). ``everyone`` caches the world-wide player name index for the line. ``types``
    supplies explicit slot types for server-handled commands without a backing verb.
    """
    pattern = parse_pattern(c.pattern)
    if types is None:
        params = _params(db.objects[c.definer]["verbs"][c.verb]["code"], c.verb)
        try:
            types = {s.name: _slot_type(params, s) for s in pattern.slots if s.name != THIS}
        except PatternError as e:
            whose = "" if c.inherited is None else f", which it inherits from #{c.inherited}.{c.verb}"
            c.reason = f"{c.label} cannot take this pattern{whose}: {e}"
            return
    if everyone is None:
        everyone = _Players(db, things)
    people = _PERSON in types.values() or _PLAYER in types.values()
    longest = _longest(db, types, things, known, everyone) if people else None
    readings = _fit(pattern, line, longest)
    if not readings:
        c.reason = NO_FIT
        return
    if matched is None:
        matched = [MAX_MATCHED]
    failure: tuple[_Failure, _Reading, str] | None = None
    ambiguity: tuple[_Failure, _Reading, str] | None = None
    fewest: tuple[_Failure, _Reading, str] | None = None  # Shortest unmatched person/player reading.
    gone: tuple[_Failure, _Reading, str] | None = None  # First reading naming an absent player.
    every = True  # True while every reading failed solely because a person/player slot matched nobody.
    for reading in readings:
        this, kwargs, failed, only_ambiguous, hows, failed_at = c.this, {}, None, True, [], ""
        parts: list[tuple[str, str, int, How | None]] = []  # List slot matches: (slot, words, oid, how).
        for name, text in reading.slots.items():
            how = None
            if name == THIS:
                this, why, how = _bind_this(db, c, text, player, things, known)
            elif types[name] == _OBJ:
                kwargs[name], why, how = _bind_thing(db, text, player, things, f"<{name}>", known)
            elif types[name] == _OBJ_OR_STR:
                kwargs[name], why, how = _bind_thing(db, text, player, things, f"<{name}>", known, words=True)
                if isinstance(kwargs[name], str) and _only_optional(
                    pattern, text
                ):  # Treat bare optional word (e.g. "look at") as missing the slot, not literal text.
                    why = _nothing(f"<{name}>", text)
            elif types[name] == _LIST:
                kwargs[name], why, named = _bind_list(db, text, player, things, f"<{name}>", known)
                parts += [(name, words, oid, said) for words, oid, said in named]
            elif types[name] == _PERSON:
                kwargs[name], why, how = _bind_person(db, text, player, things, f"<{name}>", known)
            elif types[name] == _PLAYER:
                kwargs[name], why = _bind_player(db, text, player, everyone, f"<{name}>")
            elif isinstance(types[name], Expression):
                kwargs[name], why = _bind_expression(types[name], text, name, matched)
            elif types[name] == _INT:
                kwargs[name] = _number(text)
                why = None
                if kwargs[name] is None:
                    why = _Failure(f'<{name}> takes a number, not "{text}"', f'"{text}" is not a number.')
            else:
                kwargs[name], why = text, None
            if why and why.nothing and types.get(name) in (_OBJ, _PERSON):
                elsewhere = everyone.away(text)  # Distinguish an absent player by full name from a typo.
                if elsewhere is not None:
                    why = _gone(db, f"<{name}>", text, elsewhere)
            if how is not None:
                hows.append((name, text, how))
            if why:
                failed_at = failed_at if failed else name
                failed = failed or why
                if why.slot is None:  # Non-ambiguity failure; stop checking remaining slots in this reading.
                    only_ambiguous = False
                    break
        if not failed:
            unsure = _unsure(db, reading.slots, types, kwargs, player, things, known)
            if unsure and ambiguity is not None and ambiguity[1].form != reading.form:
                break  # Prefer asking to disambiguate a form with more literals over an unsure fallback.
            c.status, c.this, c.kwargs, c.unsure = "matched", this, kwargs, unsure
            c.literals, c.optional = reading.literals, reading.optional
            bound = {
                THIS: this,
                **{k: _ref(db, v) for k, v in kwargs.items() if types[k] not in (_INT, _LIST)},
            }
            c.named, c.listed = [], []
            for name, text in reading.slots.items():
                if name != THIS and types[name] == _LIST:
                    items = [oid for oid in (_ref(db, v) for v in kwargs[name]) if oid is not None]
                    if text.split()[0].lower() == ALL:  # Exclude players from pronoun updates for "all".
                        items = [oid for oid in items if not is_person(db, oid)]
                    c.named += items
                    c.listed += items
                elif bound.get(name) is not None:
                    c.named.append(bound[name])
            c.how = [
                (name, text, bound[name], how) for name, text, how in hows if bound.get(name) is not None
            ] + [(name, words, oid, how) for name, words, oid, how in parts if how is not None]
            c.lists = [
                (name, text, tuple(oid for oid in (_ref(db, v) for v in kwargs[name]) if oid is not None))
                for name, text in reading.slots.items()
                if name != THIS and types[name] == _LIST
            ]
            if known.shown:  # Record slots matched only via dynamic display name, for @commands output.
                rests = {name: how.rest for name, _text, how in hows if how.rest}
                c.by_shown = [
                    (name, text, bound[name])
                    for name, text in reading.slots.items()
                    if bound.get(name) is not None
                    and _by_shown(db, rests.get(name, text), bound[name], known.shown)
                ] + [
                    (name, words, oid)
                    for name, words, oid, how in parts
                    if _by_shown(db, how.rest if how is not None and how.rest else words, oid, known.shown)
                ]
            return
        if failed.nothing and _only_optional(pattern, reading.slots[failed_at]):
            continue  # Skip readings where the slot captured only an optional keyword (e.g. "look at").
        failure = failure or (failed, reading, failed_at)
        if failed.absent is not None and gone is None:
            gone = (failed, reading, failed_at)
        if only_ambiguous and ambiguity is None:
            ambiguity = (failed, reading, failed_at)
        if not failed.nobody:
            every = False
        elif fewest is None or _words(reading, failed_at) < _words(fewest[1], fewest[2]):
            fewest = (failed, reading, failed_at)
    if fewest is not None and ambiguity is None:
        # Preserve priority over <this> patterns when a person/player slot matched nobody. If every reading
        # failed that way, report the shortest unmatched phrase (e.g. "Dave" in "whisper hi to Ann to Dave");
        # otherwise keep the primary reading's error and record the shortest phrase for @commands.
        if every:
            failure = fewest
        else:
            c.nobody_read = fewest[1].slots[fewest[2]]
        c.nobody = f"<{fewest[2]}>"
    if gone is not None and ambiguity is None:
        # An absent player matched by full name takes priority over other failures and sibling patterns
        # (e.g. "say to Ann hi" reports "Ann isn't here." instead of falling back to "say <text...>").
        failure, c.nobody_read = gone, None
        c.nobody, c.absent = f"<{gone[2]}>", gone[0].absent
    if failure is None:  # Every reading failed only on a bare optional keyword.
        c.reason = NO_FIT
        return
    why, reading, name = ambiguity or failure
    c.reason, c.message, c.literals = why.reason, why.message, reading.literals
    c.unfit = why.unfit
    if ambiguity:
        c.ambiguous, c.which = why.slot, why.which
    elif why.nothing:  # Record the unmatched span so `oops` can replace the bad word.
        c.blank, c.blank_player = reading.at[name], types.get(name) == _PLAYER


def _words(reading: _Reading, slot: str) -> int:
    """Return the word count captured by ``slot`` in ``reading``."""
    return len(reading.slots[slot].split())


def _only_optional(pattern: Pattern, text: str) -> bool:
    """Return True if ``text`` is a single word matching an optional literal word in ``pattern``.

    Prevents incomplete inputs like ``look at`` from binding ``at`` as a missing object name (while
    still allowing an object literally named ``at`` to match first).
    """
    words = text.lower().split()
    return len(words) == 1 and any(
        isinstance(e, Word) and e.optional and words[0] in e.words for e in pattern.elements
    )


class _Failure(NamedTuple):
    """Details of why a slot failed to bind.

    Tracks the diagnostic ``reason``, player-facing ``message``, ambiguity metadata (``slot`` and
    ``which``), whether the phrase matched nothing (``nothing``, eligible for ``oops``), whether a
    regex failed (``unfit``, eligible for near-miss hints), whether a person/player slot matched
    nobody (``nobody``), and an ``absent`` player ID matched by full name.
    """

    reason: str
    message: str | None
    slot: str | None = None
    which: tuple[str, tuple[int, ...]] | None = None
    nothing: bool = False
    unfit: bool = False
    nobody: bool = False
    absent: int | None = None


def _unsure(
    db: DB,
    reading: dict[str, str],
    types: Mapping[str, Any],
    kwargs: dict,
    player: int,
    things: list[int],
    known: _Known = _NOTHING_KNOWN,
) -> str | None:
    """Return an explanation if a bound reading should yield to a higher-priority ambiguous match.

    Applies when an ``Obj | str`` slot fell back to raw text (matching nothing in reach), or when a
    ``<this>`` phrase also matches other objects in reach that lack the command.
    """
    for name, text in reading.items():
        if name != THIS and types[name] == _OBJ_OR_STR and isinstance(kwargs.get(name), str):
            return f'<{name}> takes "{text}" as words, which name nothing in reach'
    if THIS in reading and len(_find(db, player, reading[THIS], things, False, known, nest=things)[0]) > 1:
        return f'"{reading[THIS]}" names other things in reach too, which lack this command'
    return None


def _nothing(slot: str, text: str) -> _Failure:
    """Build a not-found failure for ``slot``.

    Produces the same message regardless of hidden or closed containers to avoid leaking contents.
    """
    return _Failure(
        f'{slot}: nothing in reach is called "{text}"', f'I see no "{quoted(text)}" here.', nothing=True
    )


def _ambiguous(db: DB, slot: str, text: str, found: list[int], known: _Known) -> _Failure:
    """Build an ambiguity failure and disambiguation prompt for ``slot``."""
    which = _which(db, text, found, known.shown)
    return _Failure(f"{slot} is ambiguous: {which}", which, slot, (_key(text), tuple(found)))


def _bind_thing(
    db: DB,
    text: str,
    player: int,
    things: list[int],
    slot: str,
    known: _Known = _NOTHING_KNOWN,
    *,
    words: bool = False,
) -> tuple[Any, _Failure | None, How | None]:
    """Bind ``text`` to a single object for ``slot``, returning ``(value, failure, how)``.

    When ``words=True`` (for ``Obj | str`` slots), falls back to returning ``text`` if nothing
    matches.
    """
    # Allow object numbers anywhere and possessive lookups; the verb enforces reach if required.
    found, how = _find(db, player, text, things, True, known, nest=things, owners=things)
    if len(found) == 1:
        return objref(found[0]), None, how
    if found:
        return None, _ambiguous(db, slot, text, found, known), None
    if words:
        return text, None, None
    return None, _nothing(slot, text), None


def _people(db: DB, things: Iterable[int]) -> list[int]:
    """Filter ``things`` to valid player objects (descendants of ``sys.player``), preserving order."""
    kind = _ref(db, db.get_value(SYS, PLAYER)) if db.valid(SYS) else None
    return [] if kind is None else [t for t in things if db.valid(t) and kind in db.ancestors(t)]


def _bind_person(
    db: DB, text: str, player: int, things: list[int], slot: str, known: _Known = _NOTHING_KNOWN
) -> tuple[Any, _Failure | None, How | None]:
    """Bind ``text`` to a single player in reach for a ``Person`` slot.

    Matches only people in ``things`` directly (no out-of-reach IDs, possessives, or nested lookup).
    """
    found, how = _find(db, player, text, _people(db, things), False, known)
    if len(found) == 1:
        return objref(found[0]), None, how
    if found:
        return None, _ambiguous(db, slot, text, found, known), None
    return None, _nobody(slot, text), None


def _nobody(slot: str, text: str) -> _Failure:
    """Build a not-found failure for a ``Person`` slot; eligible for ``oops`` and blocks ``<this>``."""
    return _Failure(
        f'{slot}: nobody in reach is called "{text}"',
        f'I see nobody called "{quoted(text)}" here.',
        nothing=True,
        nobody=True,
    )


def _gone(db: DB, slot: str, text: str, who: int) -> _Failure:
    """Build a failure when ``text`` matches the full name of a player ``who`` who is not in reach.

    Marked as ``nobody`` (not ``nothing``) so it blocks ``<this>`` and sibling patterns without
    being treated as a typo by ``oops``.
    """
    name = str(db.get_value(who, "name"))
    why = f'{slot}: "{text}" is the name of {name} (#{who}), who is not here'
    return _Failure(why, f"{name} isn't here.", nobody=True, absent=who)


class _Players:
    """Lazy per-line index of all players by normalized name, plus currently connected players.

    Used to resolve ``Player`` slots, detect absent players by full name, and compute max player
    name length for greedy pre-``<rest...>`` matching.
    """

    def __init__(self, db: DB, things: Collection[int], online: Callable[[], Iterable[int]] = tuple):
        self._db, self._things, self._online = db, things, online
        self._names: dict[str, int] | None = None
        self._all: frozenset[int] = frozenset()
        self._most = 0
        self._near: set[int] | None = None
        self._connected: list[int] | None = None

    def _index(self) -> dict[str, int]:
        if self._names is None:
            from moot.world.editing import players  # Deferred to avoid a circular import.

            names: dict[str, int] = {}
            found = players(self._db)
            for oid in found:
                name = self._db.get_value(oid, "name")
                if isinstance(name, str):
                    names.setdefault(_key(name), oid)
            self._names, self._all = names, frozenset(found)
            self._most = max((len(n.split()) for n in names), default=1)
        return self._names

    def names(self) -> list[str]:
        """Return all normalized player names."""
        return list(self._index())

    def named(self, words: str) -> int | None:
        """Return the player ID whose full name matches ``words`` (case/whitespace-insensitive)."""
        return self._index().get(_key(words))

    def numbered(self, oid: int) -> bool:
        """Return True if ``oid`` is a player object."""
        self._index()
        return oid in self._all

    def most_words(self) -> int:
        """Return the maximum word count of any player name (at least 1)."""
        self._index()
        return max(self._most, 1)

    def away(self, words: str) -> int | None:
        """Return the player ID matching ``words`` by full name if they are not in reach, else ``None``."""
        found = self.named(words)
        if found is None:
            return None
        if self._near is None:
            self._near = set(self._things)
        return None if found in self._near else found

    def connected(self) -> list[int]:
        """Return sorted IDs of valid currently connected players."""
        if self._connected is None:
            self._connected = sorted({oid for oid in self._online() if self._db.valid(oid)})
        return self._connected


# Maximum number of online player names suggested when a Player slot fails to match.
MAX_NAMED = 6


def _bind_player(
    db: DB, text: str, player: int, everyone: _Players, slot: str
) -> tuple[Any, _Failure | None]:
    """Bind ``text`` to any player in the world for a ``Player`` slot.

    Matches by full name (case/whitespace-insensitive), ``me``, or a player's ``#id``. Because
    player names are unique, this never produces an ambiguity prompt.
    """
    words = " ".join(text.split())
    if words.lower() == "me":
        return objref(player), None
    number = _object_number(words.lower())
    found = everyone.named(words) if number is None else number if everyone.numbered(number) else None
    if found is not None:
        return objref(found), None
    return None, _no_player(db, slot, words, player, everyone)


def _no_player(db: DB, slot: str, words: str, player: int, everyone: _Players) -> _Failure:
    """Build a not-found failure for a ``Player`` slot with hints from currently online players.

    Lists other online players (up to ``MAX_NAMED``), or those sharing the same initial letter, or
    points to ``@who``. Never lists offline players. Eligible for ``oops`` and blocks ``<this>``.
    """
    told = f"There is no player called {words}."
    others = [db.name(oid) for oid in everyone.connected() if oid != player]
    near = [name for name in others if name[:1].lower() == words[:1].lower()]
    if 0 < len(others) <= MAX_NAMED:
        told += f" Connected now: {_english(others)}."
    elif 0 < len(near) <= MAX_NAMED:
        told += f" Did you mean {_english(near, 'or')}?"
    elif others:
        told += " @who lists who is connected."
    return _Failure(f'{slot}: no player is called "{words}"', told, nothing=True, nobody=True)


def _longest(
    db: DB, types: Mapping[str, Any], things: list[int], known: _Known, everyone: _Players
) -> Callable[[str], int]:
    """Return a slot-length bound callback for ``_fit`` when matching before a ``<rest...>`` slot.

    Returns the longest player name word count for ``Player`` slots, the longest nearby person name
    plus 2 (for article + ordinal) for ``Person`` slots, and ``0`` for all other slots.
    """
    most: list[int] = []

    def longest(name: str) -> int:
        if types.get(name) == _PLAYER:
            return everyone.most_words()
        if types.get(name) != _PERSON:
            return 0
        if not most:
            names = [n for p in _people(db, things) for n in _names(db, p, known.shown)]
            most.append(max((len(n) for n in names), default=0) + 2)
        return most[0]

    return longest


def _bind_expression(
    expression: Expression, text: str, name: str, matched: list[int]
) -> tuple[Any, _Failure | None]:
    """Fullmatch ``text`` against regex ``expression`` using RE2 within the shared ``matched`` budget.

    Returns a silent ``unfit`` failure on non-match so resolution can try other commands and treat
    the command as a near miss if nothing else matches.
    """
    if len(text) > matched[0]:
        return None, _Failure(
            f"<{name}>: the line's expressions may match {MAX_MATCHED} characters in all", None
        )
    matched[0] -= len(text)
    try:
        found = regex.fullmatch(expression.pattern, text, f"{name}'s expression")
    except WorldError as e:
        return None, _Failure(f"<{name}>: {e.message}", None)
    if found is None:
        return None, _Failure(f"the words do not fit {name}'s expression", None, unfit=True)
    return found, None


def everything(db: DB, player: int, things: Sequence[int] | None = None) -> list[int]:
    """Return what ``all`` matches for ``player``: everything in reach except ``player`` and their room."""
    room = location(db, player)
    return [t for t in (reach(db, player) if things is None else things) if t != player and t != room]


_Named = list[tuple[str, int, "How | None"]]  # List item matches: (phrase, oid, how).


def _bind_list(
    db: DB, text: str, player: int, things: list[int], slot: str, known: _Known = _NOTHING_KNOWN
) -> tuple[Any, _Failure | None, _Named]:
    """Bind ``text`` to a list of object references for a ``list[Obj]`` slot.

    Supports ``all``, ``all but/except ...``, ``all in/on/... <container>``, single object or
    pronoun matches, and comma/``and``-separated lists. Also returns per-item ``How`` records for
    ``@commands`` diagnostics.
    """
    words = text.split()
    low = [w.lower() for w in words]
    if low == [ALL]:
        return _listed(everything(db, player, things))
    if low[0] == ALL and low[1] in BUT and len(low) > 2:
        left, why, named = _parts(db, " ".join(words[2:]), player, things, slot, known, every=True)
        if why is not None:
            return None, why, []
        return _listed([t for t in everything(db, player, things) if t not in left], named)
    if low[0] == ALL and low[1] in NESTING and len(low) > 2:
        holders = _find(db, player, " ".join(words[2:]), things, False, known, nest=things)[0]
        holders = [h for h in holders if shows_contents(db, h)]
        if not holders:  # Match failure message hides whether a closed container exists or holds items.
            return None, _nothing(slot, text), []
        return _listed(list(dict.fromkeys(t for h in holders for t in _contents(db, h))))
    found, how = _find(db, player, text, things, True, known, nest=things, owners=things)
    if found and how is not None and how.pronoun:  # Plural pronoun ("them") binds all referenced items.
        return _listed(found, [(text, found[0], how)] if len(found) == 1 else [])
    if len(found) == 1:
        return _listed(found, [(text, found[0], how)])
    if found:
        return None, _ambiguous(db, slot, text, found, known), []
    left, why, named = _parts(db, text, player, things, slot, known)
    if why is not None:
        return None, why, []
    return _listed(left, named)


def _listed(found: list[int], named: _Named | None = None) -> tuple[Any, _Failure | None, _Named]:
    """Wrap matched IDs as object refs for a list slot, rejecting lists longer than ``MAX_LIST``."""
    if len(found) > MAX_LIST:
        return None, _Failure(f"the list names more than {MAX_LIST} things", TOO_MANY), []
    return [objref(t) for t in found], None, named or []


def _parts(
    db: DB,
    text: str,
    player: int,
    things: list[int],
    slot: str,
    known: _Known,
    *,
    every: bool = False,
) -> tuple[list[int], _Failure | None, _Named]:
    """Resolve a comma/``and``-separated list phrase into deduplicated object IDs.

    Fails if any part matches nothing, or if any part is ambiguous (unless ``every=True``, as in
    ``all but X``, where all matches for each part are included). Rejects more than ``MAX_LIST``
    parts before matching.
    """
    parts = _split_list(text)
    if len(parts) > MAX_LIST:
        return [], _Failure(f"the list has more than {MAX_LIST} parts", TOO_MANY), []
    if len(parts) < 2 and not every:
        return [], _nothing(slot, text), []
    found = [
        (part, *_find(db, player, part, things, True, known, nest=things, owners=things)) for part in parts
    ]
    for part, named, _how in found:
        if not named:
            return [], _nothing(slot, part), []
    for part, named, how in found:
        if len(named) > 1 and not every and not (how is not None and how.pronoun):
            return [], _ambiguous(db, slot, part, named, known), []
    out = list(dict.fromkeys(oid for _part, named, _how in found for oid in named))
    return out, None, [(part, named[0], how) for part, named, how in found if len(named) == 1]


def _split_list(text: str) -> list[str]:
    """Split ``text`` on commas and ``and`` into non-empty phrases, stopping past ``MAX_LIST``."""
    parts: list[str] = []
    current: list[str] = []
    for word in text.split():
        for i, piece in enumerate(word.split(",")):
            if i or piece.lower() == AND:
                if current:
                    parts.append(" ".join(current))
                    current = []
                if len(parts) > MAX_LIST:
                    return parts
            if piece and piece.lower() != AND:
                current.append(piece)
    if current:
        parts.append(" ".join(current))
    return parts


def _bind_this(
    db: DB, c: Candidate, text: str, player: int, things: list[int], known: _Known = _NOTHING_KNOWN
) -> tuple[Any, _Failure | None, How | None]:
    """Bind ``text`` to the target object for a ``<this>`` slot.

    Matches against objects in reach defining the command (``c.fillers``), or nested objects
    defining it (``c.nested``) when addressed by container path or ``#id``.
    """
    number = _object_number(" ".join(text.split()))
    if number is not None and number in c.nested:
        return number, None, None  # Allow direct #id lookup for nested targets (e.g. "@lock #30 with here").
    want = {*c.fillers, *c.nested}
    nest = things if c.nested else None
    found, how = _find(db, player, text, c.fillers, False, known, nest=nest, want=want)
    if len(found) == 1:
        return found[0], None, how
    if found:
        return None, _ambiguous(db, "<this>", text, found, known), None
    # Suppress "I see no X here" if another object in reach has that name (it just lacks this command).
    elsewhere = _find(db, player, text, things, False, known, nest=things)[0]
    reason = f'<this>: "{text}" names nothing in reach that has this command'
    if elsewhere:
        return None, _Failure(reason, None), None
    return None, _Failure(reason, f'I see no "{quoted(text)}" here.', nothing=True), None
