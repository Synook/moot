"""Command pattern grammar, line splitting, verb parameter annotations, and slot types."""

from __future__ import annotations

import ast
import functools
import itertools
import keyword
import re
import string
import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TypeGuard

from moot.runtime.prelude import FRAME_GLOBALS
from moot.world import regex
from moot.world.commands.models import (
    PLAYER,
    SAY,
    SYS,
    _ref,
    _verbs,
    all_command_sets,
)
from moot.world.errors import VerbNotFound, WorldError

if TYPE_CHECKING:
    from moot.world.db import DB

THIS = "this"  # Slot name targeting the object that defines the command.
EXPLAIN = "@commands"  # Handled directly by Server.run_command before verb dispatch.
NO_MATCH = "I don't understand that."
NO_FIT = "the words do not fit the pattern"  # Failure reason when input does not match a pattern's shape.
HUH = "huh"  # Fallback verb (`huh(line)`) on the room, player, or #0 when no command matches.
EXITS = "exits"  # Room property listing exits in reach from that room.
FEATURES = "features"  # Player property listing global feature objects.
FEATURE = "feature"  # Object property allowing any player to add it as a feature.
OBVIOUS = "obvious"  # Controls whether an object is listed in room/inventory display.
MAX_FEATURES = 20  # Maximum number of player features searched for commands.
# Leading articles stripped when formatting "Your ..." hints or falling back to short-form matching.
ARTICLES = ("a", "an", "the")
MINE = "my"  # Prefix restricting object matching to the player's inventory.
CURLY = "\u2019"  # Smart apostrophe normalized to straight "'" in possessives.
# Smart double quotes normalized to straight '"' when used as a prefix command word.
CURLY_QUOTES = ("\u201c", "\u201d")
# Word ordinals recognized before object names (in addition to numeric ordinals like 1st, 2nd).
ORDINALS: Mapping[str, int] = MappingProxyType(
    {
        word: n
        for n, word in enumerate(
            ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"), 1
        )
    }
)
PRONOUNS = ("it", "them", "him", "her")  # Pronouns resolved from recently referenced objects.
# Possessive pronouns mapped to their corresponding object pronoun (e.g. "his hat" -> "him").
PRONOUN_POSSESSIVES: Mapping[str, str] = MappingProxyType({"his": "him", "her": "her", "their": "them"})
# Nested container lookup: property enabling visibility, supported prepositions, and max depth.
SHOWS = "shows_contents"
NESTING = ("in", "inside", "on", "from")
MAX_NESTING = 3
# List slot keywords, item limit, and overflow message.
ALL = "all"
BUT = ("but", "except")
AND = "and"
MAX_LIST = 50
TOO_MANY = f"That is more than {MAX_LIST} things. Name {MAX_LIST} at most."
AGAIN = ("again", "g")  # Commands that repeat the player's last input line.
OOPS = "oops"  # Command word that replaces the failed word in the player's last line.
NO_NAMES: Mapping[int, str] = MappingProxyType({})
NO_PRONOUNS: Mapping[str, tuple[int, ...]] = MappingProxyType({})
NO_CHOICES: Mapping[str, int] = MappingProxyType({})

MAX_ELEMENTS = 32  # Maximum words and slots allowed after the command word in a pattern.
MAX_OPTIONAL = 4  # Maximum optional words per pattern (each doubles expanded forms).
MAX_STEPS = 10_000  # Backtracking step budget when matching one line against one pattern.
MAX_READINGS = 100  # Maximum candidate readings generated for one line and pattern.
MAX_DIGITS = 18  # Maximum digits accepted in an int slot or object number.

# Leading punctuation characters (other than @, _, <, >) treated as single-character command words.
_PREFIX = frozenset(string.punctuation) - set("@_<>")
_CUT, _OR, _OPEN, _CLOSE = "*", "|", "[", "]"  # Pattern syntax markers: abbreviation, alt, optional.
_WORD = re.compile(r"[^\s,]+")  # Token pattern used to locate unknown words in failed slots.

