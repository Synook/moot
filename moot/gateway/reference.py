"""Generator for code-derived reference guides under ``docs/guide/reference/``.

Generates ``builtins.md`` (from ``BUILTIN_STUBS``), ``commands.md`` (from core and
bundled verb docstrings), ``objects.md`` (core objects and bundled prototypes), and
``limits.md`` (runtime/server quotas). Run ``python -m moot.gateway.reference`` to
regenerate committed pages; ``builtins()`` also feeds ``GET /api/commands``.
"""

from __future__ import annotations

import argparse
import ast
import functools
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from moot.gateway.guide import GUIDE_DIR, render
from moot.runtime.engine import (
    DEFAULT_LIMITS,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_PARKED_BYTES,
    DEFAULT_TASK_BUDGET_SECS,
)
from moot.runtime.prelude import BUILTIN_STUBS

# -- builtins --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Builtin:
    """Metadata for a sandbox builtin extracted from ``BUILTIN_STUBS``.

    ``kind`` is ``"function"``, ``"exception"`` (a class with bases), or ``"class"``.
    """

    name: str
    signature: str
    doc: str
    kind: str

    @property
    def summary(self) -> str:
        """Return the first docstring paragraph as plain single-line text for editor completion."""
        first = self.doc.split("\n\n", 1)[0]
        return " ".join(first.replace("`", "").split())


def _arguments(args: ast.arguments, method: bool = False) -> str:
    """Format AST arguments as a Python signature string (omitting ``self`` when ``method`` is true)."""

    def one(arg: ast.arg, default: ast.expr | None, star: str = "") -> str:
        out = star + arg.arg + (f": {ast.unparse(arg.annotation)}" if arg.annotation else "")
        if default is not None:
            out += (" = " if arg.annotation else "=") + ast.unparse(default)
        return out

    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    parts = [one(a, d) for a, d in zip(positional, defaults, strict=True)]
    if args.posonlyargs:
        parts.insert(len(args.posonlyargs), "/")
    if args.vararg:
        parts.append(one(args.vararg, None, "*"))
    elif args.kwonlyargs:
        parts.append("*")
    parts += [one(a, d) for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True)]
    if args.kwarg:
        parts.append(one(args.kwarg, None, "**"))
    if method and parts:
        parts.pop(0)
    return ", ".join(parts)


def _signature(node: ast.FunctionDef | ast.ClassDef) -> tuple[str, str]:
    """Extract ``(signature, kind)`` for a stub function, exception class, or constructor class."""
    if isinstance(node, ast.FunctionDef):
        returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
        return f"{node.name}({_arguments(node.args)}){returns}", "function"
    if node.bases:
        return f"class {node.name}({', '.join(ast.unparse(b) for b in node.bases)})", "exception"
    init = next((n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
    args = _arguments(init.args, method=True) if init else ""
    return f"{node.name}({args}) -> {node.name}", "class"


@functools.cache
def builtins() -> tuple[Builtin, ...]:
    """Parse documented functions and classes from ``BUILTIN_STUBS`` in definition order.

    Helper typing classes without docstrings (such as ``Event`` and ``Re``) are skipped.
    """
    out = []
    for node in ast.parse(BUILTIN_STUBS).body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef) and (doc := ast.get_docstring(node)) is not None:
            signature, kind = _signature(node)
            out.append(Builtin(node.name, signature, doc, kind))
    return tuple(out)


def builtins_page() -> str:
    """Generate ``docs/guide/reference/builtins.md``."""
    out = [
        "# Builtins, A to Z",
        "Every builtin a verb can call or catch, with what it takes, what it returns and what it raises.",
        "A verb also has Python's own builtins, such as `len`, `sorted` and `isinstance`, which work as\n"
        "they do in Python. `Obj(14)` is the object numbered 14, and [Objects and their\n"
        "properties](/guide/programming/objects) says more. Chance, the time and regular expressions\n"
        "come from [Python's modules](/guide/programming/first-steps#python-s-modules).",
        "A builtin that takes an object raises `ValueError` for one that is no longer there, such as\n"
        "*#9999 is not a valid object*. Each entry says what else it raises.",
    ]
    for each in sorted(builtins(), key=lambda b: (b.name.lower(), b.name)):
        out.append(f"## `{each.name}` {{#{each.name}}}")
        out.append(f"```python\n{each.signature}\n```")
        out.append(each.doc)
    return "\n\n".join(out) + "\n"


# -- core commands and objects ---------------------------------------------------------------------------


def _packages() -> list[dict]:
    """Load the core package followed by all bundled packages."""
    from moot.core.world import _bundled, bundled_package, core_package  # Avoid circular import.

    return [core_package(), *(bundled_package(p) for p in _bundled())]


def _entries() -> dict[str, dict]:
    """Return all core and bundled package objects keyed by their ``sys`` name."""
    return {entry["sys"]: entry for package in _packages() for entry in package["objects"]}


def _function(code: str, name: str) -> ast.FunctionDef | None:
    tree = ast.parse(code)
    return next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name), None)


