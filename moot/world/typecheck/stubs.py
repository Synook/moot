"""Stub generation and verb-source annotation for Monty/ty type checking."""

from __future__ import annotations

import ast
import functools
import keyword
import re
import warnings
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, overload

from moot.runtime import is_objref
from moot.runtime.prelude import (
    BUILTIN_STUBS,
    GLOBAL_STUBS,
    OBJ_STUB,
)
from moot.world.commands import (
    ANNOTATED,
    short_expression,
)
from moot.world.db import DB

SYS = 0  # system object ID
SHADOWED = "command-shadowed"  # warning code for unreachable command patterns
FRAME_GLOBAL = "frame-global"  # error code for bindings that shadow frame globals
HIDDEN = "builtin-hidden"  # warning code for calls to builtins shadowed by local bindings
# Warning code when an override's person parameter annotation disagrees with the core slot.
OVERRIDE_SLOT = "override-slot"
# Descriptions of non-person slot types used in override-slot warnings.
WORDS = {"str": "words", "int": "a whole number"}
# Descriptions of frame globals used in frame-global diagnostics.
GLOBAL_MEANS = {
    "this": "the object it runs on",
    "player": "the player whose task runs it",
    "caller": "the object that called it",
    "argstr": "the words typed after the command word",
    "verb": "the name it was called by",
}

# Wrapper allowing ty to type-check verb source while Monty skips executing it.
GUARD = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
GUARD_LINES = 2
GUARD_INDENT = 4

# Guarded code only runs an import and a false branch, so type-checking needs minimal time.
CHECK_LIMITS = {"max_feed_duration_secs": 1.0}

OBJ = "Obj"
EVENT = "Event"
# Wrapper parts turning short regex slots Re(r'...') into Annotated[dict, Re(r'...')] for ty.
FULL_EXPRESSION = (f"{ANNOTATED}[dict, ", "]")
ANY = "Any"
OBJ_MEMBERS = frozenset({"id"})  # built-in Obj attributes that object properties/verbs cannot redeclare
HANDLER_PREFIXES = ("on_", "before_")  # event handler prefixes (see moot.world.events)
EVENT_PARAM = "event"

# Obj falls back to Any for unknown attributes; STRICT makes unknown access on concrete stubs an error.
STRICT = [
    "    def __getattr__(self, name: Never) -> Never: ...",
    "    def __setattr__(self, name: Never, value: Any) -> None: ...",
]
# Patterns matching ty's Never-based attribute errors so _from_ty can rewrite them plainly.
_STRICT_READ = re.compile(
    r"Invalid access to attribute `(?P<attr>[^`]+)` on type `(?P<type>[^`]+)`: Expected `Never`"
)
_STRICT_WRITE = re.compile(
    r"Cannot assign object of type `[^`]*` to attribute `(?P<attr>[^`]+)` on type `(?P<type>[^`]+)`: "
    r"Expected `Never`"
)

# Type names permitted when copying verb parameter annotations into generated stubs.
_KNOWN = frozenset("Any Obj Event Person Player str int float bool list dict tuple object".split())
_WARNING = frozenset({"info", "minor"})  # ty gitlab severities mapped to warnings; others are errors
_REWRITE_LINE = re.compile(r"line (\d+): ")


@dataclass(frozen=True)
class Stub:
    """Type-checking stub for a single object's verbs.

    Holds the generated stub text, class names for ``this`` and ``player``, a map from
    stub class names to human-readable object labels (``objects``), and inferred types for
    undeclared properties typed from their current values (``valued``).
    """

    text: str
    this: str
    player: str
    objects: Mapping[str, str] = field(default_factory=dict)
    valued: Mapping[str, frozenset[str]] = field(default_factory=dict)


# -- stub generation ----------------------------------------------------------