# Supported verb parameter annotations for typed command slots.
_OBJ, _STR, _INT = "Obj", "str", "int"
_OBJ_OR_STR = "Obj | str"  # Matches an object in reach, falling back to raw text.
_LIST = "list[Obj]"  # Matches one or more objects, lists, or "all" expressions.
_PERSON = "Person"  # Matches a player object in reach.
_PLAYER = "Player"  # Matches any player object in the world by full name.
# Regex slot annotations: written as `Re(r'...')` in verbs and rewritten to `Annotated[dict, Re(...)]`
# for static type checking; bound as a match dict via `moot.world.regex`.
ANNOTATED, RE = "Annotated", "Re"
MAX_MATCHED = 16_384  # Total characters regex slots may match across a single input line.


@dataclass(frozen=True)
class Expression:
    """Parsed regex slot annotation such as ``Re(r'(\\d+)d(\\d+)')``.

    ``pattern`` is ``None`` if ``Re(...)`` did not receive a string literal. ``long`` stores the inner
    ``Re(...)`` call when written in the deprecated ``Annotated[dict, Re(...)]`` form so slot validation
    can reject it with a clear rewrite suggestion.
    """

    pattern: str | None
    base: str
    text: str  # Raw annotation text quoted in error messages.
    long: str | None = None  # Inner `Re(...)` text when written as `Annotated[dict, Re(...)]`.

    def __str__(self) -> str:
        return self.text


class PatternError(ValueError):
    """Raised when a command pattern or its slot annotations are invalid."""


@dataclass(frozen=True)
class Word:
    """A literal word element in a pattern, lowercased.

    Supports ``|``-separated alternatives (e.g. ``in|into``) and optional square-bracket form
    (e.g. ``[at|in|on]``).
    """

    word: str
    optional: bool = False

    @functools.cached_property
    def words(self) -> frozenset[str]:
        """Return the set of accepted literal alternatives."""
        return frozenset(self.word.split(_OR))

    def __str__(self) -> str:
        return f"{_OPEN}{self.word}{_CLOSE}" if self.optional else self.word


@dataclass(frozen=True)
class Slot:
    """A pattern slot: ``<name>``, or ``<name...>`` when ``rest`` is True to consume the rest of the line."""

    name: str
    rest: bool = False

    def __str__(self) -> str:
        return f"<{self.name}{'...' if self.rest else ''}>"


Form = tuple[Word | Slot, ...]  # A concrete pattern expansion with optional words kept or omitted.


def _literals(elements: Form) -> int:
    return sum(isinstance(e, Word) for e in elements)


@dataclass(frozen=True)
class Pattern:
    text: str  # Original pattern string as written.
    word: str  # Full lowercased command word (e.g. "look" for "l*ook").
    elements: tuple[Word | Slot, ...]
    cut: int | None = None  # Minimum abbreviation length from `*` (e.g. 1 for "l*ook").

    @property
    def has_this(self) -> bool:
        return any(isinstance(e, Slot) and e.name == THIS for e in self.elements)

    @property
    def literals(self) -> int:
        """Maximum number of literal words after the command word, including optional words."""
        return _literals(self.elements)

    @property
    def slots(self) -> list[Slot]:
        return [e for e in self.elements if isinstance(e, Slot)]

    @functools.cached_property
    def spellings(self) -> frozenset[str]:
        """Accepted spellings of the command word (e.g. ``l``, ``lo``, ``loo``, ``look`` for ``l*ook``)."""
        if self.cut is None:
            return frozenset((self.word,))
        return frozenset(self.word[:n] for n in range(self.cut, len(self.word) + 1))

    @functools.cached_property
    def forms(self) -> tuple[tuple[Form, int], ...]:
        """Return all optional-word expansions paired with their literal counts, most literals first.

        Ties preserve expansions that retain earlier optional words first.
        """
        at = [i for i, e in enumerate(self.elements) if isinstance(e, Word) and e.optional]
        forms = []
        for keep in itertools.product((True, False), repeat=len(at)):
            left_out = {i for i, kept in zip(at, keep, strict=True) if not kept}
            form = tuple(e for i, e in enumerate(self.elements) if i not in left_out)
            forms.append((form, _literals(form)))
        return tuple(sorted(forms, key=lambda f: -f[1]))


# -- patterns and lines -------------------------------------------------------


