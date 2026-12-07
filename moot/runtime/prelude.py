"""Verb prelude assembly, on-demand slicing, host-function registry, and error hints.

Re-exports ``PRELUDE``, ``BUILTIN_STUBS``, ``OBJ_STUB``, ``GLOBAL_STUBS``, and
host helpers from ``prelude_source`` and ``stubs``.
"""

from __future__ import annotations

import ast
import functools
import io
import re
import symtable
import tokenize
from collections.abc import Iterable

from moot.runtime.prelude_source import (
    BIDI_CONTROLS,
    CONJUNCTION_MOST,
    ID_LIMIT,
    LINE_BREAKS,
    LISTED_MOST,
    ONE_LINE,
    PRELUDE,
    PRONOUN_FIELDS,
    PRONOUN_LETTERS,
    PRONOUN_LONGEST,
    PRONOUN_SETS,
    PRONOUN_WORDS,
    TEXT_OVERRIDES,
    WRAP,
    one_line,
    pronoun_words,
)
from moot.runtime.stubs import BUILTIN_STUBS, GLOBAL_STUBS, OBJ_STUB

__all__ = [
    "BIDI_CONTROLS",
    "BUILTIN_STUBS",
    "CONJUNCTION_MOST",
    "DYNAMIC",
    "ENTRY",
    "FRAME_GLOBALS",
    "GLOBAL_STUBS",
    "HOST_FUNCTIONS",
    "ID_LIMIT",
    "LINE_BREAKS",
    "LISTED_MOST",
    "OBJECT_BUILTINS",
    "OBJ_STUB",
    "ON_DEMAND",
    "ONE_LINE",
    "OVERRIDDEN",
    "OVERRIDES",
    "PRELUDE",
    "PRONOUN_FIELDS",
    "PRONOUN_LETTERS",
    "PRONOUN_LONGEST",
    "PRONOUN_SETS",
    "PRONOUN_WORDS",
    "RARE",
    "SLIM_LACKS",
    "SLIM_PRELUDE",
    "TEXT_HELD",
    "TEXT_OVERRIDES",
    "WHOLE_ONLY",
    "WHOLE_PRELUDE",
    "WRAP",
    "builtin_hint",
    "entry_call",
    "fed_text",
    "full_prelude",
    "global_names",
    "number_hint",
    "numbered_comments",
    "on_demand",
    "one_line",
    "prelude_needs",
    "pronoun_words",
    "syntax_hint",
    "with_hint",
]

# Globals bound in every verb frame before the verb function runs (via entry_call):
# current object, acting player, calling object, raw argument string, and verb name.
# Verbs read these globals without assigning them or declaring them as parameters.
FRAME_GLOBALS = ("this", "player", "caller", "argstr", "verb")

# Host functions exposed to the sandbox. Calls surface as FunctionSnapshots, handled
# directly by Runtime (_callverb, _inherited) or dispatched to Host.call().
HOST_FUNCTIONS = (
    "_getprop",
    "_setprop",
    "_callverb",
    "_inherited",
    "_suspend",
    "_notify",
    "_create",
    "_move",
    "_parent",
    "_isa",
    "_children",
    "_owner",
    "_is_wizard",
    "_set_wizard",
    "_grants",
    "_set_task_perms",
    "_set_player",
    "_fertile",
    "_set_fertile",
    "_valid",
    "_caller_perms",
    "_request_perms",
    "_fail",
    "_emit",
    "_subscribe",
    "_unsubscribe",
    "_fork",
    "_kill_task",
    "_tasks",
    "_schedule",
    "_unschedule",
    "_quota",
    "_commands",
    "_notify_event",
    "_notify_room_event",
    "_notify_location",
    "_invite",
    "_boot_player",
    "_set_disabled",
    "_delete_player",
    "_send_report",
    "_manage_inbox",
    "_verbs",
    "_properties",
    "_property_info",
    "_verb_info",
    "_add_property",
    "_add_verb",
    "_delete_verb",
    "_set_verb_perms",
    "_name_of",
    "_text_make",
    "_text_fill",
    "_text_list",
    "_text_words",
    "_text_compose",
    "_exits_of",
    "_match_things",
    "_which",
    "_in_reach",
    "_ask",
    "_recycle",
    "_chparent",
    "_chown",
    "_connected_players",
    "_players",
    "_idle_seconds",
    "_connected_seconds",
    "_status",
)