def make_stub(db: DB, oid: int) -> Stub:
    """Generate a type-checking ``Stub`` for verbs defined on ``oid``."""
    db.obj(oid)  # validate oid
    proto = _sys_ref(db, "player")  # -- core hook: player prototype (sys.player)
    root = list(db.ancestors(proto if proto is not None else oid))[-1]
    objects: dict[int, int | None] = {}  # object ID -> parent ID for all stubbed classes
    for start in (oid, proto, SYS if db.valid(SYS) else None):
        if start is not None:
            for a in db.ancestors(start):
                objects[a] = db.obj(a)["parent"]
    names = {a: _class_name(db, a) for a in objects}

    members = {a: _members(db, a) for a in objects}
    props = {n for m in members.values() for n, kind, _ in m if kind == "prop"}
    verbs = {n for m in members.values() for n, kind, _ in m if kind == "verb"}
    both = props & verbs
    # Track undeclared properties whose types were inferred from current values so
    # _by_value can explain assignment mismatches.
    declared = {n for a in objects for n in _declared(db, a)}
    valued: dict[str, set[str]] = {}
    for a in objects:
        for name, kind, line in members[a]:
            typed = line.split(": ", 1)[1] if kind == "prop" else ANY
            if typed != ANY and name not in both | declared:
                valued.setdefault(name, set()).add(typed)

    # Put root members on Obj itself; the root subclass only adds STRICT.
    out = ["from typing import Any, Never, NoReturn", OBJ_STUB.strip("\n"), *_body(members[root], both)]
    depth = {a: len(list(db.ancestors(a))) for a in objects}
    for a in sorted(objects, key=lambda a: (depth[a], a)):
        parent = objects[a]
        base = names[parent] if parent in names else OBJ
        body = [] if a == root else _body(members[a], both)
        if parent is None:  # top-level stub class: disallow unknown attributes
            body = STRICT + body
        out += ["", f"class {names[a]}({base}):", *(body or ["    pass"])]
    out += ["", BUILTIN_STUBS.strip("\n"), "", GLOBAL_STUBS.strip("\n")]
    this, player = names[oid], names[proto] if proto is not None else OBJ
    sys_class = names[SYS] if SYS in names else OBJ
    out += [f"this: {this}", f"player: {player}", f"sys: {sys_class}", ""]
    labels = {names[a]: f"{db.name(a)} #{a}" for a in objects}  # human-readable labels for errors
    return Stub("\n".join(out), this, player, labels, {n: frozenset(t) for n, t in valued.items()})


def _sys_ref(db: DB, key: str) -> int | None:
    value = db.get_value(SYS, key) if db.valid(SYS) else None
    return value["__obj__"] if is_objref(value) and db.valid(value["__obj__"]) else None


def _declared(db: DB, oid: int) -> set[str]:
    """Return property names listed in ``oid``'s own ``declarations`` dict."""
    record = db.objects[oid]["props"].get("declarations")  # see moot.world.values.DECLARATIONS
    return set(record["value"]) if record is not None and isinstance(record["value"], dict) else set()


def _class_name(db: DB, oid: int) -> str:
    """Build a valid ASCII CamelCase stub class name for ``oid`` (e.g. ``BrassLamp_12``)."""
    words = re.findall(r"[A-Za-z0-9]+", db.name(oid))
    camel = "".join(w[:1].upper() + w[1:] for w in words)
    if not camel or camel[0].isdigit():
        camel = "Obj" + camel
    return f"{camel}_{oid}"


def _declarable(name: Any) -> bool:
    return (
        isinstance(name, str)
        and name.isidentifier()
        and not keyword.iskeyword(name)
        and not name.startswith("__")
        and name not in OBJ_MEMBERS
    )


def _members(db: DB, oid: int) -> list[tuple[str, str, str]]:
    """Return ``(name, 'prop' | 'verb', stub_line)`` entries defined directly on ``oid``."""
    o = db.obj(oid)
    above = {n for a in db.ancestors(o["parent"]) for n in db.objects[a]["props"]}
    out = []
    for name, prop in o["props"].items():
        if name not in above and _declarable(name):
            out.append((name, "prop", f"{name}: {_value_type(prop)}"))
    for name, record in o["verbs"].items():
        if _declarable(name):
            out.append((name, "verb", _method(name, record["code"], "r" in record["perms"])))
    return out


def _body(members: list[tuple[str, str, str]], both: set[str]) -> list[str]:
    lines = []
    for name, _kind, declaration in members:
        text = f"{name}: Any" if name in both else declaration
        lines += ["    " + line for line in text.split("\n")]
    return lines


def _value_type(prop: dict) -> str:
    if "r" not in prop["perms"]:
        return ANY
    value = prop["value"]
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float, str)):
        return type(value).__name__
    if isinstance(value, list):
        return "list[Any]"
    if isinstance(value, dict):
        if is_objref(value):
            return OBJ
        if len(value) == 1 and "__event__" in value:
            return EVENT
        return "dict[str, Any]"
    return ANY