def split_line(line: str) -> tuple[str, str]:
    """Split ``line`` into ``(command_word, rest)``, stripping surrounding whitespace.

    Leading punctuation other than ``@``, ``_``, ``<``, and ``>`` is treated as a single-character
    command word even without a following space. Smart double quotes (``CURLY_QUOTES``) are
    normalized to straight ``"``.
    """
    line = line.strip()
    if not line:
        return "", ""
    if line[0] in CURLY_QUOTES:
        return '"', line[1:].lstrip()
    if line[0] in _PREFIX:
        return line[0], line[1:].lstrip()
    word, *rest = line.split(None, 1)
    return word, rest[0] if rest else ""


def parse_pattern(text: str) -> Pattern:
    """Parse a command pattern string, raising ``PatternError`` if invalid."""
    if not isinstance(text, str):
        raise PatternError(f"a command pattern must be a str, not {type(text).__name__}")
    return _parse(text)


@functools.lru_cache(maxsize=4096)
def _parse(text: str) -> Pattern:
    word, rest = split_line(text)
    if not word:
        raise PatternError("a command pattern needs a command word")
    if "<" in word or ">" in word:
        raise PatternError(f"{text!r} must start with a command word, not a slot")
    word, cut = _command_word(text, word.lower())
    tokens = rest.split()
    if len(tokens) > MAX_ELEMENTS:
        raise PatternError(f"{text!r} has more than {MAX_ELEMENTS} words and slots after its command word")
    elements: list[Word | Slot] = []
    for i, token in enumerate(tokens):
        if len(token) > 2 and token[0] == "<" and token[-1] == ">":
            elements.append(_slot(text, token, last=i == len(tokens) - 1))
        elif token[0] == _OPEN and ("<" in token or ">" in token):
            raise PatternError(f"{token!r} in {text!r}: only a literal word can be optional, not a slot")
        elif "<" in token or ">" in token:
            raise PatternError(
                f"{token!r} in {text!r} is not a word or a slot: a slot is a whole word, <name>"
            )
        else:
            elements.append(_word(text, token))
    names = [e.name for e in elements if isinstance(e, Slot)]
    for name in names:
        if names.count(name) > 1:
            raise PatternError(f"{text!r} has more than one <{name}>")
    if sum(isinstance(e, Word) and e.optional for e in elements) > MAX_OPTIONAL:
        raise PatternError(f"{text!r} has more than {MAX_OPTIONAL} optional words")
    return Pattern(text, word, tuple(elements), cut)


def _command_word(text: str, word: str) -> tuple[str, int | None]:
    """Parse a pattern's command word, returning ``(full_word, cut_index)``.

    For example, ``"l*ook"`` returns ``("look", 1)``. A single-character command word such as
    ``"*"`` is never treated as an abbreviation marker.
    """
    if len(word) > 1 and any(c in word for c in (_OR, _OPEN, _CLOSE)):
        raise PatternError(
            f"{text!r}: a command word has no | or [ ], so write a pattern for each word, as take <this> and "
            "get <this>"
        )
    cut = word.find(_CUT) if len(word) > 1 else -1
    if cut < 0:
        return word, None
    if word.count(_CUT) > 1 or cut == len(word) - 1:
        raise PatternError(
            f"{text!r}: a command word has one * at most, with a letter after it, as l*ook, which answers l, "
            "lo, loo and look"
        )
    return word.replace(_CUT, ""), cut


def _word(text: str, token: str) -> Word:
    """Parse a literal pattern token such as ``to``, ``in|into``, or ``[at|in|on]``."""
    optional = token[0] == _OPEN
    if optional or token[-1] == _CLOSE:
        if not (optional and token[-1] == _CLOSE and len(token) > 2):
            raise PatternError(
                f"{token!r} in {text!r}: square brackets hold one word, with | between its alternatives, "
                "as [at|in|on]"
            )
        token = token[1:-1]
    if _OPEN in token or _CLOSE in token:
        raise PatternError(f"{token!r} in {text!r}: square brackets hold one word, and no brackets")
    if _CUT in token:
        raise PatternError(f"{token!r} in {text!r}: only the command word can be cut short with *")
    words = token.lower().split(_OR)
    if not all(words):
        raise PatternError(f"{token!r} in {text!r}: a word goes each side of |, as in|into")
    return Word(_OR.join(dict.fromkeys(words)), optional)