def _doc(code: str, name: str) -> str:
    fn = _function(code, name)
    return (ast.get_docstring(fn) if fn else None) or ""


def _parts(doc: str) -> tuple[str, list[str]]:
    """Extract the summary line and bulleted rule items from a command verb docstring."""
    paragraphs = [p.strip() for p in doc.split("\n\n") if p.strip()]
    summary = " ".join(paragraphs[0].split()) if paragraphs else ""
    rules: list[str] = []
    for paragraph in paragraphs[1:]:
        if not paragraph.startswith("- "):
            continue
        for line in paragraph.split("\n"):
            line = " ".join(line.split())
            if line.startswith("- "):
                rules.append(line[2:])
            elif rules:
                rules[-1] += " " + line
    return summary, rules


def _word(pattern: str) -> str:
    """Extract the leading command verb or punctuation shortcut (e.g. ``"``) from a pattern."""
    first = pattern.strip()[:1]
    if first and not first.isalnum() and first not in "@_<>":
        return first
    return pattern.split()[0].replace("*", "")


def _words(patterns: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(_word(p) for p in patterns))


# Display order and origin descriptions for core command groups in commands.md.
# Note: dispatch priority differs (command sets beat room and thing commands; see moot.world.commands).
PLACES: tuple[tuple[str, str], ...] = (
    ("player", "One of your own commands, which you can type anywhere."),
    ("room", "One of the room's commands, which a room of yours can change."),
    ("thing", "One of the commands every thing has."),
    ("building", "One of the building commands, which everyone has."),
    ("programming", "One of the programming commands, which the programmer grant gives."),
    ("admin", "One of the admin commands, which the admin grant gives."),
)


def _ancestors(key: str, entries: dict[str, dict]) -> list[str]:
    """Return the inheritance chain of ``sys`` names starting at ``key``."""
    out: list[str] = []
    at: str | None = key
    while at is not None:
        out.append(at)
        parent = entries[at]["parent"]
        at = parent["sys"] if parent else None
    return out


def _this(key: str, entries: dict[str, dict]) -> str:
    """Return the display placeholder for ``<this>`` on ``key`` (``here`` for rooms, else ``<kind>``)."""
    if "room" in _ancestors(key, entries):
        return "here"
    return f"<{entries[key]['name'].split()[-1]}>"


def _commands(entries: dict[str, dict]) -> list[tuple[str, dict, str]]:
    """Collect ``(sys_key, verb, origin_note)`` tuples for ``commands.md`` (core first, then bundled)."""
    out = []
    for key, said in PLACES:
        out += [(key, v, said) for v in entries[key]["verbs"] if v["commands"]]
    core = {key for key, _said in PLACES}
    for key, entry in entries.items():
        if key not in core:
            name = entry["name"]
            said = f"One of the commands of the gallery's {name}, and of everything made from it."
            out += [(key, v, said) for v in entry["verbs"] if v["commands"]]
    return out


# Human-readable labels for restriction values in moot.core.sets.RESTRICTED.
WHO_MAY_EACH = {"admin": "an admin or a wizard", "wizard": "a wizard", "owner": "its owner or a wizard"}


def _who_may(need: Any) -> str | None:
    """Format a ``RESTRICTED`` entry into a sentence describing who can use the command."""
    if isinstance(need, dict):
        ways = " and ".join(f"`{pattern}`" for pattern in need)
        whom = " or ".join(sorted({str(WHO_MAY_EACH.get(n, n)) for n in need.values()}))
        return f"Only {whom} can use {ways}."
    return f"Only {WHO_MAY_EACH[need]} can use it." if need in WHO_MAY_EACH else None


