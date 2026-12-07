"""Verb type-checking driver, ty diagnostic translation, and custom static checks."""

from __future__ import annotations

import ast
import json
import re
import warnings
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from pydantic_monty import (
    MontyCrashedError,
    MontyError,
    MontyRuntimeError,
    MontySyntaxError,
    MontyTypingError,
)

from moot.runtime.prelude import (
    FRAME_GLOBALS,
    OBJECT_BUILTINS,
    number_hint,
    numbered_comments,
)
from moot.runtime.rewriter import rewrite_with_map
from moot.world.commands import (
    TAKES,
    parse_pattern,
    person_takes,
    slot_annotation,
    slot_problems,
)
from moot.world.typecheck.shadowing import (
    _explained,
    _hidden,
    _span,
)
from moot.world.typecheck.stubs import (
    _REWRITE_LINE,
    _STRICT_READ,
    _STRICT_WRITE,
    _WARNING,
    CHECK_LIMITS,
    FRAME_GLOBAL,
    GLOBAL_MEANS,
    GUARD_INDENT,
    GUARD_LINES,
    OBJ,
    OVERRIDE_SLOT,
    SHADOWED,
    WORDS,
    Stub,
    _contained,
    _diagnostic,
    _entry,
    _Names,
    _parse_or_error,
    _unannotated,
    annotate,
    guarded,
    plain,
)

# -- checking -------------------------------------------------------------------


class _Positions:
    """Maps a position in the guarded, annotated source back to the source as written."""

    def __init__(self, source: str, inserted: dict[int, list[tuple[int, int]]]):
        self.lines = source.split("\n")
        self.inserted = inserted

    def __call__(self, row: int, col: int) -> tuple[int, int]:
        """Map a 1-based ``(row, col)`` in the guarded source back to 1-based ``(line, col)`` in source."""
        line = row - GUARD_LINES
        if line < 1:
            return 1, 1
        if line > len(self.lines):
            line = len(self.lines)
            return line, len(self.lines[-1]) + 1
        at = max(0, col - 1 - GUARD_INDENT)
        shift = 0
        for start, length in self.inserted.get(line, ()):
            if at < start + shift:
                break
            if at < start + shift + length:  # clamp positions inside injected annotations to insertion point
                at = start + shift
                break
            shift += length
        text = self.lines[line - 1]
        return line, min(len(text), at - shift) + 1

    def whole_line(self, line: int) -> dict:
        line = min(max(line, 1), len(self.lines))
        end = len(self.lines[line - 1]) + 1
        return {"line": line, "col": 1, "end_line": line, "end_col": max(end, 1)}


