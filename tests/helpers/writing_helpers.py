"""Shared player-facing copy rules and source extractors for writing, guide, reference, and inbox tests."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from conftest import REPO_ROOT as ROOT

from moot.bundled import BUNDLED
from moot.core.world import bundled_package, core_package

GAP = "…"  # Placeholder for interpolated values (names, numbers, object refs).
BANNED = (" say,", ", say", "whatever", "of its own")  # Phrases disallowed by docs/writing.md.
LONGEST = 160  # Max characters per player-facing message line.
FIRST_LINE = 60  # Max characters for a command docstring's first line (strictly less than).
WIDEST = 100  # Max line width for verb comments and docstrings, including indentation.
MODULE = re.compile(r"\bmoot\.\w")  # Python module reference (e.g. moot.world.commands).

# Non-prose tokens stripped before punctuation checks: JSON/brace blocks, quoted commands or code, URLs.
CODE = re.compile(r"\{[^{}]*\}|\"[^\"]*\"|'[^'\s]*'|\w+://\S+")


def _prose_only(text: str) -> str:
    while CODE.search(text):
        text = CODE.sub(" ", text)
    return text


def problems(text: str) -> list[str]:
    """Return style-rule violations in ``text``, checked line by line."""
    found = []
    for line in text.split("\n"):
        prose = _prose_only(line)
        if ";" in prose:
            found.append("a semicolon")
        if prose.count(":") > 1:
            found.append("more than one colon")
        if len(line) > LONGEST:
            found.append(f"{len(line)} characters, over {LONGEST}")
        lowered = line.lower()
        found += [repr(phrase.strip(" ,")) for phrase in BANNED if phrase in lowered]
    return found


# Explicit allowlist for strings that intentionally trigger a mechanical rule, with rationale.
ALLOWED: dict[str, str] = {
    'You say, "…"': 'say echoes the line as LambdaMOO does, You say, "hello", whose comma is no filler.',
}


def refused(found: Iterator[tuple[str, str]]) -> list[str]:
    """Return formatted style violations for items in ``found`` not exempted by ``ALLOWED``."""
    return [
        f"{where}: {text!r}: {', '.join(problems(text))}"
        for where, text in found
        if problems(text) and text not in ALLOWED
    ]


# -- Extracting strings from AST ----------------------------------------------------------------


def text_of(node: ast.AST) -> str | None:
    """Reconstruct a string expression from ``node``, replacing dynamic parts with ``GAP``."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else GAP for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = text_of(node.left), text_of(node.right)
        if left is None and right is None:
            return None
        return (GAP if left is None else left) + (GAP if right is None else right)
    if _text_parts(node) is not None:  # Tagged Text dict: join literal parts, replace dynamic items with GAP.
        words = [text_of(part) for part in _text_parts(node) or []]
        return "".join(GAP if said is None else said for said in words) if any(words) else None
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
        and isinstance(node.func.value, ast.Constant)
    ):
        return text_of(node.func.value)
    return None


def _text_parts(node: ast.AST | None) -> list[ast.AST | None] | None:
    """Return element AST nodes from a tagged ``{'__text__': [...]}`` dict, or ``None`` otherwise."""
    if not (
        isinstance(node, ast.Dict)
        and len(node.keys) == 1
        and isinstance(node.keys[0], ast.Constant)
        and node.keys[0].value == "__text__"
    ):
        return None

    def listed(value: ast.AST) -> list[ast.AST | None]:
        if isinstance(value, ast.List):
            return list(value.elts)
        if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
            return listed(value.left) + listed(value.right)
        return [None]

    return listed(node.values[0])


def _pieces(node: ast.AST) -> list[ast.AST]:
    """Return dynamic sub-expressions inside a string expression so their inner strings are checked too."""
    if isinstance(node, ast.BinOp):
        sides = (node.left, node.right)
        return [s for s in sides if text_of(s) is None] + [
            p for s in sides if text_of(s) is not None for p in _pieces(s)
        ]
    if isinstance(node, ast.JoinedStr):
        return [part.value for part in node.values if isinstance(part, ast.FormattedValue)]
    if isinstance(node, ast.Call):
        return [*node.args, *(k.value for k in node.keywords)]
    return []


def _docstrings(tree: ast.AST) -> set[int]:
    """Return AST node IDs of docstrings in ``tree`` so they can be skipped as non-messages."""
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                out.add(id(first.value))
    return out