def commands_page() -> str:
    """Generate ``docs/guide/reference/commands.md``."""
    from moot.core.sets import RESTRICTED  # Avoid circular import.

    entries = _entries()
    out = [
        "# Commands",
        "Every command a world starts with, by where it comes from, in the words `help` gives.",
        "Your own commands come first, then the room's, those every thing has, and the building,\n"
        "programming and admin commands. The commands of the gallery's things come last. When two\n"
        "commands fit a line, [Which command wins](/guide/programming/commands#which-command-wins)\n"
        "says which one runs. A pattern's `here` is the room, and a word in angle brackets is what you\n"
        "fill in. In the world, typing `help` and a command's name shows the same first line, patterns\n"
        "and rules. The line that says where each command comes from, and the line that says who can\n"
        "use it, are this page's own.",
    ]
    for key, verb, said in _commands(entries):
        this = _this(key, entries)
        summary, rules = _parts(_doc(verb["code"], verb["name"]))
        patterns = [" ".join(this if w == "<this>" else w for w in p.split()) for p in verb["commands"]]
        out.append("## " + ", ".join(f"`{w}`" for w in _words(verb["commands"])))
        out += [summary, said] if summary else [said]
        out.append("```\n" + "\n".join(patterns) + "\n```")
        if who := _who_may(RESTRICTED.get(f"{key}:{verb['name']}")):
            rules.append(who)
        if rules:
            out.append("\n".join(f"- {rule}" for rule in rules))
    return "\n\n".join(out) + "\n"


def _command_anchors(entries: dict[str, dict]) -> dict[tuple[str, str], str]:
    """Map ``(sys_key, verb_name)`` to its generated heading anchor ID in ``commands.md``."""
    commands = [h.id for h in render(commands_page()).headings if h.level == 2]
    verbs = [(key, verb["name"]) for key, verb, _said in _commands(entries)]
    assert len(verbs) == len(commands), "the commands page has a heading for each command"
    return dict(zip(verbs, commands, strict=True))


# One-line descriptions for core objects in objects.md.
WHAT = {
    "sys": "The system object. It names the world's prototypes and places, such as `sys.thing`.",
    "root": "What every object is made from.",
    "thing": "The generic thing, which everything you carry is made from.",
    "room": "The generic room, which every room you dig is made from.",
    "exit": "The generic exit, which every exit is made from.",
    "player": "The generic player, which every player is made from.",
    "start_room": "The first room, where new players start.",
    "nowhere": "Where players wait while they are not connected.",
    "building": "The building commands, a command set everyone has.",
    "programming": "The programming commands, a command set the programmer grant gives.",
    "admin": "The admin commands, a command set the admin grant gives.",
}

# Fallback descriptions for undeclared core properties (declared ones use their own description).
PROPERTIES = {
    "name": "What everyone calls it.",
    "aliases": "Other words for it, which commands take.",
    "description": "What someone sees when they look at it.",
    "kinds": "The prototype for each kind that `@create` makes, such as `container`.",
    "opposites": "The opposite of each direction, such as `south` for `north`. `@dig` names the exit back "
    "with it.",
    "abbreviations": "The short form of each direction, such as `n` for `north`.",
    "declarations": "The properties a builder sets in a form on each object made from it.",
    "gallery": "Whether the gallery offers it as a prototype.",
    "location": "Where it is, which is a room, whoever carries it, or `None` for nowhere.",
    "contents": "What is in it, in order. The world writes it as things move.",
    "key": "Its key, which is an object or a list of them, or `None` for no key. Whoever carries the key "
    "gets past its lock.",
    "exits": "Its exits, which only its `add_exit` and `remove_exit` change.",
    "buildable": "Whether anyone may dig from it.",
    "allowed": "The players it lets in while it is locked.",
    "source": "The room it leads from, which only a room's `add_exit` and `remove_exit` change.",
    "home": "The room `home` takes them to, which only `set_home` changes.",
    "quota_objects": "How many objects they may own, or `None` for the world's default.",
    "quota_schedules": "How many schedules they may have, or `None` for the world's default.",
    "grants": "Their grants, `admin` and `programmer`, which only a wizard's verb changes.",
    "gagged": "The players they gag. Only they can read it.",
    "features": "Their features, whose commands are theirs anywhere.",
    "away_msg": "What they said as they went away, or `''`.",
    "rooms": "The rooms `@go` takes them to by name. Only they can read it.",
    "last_connect_time": "When they last came into the world, in seconds since 1970, or `None`.",
    "last_disconnect_time": "When they last left it, in seconds since 1970, or `None`.",
}