@functools.lru_cache(maxsize=4096)
def _method(name: str, code: str, readable: bool) -> str:
    """Build a stub method signature for verb ``name``, falling back to ``(*args, **kwargs)``."""
    fn = _entry(code, name) if readable else None
    if fn is None:
        return f"def {name}(self, *args: Any, **kwargs: Any) -> Any: ..."
    a = fn.args
    positional = [*a.posonlyargs, *a.args]
    first_default = len(positional) - len(a.defaults)
    kept = [(arg, i >= first_default, i < len(a.posonlyargs)) for i, arg in enumerate(positional)]
    me = ast.arg(arg="self", annotation=None)
    posonly = [_stub_arg(arg) for arg, _, only in kept if only]
    regular = [_stub_arg(arg) for arg, _, only in kept if not only]
    args = ast.arguments(
        posonlyargs=[me, *posonly] if posonly else [],
        args=regular if posonly else [me, *regular],
        vararg=_stub_arg(a.vararg) if a.vararg else None,
        kwonlyargs=[_stub_arg(arg) for arg in a.kwonlyargs],
        kw_defaults=[None if d is None else ast.Constant(...) for d in a.kw_defaults],
        kwarg=_stub_arg(a.kwarg) if a.kwarg else None,
        defaults=[ast.Constant(...) for _, has_default, _ in kept if has_default],
    )
    stub = ast.FunctionDef(
        name=name,
        args=args,
        body=[ast.Expr(ast.Constant(...))],
        decorator_list=[],
        returns=_safe(fn.returns),
        type_comment=None,
        type_params=[],
    )
    return ast.unparse(ast.fix_missing_locations(stub))


def _stub_arg(arg: ast.arg) -> ast.arg:
    return ast.arg(arg=arg.arg, annotation=_safe(arg.annotation))


def _safe(annotation: ast.expr | None) -> ast.expr:
    """Return ``annotation`` unquoted if it uses only known stub types, else ``Any``."""
    annotation = unquoted(annotation)
    if annotation is not None and _known(annotation):
        return annotation
    return ast.Name(id=ANY, ctx=ast.Load())


@overload
def unquoted(annotation: ast.expr) -> ast.expr: ...


@overload
def unquoted(annotation: None) -> None: ...


def unquoted(annotation: ast.expr | None) -> ast.expr | None:
    """Parse stringified type annotations (e.g. ``'Obj | str'``) recursively into AST expressions.

    Monty never evaluates annotations at runtime, so quoted forward references carry no extra meaning.
    """
    match annotation:
        case ast.Constant(value=str() as text):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    return unquoted(ast.parse(text.strip(), mode="eval").body)
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                return annotation
        case ast.BinOp(left=left, op=ast.BitOr() as op, right=right):
            return ast.BinOp(unquoted(left), op, unquoted(right))
        case ast.Subscript(value=value, slice=index, ctx=ctx):
            return ast.Subscript(unquoted(value), unquoted(index), ctx)
        case ast.Tuple(elts=elts, ctx=ctx):
            return ast.Tuple([unquoted(e) for e in elts], ctx)
    return annotation


def _known(node: ast.expr) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _KNOWN
        case ast.Constant(value=None):
            return True
        case ast.Subscript(value=value, slice=index):
            return _known(value) and _known(index)
        case ast.Tuple(elts=elts):
            return all(_known(e) for e in elts)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _known(left) and _known(right)
    return False


def _parse(source: str) -> ast.Module | None:
    return _parse_or_error(source)[0]


def _parse_or_error(source: str) -> tuple[ast.Module | None, Exception | None]:
    """Parse ``source`` with CPython's AST parser, returning ``(tree, None)`` or ``(None, error)``."""
    try:
        with warnings.catch_warnings():  # ignore SyntaxWarning from invalid escape sequences
            warnings.simplefilter("ignore")
            return ast.parse(source), None
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        return None, e


def _entry(source: str, name: str, tree: ast.Module | None = None) -> ast.FunctionDef | None:
    """Return the last top-level ``def <name>`` AST node in ``source``, or ``None`` if absent."""
    tree = tree if tree is not None else _parse(source)
    if tree is None:
        return None
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    return defs[-1] if defs else None


# -- parameter annotation injection -------------------------------------------