def _slot(text: str, token: str, last: bool) -> Slot:
    name = token[1:-1]
    rest = name.endswith("...")
    if rest:
        name = name[:-3]
    if not name.isidentifier() or keyword.iskeyword(name):
        raise PatternError(f"{token} in {text!r}: a slot's name must be a Python identifier")
    if name == "player":
        raise PatternError(f"{token} in {text!r}: the player is always passed as player")
    if rest and name == THIS:
        raise PatternError(f"{token} in {text!r}: <this> names an object, not the rest of the line")
    if rest and not last:
        raise PatternError(f"{token} in {text!r} takes the rest of the line, so it must come last")
    return Slot(name, rest)


def match(pattern: Pattern, line: str) -> list[dict[str, str]]:
    """Return all slot mappings for ``line`` matching ``pattern``, ordered most likely first.

    Forms are tried in ``Pattern.forms`` order (most literal words first). Earlier slots match as
    few words as possible, so ``give <thing> to <person>`` tries ``rock`` and ``to Bob`` first for
    ``give rock to to Bob``. Bounded by ``MAX_READINGS`` and ``MAX_STEPS``.
    """
    return [r.slots for r in _fit(pattern, line)]


@dataclass(frozen=True)
class _Reading:
    """One structural match of a line against a pattern form.

    Tracks captured slot text, matched literal count (including optional words), matched optional
    words as typed, form index, and ``(start, end)`` spans in the argument string for ``oops``.
    """

    slots: dict[str, str]
    literals: int
    optional: tuple[str, ...]
    form: int
    at: dict[str, tuple[int, int]]


def _fit(pattern: Pattern, line: str, longest: Callable[[str], int] | None = None) -> list[_Reading]:
    """Return up to ``MAX_READINGS`` matches of ``line`` against ``pattern`` within ``MAX_STEPS``.

    If provided, ``longest(slot_name)`` returns the maximum word count to try greedily (longest
    first) for a slot immediately preceding a ``<rest...>`` slot, or ``0`` for default shortest-first
    matching.
    """
    word, rest = split_line(line)
    if word.lower() not in pattern.spellings:
        return []
    spans = _spans(rest)
    steps = [MAX_STEPS]  # Shared step budget across all optional-word forms.
    out: list[_Reading] = []
    for at, (form, literals) in enumerate(pattern.forms):
        for slots, optional, where in _readings(form, rest, spans, steps, longest):
            out.append(_Reading(slots, literals, optional, at, where))
            if len(out) == MAX_READINGS:
                return out
    return out


def _spans(text: str) -> list[tuple[int, int]]:
    """Return ``(start, end)`` character indices for each whitespace-delimited word in ``text``."""
    spans, i, n = [], 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        j = i
        while j < n and not text[j].isspace():
            j += 1
        spans.append((i, j))
        i = j
    return spans


def _readings(
    elements: Form,
    text: str,
    spans: list[tuple[int, int]],
    steps: list[int],
    longest: Callable[[str], int] | None = None,
) -> Iterator[tuple[dict, tuple[str, ...], dict]]:
    """Yield ``(slots, optional_words, spans)`` matches of ``text`` against ``elements``.

    Decrements ``steps[0]`` on each recursive call to bound backtracking. Slots normally match
    shortest-first; a slot immediately before a ``<rest...>`` slot matches longest-first up to
    ``longest(slot.name)`` words when ``longest`` returns a positive bound.
    """
    bound: dict[str, str] = {}
    where: dict[str, tuple[int, int]] = {}
    said: list[str] = []

    def walk(i: int, w: int) -> Iterator[tuple[dict, tuple[str, ...], dict]]:
        steps[0] -= 1
        if steps[0] < 0:
            return
        if i == len(elements):
            if w == len(spans):
                yield dict(bound), tuple(said), dict(where)
            return
        element, left = elements[i], len(spans) - w
        if isinstance(element, Word):
            typed = text[spans[w][0] : spans[w][1]] if left else ""
            if left and typed.lower() in element.words:
                if element.optional:
                    said.append(typed)
                yield from walk(i + 1, w + 1)
                if element.optional:
                    said.pop()
            return
        if element.rest:
            ends: Iterable[int] = [len(spans)] if left else []
        else:  # Reserve at least one word for each remaining element.
            last = len(spans) - (len(elements) - i - 1)
            ends = range(w + 1, last + 1)
            after = elements[i + 1] if i + 1 < len(elements) else None
            most = (
                longest(element.name) if longest is not None and isinstance(after, Slot) and after.rest else 0
            )
            if most:  # Try multi-word names longest-first (e.g. "say to Ann Lee hello").
                ends = range(min(last, w + most), w, -1)
        for end in ends:
            where[element.name] = (spans[w][0], spans[end - 1][1])
            bound[element.name] = text[slice(*where[element.name])]
            yield from walk(i + 1, end)
        bound.pop(element.name, None)
        where.pop(element.name, None)

    return walk(0, 0)


