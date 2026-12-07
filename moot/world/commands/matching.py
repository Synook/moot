"""Object reach, nested container lookup, short forms, possessives, ordinals, and name matching."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from moot.world.commands.models import (
    ORDER,
    PLAYER,
    REFUSES,
    SYS,
    How,
    _ref,
    all_command_sets,
    command_sets,
    is_person,
)
from moot.world.commands.patterns import (
    ARTICLES,
    CURLY,
    EXITS,
    FEATURE,
    FEATURES,
    MAX_DIGITS,
    MAX_FEATURES,
    MAX_NESTING,
    MINE,
    NESTING,
    NO_CHOICES,
    NO_NAMES,
    NO_PRONOUNS,
    OBVIOUS,
    ORDINALS,
    PRONOUN_POSSESSIVES,
    PRONOUNS,
    SHOWS,
    _says_to,
)
from moot.world.errors import VerbNotFound

if TYPE_CHECKING:
    from moot.world.db import DB

# -- object reach and visibility ----------------------------------------------


def location(db: DB, oid: int) -> int | None:
    return _ref(db, db.get_value(oid, "location"))


def _contents(db: DB, oid: int, name: str = "contents") -> list[int]:
    """Return valid object IDs stored in ``oid``'s list property ``name``."""
    contents = db.get_value(oid, name)
    if not isinstance(contents, list):
        return []
    return [r for r in (_ref(db, v) for v in contents) if r is not None]


def _exits(db: DB, room: int | None) -> list[int]:
    """Return valid exit object IDs listed on ``room``."""
    return [] if room is None else _contents(db, room, EXITS)


def reach(db: DB, player: int) -> list[int]:
    """Return objects directly in reach of ``player``: self, inventory, room, room contents, and exits."""
    things = [player, *_contents(db, player)]
    room = location(db, player)
    if room is not None:
        things += [room, *_contents(db, room), *_exits(db, room)]
    return list(dict.fromkeys(things))


def shows_contents(db: DB, oid: int) -> bool:
    """Return True if ``oid`` exposes its contents for nested lookup (never True for players)."""
    return db.get_value(oid, SHOWS) is True and not is_person(db, oid)


def nested_reach(db: DB, player: int, things: Sequence[int] | None = None) -> list[tuple[int, int]]:
    """Return ``(oid, holder)`` pairs for objects inside visible containers up to ``MAX_NESTING`` deep.

    Excludes objects already in direct reach; nested objects are addressed by container preposition
    (e.g. ``note in desk``).
    """
    near = reach(db, player) if things is None else list(things)
    seen, out, level = set(near), [], near
    for _ in range(MAX_NESTING):
        inside = []
        for holder in level:
            if not shows_contents(db, holder):
                continue
            for oid in _contents(db, holder):
                if oid not in seen:
                    seen.add(oid)
                    out.append((oid, holder))
                    inside.append(oid)
        level = inside
    return out


def in_reach(db: DB, player: int, thing: int) -> bool:
    """Return True if ``thing`` is in ``player``'s direct or nested reach (up to ``MAX_NESTING`` deep).

    Backs the ``in_reach()`` builtin so verbs accept any object a command slot can bind. Reads
    only location/contents/visibility properties and runs no verbs.
    """
    if not db.valid(thing):
        return False
    near = reach(db, player)
    if thing in near:
        return True
    at = thing
    for _ in range(MAX_NESTING):
        holder = location(db, at)
        if holder is None or at not in _contents(db, holder) or not shows_contents(db, holder):
            return False
        if holder in near:
            return True
        at = holder
    return False


def _names(
    db: DB, oid: int, shown: Mapping[int, str] = NO_NAMES, read: Callable[[int, str], Any] | None = None
) -> list[list[str]]:
    """Return tokenized lowercase names for ``oid``: ``name``, last display name, and ``aliases``."""
    read = db.get_value if read is None else read
    names = [read(oid, "name"), shown.get(oid)]
    aliases = read(oid, "aliases")
    if isinstance(aliases, list):
        names += aliases
    return [n.lower().split() for n in names if isinstance(n, str) and n.strip()]