def annotate(
    source: str, fn: ast.FunctionDef, rest_slots: Iterable[str] = ()
) -> tuple[str, dict[int, list[tuple[int, int]]]]:
    """Inject inferred parameter annotations into ``fn`` in ``source`` and return ``(annotated, insertions)``.

    Wraps short regex slot annotations ``Re(r'...')`` as ``Annotated[dict, Re(r'...')]`` so ty
    accepts them while still checking arguments to ``Re`` in place.

    ``insertions`` maps 1-based line numbers to ordered ``(col, length)`` pairs (0-based code-point
    offsets in the original line) so diagnostic positions can be mapped back.
    """
    edits = []
    for p, kind in _unannotated(fn, rest_slots):
        if kind is None:  # expand Re(r'...') to Annotated[dict, Re(r'...')] for ty
            call = short_expression(p.annotation)
            if call is not None:
                edits.append((call.lineno, call.col_offset, FULL_EXPRESSION[0]))
                edits.append((call.end_lineno, call.end_col_offset, FULL_EXPRESSION[1]))
            continue
        edits.append((p.lineno, p.end_col_offset, f": {kind}"))
    lines = source.split("\n")
    inserted: dict[int, list[tuple[int, int]]] = {}
    for row, col, text in sorted(edits, reverse=True):  # apply right-to-left using UTF-8 byte offsets
        line = lines[row - 1].encode()
        lines[row - 1] = (line[:col] + text.encode() + line[col:]).decode()
        inserted.setdefault(row, []).insert(0, (len(line[:col].decode()), len(text)))
    return "\n".join(lines), inserted


def _unannotated(fn: ast.FunctionDef, rest_slots: Iterable[str] = ()) -> list[tuple[ast.arg, str | None]]:
    """Return ``(arg, type_str | None)`` edits for ``fn``'s parameters.

    Yields ``None`` for ``Re(...)`` annotations that need ``Annotated`` wrapping, and infers
    ``Event``, ``str`` (for rest slots), ``Obj | None`` (default ``None``), or ``Obj`` for
    unannotated parameters.
    """
    a = fn.args
    positional = [*a.posonlyargs, *a.args]
    with_defaults = positional[len(positional) - len(a.defaults) :]
    defaults = dict(zip([p.arg for p in with_defaults], a.defaults, strict=True))
    defaults.update((p.arg, d) for p, d in zip(a.kwonlyargs, a.kw_defaults, strict=True) if d is not None)
    rest = set(rest_slots)
    handler = fn.name.startswith(HANDLER_PREFIXES)
    out: list[tuple[ast.arg, str | None]] = []
    for i, p in enumerate([*positional, *a.kwonlyargs]):
        if short_expression(p.annotation) is not None:
            out.append((p, None))
            continue
        if p.annotation is not None:
            continue
        if p.arg == EVENT_PARAM:
            kind = EVENT
        elif handler and i == 0 and positional:
            continue
        elif p.arg in rest:
            kind = "str"
        elif p.arg in defaults:
            default = defaults[p.arg]
            if not (isinstance(default, ast.Constant) and default.value is None):
                continue
            kind = f"{OBJ} | None"
        else:
            kind = OBJ
        out.append((p, kind))
    return out


def plain(source: str) -> str:
    """Normalize line endings to ``\\n`` and replace form feeds with spaces while preserving offsets.

    Prevents lone ``\\r`` line breaks or ``\\f`` indentation resets from breaking out of ``guarded()``.
    """
    return source.replace("\r\n", "\n").replace("\r", "\n").replace("\f", " ")


def guarded(source: str) -> str:
    """Normalize ``source`` with ``plain()`` and indent it under ``if TYPE_CHECKING:`` so Monty skips it."""
    return GUARD + "".join(" " * GUARD_INDENT + line + "\n" for line in plain(source).split("\n"))


def _contained(code: str) -> bool:
    """Return whether guarded ``code`` parses strictly as the ``TYPE_CHECKING`` import and ``if`` block."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            body = ast.parse(code).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True
    return len(body) == 2 and isinstance(body[0], ast.ImportFrom) and isinstance(body[1], ast.If)


@dataclass(frozen=True)
class _Names:
    """Collected name bindings and direct function call names from a single AST walk."""

    bound: list[tuple[ast.AST, str]]
    called: set[str]


def _diagnostic(where: dict, message: str, code: str, severity: str = "error") -> dict:
    return {**where, "message": message, "severity": severity, "code": code}