# -- verb parameter inspection ------------------------------------------------


@dataclass(frozen=True)
class _Params:
    annotations: dict[str, str | Expression]  # Keyword-capable parameter name -> annotation ("" if none).
    positional_only: frozenset[str]
    any_keyword: bool  # True if the function accepts **kwargs.


@functools.lru_cache(maxsize=1024)
def _function(source: str, verb: str) -> ast.FunctionDef | None:
    """Return the last top-level ``FunctionDef`` named ``verb`` in ``source``, or ``None``."""
    try:
        with warnings.catch_warnings():  # Suppress SyntaxWarning (e.g. invalid escape sequences).
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == verb]
    return defs[-1] if defs else None  # Python binds the last definition at runtime.


def docstring(source: str, verb: str) -> str:
    """Return the cleaned docstring of function ``verb`` in ``source``, or ``""``."""
    func = _function(source, verb)
    return (ast.get_docstring(func) or "") if func is not None else ""


def inherits(record: Mapping[str, Any]) -> bool:
    """Return True if verb ``record`` inherits its command patterns (``commands`` is ``None``)."""
    return record.get("commands", ()) is None


def commands_of(db: DB, definer: int, name: str) -> tuple[Sequence[str], int | None]:
    """Return ``(patterns, owner_oid)`` for verb ``name`` defined on ``definer``.

    If the verb inherits its commands, walks up ancestors to find the nearest verb defining explicit
    patterns. Returns ``((), None)`` if none is found.
    """
    record = db.objects[definer]["verbs"][name]
    at = definer
    while True:
        commands = record.get("commands", ())
        if commands is not None:
            return commands, at
        parent = db.objects[at]["parent"]
        if parent is None:
            return (), None
        try:
            at, record = db.find_verb(parent, name)
        except VerbNotFound:
            return (), None


def inherited_commands(db: DB, oid: int, name: str) -> tuple[Sequence[str], int | None]:
    """Return ``(patterns, owner_oid)`` that a verb ``name`` on ``oid`` would inherit from ancestors.

    Returns ``((), None)`` if no ancestor defines command patterns for ``name``.
    """
    parent = db.objects[oid]["parent"]
    if parent is None:
        return (), None
    try:
        definer, _record = db.find_verb(parent, name)
    except VerbNotFound:
        return (), None
    return commands_of(db, definer, name)


def _patterns(db: DB, definer: int, name: str, record: Mapping[str, Any]) -> Sequence[str]:
    """Return the effective command patterns for ``definer``'s verb ``name``, resolving inheritance."""
    commands = record.get("commands", ())
    return commands_of(db, definer, name)[0] if commands is None else commands


def offered(db: DB, oid: int) -> list[tuple[int, str, dict, Sequence[str]]]:
    """Return ``(definer, name, record, patterns)`` for every verb on ``oid`` that has patterns.

    Uses the nearest definition of each verb along ``oid``'s ancestry and resolves inherited patterns.
    """
    out = []
    for a, name, record in _verbs(db, oid):
        patterns = _patterns(db, a, name, record)
        if patterns:
            out.append((a, name, record, patterns))
    return out


@functools.lru_cache(maxsize=1024)
def _params(source: str, verb: str) -> _Params | None:
    """Inspect parameter annotations of ``verb`` in ``source``, or return ``None`` if unavailable."""
    func = _function(source, verb)
    if func is None:
        return None
    args = func.args
    positional = [*args.posonlyargs, *args.args]
    positional_only = frozenset(a.arg for a in args.posonlyargs)
    annotations = {
        a.arg: _annotation(a.annotation)
        for a in [*positional, *args.kwonlyargs]
        if a.arg not in positional_only
    }
    return _Params(annotations, positional_only, args.kwarg is not None)