def shown_name(db: DB, oid: int, shown: Mapping[int, str] = NO_NAMES) -> str:
    """Return ``oid``'s last display name shown to the player, falling back to its stored name."""
    name = shown.get(oid)
    return name if isinstance(name, str) and name else db.name(oid)


def _by_shown(db: DB, text: str, oid: int, shown: Mapping[int, str]) -> bool:
    """Return True if ``text`` matches ``oid`` only via its last display name, not its name or aliases."""
    words = text.lower().split()
    if not words or " ".join(words) in ("me", "here"):
        return False

    def fits(names: list[list[str]]) -> bool:
        return any(words == name or _starts_a_run(name, words) for name in names)

    seen = shown.get(oid)
    return isinstance(seen, str) and fits([seen.lower().split()]) and not fits(_names(db, oid))


def _starts_a_run(name: list[str], words: list[str]) -> bool:
    """Return True if ``words`` prefix a contiguous run in ``name`` (e.g. ``gr ro`` in ``a grey rock``)."""
    return any(
        all(name[i + j].startswith(w) for j, w in enumerate(words)) for i in range(len(name) - len(words) + 1)
    )


def features(db: DB, player: int) -> list[int]:
    """Return global command objects for ``player``: granted command sets followed by valid features.

    Inspects up to ``MAX_FEATURES`` entries from ``player``'s ``features`` list, deduplicating and
    excluding ``player``, their current room, command sets, and objects disallowed by ``may_feature``.
    """
    room = location(db, player)
    out: list[int] = []
    for oid in _contents(db, player, FEATURES)[:MAX_FEATURES]:
        if oid in (player, room) or oid in out:
            continue
        if may_feature(db, player, oid):
            out.append(oid)
    return [*command_sets(db, player), *out]


def may_feature(db: DB, player: int, oid: int) -> bool:
    """Return True if ``player`` may add ``oid`` as a feature object.

    Allowed for objects the player owns, fertile objects, objects with ``feature=True``, or any
    object for wizards. Command sets can never be added as features because they are grant-gated.
    """
    if any(oid == found for found, _grant in all_command_sets(db)):
        return False
    if db.is_wizard(player) or db.owner(oid) == player or db.is_fertile(oid):
        return True
    return db.get_value(oid, FEATURE) is True


def _searched(things: list[int], extra: list[int], room: int | None) -> list[int]:
    """Return command search order: player and inventory, non-local features/sets, then room and beyond."""
    at = things.index(room) if room in things else len(things)
    return [*things[:at], *(f for f in extra if f not in things), *things[at:]]


def searched(db: DB, player: int) -> list[tuple[int, str]]:
    """Return ``(oid, scope_label)`` pairs in the order ``resolve`` searches them for ``player``.

    Labels are ``'player'``, ``'held'``, ``'set'``, ``'feature'``, ``'room'``, or ``'exit'``.
    """
    room = location(db, player)
    things = reach(db, player)
    held = set(_contents(db, player))
    here = set(_contents(db, room)) if room is not None else set()
    sets = set(command_sets(db, player))
    out = []
    for oid in _searched(things, features(db, player), room):
        if oid == player:
            where = "player"
        elif oid in held:
            where = "held"
        elif oid == room or oid in here:
            where = "room"
        elif oid in things:
            where = "exit"
        elif oid in sets:
            where = "set"
        else:
            where = "feature"
        out.append((oid, where))
    return out


def hidden(db: DB, place: int, oid: int) -> bool:
    """Return True if ``oid`` is hidden inside ``place`` (room or player) by the ``obvious`` rule.

    An object is hidden only when ``obvious`` is ``False`` and it is owned by ``place``'s owner or
    a wizard, preventing players from hiding items in someone else's room or inventory. Reads only
    properties and does not invoke ``get_display_contents``.
    """
    if db.get_value(oid, OBVIOUS, True) is not False:
        return False
    whose = db.owner(oid)
    return whose == db.owner(place) or db.is_wizard(whose)