def _declared(entries: dict[str, dict]) -> dict[tuple[str, str], str]:
    """Collect property descriptions from each object's ``declarations`` metadata."""
    out = {}
    for key, entry in entries.items():
        for prop in entry["props"]:
            if prop["name"] == "declarations" and isinstance(prop["value"], dict):
                for name, declared in prop["value"].items():
                    if isinstance(declared, dict) and isinstance(declared.get("description"), str):
                        out[(key, name)] = declared["description"]
    return out


def objects_page() -> str:
    """Generate ``docs/guide/reference/objects.md``."""
    entries = _entries()
    declared = _declared(entries)
    commands_at = _command_anchors(entries)
    out = [
        "# The core's objects",
        "The objects every world starts with, as `sys` names them, with their commands, verbs and\n"
        "properties.",
        "The core is what every world starts with. Its objects are named in `sys`. Their commands, verbs,\n"
        "properties and messages are the core's API, which the guides document. Object numbers are not\n"
        "part of it, because they differ from world to world. So name the core's objects by `sys`.",
        "The core's objects are locked. Nobody changes them, not even a wizard, until a wizard unlocks\n"
        "the core. To change what one does, make an object of yours from it and give that object its\n"
        "own verb. Every room you dig is made from `sys.room`, so a room of yours is already such an\n"
        "object. The packages a world starts with add more objects, which come after the core's here.\n"
        "Their objects are not locked.",
    ]
    for key, entry in entries.items():
        chain = _ancestors(key, entries)
        out.append(f"## `{'sys' if key == 'sys' else 'sys.' + key}`")
        what = WHAT.get(key) or f"The {entry['name']}, from a package that a world starts with."
        parent = entry["parent"]
        out.append(what + (f" It is made from `sys.{parent['sys']}`." if parent else ""))
        verbs = entry["verbs"]
        if with_commands := [v for v in verbs if v["commands"]]:
            links = []
            for v in with_commands:
                label = ", ".join(f"`{w}`" for w in _words(v["commands"]))
                links.append(f"[{label}](/guide/reference/commands#{commands_at[(key, v['name'])]})")
            out.append(f"Its commands: {', '.join(links)}.")
        if others := [v for v in verbs if not v["commands"]]:
            lines = []
            for v in others:
                fn = _function(v["code"], v["name"])
                summary = " ".join(_doc(v["code"], v["name"]).split("\n\n", 1)[0].split())
                head = f"- `{v['name']}({_arguments(fn.args) if fn else ''})`"
                lines.append(head + (f": {summary}" if summary else ""))
            out.append("Its other verbs:\n\n" + "\n".join(lines))
        # List only properties newly defined on this object, excluding inherited overrides.
        above = {p["name"] for a in chain[1:] for p in entries[a]["props"]}
        own = [p for p in entry["props"] if p["name"] not in above]
        if plain := [p for p in own if not p["name"].endswith("_msg")]:
            lines = []
            for p in plain:
                said = next((declared[(a, p["name"])] for a in chain if (a, p["name"]) in declared), None)
                said = said or (declared.get(("thing", p["name"])) if key == "root" else None)
                said = said or PROPERTIES.get(p["name"], "")
                perms = f"`{p['perms']}`" if p["perms"] else "no perms"
                lines.append(f"- `{p['name']}`, {perms}" + (f": {said}" if said else ""))
            out.append("Its properties, each with its perms:\n\n" + "\n".join(lines))
        if messages := [p["name"] for p in own if p["name"].endswith("_msg")]:
            listed = ", ".join(f"`{m}`" for m in messages)
            fields = "[Message fields](/guide/reference/messages) says what each fills in."
            out.append(f"Its messages: {listed}. {fields}")
    return "\n\n".join(out) + "\n"


# -- limits ----------------------------------------------------------------------------------------------