def _annotation(node: ast.expr | None) -> str | Expression:
    """Extract a slot type name or ``Expression`` from a parameter annotation AST node.

    Stringified annotations (e.g. ``'Obj | str'``) are parsed, and trailing ``| None`` unions are
    unwrapped because optional parameters often default to ``None``. Returns ``""`` if unannotated.
    """
    if node is None:
        return ""
    node = _unquoted(node)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.strip()  # Unparseable string annotation; keep text so validation rejects it.
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr) and _is_none(node.right):
        return _annotation(node.left)
    if isinstance(node, ast.Name):
        return node.id
    return _expression(node) or ast.unparse(node)


def _unquoted(node: ast.expr) -> ast.expr:
    """Parse a string-literal annotation into its expression AST, or return ``node`` unchanged."""
    if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
        return node
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(node.value.strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return node


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _is_re(node: ast.expr | None) -> TypeGuard[ast.Call]:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == RE


def short_expression(node: ast.expr | None) -> ast.Call | None:
    """Return the ``Re(...)`` call from a ``Re(...)`` or ``Re(...) | None`` annotation, else ``None``.

    Used by ``moot.world.typecheck.annotate`` to rewrite shorthand regex annotations into
    ``Annotated[dict, Re(...)]`` for static type checking.
    """
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr) and _is_none(node.right):
        node = node.left
    return node if _is_re(node) else None


def _expression(node: ast.expr) -> Expression | None:
    """Parse a ``Re(...)`` or legacy ``Annotated[dict, Re(...)]`` annotation without evaluating it.

    The legacy ``Annotated[...]`` form is recognized only so ``_expression_type`` can reject it with
    a helpful message directing the author to the short ``Re(...)`` form.
    """
    if _is_re(node):
        return Expression(_written(node), "dict", ast.unparse(node))
    if not (
        isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == ANNOTATED
    ):
        return None
    parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    call = next((p for p in parts[1:] if _is_re(p)), None)
    if call is None:
        return None
    return Expression(_written(call), ast.unparse(parts[0]), ast.unparse(node), ast.unparse(call))


def _written(call: ast.Call) -> str | None:
    """Extract the string literal argument from a single-argument ``Re(...)`` call, else ``None``."""
    arg = call.args[0] if len(call.args) == 1 and not call.keywords else None
    return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None


def _expression_type(name: str, expression: Expression) -> Expression:
    """Validate and compile a regex ``Expression`` for slot ``name``, raising ``PatternError`` if invalid."""
    if expression.long is not None:
        raise PatternError(f"{name} is annotated {expression}. Write {name}: {expression.long} instead")
    if expression.pattern is None:
        raise PatternError(f"{name}'s Re() takes its expression written out as a string, as Re(r'\\d+')")
    try:
        regex.compiled(expression.pattern, f"{name}'s expression")
    except WorldError as e:
        raise PatternError(f"{name}'s expression will not do, as {e.message}") from None
    return expression


def _slot_type(params: _Params | None, slot: Slot) -> str | Expression:
    """Return the slot type for ``slot`` given the verb's parsed parameters.

    Returns one of ``'Obj'``, ``'str'``, ``'int'``, ``'Obj | str'``, ``'list[Obj]'``, ``'Person'``,
    ``'Player'``, or an ``Expression``. Raises ``PatternError`` if the verb signature cannot accept
    the slot. If ``params`` is ``None`` (unparseable source), defaults to ``'str'`` for rest slots
    and ``'Obj'`` otherwise so the syntax error surfaces when the verb runs.
    """
    if params is None:
        return _STR if slot.rest else _OBJ
    name = slot.name
    if name in FRAME_GLOBALS:
        raise PatternError(f"{slot} would bind {name}, which every verb has already as a global")
    if name in params.positional_only:
        raise PatternError(f"{slot} would bind {name}, which the verb takes by position only")
    annotation = params.annotations.get(name)
    if annotation is None:
        if not params.any_keyword:
            raise PatternError(f"the verb has no parameter {name}")
        annotation = ""
    if slot.rest:
        if annotation not in ("", _STR):
            raise PatternError(
                f"{slot} takes the rest of the line as text, but {name} is annotated {annotation}"
            )
        return _STR
    if isinstance(annotation, Expression):
        return _expression_type(name, annotation)
    if annotation in ("", _OBJ):
        return _OBJ
    if annotation in (_STR, _INT):
        return annotation
    if "".join(annotation.split()) == "".join(_OBJ_OR_STR.split()):
        return _OBJ_OR_STR
    if "".join(annotation.split()) == _LIST:
        return _LIST
    if annotation in (_PERSON, _PLAYER):
        return annotation
    raise PatternError(
        f"{name} is annotated {annotation}. A slot takes Obj, str, int, Obj | str, list[Obj], Person, Player "
        "or Re(...), each with | None or not"
    )