# Entry-call line that invokes the verb; tracebacks.py strips this synthetic frame.
ENTRY = "__entry__(*_wrap(__args__), **_wrap(__kwargs__))"
# Entry-call line that binds FRAME_GLOBALS from Monty input variables.
BIND = (
    "this, player, caller, argstr, verb = "
    "Obj(__this__), Obj(__player__), Obj(__caller__), __argstr__, __verb__"
)


def entry_call(verb: str) -> str:
    """Return code appended to a verb's source to bind ``FRAME_GLOBALS`` and call ``verb``.

    Captures the target function before binding globals so verbs named ``this``,
    ``player``, ``caller``, ``argstr``, or ``verb`` still resolve. Appending instead of
    prepending preserves source line numbers; consequently, top-level verb code runs
    before globals are bound, while function bodies see them when called.
    """
    return f"\n__entry__ = {verb}\n{BIND}\n{ENTRY}\n"


# -- slim prelude and on-demand slicing ----------------------------------------------

# Builtins omitted from SLIM_PRELUDE (and their private helpers); frames using any of
# these load WHOLE_PRELUDE instead.
RARE = frozenset(
    {
        *("ask", "confirm"),  # interactive prompts
        *("suspend", "fork", "kill_task", "tasks", "schedule", "unschedule"),  # scheduling
        *("subscribe", "unsubscribe", "quota", "commands"),
        *("invite", "boot_player", "set_disabled", "delete_player", "report"),  # admin
        "manage_inbox",  # inbox commands
        *("grants", "has_grant", "set_wizard", "idle_seconds", "connected_seconds"),
        # introspection and programming
        *("properties", "property_info", "add_property", "add_verb", "delete_verb"),
        "set_verb_perms",
        *("create", "recycle", "chparent", "chown", "set_fertile", "request_perms"),  # building
    }
)

# Helpers omitted from both SLIM_PRELUDE and WHOLE_PRELUDE and injected on demand when
# referenced by a verb (along with their transitive dependencies within ON_DEMAND).
ON_DEMAND = frozenset(
    {
        *("fill", "_PRONOUN_FIELDS", "_fill_name", "_fill_pronouns", "_fill_too_wide", "_fill_words"),
        "_fill_each",  # fallback used by fill() for templates with unknown fields
        "one_line",  # used by fill() and core message()
        *("english_list", "match_things", "which"),
        *("in_reach", "verb_info"),
        *("exits_of", "notify_location"),
        # Text class and builders; loaded whenever a verb uses Text, make_text, link,
        # or formatting helpers that construct Text values.
        *("Text", "_text_join", "make_text", "link"),
        # Omitted from SLIM_PRELUDE because it accepts Text values; core verbs use tell().
        "notify",
    }
)

# Post-definition overrides appended when specific ON_DEMAND names are loaded.
# For Text, TEXT_OVERRIDES replaces _wrap, _text_listing, and fail so frames using Text
# wrap incoming tagged texts into Text instances while other frames keep raw dicts.
OVERRIDES = {"Text": TEXT_OVERRIDES}

# Monty builtins that can dynamically access globals not statically referenced.
DYNAMIC = frozenset({"eval", "exec", "locals"})


def global_names(source: str) -> frozenset[str]:
    """Return names read as globals in ``source`` according to Python's ``symtable``.

    Includes top-level references and names read or assigned via ``global`` inside nested
    scopes. Local variables or parameters shadowing builtin names (such as ``fill`` or
    ``which``) are excluded. Raises ``SyntaxError`` (or other ``symtable`` errors) on
    invalid source.
    """
    top = symtable.symtable(source, "<verb>", "exec")
    out: set[str] = set()
    todo = [top]
    while todo:
        table = todo.pop()
        todo.extend(table.get_children())
        for symbol in table.get_symbols():
            if table is top:
                used = symbol.is_referenced()
            else:
                used = symbol.is_global() and (symbol.is_referenced() or symbol.is_assigned())
            if used:
                out.add(symbol.get_name())
    return frozenset(out)


def _statements(prelude: str) -> list[tuple[frozenset[str], frozenset[str], str]]:
    """Split ``prelude`` into top-level statements as ``(bound_names, used_globals, source)``.

    Raises ``ValueError`` if any top-level statement is not a ``def``, ``class``, or
    plain name assignment.
    """
    lines = prelude.split("\n")
    out = []
    for node in ast.parse(prelude).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            binds = {node.name}
        elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
            binds = {t.id for t in node.targets if isinstance(t, ast.Name)}
        else:
            raise ValueError(f"the prelude's line {node.lineno} is not a def, a class or an assignment")
        text = "\n".join(lines[node.lineno - 1 : node.end_lineno])
        out.append((frozenset(binds), global_names(text), text))
    return out