def _tell_cuts() -> tuple[int, int]:
    """Extract line and block truncation limits from the core ``player.tell`` verb source."""
    [tell] = [v for v in _entries()["player"]["verbs"] if v["name"] == "tell"]
    line = re.search(r"line\[:(\d+)\] \+ ' \[cut\]'", tell["code"])
    block = re.search(r"block\[:(\d+)\] \+ ' \[cut\]'", tell["code"])
    assert line and block, "the core's tell cuts no line, or no block"
    return int(line.group(1)), int(block.group(1))


def limits_page() -> str:
    """Generate ``docs/guide/reference/limits.md``."""
    from moot.world import regex
    from moot.world.commands import MAX_MATCHED
    from moot.world.server import Quotas, Sizes

    sizes, quotas = Sizes(), Quotas()
    line, block = _tell_cuts()
    turn = DEFAULT_LIMITS["max_turn_duration_secs"]
    budget = DEFAULT_TASK_BUDGET_SECS
    return f"""\
# Limits

What the world holds every task to, in time, memory and size.

The world holds every task to these limits. A task stopped for time or memory
ends there, and no `except` catches it. You are told which limit stopped it.
Each other limit raises an error that a verb can catch, but `tell` cuts what it
tells instead.

## Time between calls

Code runs for at most {turn:g} seconds between calls into the world, such as
reading a property or telling someone. Past that, the task stops with *turn
time limit exceeded*.

## Time in all

A task computes for at most {budget:g} seconds in all between waits, such as
`suspend` or `ask`. Past that, it stops with *task time budget of {budget:g}s
exceeded*.

## Memory

A verb uses at most {DEFAULT_LIMITS["max_memory"] >> 20} MiB of memory. Past that, the task stops with
*memory limit exceeded*. The verbs of a task that wait on the verbs they
called hold at most {DEFAULT_MAX_PARKED_BYTES >> 20} MiB between them.

## Calls deep

Verbs call each other at most {DEFAULT_MAX_DEPTH} deep. The call past that raises
`RecursionError`.

## A property and an event

A property holds at most {sizes.max_value:,} characters of JSON, and an event's data
{sizes.max_event:,}.

## What is told at once

`notify()` sends at most {sizes.max_notify:,} characters at once. `tell` cuts a line longer
than {line:,} characters, and what it tells at once past {block:,}. It marks each
cut *[cut]*.

## A line you type

A line you type is at most {sizes.max_line:,} characters, and so is a line of code at the console.

## A slot's regular expression

A slot's regular expression is at most {regex.MAX_PATTERN:,} characters, and a line's
expressions match at most {MAX_MATCHED:,} characters in all ([Slot
types](/guide/reference/slot-types#regular-expressions-re)).

## Tasks and schedules

You can have {quotas.max_tasks} tasks waiting, and {quotas.max_schedules} schedules unless your quota says
otherwise. A wizard can have any number of schedules. Schedules run at least
{quotas.min_interval_secs:g} seconds apart, unless a wizard sets them.
"""


# -- CLI and file output ---------------------------------------------------------------------------------

PAGES = {"builtins": builtins_page, "commands": commands_page, "objects": objects_page, "limits": limits_page}


def pages() -> dict[str, str]:
    """Generate all reference pages as a ``{slug: markdown}`` mapping."""
    return {name: make() for name, make in PAGES.items()}


def write(directory: Path = GUIDE_DIR) -> list[str]:
    """Write generated reference pages under ``directory/reference/`` and return updated slugs."""
    changed = []
    for name, text in pages().items():
        path = directory / "reference" / f"{name}.md"
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed.append(name)
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m moot.gateway.reference",
        description="write the guides' generated reference pages, from the code",
    )
    parser.add_argument("--check", action="store_true", help="write nothing: fail if a page is out of date")
    parser.add_argument("--dir", type=Path, default=GUIDE_DIR, help="the guides' directory (docs/guide)")
    args = parser.parse_args(argv)
    if args.check:
        stale = [n for n, t in pages().items() if (args.dir / "reference" / f"{n}.md").read_text() != t]
        for name in stale:
            print(f"docs/guide/reference/{name}.md is out of date: run python -m moot.gateway.reference")
        return 1 if stale else 0
    for name in write(args.dir):
        print(f"wrote docs/guide/reference/{name}.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