# Client-facing slot kind names used for autocomplete.
KINDS: Mapping[str, str] = MappingProxyType(
    {
        _OBJ: "thing",
        _LIST: "things",
        _OBJ_OR_STR: "thing or words",
        _PERSON: "person",
        _PLAYER: "player",
        _STR: "text",
        _INT: "number",
    }
)
EXPRESSION_KIND = "expression"


def slot_kinds(source: str, verb: str, pattern: str) -> dict[str, str]:
    """Map each non-``<this>`` slot in ``pattern`` to its client completion kind.

    Invalid patterns and incompatible slots are omitted.
    """
    try:
        slots = parse_pattern(pattern).slots
    except PatternError:
        return {}
    params = _params(source, verb)
    out = {}
    for slot in slots:
        if slot.name == THIS:
            continue
        try:
            kind = _slot_type(params, slot)
        except PatternError:
            continue
        out[slot.name] = EXPRESSION_KIND if isinstance(kind, Expression) else KINDS[kind]
    return out


def slot_problems(source: str, verb: str, patterns: Iterable[str]) -> list[tuple[str, str]]:
    """Return ``(pattern, message)`` pairs for patterns with slots incompatible with ``verb``.

    Returns an empty list if ``source`` does not parse or does not define ``verb``.
    """
    params = _params(source, verb)
    if params is None:
        return []
    problems = []
    for text in patterns:
        try:
            for slot in parse_pattern(text).slots:
                if slot.name != THIS:
                    _slot_type(params, slot)
        except PatternError as e:
            problems.append((text, str(e)))
    return problems


# Core player commands that delegate to the same-named hook verb on each target object (moot.core.things).
THING_HOOKS = ("take", "drop", "give")


def shadowed(db: DB, oid: int, verb: str, source: str, patterns: Iterable[str]) -> list[tuple[str, str]]:
    """Find ``<this>`` patterns on ``oid`` that are completely shadowed by built-in player commands.

    Returns ``(pattern, explanation)`` pairs for patterns that can never win resolution because a
    command available to every player (on ``sys.player`` or an unrestricted command set) matches
    every input line first under scope precedence. Does not execute any verbs.
    """
    params = _params(source, verb)
    if params is None:
        return []
    people = _ref(db, db.get_value(SYS, PLAYER)) if db.valid(SYS) else None
    every = [people] if people is not None else []
    every += [found for found, grant in all_command_sets(db) if grant is None]
    theirs: list[tuple[Pattern, dict[str, str | Expression], str]] = []
    for holder in every:
        for _definer, name, record, texts in offered(db, holder):
            for text in texts:
                try:
                    pattern = parse_pattern(text)
                    if pattern.has_this:
                        continue
                    types = {s.name: _slot_type(_params(record["code"], name), s) for s in pattern.slots}
                except PatternError:
                    continue
                theirs.append((pattern, types, name))
    out = []
    for text in patterns:
        try:
            pattern = parse_pattern(text)
            if not pattern.has_this:
                continue
            types = {s.name: _slot_type(params, s) for s in pattern.slots if s.name != THIS}
        except PatternError:
            continue
        beaten = [
            (other, name)
            for other, their_types, name in theirs
            if pattern.spellings <= other.spellings
            and all(
                any(_takes(form, types, them, their_types) for them, _n in other.forms)
                for form, _n in pattern.forms
            )
        ]
        if not beaten:
            continue
        other, name = beaten[0]
        if name in THING_HOOKS and name == verb:
            then = "It calls this verb anyway, so the pattern can go."
        elif name in THING_HOOKS and _answers(db, oid, name):
            then = f"Override {name} instead, which it calls."
        else:
            then = "Give it another command word."
        out.append((text, f"every player's {other.text!r} comes first. {then}"))
    return out