def check(
    pool: Any,
    stub: Stub,
    source: str,
    verb: str,
    commands: Iterable[str] = (),
    *,
    limits: dict | None = None,
    rewrite: Callable[[str], Any] = rewrite_with_map,
    inherited: str | None = None,
    shadowed: Iterable[tuple[str, str]] = (),
    slotted: str | None = None,
) -> list[dict]:
    """Type-check and statically validate ``source`` as verb ``verb`` with ``commands`` using ``stub``.

    Returns diagnostics sorted by position (``[]`` when clean) without executing any player code.
    ``pool`` must be a dedicated check-only Monty pool (``Runtime.check_pool``). Optional
    ``inherited``, ``shadowed``, and ``slotted`` supply inherited command context, unreachable
    pattern warnings, and core ``person`` slot expectations.
    """
    source = plain(source)
    positions = _Positions(source, {})
    tree, parse_error = _parse_or_error(source)
    found: list[dict] = []
    rest_slots: list[str] = []
    for text in commands:
        try:
            rest_slots += [s.name for s in parse_pattern(text).slots if s.rest]
        except ValueError:
            pass  # invalid patterns are rejected when the verb is saved
    fn = _entry(source, verb, tree) if tree is not None else None
    code = source
    objects: list[str] = []  # unannotated parameters defaulted to Obj by annotate()
    if fn is not None:
        code, inserted = annotate(source, fn, rest_slots)
        positions = _Positions(source, inserted)
        objects = [p.arg for p, kind in _unannotated(fn, rest_slots) if kind == OBJ]
    if tree is not None and not tree.body:
        code += "\npass"  # keep the TYPE_CHECKING block syntactically valid for empty source

    by_ty = _ty(pool, stub, code, positions, limits)
    names = _named(tree) if tree is not None else _Names([], set())
    hidden = _hidden(source, tree, names, verb) if tree is not None else []
    # Merge shadowed-builtin warnings into ty errors and enrich remaining ty diagnostics with hints.
    typed, hidden = _explained(
        by_ty, hidden, lambda d: _as_words(_by_value(_builtin(d, source), stub.valued), source, objects)
    )
    found += typed + hidden
    if parse_error is not None and not any(d["code"] == "invalid-syntax" for d in typed):
        found.append(_syntax(parse_error, positions))  # catches errors hidden by guard indentation
    if parse_error is not None:
        found += _numbered(source)  # warn when #N object numbers start comments (e.g. look(#23))
    if tree is not None:
        found += _rewritable(source, positions, rewrite)
        found += _globals(source, names, fn)
    if tree is not None and fn is None:
        found.append(
            _diagnostic(
                positions.whole_line(1),
                f"The source defines no function {verb}(), which the verb runs: def {verb}():",
                "missing-entry",
            )
        )
    if fn is not None:
        for pattern, message in slot_problems(source, verb, commands):
            where = positions.whole_line(fn.lineno)
            if inherited is None:
                said = f"The command {pattern!r} cannot run: {message}."
            else:  # inherited commands must still match this override's parameters
                said = f"The command {pattern!r} of {inherited} cannot run here: {message}."
            found.append(_diagnostic(where, said, "command-slot"))
        for pattern, why in shadowed:
            where = positions.whole_line(fn.lineno)
            found.append(
                _diagnostic(where, f"The command {pattern!r} never runs: {why}", SHADOWED, "warning")
            )
        if slotted is not None:
            found += _person_slot(source, fn, verb, slotted)
    # Deduplicate diagnostics by (span, code), e.g. augmented assignment triggering both read and write.
    unique: dict[tuple, dict] = {}
    for d in found:
        unique.setdefault((d["line"], d["col"], d["end_line"], d["end_col"], d["code"]), d)
    return sorted(unique.values(), key=lambda d: (d["line"], d["col"]))


def _person_slot(source: str, fn: ast.FunctionDef, verb: str, kind: str) -> list[dict]:
    """Warn if an override's ``person`` annotation disagrees with core slot ``kind`` (Person/Player)."""
    annotated = slot_annotation(source, verb, "person")
    found = next((a for a in [*fn.args.args, *fn.args.kwonlyargs] if a.arg == "person"), None)
    if annotated is None or annotated == kind or found is None:
        return []
    line, col, end_line, end_col = _span(source.split("\n"), found)
    where = {"line": line, "col": col, "end_line": end_line, "end_col": end_col}
    message = _person_message(verb, kind, annotated, _defaults(fn, found))
    return [_diagnostic(where, message, OVERRIDE_SLOT, "warning")]


def _defaults(fn: ast.FunctionDef, arg: ast.arg) -> bool:
    """Return whether parameter ``arg`` of ``fn`` has a default value."""
    args = fn.args
    if arg in args.kwonlyargs:
        return args.kw_defaults[args.kwonlyargs.index(arg)] is not None
    positional = [*args.posonlyargs, *args.args]
    return positional.index(arg) >= len(positional) - len(args.defaults)


def _person_message(verb: str, kind: str, annotated: str, defaults: bool) -> str:
    """Format an ``override-slot`` warning comparing ``person``'s annotation to the core slot ``kind``."""
    takes = person_takes(annotated)
    if not annotated:
        said = f"`person` has no annotation, so it takes {TAKES[OBJ]}."
    elif takes is not None or annotated in WORDS:
        said = f"`person` is annotated `{annotated}`, so it takes {TAKES.get(annotated) or WORDS[annotated]}."
    else:
        said = f"`person` is annotated `{annotated}`."
    write = f"{kind} | None" if defaults else kind
    return f"{said} The core's `{verb}` takes {TAKES[kind]}. Write `person: {write}`."


