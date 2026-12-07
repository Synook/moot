"""Shared data types, constants, and lightweight DB helpers for command parsing."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from moot.runtime.values import is_objref

if TYPE_CHECKING:
    from moot.world.db import DB

SYS = 0  # System object ID.
PLAYER = "player"  # sys property holding the generic player prototype.
# Built-in command sets (moot.core.sets) in search order: (sys property name, required grant or None).
COMMAND_SETS: tuple[tuple[str, str | None], ...] = (
    ("building", None),
    ("programming", "programmer"),
    ("admin", "admin"),
)
# Commands within a command set restricted to wizards even when a player holds the set's grant.
# Used by help filtering (moot.core.sets) and command-set hints.
WIZARD_COMMANDS: tuple[tuple[str, str], ...] = (
    ("admin", "make_wizard"),
    ("admin", "unmake_wizard"),
    ("admin", "chown_thing"),
)
_WIZARD = "wizard"  # Mirrors moot.world.permissions.WIZARD_GRANT to avoid a circular import.

# Core hooks for orders: things handle orders via `obey` (unless inheriting the generic thing's refusing
# default), while players receive orders as speech via the room's `say` verb.
ORDER = "obey"  # Plain verb hook, not an event handler (`on_`).
SAY = "say"
REFUSES = "thing"  # sys property for the generic thing prototype, whose `obey` refuses all orders.

_ORDER = {"won": 0, "ambiguous": 1, "lost": 2, "no match": 3, "ignored": 4}


@dataclass(frozen=True)
class How:
    """Records how a slot phrase resolved to an object when not matched by plain name.

    Used by ``@commands`` diagnostics to explain non-trivial matches:
    - ``pronoun``: resolved via a pronoun (e.g. ``"it"``).
    - ``chosen``: selected via an earlier disambiguation answer.
    - ``rest``, ``mine``, ``nth``: matched after stripping an article, ``my``, or an ordinal.
    - ``within``: matched inside a container via a nesting preposition (e.g. ``"on"``).
    - ``owned``: matched in another player's inventory via a possessive (e.g. ``"Bob's hat"``).
    """

    pronoun: str = ""
    chosen: bool = False
    rest: str = ""
    mine: bool = False
    nth: int = 0
    within: str = ""
    owned: bool = False


@dataclass
class Candidate:
    """A candidate command considered while resolving a player's input line.

    ``status`` is one of ``"won"``, ``"lost"``, ``"ambiguous"``, ``"no match"``, or ``"ignored"``
    (out of scope), with ``reason`` explaining the outcome. ``scope`` is ``"this"`` for a ``<this>``
    pattern, ``"player"``, ``"set"``, ``"feature"``, ``"room"``, ``"elsewhere"``, or ``"huh"`` for
    a fallback ``huh`` verb.
    """

    pattern: str
    definer: int  # Object where the verb and pattern are defined.
    verb: str
    scope: str
    this: int | None = None  # Target object the verb would run on.
    literals: int = 0
    status: str = "no match"
    reason: str = ""
    kwargs: dict = field(default_factory=dict)  # Bound slot values passed as keyword arguments.
    message: str | None = None  # Failure message shown to the player if this is the best failure.
    fillers: list[int] = field(default_factory=list)  # Objects in reach that define this <this> verb.
    nested: list[int] = field(default_factory=list)  # Nested objects defining this <this> verb.
    ambiguous: str | None = None  # Slot name if ambiguity alone prevented binding.
    nobody: str | None = None  # Person/player slot that matched nobody in at least one reading.
    nobody_read: str | None = None  # Unmatched slot text when only some readings failed on nobody.
    absent: int | None = None  # Absent player matched by full name when no reading bound.
    unsure: str | None = None  # Reason binding is weaker than an ambiguous higher-priority match.
    by_shown: list[tuple[str, str, int]] = field(
        default_factory=list
    )  # (slot, words, oid) matched by display name only.
    lacks: tuple[str, str] | None = None  # (sys set name, required grant) if player lacks this set.
    short: bool = False  # True if the command word was abbreviated.
    optional: tuple[str, ...] = ()  # Optional literal words present in the input, as typed.
    how: list[tuple[str, str, int, How]] = field(default_factory=list)  # (slot, words, oid, how)
    named: list[int] = field(default_factory=list)  # Bound objects in input order, for pronouns.
    listed: list[int] = field(default_factory=list)  # Objects bound by list slots, for "them".
    lists: list[tuple[str, str, tuple[int, ...]]] = field(default_factory=list)  # (slot, words, oids)
    which: tuple[str, tuple[int, ...]] | None = None  # (phrase, oids) for a disambiguation prompt.
    inherited: int | None = None  # Ancestor ID if this verb inherits its command patterns.
    blank: tuple[int, int] | None = None  # (start, end) span after command word for an unmatched slot.
    blank_player: bool = False  # True if `blank` came from a Player slot.
    unfit: bool = False  # True if input matched the pattern shape but failed a regex slot.

    @property
    def label(self) -> str:
        return f"#{self.definer}.{self.verb}"


@dataclass(frozen=True)
class Question:
    """Disambiguation prompt awaiting a follow-up answer from the player.

    Stores the original input ``line``, any prior ``chosen`` disambiguations, the normalized
    ambiguous ``words``, and the candidate object IDs in prompt order.
    """

    line: str
    chosen: Mapping[str, int]
    words: str
    things: tuple[int, ...]


@dataclass
class Resolution:
    """Outcome of resolving a command line.

    If ``winner`` is set, that command executes. Otherwise ``message`` explains the failure, and
    ``question`` holds any disambiguation prompt awaiting the player's next line.
    """

    line: str
    argstr: str
    candidates: list[Candidate]
    winner: Candidate | None = None
    message: str | None = None
    hint: str | None = None  # "Try: ..." hint attached if a fallback huh verb fails.
    shown: Mapping[int, str] = field(default_factory=dict)  # Last display name per object.
    chosen: Mapping[str, int] = field(default_factory=dict)  # Disambiguation choices applied.
    question: Question | None = None  # Pending disambiguation question for the next line.
    failed: Candidate | None = None  # Selected failing candidate when no command matched.
    fix: tuple[int, int] | None = None  # (start, end) span of the failing word in `line`, for `oops`.


def _ref(db: DB, value: Any) -> int | None:
    if is_objref(value):
        oid = value["__obj__"]
        if type(oid) is int and db.valid(oid):
            return oid
    return None


def _verbs(db: DB, oid: int) -> Iterator[tuple[int, str, dict]]:
    """Yield ``(definer, name, record)`` for every verb on ``oid``, nearest definer first."""
    seen: set[str] = set()
    for a in db.ancestors(oid):
        for name, record in db.objects[a]["verbs"].items():
            if name not in seen:
                seen.add(name)
                yield a, name, record


def is_person(db: DB, oid: int) -> bool:
    """Return True if ``oid`` descends from ``sys.player``."""
    people = _ref(db, db.get_value(SYS, PLAYER)) if db.valid(SYS) else None
    return people is not None and db.valid(oid) and people in db.ancestors(oid)


def all_command_sets(db: DB) -> list[tuple[int, str | None]]:
    """Return ``(oid, grant)`` pairs for all valid command sets configured on ``sys``."""
    if not db.valid(SYS):
        return []
    found = ((_ref(db, db.get_value(SYS, key)), grant) for key, grant in COMMAND_SETS)
    return [(oid, grant) for oid, grant in found if oid is not None]


def command_sets(db: DB, player: int) -> list[int]:
    """Return the command set object IDs available to ``player`` based on their grants."""
    from moot.world.permissions import has_grant  # Deferred to avoid a circular import.

    return [oid for oid, grant in all_command_sets(db) if grant is None or has_grant(db, player, grant)]


def _english(words: list[str], conjunction: str = "and") -> str:
    """Join ``words`` with commas and ``conjunction`` (e.g. ``'a, b and c'``)."""
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + f" {conjunction} " + words[-1]


def _key(text: str) -> str:
    """Normalize text to lowercase with collapsed whitespace for disambiguation lookups."""
    return " ".join(text.lower().split())