def nameable(db: DB, player: int) -> list[tuple[int, str, int | None]]:
    """Return ``(oid, location_kind, container_oid)`` tuples for client autocomplete suggestions.

    Lists objects in reach (with exits last), nested objects inside visible containers (``'inside'``),
    and visible items carried by other players in the room (``'carried'``). Excludes hidden objects
    in the room or carried by other players, though command slots can still match them directly.
    """
    room = location(db, player)
    exits = set(_exits(db, room))
    held = set(_contents(db, player))
    things = reach(db, player)
    if room is not None:
        unseen = {oid for oid in _contents(db, room) if hidden(db, room, oid)}
        things = [t for t in things if t not in unseen]
    people = _ref(db, db.get_value(SYS, PLAYER)) if db.valid(SYS) else None
    out: list[tuple[int, str, int | None]] = []
    for oid in [*(t for t in things if t not in exits), *(t for t in things if t in exits)]:
        if oid in exits:
            where = "exit"
        elif oid == player or (oid not in held and people is not None and people in db.ancestors(oid)):
            where = "player"
        elif oid in held:
            where = "held"
        else:
            where = "here"
        out.append((oid, where, None))
    out += [(oid, "inside", holder) for oid, holder in nested_reach(db, player, things)]
    # Include visible items carried by other players so clients can complete possessives (e.g. "Bob's hat").
    listed = {oid for oid, _where, _holder in out}
    out += [
        (oid, "carried", person)
        for person, where, _ in list(out)
        if where == "player" and person != player
        for oid in _contents(db, person)
        if oid not in listed and not hidden(db, person, oid)
    ]
    return out


def takes_orders(db: DB, player: int, things: Iterable[int]) -> set[int]:
    """Return the subset of ``things`` that accept ``<name>, <order>`` commands from ``player``.

    Includes other players when the current room's ``say`` accepts a ``person`` argument, and
    objects whose ``obey`` verb overrides the generic thing's default refusal. Runs no verbs.
    """
    room = location(db, player)
    says = None if room is None else _says_to(db, room)
    refuses = _ref(db, db.get_value(SYS, REFUSES)) if db.valid(SYS) else None
    out = set()
    for oid in things:
        if oid == player or not db.valid(oid):
            continue
        if is_person(db, oid):
            if says is not None:
                out.add(oid)
            continue
        try:
            definer, _record = db.find_verb(oid, ORDER)
        except VerbNotFound:
            continue
        if definer != refuses:
            out.add(oid)
    return out


def aliases(db: DB, oid: int) -> list[str]:
    """Return non-blank string aliases stored on ``oid``."""
    value = db.get_value(oid, "aliases")
    return [a for a in value if isinstance(a, str) and a.strip()] if isinstance(value, list) else []


def find_things(
    db: DB,
    player: int,
    text: str,
    among: Iterable[int] | None = None,
    *,
    anywhere: bool = False,
    shown: Mapping[int, str] = NO_NAMES,
    pronouns: Mapping[str, Sequence[int]] = NO_PRONOUNS,
    chosen: Mapping[str, int] = NO_CHOICES,
) -> list[int]:
    """Match ``text`` against ``among`` (defaulting to ``reach(db, player)``).

    Exact name, display-name, or alias matches beat prefix matches. Supports ``me``, ``here``,
    object numbers (``#4``, anywhere if ``anywhere=True``), articles, ``my``, ordinals, pronouns,
    and prior disambiguation ``chosen`` mappings. Does not perform nested container lookup.
    """
    return _find(db, player, text, among, anywhere, _Known(shown, pronouns, chosen))[0]


@dataclass(frozen=True)
class _Known:
    """Per-player context used during name resolution: display names, pronouns, and prior choices.

    ``read(oid, prop)`` overrides property access when a sandboxed verb calls ``match_among`` so
    unreadable ``name``/``aliases`` properties are hidden.
    """

    shown: Mapping[int, str] = NO_NAMES
    pronouns: Mapping[str, Sequence[int]] = NO_PRONOUNS
    chosen: Mapping[str, int] = NO_CHOICES
    read: Callable[[int, str], Any] | None = None