def _ty(pool: Any, stub: Stub, code: str, positions: _Positions, limits: dict | None) -> list[dict]:
    """Run ty and Monty's parser on guarded ``code`` without executing it; return editor diagnostics."""
    code = guarded(code)
    if not _contained(code):  # defense-in-depth: refuse if anything could escape TYPE_CHECKING
        message = "The source cannot be checked: a line of it would not stay inside the check."
        return [_diagnostic(positions.whole_line(1), message, "invalid-syntax")]
    limits = {**(limits or {}), **CHECK_LIMITS}
    try:
        with pool.checkout(
            type_check=True, type_check_stubs=stub.text, type_check_format="gitlab", limits=limits
        ) as session:
            session.feed_run(code)
    except MontyTypingError as e:
        return [_from_ty(d, positions, stub.objects) for d in json.loads(e.display())]
    except (MontyRuntimeError, MontySyntaxError) as e:
        return [_from_monty(e, positions)]
    except (TimeoutError, MontyCrashedError, MontyError) as e:
        message = f"The source could not be type-checked this time: {e}"
        return [_diagnostic(positions.whole_line(1), message, "checker-unavailable", "warning")]
    return []


def _from_ty(raw: dict, positions: _Positions, objects: Mapping[str, str] | None = None) -> dict:
    """Convert a raw ty gitlab diagnostic into editor coordinates with plain object labels and messages."""
    code = raw.get("check_name", "")
    message = raw.get("description", "").removeprefix(f"{code}: ")
    if found := _STRICT_READ.match(message):
        code = "unresolved-attribute"
        message = f"There is no property or verb `{found['attr']}` on {_plainly(found['type'], objects)}."
    elif found := _STRICT_WRITE.match(message):
        code = "unresolved-attribute"
        message = f"There is no property `{found['attr']}` on {_plainly(found['type'], objects)}."
    else:
        message = _STUB_CLASS.sub(lambda m: _plainly(m[0], objects), message)
    where = raw["location"]["positions"]
    line, col = positions(where["begin"]["line"], where["begin"]["column"])
    end_line, end_col = positions(where["end"]["line"], where["end"]["column"])
    severity = "warning" if raw.get("severity") in _WARNING else "error"
    return {
        "line": line,
        "col": col,
        "end_line": end_line,
        "end_col": end_col,
        "message": message,
        "severity": severity,
        "code": code,
    }


# Matches generated stub class names like BrassLamp_12 (see stubs._class_name).
_STUB_CLASS = re.compile(r"\b[A-Za-z][A-Za-z0-9]*_\d+\b")
# Matches unresolved-member errors that may have meant a 1-arg builtin (e.g. owner(x)).
_NO_MEMBER = re.compile(r"There is no property or verb `(?P<attr>\w+)` on ")
# Builtins taking one object argument (e.g. owner, parent, children, valid).
ONE_OBJECT = frozenset(name for name, needs in OBJECT_BUILTINS.items() if needs == 1)


def _plainly(name: str, objects: Mapping[str, str] | None) -> str:
    """Replace stub class name ``name`` with its human-readable object label, or keep ``name``."""
    return (objects or {}).get(name, name)


def _builtin(diagnostic: dict, source: str) -> dict:
    """Add a call hint (e.g. ``owner(this)``) when an unresolved attribute matches a 1-arg builtin."""
    found = _NO_MEMBER.match(diagnostic["message"])
    if found is None or found["attr"] not in ONE_OBJECT or diagnostic["line"] != diagnostic["end_line"]:
        return diagnostic
    lines = source.split("\n")
    if not 0 < diagnostic["line"] <= len(lines):
        return diagnostic
    text = lines[diagnostic["line"] - 1][diagnostic["col"] - 1 : diagnostic["end_col"] - 1]
    name = found["attr"]
    receiver = text[: -len(name)].rstrip().removesuffix(".").strip() if text.endswith(name) else ""
    if not receiver:
        return diagnostic
    return {**diagnostic, "message": f"{diagnostic['message']} Write {name}({receiver}) instead."}


# Matches ty assignment type-mismatch errors and maps type names to plain descriptions and sample values.
_ASSIGNED = re.compile(
    r"Object of type `(?P<new>.+)` is not assignable to attribute `(?P<attr>\w+)` of type `(?P<old>[^`]+)`$"
)
_PLAIN_TYPES = {
    "str": ("text", "a str", '""'),
    "int": ("a whole number", "an int", "0"),
    "float": ("a number", "a float", "0.5"),
    "bool": ("true or false", "a bool", "false"),
    "list": ("a list", "a list", "[]"),
    "dict": ("a dict", "a dict", "{}"),
    "Obj": ("an object", "an Obj", "an object"),
    "None": ("nothing", "None", "null"),
}