def _without(prelude: str, rare: frozenset[str]) -> tuple[str, frozenset[str]]:
    """Return ``(filtered_prelude, omitted_names)`` excluding statements that bind names in ``rare``.

    Raises ``ValueError`` if any retained statement references an omitted name.
    """
    kept: list[str] = []
    left: set[str] = set()
    needs: set[str] = set()
    for binds, uses, text in _statements(prelude):
        if binds & rare:
            left |= binds
        else:
            kept.append(text)
            needs |= uses
    if needs & left:
        raise ValueError(f"the slim prelude needs {', '.join(sorted(needs & left))}, which it leaves out")
    return "\n" + "\n\n".join(kept) + "\n", frozenset(left)


def _on_demand_statements(
    prelude: str, on_demand: frozenset[str], whole_only: frozenset[str]
) -> tuple[tuple[frozenset[str], frozenset[str], str], ...]:
    """Extract top-level statements from ``prelude`` that bind names in ``on_demand``.

    Returns tuples of ``(bound_names, on_demand_dependencies, source)`` in definition
    order. Raises ``ValueError`` if a matching statement binds a name outside
    ``on_demand`` or depends on a name in ``whole_only``.
    """
    out = []
    for binds, uses, text in _statements(prelude):
        if not binds & on_demand:
            continue
        lacked, needed = ", ".join(sorted(binds - on_demand)), ", ".join(sorted(uses & whole_only))
        if lacked:
            raise ValueError(f"ON_DEMAND lacks {lacked}, which its statements bind")
        if needed:
            raise ValueError(f"{', '.join(sorted(binds))} needs {needed}, which only the whole prelude has")
        out.append((binds, uses & on_demand, text))
    return tuple(out)


SLIM_PRELUDE, SLIM_LACKS = _without(PRELUDE, RARE | ON_DEMAND)
# Names available only in WHOLE_PRELUDE (excluded from both SLIM_PRELUDE and ON_DEMAND).
WHOLE_ONLY = SLIM_LACKS - ON_DEMAND
# Full prelude minus ON_DEMAND definitions; frames referencing WHOLE_ONLY load this plus
# any ON_DEMAND definitions they need.
WHOLE_PRELUDE = _without(PRELUDE, ON_DEMAND)[0]
_DEMANDED = _on_demand_statements(PRELUDE, ON_DEMAND, WHOLE_ONLY)
# Names rebound by OVERRIDES. Because ON_DEMAND statements never bind these names,
# overrides always win regardless of what extra ON_DEMAND code is appended later.
OVERRIDDEN = frozenset().union(
    *(binds for code in OVERRIDES.values() for binds, _uses, _text in _statements(code))
)
assert OVERRIDDEN and not OVERRIDDEN & ON_DEMAND


def prelude_needs(code: str) -> tuple[bool, frozenset[str]]:
    """Analyze ``code`` and return ``(needs_whole_prelude, on_demand_names)``.

    Returns ``(True, ON_DEMAND)`` if ``code`` references any name in ``DYNAMIC`` (which
    could access globals dynamically) or cannot be parsed (letting Monty report the
    error). Local variables shadowing builtin names are ignored via ``global_names()``.
    """
    try:
        names = global_names(code)
    except Exception:  # noqa: BLE001 - SyntaxError, or too deep for the parser
        return True, ON_DEMAND
    if names & DYNAMIC:
        return True, ON_DEMAND
    return bool(names & WHOLE_ONLY), frozenset(names & ON_DEMAND)


def full_prelude(code: str) -> bool:
    """Return ``True`` if ``code`` requires ``WHOLE_PRELUDE`` instead of ``SLIM_PRELUDE``."""
    return prelude_needs(code)[0]


def on_demand(names: Iterable[str], held: Iterable[str] = ()) -> str:
    """Return newline-terminated ``ON_DEMAND`` definitions needed by ``names``, or ``""``.

    Includes transitive dependencies and any matching ``OVERRIDES`` in prelude order.
    When ``held`` is given (for sessions that already loaded ``on_demand(held)``, such as
    warm ``Text`` sessions), returns only the missing definitions and overrides.
    """
    return _on_demand(frozenset(names) & ON_DEMAND, frozenset(held) & ON_DEMAND)