_NOTHING_KNOWN = _Known()


def _object_number(phrase: str) -> int | None:
    """Parse an object reference like ``#4`` into its integer ID, or return ``None``."""
    if phrase.startswith("#") and _number(phrase[1:]) is not None and phrase[1:2].isdigit():
        return int(phrase[1:])
    return None


def _find(
    db: DB,
    player: int,
    text: str,
    among: Iterable[int] | None,
    anywhere: bool,
    known: _Known,
    *,
    nest: Sequence[int] | None = None,
    want: Collection[int] | None = None,
    owners: Sequence[int] | None = None,
    limit: Collection[int] | None = None,
) -> tuple[list[int], How | None]:
    """Resolve ``text`` to matching object IDs and an optional ``How`` explanation.

    Tries direct matching against ``among`` first, then nested container matching (within ``nest``,
    filtered by ``want`` if given), then possessive matching (among ``owners``, filtered by ``limit``
    if given). Finally applies any prior disambiguation choice in ``known.chosen``.
    """
    among = reach(db, player) if among is None else list(among)
    words = text.lower().split()
    phrase = " ".join(words)
    found, how = _direct(db, player, words, among, anywhere, known)
    if phrase in ("me", "here") or _object_number(phrase) is not None:
        return found, how  # Unambiguous literals bypass nested/possessive lookup and disambiguation.
    if not found and nest is not None:
        found, how = _within(db, player, words, list(nest), known, MAX_NESTING)
        if want is not None:
            found = [t for t in found if t in want]
    if not found and owners is not None:
        found, how = _possessed(db, player, words, owners, known, limit)
    chosen = known.chosen.get(phrase)
    if chosen is not None:  # Honor the disambiguated choice only if it is still among the matches.
        return ([chosen] if chosen in found else []), How(chosen=True)
    return found, how


def _direct(
    db: DB, player: int, words: list[str], among: list[int], anywhere: bool, known: _Known
) -> tuple[list[int], How | None]:
    """Match lowercased ``words`` directly against ``among`` via literals, pronouns, or names."""
    phrase = " ".join(words)
    if phrase == "me":
        return ([player] if player in among else []), None
    if phrase == "here":
        room = location(db, player)
        return ([room] if room is not None and room in among else []), None
    number = _object_number(phrase)
    if number is not None:
        return ([number] if number in among or (anywhere and db.valid(number)) else []), None
    if not words:
        return [], None
    if phrase in PRONOUNS:  # Restrict pronouns to `among` so they never leak objects out of reach.
        return [t for t in known.pronouns.get(phrase, ()) if t in among], How(pronoun=phrase)
    return _by_words(db, player, words, among, known.shown, known.read)


def _within(
    db: DB, player: int, words: list[str], outside: list[int], known: _Known, steps: int
) -> tuple[list[int], How | None]:
    """Match nested container phrases (e.g. ``note in desk``) up to ``steps`` levels deep.

    Splits at the last nesting preposition in ``NESTING``, resolves the container among visible
    holders in ``outside``, and matches the inner phrase inside their contents.
    """
    at = next((i for i in range(len(words) - 2, 0, -1) if words[i] in NESTING), None)
    if at is None:
        return [], None
    inner, outer = words[:at], words[at + 1 :]
    holders = [h for h in _direct(db, player, outer, outside, False, known)[0] if shows_contents(db, h)]
    held = list(dict.fromkeys(t for h in holders for t in _contents(db, h)))
    if not held:
        return [], None
    found, _how = _direct(db, player, inner, held, False, known)
    if found:
        return found, How(rest=" ".join(inner), within=words[at])
    if steps > 1:
        return _within(db, player, inner, held, known, steps - 1)
    return [], None


def _straight(text: str) -> str:
    """Normalize smart apostrophes in ``text`` to straight ASCII apostrophes."""
    return text.replace(CURLY, "'")