def _kind(typed: str) -> str | None:
    """Normalize a ty type string (literals or stub labels) to a ``_PLAIN_TYPES`` key, or ``None``."""
    literal = re.fullmatch(r"Literal\[(.+)\]", typed)
    if literal is not None:
        value = literal[1]
        if value in ("True", "False"):
            return "bool"
        if value[:1] in "\"'":
            return "str"
        return "int" if re.fullmatch(r"-?\d+", value) else None
    base = typed.split("[", 1)[0]
    if base in _PLAIN_TYPES:
        return base
    if base == "LiteralString":
        return "str"
    return "Obj" if re.fullmatch(r".+ #\d+", typed) else None


def _by_value(diagnostic: dict, valued: Mapping[str, frozenset[str]]) -> dict:
    """Explain assignment mismatches on undeclared properties typed from their current value."""
    found = _ASSIGNED.match(diagnostic["message"])
    if found is None or found["old"] not in valued.get(found["attr"], ()):
        return diagnostic
    old, new = _kind(found["old"]), _kind(found["new"])
    if old is None or new is None or old == new:
        return diagnostic
    holds, read_as, _ = _PLAIN_TYPES[old]
    keep, _, value = _PLAIN_TYPES[new]
    said = (
        f"{found['attr']} holds {holds} now, so the check reads it as {read_as}. "
        f"To keep {keep} in it, set its value to {value} in the objects pane."
    )
    return {**diagnostic, "message": f"{diagnostic['message'].rstrip('.')}. {said}"}


def _as_words(diagnostic: dict, source: str, objects: list[str]) -> dict:
    """Add a ``str`` or ``int`` hint when an unannotated parameter defaulted to ``Obj`` fails checking."""
    message = diagnostic["message"]
    if diagnostic["severity"] != "error" or f"`{OBJ}`" not in message or not objects:
        return diagnostic
    lines = source.split("\n")
    first, last = diagnostic["line"] - 1, diagnostic["end_line"] - 1
    if not 0 <= first <= last < len(lines):
        return diagnostic
    span = lines[first : last + 1]
    span[-1] = span[-1][: diagnostic["end_col"] - 1]
    span[0] = span[0][diagnostic["col"] - 1 :]
    text = "\n".join(span)
    name = next((n for n in objects if re.search(rf"(?<![\w.]){re.escape(n)}(?!\w)", text)), None)
    if name is None:
        return diagnostic
    number = re.search(r"Literal\[-?\d|`(int|float)`", message) is not None  # numeric mismatch suggests int
    want = f"For a number, write `{name}: int`." if number else f"For words, write `{name}: str`."
    hint = f"`{name}` has no annotation, so it is an `{OBJ}`. {want}"
    return {**diagnostic, "message": f"{message.rstrip('.')}. {hint}"}


def _from_monty(e: MontyError, positions: _Positions) -> dict:
    """Translate a Monty syntax/runtime error raised for constructs ty accepts (e.g. ``yield``)."""
    exc = e.exception()
    message = f"{type(exc).__name__}: {exc}"
    tb_fn = getattr(e, "traceback", None)
    frames = [f for f in (tb_fn() if tb_fn is not None else ()) if f.line > GUARD_LINES]
    if not frames:
        return _diagnostic(positions.whole_line(1), message, "unsupported-syntax")
    f = frames[-1]
    line, col = positions(f.line, f.column)
    end_line, end_col = positions(f.end_line, f.end_column)
    where = {"line": line, "col": col, "end_line": end_line, "end_col": end_col}
    return _diagnostic(where, message, "unsupported-syntax")


def _syntax(error: Exception, positions: _Positions) -> dict:
    """Convert a CPython parse error into an editor diagnostic."""
    if not isinstance(error, SyntaxError):  # e.g. null byte or RecursionError
        return _diagnostic(positions.whole_line(1), f"{type(error).__name__}: {error}", "invalid-syntax")
    where = positions.whole_line(error.lineno or 1)
    if error.offset:
        where["col"] = min(where["end_col"], error.offset)  # SyntaxError.offset is 1-based code points
    return _diagnostic(where, f"{type(error).__name__}: {error.msg}", "invalid-syntax")