def fed_text(names: Iterable[str]) -> bool:
    """Return ``True`` if loading on-demand definitions for ``names`` pulls in ``Text``."""
    return "Text" in _needed(frozenset(names) & ON_DEMAND)


# On-demand names preloaded into warm Text sessions (pulls in Text, helpers, and TEXT_OVERRIDES).
# Loading make_text and link alongside Text is harmless because verbs cannot access them
# without referencing them, and verb-defined functions of the same name shadow them.
TEXT_HELD = frozenset({"Text", "make_text", "link"})


@functools.lru_cache(maxsize=256)
def _needed(wanted: frozenset[str]) -> frozenset[str]:
    """Return the transitive closure of ``wanted`` within ``ON_DEMAND``."""
    needed = set(wanted)
    while more := {n for binds, uses, _text in _DEMANDED if binds & needed for n in uses} - needed:
        needed |= more
    return frozenset(needed)


@functools.lru_cache(maxsize=64)
def _on_demand(wanted: frozenset[str], held: frozenset[str]) -> str:
    needed, had = _needed(wanted), _needed(held)
    fed = "".join(text + "\n\n" for binds, _uses, text in _DEMANDED if binds & needed and not binds & had)
    return fed + "".join(
        text + "\n" for name, text in OVERRIDES.items() if name in needed and name not in had
    )


# -- error hints -----------------------------------------------------------------------
#
# Output displays objects as #23, but in Python code '#' starts a comment, so writing
# look(#23) causes an opaque SyntaxError. Similarly, reading a builtin as an attribute
# (e.g. t.owner instead of owner(t)) raises AttributeError. These helpers append a hint.

_NUMBERED = re.compile(r"#(\d{1,18})")  # comment beginning with an object ID like #23


def numbered_comments(source: str) -> list[tuple[int, int, str]]:
    """Find comments in ``source`` starting with an object ID like ``#23``.

    Returns ``(line, col, matched_text)`` tuples (1-based line, 0-based code-point column).
    Uses ``tokenize`` so ``'#23'`` inside string literals is ignored.
    """
    found: list[tuple[int, int, str]] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT and (number := _NUMBERED.match(token.string)):
                found.append((token.start[0], token.start[1], number.group(0)))
    except (tokenize.TokenError, SyntaxError, ValueError, RecursionError):
        pass  # partial or unparseable source (e.g. unclosed look(#23)) stops tokenization early
    return found


def number_hint(written: str) -> str:
    """Format a hint telling the user to write ``Obj(N)`` instead of ``#N``."""
    return f"{written} starts a comment in code, so write Obj({int(written[1:])}) instead."


def syntax_hint(source: str) -> str | None:
    """Return an ``Obj(N)`` hint for the first object-ID comment in ``source``, or ``None``."""
    found = numbered_comments(source)
    return number_hint(found[0][2]) if found else None


def _object_builtins() -> dict[str, int]:
    """Map prelude builtins whose first parameter is an ``Obj`` to their required arity.

    Derived from ``PRELUDE`` and ``BUILTIN_STUBS`` (excluding Monty builtins like
    ``getattr``) to suggest ``fn(#oid)`` when a verb accesses ``obj.fn`` as a property.
    """
    defined = {node.name for node in ast.parse(PRELUDE).body if isinstance(node, ast.FunctionDef)}
    out = {}
    for node in ast.parse(BUILTIN_STUBS).body:
        if not isinstance(node, ast.FunctionDef) or node.name not in defined or node.name.startswith("_"):
            continue
        params = [*node.args.posonlyargs, *node.args.args]
        first = params[0] if params else None
        kind = ast.unparse(first.annotation).split(" | ")[0] if first and first.annotation else ""
        if first is not None and (kind == "Obj" or first.arg == "obj"):
            out[node.name] = len(params) - len(node.args.defaults)
    return out


OBJECT_BUILTINS = _object_builtins()


def builtin_hint(name: str, oid: int) -> str | None:
    """Return a hint to call ``name(#oid)`` if ``name`` is an object builtin, else ``None``."""
    needs = OBJECT_BUILTINS.get(name)
    if needs is None:
        return None
    return f"{name} is a builtin, so write {name}(#{oid}{', ...' if needs > 1 else ''}) instead."


def with_hint(text: str, hint: str | None) -> str:
    """Append ``hint`` as a separate sentence to the end of ``text`` if present."""
    if not hint:
        return text
    text = text.rstrip()
    return f"{text}{'' if text.endswith(('.', '?', '!')) else '.'} {hint}"