def _possessive(word: str) -> str | None:
    """Strip a possessive suffix (``'s`` or ``s'``) from ``word``, or return ``None``."""
    word = _straight(word)
    if word.endswith("'s") and len(word) > 2:
        return word[:-2]
    if word.endswith("s'") and len(word) > 2:
        return word[:-1]
    return None


def _possessed(
    db: DB,
    player: int,
    words: list[str],
    owners: Sequence[int],
    known: _Known,
    limit: Collection[int] | None = None,
) -> tuple[list[int], How | None]:
    """Match possessive phrases such as ``Bob's hat`` or ``his hat`` against items carried by players.

    Resolves the possessor among players in ``owners`` (by name before ``'s``/``s'`` or via a
    possessive pronoun), then matches the remaining words against their inventory (optionally
    restricted to ``limit``). Reads only properties and runs no verbs.
    """
    pronoun = PRONOUN_POSSESSIVES.get(words[0]) if len(words) > 1 else None
    at = None
    if pronoun is None:
        at = next((i for i, w in enumerate(words[:-1]) if _possessive(w) is not None), None)
        if at is None:
            return [], None
    people = [t for t in owners if is_person(db, t)]
    if at is None:  # Pronoun possessive (e.g. "his hat") resolves via the player's current pronouns.
        whose = _whose(known.pronouns, words[0], people)
        rest = words[1:]
    else:
        who = [*(_straight(w) for w in words[:at]), _possessive(words[at]) or ""]
        whose = _direct(db, player, who, people, False, known)[0]
        rest = words[at + 1 :]
    if not whose:
        return [], None
    held = list(dict.fromkeys(t for owner in whose for t in _contents(db, owner)))
    if limit is not None:
        held = [t for t in held if t in limit]
    found, how = _by_words(db, player, rest, held, known.shown, known.read)
    if not found:
        return [], None
    said = how.rest if how is not None else " ".join(rest)
    return found, How(rest=said, nth=how.nth if how is not None else 0, owned=True)


def _whose(pronouns: Mapping[str, Sequence[int]], word: str, people: Collection[int]) -> list[int]:
    """Return players in ``people`` currently referenced by possessive pronoun ``word``."""
    return [t for t in pronouns.get(PRONOUN_POSSESSIVES.get(word, ""), ()) if t in people]


def possessors(
    db: DB, player: int, pronouns: Mapping[str, Sequence[int]], things: Sequence[int] | None = None
) -> dict[str, int]:
    """Map ``his``/``her``/``their`` to the unique reachable player they refer to, for autocomplete."""
    people = [t for t in (reach(db, player) if things is None else things) if is_person(db, t)]
    out = {}
    for word in PRONOUN_POSSESSIVES:
        whose = _whose(pronouns, word, people)
        if len(whose) == 1:
            out[word] = whose[0]
    return out


def _by_words(
    db: DB,
    player: int,
    words: list[str],
    among: list[int],
    shown: Mapping[int, str],
    read: Callable[[int, str], Any] | None = None,
) -> tuple[list[int], How | None]:
    """Match ``words`` against ``among`` (exits last), trying exact/prefix names then short forms.

    Short forms handle leading ``my`` (restricting to inventory), leading articles (``a``, ``an``,
    ``the``), and leading ordinals (e.g. ``second``, ``2nd``).
    """
    room = location(db, player)
    exits = set(_exits(db, room))  # Prefer non-exits so "n" matches a necklace before the north exit.
    mine = words[0] == MINE and len(words) > 1
    if mine:
        held = set(_contents(db, player))
        among = [t for t in among if t in held]
    found = _near_first(db, words, among, exits, shown, read)
    if found:
        return found, (How(rest=" ".join(words), mine=True) if mine else None)
    rest = words[1:] if mine or (words[0] in ARTICLES and len(words) > 1) else words
    nth = _ordinal(rest[0]) if len(rest) > 1 else None
    if nth is not None:
        rest = rest[1:]
    if len(rest) == len(words):
        return [], None
    found = _near_first(db, rest, among, exits, shown, read)
    if nth is not None:
        found = found[nth - 1 : nth]  # Match the same 1-based ordering shown in disambiguation prompts.
    return found, How(rest=" ".join(rest), mine=mine, nth=nth or 0)