def _numbered(source: str) -> list[dict]:
    """Emit warnings for comments starting with ``#N`` in unparseable source, suggesting ``Obj(N)``."""
    return [
        _diagnostic(
            {"line": line, "col": col + 1, "end_line": line, "end_col": col + 1 + len(text)},
            number_hint(text),
            "object-number",
            "warning",
        )
        for line, col, text in numbered_comments(source)
    ]


_DEFINES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_CAPTURES = (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)


def _named(tree: ast.Module) -> _Names:
    """Collect all name-binding AST nodes and direct function-call names in ``tree``."""
    bound: list[tuple[ast.AST, str]] = []
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if not isinstance(node.ctx, ast.Load):
                bound.append((node, node.id))
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called.add(node.func.id)
        elif isinstance(node, ast.arg):
            bound.append((node, node.arg))
        elif isinstance(node, _DEFINES):
            bound.append((node, node.name))
        elif isinstance(node, ast.alias):
            bound.append((node, node.asname or node.name.split(".")[0]))
        elif isinstance(node, _CAPTURES):
            if node.name:
                bound.append((node, node.name))
        elif isinstance(node, ast.MatchMapping):
            if node.rest:
                bound.append((node, node.rest))
    return _Names(bound, called)


def _globals(source: str, names: _Names, fn: ast.FunctionDef | None) -> list[dict]:
    """Report errors wherever ``source`` binds a frame global (``FRAME_GLOBALS``).

    Frame globals are injected before the verb executes, so binding one locally would shadow
    it or cause ``UnboundLocalError``. Allows the verb function itself to share a name with a
    frame global, and allows helper functions to take parameters with those names.
    """
    lines = source.split("\n")
    found: list[tuple[int, int, str, bool]] = []  # (line, col, name, is_parameter)

    def at(node: ast.AST, name: str, parameter: bool = False) -> None:
        line = getattr(node, "lineno", 1)
        text = lines[line - 1] if 0 < line <= len(lines) else ""
        col = len(text.encode()[: getattr(node, "col_offset", 0)].decode(errors="ignore"))
        if not isinstance(node, (ast.Name, ast.arg)):  # locate identifier after keyword (e.g. def/as)
            named = re.compile(rf"(?<![\w.]){re.escape(name)}(?!\w)").search(text, col)
            col = named.start() if named else col
        found.append((line, col, name, parameter))

    for node, name in names.bound:
        if name in FRAME_GLOBALS and node is not fn and not isinstance(node, ast.arg):
            at(node, name)
    if fn is not None:
        a = fn.args
        for p in [*a.posonlyargs, *a.args, *a.kwonlyargs, *(p for p in (a.vararg, a.kwarg) if p is not None)]:
            if p.arg in FRAME_GLOBALS:
                at(p, p.arg, parameter=True)
    out = []
    for line, col, name, parameter in sorted(set(found)):
        where = {"line": line, "col": col + 1, "end_line": line, "end_col": col + 1 + len(name)}
        todo = "Remove the parameter." if parameter else "Use another name here."
        message = f"Every verb has `{name}` already, {GLOBAL_MEANS[name]}. {todo}"
        out.append(_diagnostic(where, message, FRAME_GLOBAL))
    return out


def _rewritable(source: str, positions: _Positions, rewrite: Callable[[str], Any]) -> list[dict]:
    """Run the runtime AST rewriter on ``source`` and report any unsupported syntax diagnostics."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            rewrite(source)
    except SyntaxError as e:  # defensive fallback if a custom rewriter raises SyntaxError
        return [_syntax(e, positions)]
    except NotImplementedError as e:
        found = _REWRITE_LINE.match(str(e))
        line = int(found.group(1)) if found else 1
        message = str(e)[found.end() :] if found else str(e)
        return [_diagnostic(positions.whole_line(line), message[:1].upper() + message[1:] + ".", "rewriter")]
    except RecursionError:
        return [_diagnostic(positions.whole_line(1), "The source is nested too deeply to run.", "rewriter")]
    return []
