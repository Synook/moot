"""Command resolution, candidate collection, ranking, orders, pronouns, and disambiguation answers."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import TYPE_CHECKING

from moot.runtime.values import objref
from moot.world.commands.binding import (
    _bind,
    _Players,
)
from moot.world.commands.explain import describe
from moot.world.commands.hints import (
    _fall_back_to_huh,
    _feature_hint,
    _fix,
    _near_miss,
    _set_hint,
)
from moot.world.commands.matching import (
    _NOTHING_KNOWN,
    _find,
    _Known,
    _ordinal,
    _searched,
    _thing,
    _which,
    features,
    find_things,
    location,
    nested_reach,
    reach,
)
from moot.world.commands.models import (
    _ORDER,
    _WIZARD,
    COMMAND_SETS,
    ORDER,
    REFUSES,
    SAY,
    SYS,
    WIZARD_COMMANDS,
    Candidate,
    Question,
    Resolution,
    _english,
    _key,
    _ref,
    all_command_sets,
    is_person,
)
from moot.world.commands.patterns import (
    AGAIN,
    ARTICLES,
    EXPLAIN,
    MAX_DIGITS,
    MAX_MATCHED,
    NESTING,
    NO_CHOICES,
    NO_MATCH,
    NO_NAMES,
    NO_PRONOUNS,
    OOPS,
    PRONOUNS,
    Pattern,
    PatternError,
    _answers,
    _patterns,
    _says_to,
    commands_of,
    parse_pattern,
    split_line,
)

if TYPE_CHECKING:
    from moot.world.db import DB


def resolve(
    db: DB,
    player: int,
    line: str,
    shown: Mapping[int, str] = NO_NAMES,
    *,
    pronouns: Mapping[str, Sequence[int]] = NO_PRONOUNS,
    chosen: Mapping[str, int] = NO_CHOICES,
    online: Callable[[], Iterable[int]] = tuple,
) -> Resolution:
    """Resolve ``line`` typed by ``player`` into a winning candidate or failure ``Resolution``.

    Uses per-player ``shown`` display names, ``pronouns``, and prior disambiguation ``chosen``
    mappings during slot binding. ``online()`` provides currently connected player IDs when a
    ``Player`` slot needs failure hints. Falls back to comma-addressed orders, then ``huh``, then
    near-miss/feature/command-set hints and ``oops`` span detection. Runs no verbs.
    """
    word, argstr = split_line(line)
    room = location(db, player)
    things = reach(db, player)
    extra = features(db, player)
    known = _Known(shown, pronouns, chosen) if (shown or pronouns or chosen) else _NOTHING_KNOWN
    # Only scan nested containers for <this> commands if the line uses a nesting preposition or #id.
    says_where = any(w in NESTING or w[:1] == "#" for w in argstr.lower().split())
    nested = [oid for oid, _holder in nested_reach(db, player, things)] if says_where else []
    candidates = _candidates(db, player, room, things, extra, word.lower(), nested)
    matched = [MAX_MATCHED]  # Shared character budget across all regex slots on the line.
    everyone = _Players(db, things, online)
    for c in candidates:
        if c.status != "ignored":
            _bind(db, c, line, player, things, known, matched, everyone)
    resolution = Resolution(line, argstr, candidates, shown=shown, chosen=chosen)
    _rank(db, resolution)
    if resolution.winner is None and resolution.message == NO_MATCH:
        if not _order(db, resolution, player, room, things, known):
            _fall_back_to_huh(db, resolution, player, room)
    _near_miss(db, player, resolution)
    _feature_hint(db, player, resolution, things, extra, known, matched, everyone)
    _set_hint(resolution)
    resolution.fix = _fix(db, resolution, player, things, known, everyone)
    return resolution


def resolve_own(
    db: DB,
    player: int,
    line: str,
    patterns: Sequence[str],
    types: Mapping[str, str],
    *,
    online: Callable[[], Iterable[int]] = tuple,
) -> Resolution:
    """Resolve ``line`` against server-owned command ``patterns`` and slot ``types`` without verbs.

    Used for built-in commands like ``@send`` and ``@reply`` (``moot.world.messages``) so no
    in-world verb can intercept or inspect the command text. Ties go to the first pattern listed.
    Sets each candidate's ``definer`` and ``this`` to ``player``, and ``verb`` to the command word.
    """
    things = reach(db, player)
    everyone = _Players(db, things, online)
    candidates = []
    for text in patterns:
        pattern = parse_pattern(text)
        candidates.append(Candidate(text, player, pattern.word, "player", player, pattern.literals))
    matched = [MAX_MATCHED]
    for c in candidates:
        _bind(db, c, line, player, things, _NOTHING_KNOWN, matched, everyone, types)
    res = Resolution(line, split_line(line)[1], candidates)
    _rank(db, res)
    _near_miss(db, player, res)
    res.fix = _fix(db, res, player, things, _NOTHING_KNOWN, everyone)
    return res


def _order(db: DB, res: Resolution, player: int, room: int | None, things: list[int], known: _Known) -> bool:
    """Try interpreting an unmatched line as a comma-addressed order (``<target>, <text>``).

    If the text before the first comma matches a nearby player (when the room's ``say`` accepts a
    ``person`` parameter) or an object with an ``obey`` verb, binds it as the winner and returns
    True. Prompts for disambiguation if multiple valid targets match. Runs no verbs.
    """
    before, comma, after = res.line.partition(",")
    words, text = " ".join(before.split()), after.strip()
    if not comma or not words or not text:
        return False
    found, how = _find(db, player, words, things, False, known, nest=things)
    say = _says_to(db, room) if any(is_person(db, t) for t in found) else None
    takers = [
        t for t in found if t != player and (say is not None if is_person(db, t) else _answers(db, t, ORDER))
    ]
    if not takers:
        return False
    if len(takers) > 1:
        res.message = _which(db, words, takers, known.shown)
        res.question = Question(res.line, dict(res.chosen), _key(words), tuple(takers))
        return True
    target, named = takers[0], f'"{words}" before the comma names {_thing(db, takers[0], res.shown)}'
    if is_person(db, target) and say is not None:
        why = f"no command fits, and {named}, a player, so the line is an order, said to them"
        kwargs = {"text": text, "person": objref(target)}  # Matches `say to <person> <text...>`.
        c = Candidate("", say, SAY, "order", room, status="won", reason=why, kwargs=kwargs)
    else:
        why = f"no command fits, and {named}, so the line is an order, for its verb {ORDER}"
        definer = db.find_verb(target, ORDER)[0]
        c = Candidate("", definer, ORDER, "order", target, status="won", reason=why, kwargs={"text": text})
    c.named = [target]
    c.how = [("", words, target, how)] if how is not None else []
    res.candidates.append(c)
    res.winner, res.message = c, None
    return True


def ordered(db: DB, c: Candidate) -> int | None:
    """Return the target object ID if ``c`` is an order to a thing with a custom ``obey`` verb.

    Returns ``None`` for non-orders, speech orders addressed to players, and objects inheriting the
    generic thing's default refusing ``obey`` verb.
    """
    if c.scope != "order" or c.verb != ORDER or c.this is None:
        return None
    refuses = _ref(db, db.get_value(SYS, REFUSES)) if db.valid(SYS) else None
    return None if c.definer == refuses else c.this


def explain(
    db: DB,
    player: int,
    line: str,
    shown: Mapping[int, str] = NO_NAMES,
    *,
    pronouns: Mapping[str, Sequence[int]] = NO_PRONOUNS,
    chosen: Mapping[str, int] = NO_CHOICES,
    online: Callable[[], Iterable[int]] = tuple,
) -> list[Candidate]:
    """Return all candidate commands considered for ``line``, ordered with the winner first."""
    found = resolve(db, player, line, shown, pronouns=pronouns, chosen=chosen, online=online)
    return sorted(found.candidates, key=lambda c: _ORDER[c.status])


# Per-object verb match cache for a command word:
# ([(verb, pattern_owner_oid, pattern_text, Pattern | PatternError)], all_defined_verb_names).
_Spelled = tuple[list[tuple[str, int, str, "Pattern | PatternError"]], frozenset[str]]


def _spelled(db: DB, oid: int, word: str) -> _Spelled:
    """Collect verbs directly on ``oid`` whose command patterns match ``word`` (or fail parsing).

    Resolves inherited command patterns via ``commands_of`` and returns all verb names defined on
    ``oid`` so callers can skip shadowed ancestor definitions.
    """
    verbs = db.objects[oid]["verbs"]
    out = []
    for name, record in verbs.items():
        commands, source = record.get("commands", ()), oid
        if commands is None:
            commands, found = commands_of(db, oid, name)
            source = oid if found is None else found
        for text in commands:
            if not isinstance(text, str):
                continue
            try:
                pattern = parse_pattern(text)
            except PatternError as e:
                if split_line(text)[0].lower() == word:
                    out.append((name, source, text, e))
                continue
            if word in pattern.spellings:
                out.append((name, source, text, pattern))
    return out, frozenset(verbs)


def _candidates(
    db: DB,
    player: int,
    room: int | None,
    things: list[int],
    extra: list[int],
    word: str,
    nested: Sequence[int] = (),
) -> list[Candidate]:
    """Gather all command candidates matching ``word`` across reach, sets, features, and nested items.

    Caches per-definer pattern scans via ``_spelled`` so shared prototypes are scanned once per
    line, and respects verb overriding along each object's ancestry. Also records ignored candidates
    from ungranted command sets so hint generation can explain missing grants.
    """
    found: dict[tuple, Candidate] = {}
    ignored: dict[tuple, Candidate] = {}
    near = set(things)
    sets = {oid for oid, _grant in all_command_sets(db)}
    index: dict[int, _Spelled] = {}
    for thing in _searched(things, extra, room):
        scope = "player" if thing == player else "room" if thing == room else None
        if scope is None and thing in extra:
            scope = "set" if thing in sets else "feature"
        nearer: list[frozenset[str]] = []  # Verb names defined closer to `thing` that shadow ancestors.
        for definer in db.ancestors(thing):
            spelled = index.get(definer)
            if spelled is None:
                spelled = index[definer] = _spelled(db, definer, word)
            for verb, source, text, pattern in spelled[0]:
                if any(verb in names for names in nearer):
                    continue
                key = (definer, verb, text)
                inherited = None if source == definer else source
                if isinstance(pattern, PatternError):
                    ignored.setdefault(
                        key, _ignored(text, definer, verb, f"the pattern does not parse: {pattern}")
                    )
                    continue
                short = word != pattern.word
                if pattern.has_this and thing not in near:
                    why = f"it has <this>, and {_thing(db, thing)} is a feature, not in reach"
                    ignored.setdefault(key, _ignored(text, definer, verb, why))
                elif pattern.has_this:
                    c = found.setdefault(("this", *key), Candidate(text, definer, verb, "this"))
                    c.literals, c.short, c.inherited = pattern.literals, short, inherited
                    c.fillers.append(thing)
                elif scope is not None:
                    found[(scope, thing, *key)] = Candidate(
                        text, definer, verb, scope, thing, pattern.literals, short=short, inherited=inherited
                    )
                else:
                    why = f"it has no <this>, and {_thing(db, thing)} is not the player or the room"
                    ignored.setdefault(key, _ignored(text, definer, verb, why))
            nearer.append(spelled[1])
    for thing in nested:  # Collect <this> patterns from nested objects addressable by path or #id.
        nearer = []
        for definer in db.ancestors(thing):
            spelled = index.get(definer)
            if spelled is None:
                spelled = index[definer] = _spelled(db, definer, word)
            for verb, source, text, pattern in spelled[0]:
                if any(verb in names for names in nearer):
                    continue
                if isinstance(pattern, Pattern) and pattern.has_this:
                    key = ("this", definer, verb, text)
                    c = found.setdefault(key, Candidate(text, definer, verb, "this"))
                    c.literals, c.short = pattern.literals, word != pattern.word
                    c.inherited = None if source == definer else source
                    c.nested.append(thing)
            nearer.append(spelled[1])
    for c in _lacked(db, extra, word):
        ignored.setdefault((c.definer, c.verb, c.pattern), c)
    in_scope = {(c.definer, c.verb, c.pattern) for c in found.values()}
    return [*found.values(), *(c for key, c in ignored.items() if key not in in_scope)]


def _ignored(text: str, definer: int, verb: str, reason: str) -> Candidate:
    return Candidate(text, definer, verb, "elsewhere", status="ignored", reason=reason)


def _lacked(db: DB, extra: list[int], word: str) -> list[Candidate]:
    """Return ignored candidates for ``word`` from command sets the player lacks grants for.

    Inspects only verbs defined directly on each command set object, recording the required grant
    (or ``wizard`` for ``WIZARD_COMMANDS``) in ``Candidate.lacks``.
    """
    out = []
    for key, grant in COMMAND_SETS:
        if grant is None:
            continue
        oid = _ref(db, db.get_value(SYS, key)) if db.valid(SYS) else None
        if oid is None or oid in extra:
            continue
        for verb, record in db.objects[oid]["verbs"].items():
            for text in _patterns(db, oid, verb, record):
                try:
                    if not isinstance(text, str) or word not in parse_pattern(text).spellings:
                        continue
                except PatternError:
                    continue
                why = f"the player has no {grant} grant, which gives this command set"
                c = _ignored(text, oid, verb, why)
                c.lacks = (key, _WIZARD if (key, verb) in WIZARD_COMMANDS else grant)
                out.append(c)
    return out


question_key = _key  # Normalization helper shared with Server for `which()` disambiguation keys.


def _lose(c: Candidate, to: Candidate, why: str) -> None:
    c.status, c.reason = "lost", f"{to.label} ({to.pattern!r}) wins: {why}"


def _outranks(db: DB, asker: Candidate, c: Candidate) -> str | None:
    """Return why ambiguous candidate ``asker`` would outrank matched ``c`` in the same scope, else ``None``.

    Compares specificity by inheritance (descendant definer beats ancestor) and then literal word
    count so a more specific ambiguous pattern prompts instead of falling through to a broader one.
    """
    if asker.definer != c.definer and c.definer in db.ancestors(asker.definer):
        return f"#{asker.definer} is a descendant of #{c.definer}, so its command is more specific"
    if asker.definer != c.definer and asker.definer in db.ancestors(c.definer):
        return None
    if asker.literals > c.literals:
        return f"it has {asker.literals} literal words to this one's {c.literals}"
    return None


def _ask(res: Resolution, asker: Candidate, pool: list[Candidate], db: DB) -> None:
    """Turn ``asker`` into a disambiguation prompt and mark lower-priority candidates in ``pool`` lost."""
    slot = asker.ambiguous
    if pool:
        asker.reason = f"{slot} is ambiguous and this command comes first, so the player is asked which"
    else:
        asker.reason = f"{slot} is ambiguous, so the player is asked which"
    asker.status = "ambiguous"
    for c in pool:
        why = _BEATS.get((asker.scope, c.scope)) or (
            FULL_BEATS_SHORT if c.short != asker.short else c.unsure or _outranks(db, asker, c)
        )
        c.status, c.reason = "lost", f"{asker.label} ({asker.pattern!r}) comes first and asks which: {why}"
    res.message = asker.message
    if asker.which is not None:
        words, things = asker.which
        res.question = Question(res.line, dict(res.chosen), words, things)


FULL_BEATS_SHORT = "a command word typed in full beats one cut short"
# Shown when an abbreviated command word ties across multiple distinct full command words.
SHORT_TIE = '"{typed}" is short for {words}. Type more of it.'


# Scope precedence order: player, command set, feature, room, then <this> commands.
# Higher scopes beat lower ones so objects dropped in a room cannot hijack player or room commands.
_SCOPES = ("player", "set", "feature", "room", "this")
_BEATS = {
    ("player", "set"): "the player's beats a command set's",
    ("player", "feature"): "the player's beats a feature's",
    ("player", "room"): "the player's beats the room's",
    ("player", "this"): "the player's beats a <this> pattern",
    ("set", "feature"): "a command set's beats a feature's",
    ("set", "room"): "a command set's beats the room's",
    ("set", "this"): "a command set's beats a <this> pattern",
    ("feature", "room"): "a feature's beats the room's",
    ("feature", "this"): "a feature's beats a <this> pattern",
    ("room", "this"): "the room's beats a <this> pattern",
}
_RANKS = {scope: i for i, scope in enumerate(_SCOPES)}
_BEFORE_THIS = frozenset(_SCOPES[:-1])  # Scopes whose unmatched Person/Player slots block <this> matches.


def _refuse(res: Resolution, refuser: Candidate, pool: list[Candidate], db: DB) -> None:
    """Block ``<this>`` matches in ``pool`` when a higher-scope command failed on an unmatched person/player.

    Prevents an object in the room from hijacking a command intended for a player who is not present
    (e.g. whispering to someone who just left).
    """
    if pool:
        refuser.reason += ", and this command comes first, so nothing runs"
    whom = "nobody"
    if refuser.absent is not None:
        whom = f"{db.get_value(refuser.absent, 'name')} (#{refuser.absent}), who is not here"
    for c in pool:
        why = _BEATS[refuser.scope, c.scope]
        c.status = "lost"
        said = f"{refuser.label} ({refuser.pattern!r}) comes first, and its {refuser.nobody} names {whom}"
        if refuser.nobody_read is not None:
            said += f' read as "{refuser.nobody_read}"'
        c.reason = f"{said}: {why}"
    res.message, res.failed = refuser.message, refuser


def _rank(db: DB, res: Resolution) -> None:
    """Select the winning candidate from ``res.candidates``, or populate failure/disambiguation state."""
    pool = [c for c in res.candidates if c.status == "matched"]

    def place(c: Candidate) -> tuple[int, bool]:
        return _RANKS[c.scope], c.short

    # If a pattern failed because a slot matched an absent player by full name, suppress sibling
    # patterns on the same verb (e.g. `say to Ann hi` blocks fallback to `say <text...>`).
    for gone in res.candidates:
        if (absent := gone.absent) is None:
            continue
        for c in pool:
            if (c.definer, c.verb, c.this) == (gone.definer, gone.verb, gone.this):
                who = f"{db.get_value(absent, 'name')} (#{absent})"
                said = f"{gone.label} ({gone.pattern!r}), of the same verb, comes first"
                c.status, c.reason = "lost", f"{said}: its {gone.nobody} names {who}, who is not here"
    pool = [c for c in pool if c.status == "matched"]
    # Higher-scope commands that failed on an unmatched person/player block lower-priority <this> matches.
    refusers = [c for c in res.candidates if c.nobody and c.scope in _BEFORE_THIS]
    refuser = None
    if refusers and all(c.scope == "this" for c in pool):
        refuser = min(refusers, key=lambda c: (*place(c), -c.literals))

    # Ambiguous candidates keep their scope/abbreviation precedence; prompt instead of running a weaker match.
    unclear = sorted((c for c in res.candidates if c.ambiguous), key=lambda c: (*place(c), -c.literals))
    if unclear and (refuser is None or place(unclear[0]) <= place(refuser)):
        first_place, asker = place(unclear[0]), unclear[0]
        if all(
            first_place < place(c) or (first_place == place(c) and (c.unsure or _outranks(db, asker, c)))
            for c in pool
        ):
            _ask(res, asker, pool, db)
            return
    if refuser is not None:
        _refuse(res, refuser, pool, db)
        return
    if not pool:
        # When nothing matched, prefer <this> slot errors (e.g. "take coin from boz" fails on "boz")
        # and then full command words with more literals. All messages are parser-generated.
        failed = [c for c in res.candidates if c.message]
        failed.sort(key=lambda c: (c.scope != "this", c.short, -c.literals))
        res.message = failed[0].message if failed else NO_MATCH
        res.failed = failed[0] if failed else None
        return
    matched = len(pool)

    # 1. Scope precedence: player > set > feature > room > <this>.
    first_scope = next(scope for scope in _SCOPES if any(c.scope == scope for c in pool))
    kept = [c for c in pool if c.scope == first_scope]
    for c in pool:
        if c.scope != first_scope:
            _lose(c, kept[0], _BEATS[first_scope, c.scope])
    pool = kept

    # 2. Full command word beats an abbreviated command word.
    full = [c for c in pool if not c.short]
    if full and len(full) < len(pool):
        for c in pool:
            if c.short:
                _lose(c, full[0], FULL_BEATS_SHORT)
        pool = full

    # 3. Descendant definer beats ancestor definer.
    beaten = {}
    for c in pool:
        for d in pool:
            if d.definer != c.definer and c.definer in db.ancestors(d.definer):
                beaten[id(c)] = d
                break
    for c in pool:
        if id(c) in beaten:
            d = beaten[id(c)]
            _lose(c, d, f"#{d.definer} is a descendant of #{c.definer}, so its command is more specific")
    pool = [c for c in pool if id(c) not in beaten]

    # 4. More matched literal words beat fewer (including matched optional words).
    most = max(c.literals for c in pool)
    longest = [c for c in pool if c.literals == most]
    for c in pool:
        if c.literals < most:
            _lose(c, longest[0], f"it has {most} literal words to this one's {c.literals}")
    pool = longest

    # 5. Earlier feature in the player's list (or earlier command set in COMMAND_SETS) wins ties.
    if (
        len(pool) > 1
        and all(c.scope == pool[0].scope for c in pool)
        and pool[0].scope in ("feature", "set")
        and (top_this := pool[0].this) is not None
    ):
        whose = "the player's features" if pool[0].scope == "feature" else "the command sets"
        for c in pool[1:]:
            _lose(c, pool[0], f"{_thing(db, top_this)} comes first in {whose}")
        pool = pool[:1]

    # 6. Earlier pattern declared on the same verb and target wins ties.
    first: dict[tuple, Candidate] = {}
    for c in pool:
        key = (c.definer, c.verb, c.this)
        if key in first:
            _lose(c, first[key], f"it comes first of the patterns of #{c.definer}.{c.verb}")
        else:
            first[key] = c
    pool = list(first.values())

    # 7. Remaining ties are reported as ambiguous.
    if len(pool) == 1:
        winner = res.winner = pool[0]
        winner.status = "won"
        winner.reason = "the only command that matches" if matched == 1 else f"beats the other {matched - 1}"
        return
    for c in pool:
        others = ", ".join(d.label for d in pool if d is not c)
        c.status, c.reason = "ambiguous", f"ties with {others}"
    words = sorted({parse_pattern(c.pattern).word for c in pool})
    if all(c.short for c in pool) and len(words) > 1:  # Ambiguous abbreviation across distinct commands.
        typed = split_line(res.line)[0].lower()
        res.message = SHORT_TIE.format(typed=typed, words=_english(words))
        return
    res.message = "\n".join(["Which did you mean?", *(f"  {describe(db, c, res.shown)}" for c in pool)])


# -- pronouns and disambiguation answers --------------------------------------

# Maps preset subject pronouns (from `@pronouns`) to the object pronoun matched by command slots.
OBJECT_PRONOUNS: Mapping[str, str] = MappingProxyType({"she": "her", "he": "him", "they": "them", "it": "it"})
PRONOUNS_PROP = "pronouns"
# Shown when a numeric/ordinal/#id answer to a disambiguation prompt is out of range.
NOT_A_CHOICE = '"{answer}" is not one of the choices. Type again to be asked again.'


def pronoun_of(db: DB, oid: int) -> str:
    """Return the object pronoun (``her``, ``him``, ``them``, or ``it``) for player ``oid``.

    Reads ``oid.pronouns`` (either a preset like ``"she"`` or a 5-part slash-separated string),
    defaulting to ``"them"``.
    """
    value = db.get_value(oid, PRONOUNS_PROP)
    if isinstance(value, str):
        value = value.strip().lower()
        if value in OBJECT_PRONOUNS:
            return OBJECT_PRONOUNS[value]
        words = value.split("/")
        if len(words) == 5:
            return words[1].strip()
    return OBJECT_PRONOUNS["they"]


def pronouns_after(
    db: DB,
    player: int,
    pronouns: Mapping[str, Sequence[int]],
    named: Iterable[int],
    listed: Iterable[int] = (),
) -> dict[str, tuple[int, ...]]:
    """Return updated pronoun bindings for ``player`` after a command references ``named`` objects.

    Non-player objects update ``it`` (last item) and ``them`` (all items). Players update their own
    object pronoun (via ``pronoun_of``) afterwards, except explicit ``listed`` items always take
    precedence for ``them``. Excludes ``player`` itself and preserves untouched pronouns.
    """
    out = {word: tuple(found) for word, found in pronouns.items()}
    named = [oid for oid in dict.fromkeys(named) if oid != player and db.valid(oid)]
    people = [oid for oid in named if is_person(db, oid)]
    things = [oid for oid in named if oid not in people]
    if things:
        out["it"], out["them"] = (things[-1],), tuple(things)
    for oid in people:
        word = pronoun_of(db, oid)
        if word in PRONOUNS:
            out[word] = (oid,)
    listed = [oid for oid in dict.fromkeys(listed) if oid in things]
    if listed:
        out["them"] = tuple(listed)
    return out


def is_command_word(db: DB, player: int, word: str) -> bool:
    """Return True if ``word`` matches any in-scope command for ``player``, ``@commands``, or ``oops``."""
    word = word.lower()
    if word in (EXPLAIN, OOPS):
        return True
    room, things = location(db, player), reach(db, player)
    candidates = _candidates(db, player, room, things, features(db, player), word)
    return any(c.status != "ignored" for c in candidates)


def read_answer(
    db: DB,
    player: int,
    line: str,
    question: Question,
    shown: Mapping[int, str] = NO_NAMES,
    pronouns: Mapping[str, Sequence[int]] = NO_PRONOUNS,
    *,
    refusal: str = NOT_A_CHOICE,
) -> int | str | None:
    """Interpret ``line`` as a possible reply to disambiguation ``question``.

    Returns the selected object ID, an error message string (formatted from ``refusal``) for an
    invalid numeric/ordinal/``#id`` reply, or ``None`` if ``line`` should instead run as a new
    command. Word replies are accepted only when they uniquely identify one offered object and the
    first word is neither ``again`` nor an in-scope command word. Runs no verbs.
    """
    words = line.lower().split()
    if len(words) > 1 and words[0] in ARTICLES:
        words = words[1:]
    phrase = " ".join(words)
    things = question.things
    if phrase.isascii() and phrase.isdigit() and len(phrase) <= MAX_DIGITS:
        n: int | None = int(phrase)
    else:
        n = _ordinal(phrase)
    if n is not None:
        return things[n - 1] if 1 <= n <= len(things) else refusal.format(answer=" ".join(line.split()))
    if phrase[:1] == "#" and phrase[1:].isascii() and phrase[1:].isdigit() and len(phrase) <= MAX_DIGITS + 1:
        oid = int(phrase[1:])
        return oid if oid in things else refusal.format(answer=phrase)
    if not phrase or _key(line) in AGAIN or is_command_word(db, player, split_line(line)[0]):
        return None
    found = find_things(db, player, line, things, shown=shown, pronouns=pronouns)
    return found[0] if len(found) == 1 else None