def _takes(
    form: Form,
    types: Mapping[str, str | Expression],
    their: Form,
    their_types: Mapping[str, str | Expression],
) -> bool:
    """Return True if non-``<this>`` form ``their`` subsumes every input matching ``<this>`` form ``form``."""
    if len(form) != len(their):
        return False
    anything = (_STR, _OBJ_OR_STR)
    for mine, theirs in zip(form, their, strict=True):
        if isinstance(mine, Word):
            if not isinstance(theirs, Word) or not mine.words <= theirs.words:
                return False
            continue
        if not isinstance(theirs, Slot) or mine.rest != theirs.rest:
            return False
        took = their_types[theirs.name]
        if mine.name == THIS:  # Person/Player slots also block <this> even when matching nobody.
            if took not in (_OBJ, _LIST, _OBJ_OR_STR, _PERSON, _PLAYER):
                return False
        elif not (
            took in anything or took == types[mine.name] or (took == _LIST and types[mine.name] == _OBJ)
        ):
            return False
    return True


def _answers(db: DB, oid: int, verb: str) -> bool:
    """Return True if ``oid`` defines or inherits ``verb``."""
    try:
        db.find_verb(oid, verb)
    except VerbNotFound:
        return False
    return True


def slot_annotation(source: str, verb: str, name: str) -> str | None:
    """Return the normalized slot annotation of parameter ``name`` on ``verb`` in ``source``.

    Returns ``""`` if unannotated, or ``None`` if ``source`` does not parse or lacks ``name``.
    """
    params = _params(source, verb)
    if params is None or name not in params.annotations:
        return None
    return str(params.annotations[name])


# Core verbs whose `person` slot binds a typed `Person` or `Player` object: verb -> (sys key, slot type).
# Checked during core upgrades (moot.core.upgrade) and verb type checking (moot.world.typecheck)
# to flag overrides whose `person` parameter expects a different type (such as `str`).
SLOTTED: dict[str, tuple[str, str]] = {
    "say": ("room", _PERSON),
    "whisper": ("player", _PERSON),
    "allow": ("room", _PLAYER),
    "disallow": ("room", _PLAYER),
    "show_grants": ("player", _PLAYER),
    "gag": ("player", _PLAYER),
    "ungag": ("player", _PLAYER),
    "page": ("player", _PLAYER),
    "show_quota": ("building", _PLAYER),
    "give_grant": ("admin", _PLAYER),
    "take_grant": ("admin", _PLAYER),
    "make_wizard": ("admin", _PLAYER),
    "unmake_wizard": ("admin", _PLAYER),
    "boot": ("admin", _PLAYER),
    "disable": ("admin", _PLAYER),
    "enable": ("admin", _PLAYER),
    "toad": ("admin", _PLAYER),
    "chown_thing": ("admin", _PLAYER),
}
# Human-readable slot descriptions used in upgrade notes and typecheck warnings.
TAKES = {_OBJ: "a thing in reach", _PERSON: "a person in reach", _PLAYER: "a player anywhere"}


def slotted(db: DB, oid: int, verb: str) -> str | None:
    """Return ``'Person'`` or ``'Player'`` if ``oid`` overrides a ``SLOTTED`` core verb, else ``None``."""
    if verb not in SLOTTED or not db.valid(SYS):
        return None
    key, kind = SLOTTED[verb]
    top = _ref(db, db.get_value(SYS, key)) if key in db.objects[SYS]["props"] else None
    if top is None or oid == top or not db.valid(oid) or top not in db.ancestors(oid):
        return None
    return kind


def person_takes(annotation: str) -> str | None:
    """Map a parameter annotation to the object slot kind it accepts (``Obj``, ``Person``, or ``Player``).

    Returns ``None`` if the annotation cannot receive an object bound by a ``SLOTTED`` core verb.
    """
    if annotation in ("", _OBJ):
        return _OBJ
    return annotation if annotation in (_PERSON, _PLAYER) else None


def _says_to(db: DB, room: int | None) -> int | None:
    """Return the definer of ``room``'s ``say`` verb if it accepts ``text`` and ``person``, else ``None``."""
    if room is None or not db.valid(room):
        return None
    try:
        definer, record = db.find_verb(room, SAY)
    except VerbNotFound:
        return None
    params = _params(record["code"], SAY)
    if params is None or not all(n in params.annotations or params.any_keyword for n in ("text", "person")):
        return None
    return definer