def string_nodes(tree: ast.AST) -> Iterator[tuple[ast.AST, str]]:
    """Yield ``(node, text)`` for every non-docstring string expression in ``tree``."""
    skip = _docstrings(tree)

    def walk(node: ast.AST) -> Iterator[tuple[ast.AST, str]]:
        text = None if id(node) in skip else text_of(node)
        if text is not None:
            yield node, text
        for part in _pieces(node) if text is not None else ast.iter_child_nodes(node):
            yield from walk(part)

    yield from walk(tree)


def _prose(text: str) -> bool:
    """Return whether ``text`` contains at least two words."""
    return len(re.findall(r"[A-Za-z']{2,}", re.sub(r"\{[^}]*\}", " ", text))) >= 2


def _sentence(text: str) -> bool:
    """Return whether ``text`` looks like a sentence (capital/placeholder start, terminal punctuation)."""
    text = text.strip()
    return _prose(text) and (text[:1].isupper() or text[:1] in (GAP, "#")) and text[-1:] in ".?!"


# -- Server and core message extractors ---------------------------------------------------------

# Functions/exceptions in gateway and world modules whose argument at the given index is player-facing.
MESSAGES = {
    "Refusal": 1,
    "close_sessions": 1,
    "notify_raw": 1,
    "disconnect": 1,
    "close": 0,
    **{
        name: 0
        for name in (
            "fail",
            "PermissionDenied",
            "CoreLocked",
            "InvalidValue",
            "ValueError",
            "PermissionError",
            "InvalidObject",
            "QuotaExceeded",
            "InUse",
            "TaskNotFound",
            "AlreadyDefined",
            "Vetoed",
            "PlayerNameError",
            "PlayerNameTaken",
            "AccountError",
            "LoginTaken",
        )
    },
}


def _called(node: ast.Call) -> str:
    func = node.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def messages_in(path: Path) -> Iterator[tuple[int, str]]:
    """Yield ``(lineno, text)`` for player-facing messages in a gateway or world Python module."""
    tree = ast.parse(path.read_text())
    given = set()  # Error and refusal message arguments.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _called(node) in MESSAGES:
            at = MESSAGES[_called(node)]
            if len(node.args) > at:
                given.add(id(node.args[at]))
    verbs = set()  # Inline verb source constants whose inner strings are parsed separately.
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            source = node.value.value
            if isinstance(source, str) and source.lstrip().startswith("def "):
                verbs.add(id(node.value))
                for _, text in string_nodes(ast.parse(source)):
                    if _prose(text):
                        yield node.lineno, text
    for node, text in string_nodes(tree):
        if id(node) not in verbs and (_sentence(text) or (id(node) in given and _prose(text))):
            yield node.lineno, text


def server_strings() -> Iterator[tuple[str, str]]:
    """Yield ``(path:line, text)`` for all player-facing messages in gateway, world, and core Python."""
    paths = [
        *sorted((ROOT / "moot" / "gateway").rglob("*.py")),
        *sorted((ROOT / "moot" / "world").rglob("*.py")),
        ROOT / "moot" / "core" / "world.py",
        ROOT / "moot" / "core" / "upgrade.py",  # Upgrade refusal messages for older worlds/overrides.
    ]
    for path in paths:
        for line, text in messages_in(path):
            yield f"{path.relative_to(ROOT)}:{line}", text


def entries() -> Iterator[dict]:
    """Yield every object definition across the core and all bundled packages."""
    for package in (core_package(), *(bundled_package(p) for p in BUNDLED)):
        yield from package["objects"]


def core_strings() -> Iterator[tuple[str, str]]:
    """Yield ``(location, text)`` for player-facing strings in core and bundled verbs/properties."""
    for entry in entries():
        key = entry["sys"]
        for verb in entry["verbs"]:
            for _, text in string_nodes(ast.parse(verb["code"])):
                if _prose(text):
                    yield f"{key}:{verb['name']}", text
        for prop in entry["props"]:
            name, value = prop["name"], prop["value"]
            if (name.endswith("_msg") or name == "description") and isinstance(value, str):
                yield f"{key}.{name}", value
            elif name == "declarations" and isinstance(value, dict):
                for declared, declaration in value.items():
                    yield f"{key}.declarations.{declared}", declaration["description"]