def _near_first(
    db: DB,
    words: list[str],
    things: list[int],
    exits: set[int],
    shown: Mapping[int, str],
    read: Callable[[int, str], Any] | None = None,
) -> list[int]:
    """Match ``words`` against non-exit objects in ``things`` first, falling back to ``exits``."""
    near = [t for t in things if t not in exits]
    far = [t for t in things if t in exits]
    return _named(db, words, near, shown, read) or (_named(db, words, far, shown, read) if far else [])


def _ordinal(word: str) -> int | None:
    """Parse an ordinal word or suffix (e.g. ``second``, ``2nd``) into a 1-based integer, else ``None``."""
    if word in ORDINALS:
        return ORDINALS[word]
    digits, suffix = word[:-2], word[-2:]
    if (
        suffix in ("st", "nd", "rd", "th")
        and digits.isascii()
        and digits.isdigit()
        and len(digits) <= MAX_DIGITS
    ):
        return int(digits) or None
    return None


def _nth(n: int) -> str:
    """Format a 1-based integer as an English ordinal (e.g. ``second``, ``12th``)."""
    word = next((w for w, i in ORDINALS.items() if i == n), None)
    if word is not None:
        return word
    suffix = "th" if n % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def match_among(
    db: DB,
    player: int,
    text: str,
    things: Iterable[int],
    *,
    shown: Mapping[int, str] = NO_NAMES,
    pronouns: Mapping[str, Sequence[int]] = NO_PRONOUNS,
    chosen: Mapping[str, int] = NO_CHOICES,
    read: Callable[[int, str], Any] | None = None,
) -> list[int]:
    """Match ``text`` against an explicit list of ``things`` for ``player`` using full slot rules.

    Backs the ``match_things()`` and ``which()`` builtins. Supports exact/prefix names, display
    names, aliases, articles, ``my``, ordinals, pronouns, ``me``/``here``/``#id``, nested container
    paths within ``things``, possessives for players in reach, and prior disambiguation choices.
    Uses ``read`` (when provided) to enforce the caller's property read permissions. Runs no verbs.
    """
    among = [t for t in things if db.valid(t)]
    if not text.split():
        return []
    known = _Known(shown, pronouns, chosen, read)
    owns = "'" in text or CURLY in text or text.split()[0].lower() in PRONOUN_POSSESSIVES
    owners = reach(db, player) if owns else None
    return _find(db, player, text, among, False, known, nest=among, owners=owners, limit=among)[0]


def _named(
    db: DB,
    words: list[str],
    things: list[int],
    shown: Mapping[int, str] = NO_NAMES,
    read: Callable[[int, str], Any] | None = None,
) -> list[int]:
    """Return objects in ``things`` matching ``words`` by exact name, falling back to word-prefix runs."""
    named = [(t, _names(db, t, shown, read)) for t in things]
    exact = [t for t, names in named if words in names]
    return exact or [t for t, names in named if any(_starts_a_run(n, words) for n in names)]


def _number(text: str) -> int | None:
    digits = text[1:] if text[:1] in "+-" else text
    if digits.isascii() and digits.isdigit() and len(digits) <= MAX_DIGITS:
        return int(text)
    return None


def _thing(db: DB, oid: int, shown: Mapping[int, str] = NO_NAMES) -> str:
    return f"{shown_name(db, oid, shown)} (#{oid})"


def _which(db: DB, text: str, things: list[int], shown: Mapping[int, str] = NO_NAMES) -> str:
    names = [_thing(db, t, shown) for t in things]
    return f'Which "{quoted(text)}" do you mean: {", ".join(names[:-1])} or {names[-1]}?'


def quoted(text: str) -> str:
    """Format a slot phrase for error messages, stripping a leading article (``a``/``an``/``the``).

    Preserves ``my`` since it conveys where the player looked.
    """
    first, *rest = text.split(None, 1) or [""]
    return rest[0] if rest and first.lower() in ARTICLES else text
