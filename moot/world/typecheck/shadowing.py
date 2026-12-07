"""Detection of local bindings that shadow prelude or Python builtins in verb source."""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass

from moot.runtime.prelude import (
    BUILTIN_STUBS,
    PRELUDE,
)
from moot.world.typecheck.stubs import (
    HIDDEN,
    _diagnostic,
    _Names,
)

# -- builtin shadowing detection ------------------------------------------------------------------------

# Callable Python builtins provided by Monty 1.7.0 and known to ty (excluding constants like
# None/Ellipsis/NotImplemented). Verified by test_hidden_builtins.py.
PYTHON_BUILTINS = frozenset(
    """
    ArithmeticError AssertionError AttributeError BaseException Exception FileExistsError
    FileNotFoundError ImportError IndexError IsADirectoryError KeyError KeyboardInterrupt LookupError
    MemoryError ModuleNotFoundError NameError NotADirectoryError NotImplementedError OSError
    OverflowError PermissionError RecursionError RuntimeError StopIteration SyntaxError SystemExit
    TimeoutError TypeError UnboundLocalError UnicodeDecodeError ValueError ZeroDivisionError abs all
    any bin bool bytes chr complex dict divmod enumerate eval exec filter float format frozenset
    getattr hasattr hash hex id int isinstance iter len list locals map max min next object oct open
    ord pow print property range repr reversed round set setattr slice sorted str sum tuple type zip
    """.split()
)


def _prelude_builtins() -> frozenset[str]:
    """Return callable prelude builtins declared in ``BUILTIN_STUBS`` and defined in ``PRELUDE``/Monty.

    Excludes type-only helpers such as ``Re``.
    """
    defined: set[str] = set()
    for node in ast.parse(PRELUDE).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            defined |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    stubs = ast.parse(BUILTIN_STUBS).body
    declared = {n.name for n in stubs if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    return frozenset(declared & (defined | PYTHON_BUILTINS))


# All builtin names that a local or module binding in verb source can shadow.
BUILTIN_NAMES = _prelude_builtins() | PYTHON_BUILTINS

# Binding-kind labels used in builtin-shadowing warnings.
PARAMETER, LOCAL, LOOP, GLOBAL = "parameter", "local", "loop variable", "global"
FUNCTION, CLASS, IMPORT, VERB = "function", "class", "import", "verb"

# ty diagnostic codes on calls that can be explained by a shadowed builtin, grouped by
# whether ty highlights the full call or a single argument.
_WHOLE_CALL = frozenset({"call-non-callable", "missing-argument", "no-matching-overload"})
_ONE_ARGUMENT = frozenset(
    {
        "invalid-argument-type",
        "too-many-positional-arguments",
        "unknown-argument",
        "parameter-already-assigned",
    }
)

_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)


class _Scope:
    """Lexical Python scope tracking local bindings and ``global``/``nonlocal`` declarations."""

    __slots__ = ("kind", "parent", "bindings", "globals", "nonlocals")

    def __init__(self, kind: str, parent: _Scope | None):
        self.kind = kind  # "module", "function", "class", or "comprehension"
        self.parent = parent
        self.bindings: dict[str, list[tuple[ast.AST, str]]] = {}
        self.globals: set[str] = set()
        self.nonlocals: set[str] = set()


@dataclass(frozen=True)
class _Hidden:
    """Shadowed-builtin warning paired with the call and argument spans used to merge ty errors."""

    diagnostic: dict
    call: tuple[int, int, int, int]
    arguments: frozenset[tuple[int, int, int, int]]


def _hidden_message(name: str, kind: str, line: int | None) -> str:
    """Format a warning explaining that ``kind`` binding ``name`` (on ``line``) shadows builtin ``name()``."""
    what = "the verb itself" if kind == VERB else f"the {kind}"
    on = f" on line {line}" if line is not None else ""
    return f"The {kind} {name}{on} hides the builtin {name}(), so {name}(...) here calls {what}. Rename it."


def _hidden(source: str, tree: ast.Module, names: _Names, verb: str) -> list[_Hidden]:
    """Find calls in ``tree`` to builtins in ``BUILTIN_NAMES`` shadowed by a lexical binding in ``source``.

    Follows Python scoping rules (including ``global``/``nonlocal``, comprehensions, class bodies,
    and the verb's own top-level function), ignores type annotations, and flags only direct calls.
    """
    called = names.called & BUILTIN_NAMES
    called &= {name for _, name in names.bound}
    if not called:
        return []  # fast path: no called builtin is bound anywhere in the source
    module, events, calls = _scopes(tree, called)
    for scope, name, node, kind in events:
        if name in scope.nonlocals:
            continue  # binding belongs to the enclosing function scope
        if name in scope.globals or scope is module:
            scope, kind = module, GLOBAL if kind == LOCAL else kind
        scope.bindings.setdefault(name, []).append((node, kind))

    lines = source.split("\n")
    out = []
    for call, scope in calls:
        assert isinstance(call.func, ast.Name)
        name = call.func.id
        found = _binding(name, scope, module)
        if found is None:
            continue
        node, kind = found
        if kind == FUNCTION and name == verb and node in tree.body:
            kind = VERB
        line = getattr(node, "lineno", call.lineno)
        span = _span(lines, call.func)
        message = _hidden_message(name, kind, None if line == call.lineno or kind == VERB else line)
        where = {"line": span[0], "col": span[1], "end_line": span[2], "end_col": span[3]}
        arguments = frozenset(_span(lines, a) for a in [*call.args, *call.keywords])
        out.append(_Hidden(_diagnostic(where, message, HIDDEN, "warning"), _span(lines, call), arguments))
    return out


def _scopes(
    tree: ast.Module, called: set[str]
) -> tuple[_Scope, list[tuple[_Scope, str, ast.AST, str]], list[tuple[ast.Call, _Scope]]]:
    """Walk ``tree`` iteratively to collect scopes, bindings of names in ``called``, and calls to them.

    Evaluates decorators, defaults, class bases, and comprehension head iterables in their
    enclosing scopes, and binds comprehension walrus targets in the nearest non-comprehension scope.
    """
    module = _Scope("module", None)
    events: list[tuple[_Scope, str, ast.AST, str]] = []
    calls: list[tuple[ast.Call, _Scope]] = []

    def bind(scope: _Scope, name: str, node: ast.AST, kind: str) -> None:
        if name in called:
            events.append((scope, name, node, kind))

    def bind_targets(target: ast.AST, scope: _Scope, kind: str) -> list[tuple[ast.AST, _Scope]]:
        """Bind assigned target names as ``kind`` and return non-name sub-expressions to visit."""
        rest: list[tuple[ast.AST, _Scope]] = []
        parts = [target]
        while parts:
            part = parts.pop()
            if isinstance(part, ast.Name):
                bind(scope, part.id, part, kind)
            elif isinstance(part, (ast.Tuple, ast.List)):
                parts += part.elts
            elif isinstance(part, ast.Starred):
                parts.append(part.value)
            else:
                rest.append((part, scope))
        return rest

    def function(
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, scope: _Scope
    ) -> list[tuple[ast.AST, _Scope]]:
        """Bind function parameters in a new function scope and return defaults and body nodes to visit."""
        a = node.args
        todo: list[tuple[ast.AST, _Scope]] = [(d, scope) for d in [*a.defaults, *a.kw_defaults] if d]
        inner = _Scope("function", scope)
        for p in [*a.posonlyargs, *a.args, a.vararg, *a.kwonlyargs, a.kwarg]:
            if p is not None:
                bind(inner, p.arg, p, PARAMETER)
        body = node.body if isinstance(node.body, list) else [node.body]
        return todo + [(n, inner) for n in body]

    todo: list[tuple[ast.AST, _Scope]] = [(n, module) for n in tree.body]
    while todo:
        node, scope = todo.pop()
        more: list[tuple[ast.AST, _Scope]] = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            bind(scope, node.name, node, FUNCTION)
            more = [(d, scope) for d in node.decorator_list] + function(node, scope)
        elif isinstance(node, ast.Lambda):
            more = function(node, scope)
        elif isinstance(node, ast.ClassDef):
            bind(scope, node.name, node, CLASS)
            inner = _Scope("class", scope)
            outer: list[ast.AST] = [*node.decorator_list, *node.bases, *(k.value for k in node.keywords)]
            more = [(n, scope) for n in outer] + [(n, inner) for n in node.body]
        elif isinstance(node, _COMPREHENSIONS):
            inner = _Scope("comprehension", scope)
            more = [(node.generators[0].iter, scope)]
            for i, g in enumerate(node.generators):
                more += [(g.iter, inner)] if i else []
                more += bind_targets(g.target, inner, LOOP) + [(c, inner) for c in g.ifs]
            ends = [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
            more += [(n, inner) for n in ends]
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            more = bind_targets(node.target, scope, LOOP)
            more += [(n, scope) for n in [node.iter, *node.body, *node.orelse]]
        elif isinstance(node, ast.NamedExpr):
            around = scope
            while around.kind == "comprehension" and around.parent is not None:
                around = around.parent
            bind(around, node.target.id, node.target, LOCAL)
            more = [(node.value, scope)]
        elif isinstance(node, ast.AnnAssign):  # skip annotation since Monty never executes it
            more = [(n, scope) for n in (node.target, node.value) if n is not None]
        elif isinstance(node, ast.Global):
            scope.globals.update(node.names)
        elif isinstance(node, ast.Nonlocal):
            scope.nonlocals.update(node.names)
        elif isinstance(node, ast.Name):
            if not isinstance(node.ctx, ast.Load):
                bind(scope, node.id, node, LOCAL)
        elif isinstance(node, ast.alias):
            bind(scope, node.asname or node.name.split(".")[0], node, IMPORT)
        else:
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in called:
                calls.append((node, scope))
            elif isinstance(node, ast.ExceptHandler) and node.name:
                bind(scope, node.name, node, LOCAL)
            elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
                bind(scope, node.name, node, LOCAL)
            elif isinstance(node, ast.MatchMapping) and node.rest:
                bind(scope, node.rest, node, LOCAL)
            more = [(n, scope) for n in ast.iter_child_nodes(node)]
        todo += reversed(more)
    return module, events, calls


def _binding(name: str, scope: _Scope, module: _Scope) -> tuple[ast.AST, str] | None:
    """Resolve ``name`` in ``scope`` via LEGB rules (skipping enclosing class scopes), or ``None``."""
    at: _Scope | None = scope
    while at is not None and at is not module:
        if name in at.globals:
            break
        if (at is scope or at.kind != "class") and name not in at.nonlocals and name in at.bindings:
            return _first(at.bindings[name])
        at = at.parent
    return _first(module.bindings[name]) if name in module.bindings else None


def _first(bindings: list[tuple[ast.AST, str]]) -> tuple[ast.AST, str]:
    return min(bindings, key=lambda b: (getattr(b[0], "lineno", 0), getattr(b[0], "col_offset", 0)))


def _span(lines: list[str], node: ast.AST) -> tuple[int, int, int, int]:
    """Convert ``node``'s 0-based UTF-8 byte AST offsets into 1-based code-point diagnostic coordinates."""

    def points(line: int, offset: int) -> int:
        text = lines[line - 1] if 0 < line <= len(lines) else ""
        return len(text.encode()[:offset].decode(errors="ignore")) + 1

    line: int = getattr(node, "lineno", 0)
    col: int = getattr(node, "col_offset", 0)
    end_line: int = getattr(node, "end_lineno", None) or line
    end_col: int = getattr(node, "end_col_offset", None) or col
    return line, points(line, col), end_line, points(end_line, end_col)


def _explained(
    by_ty: list[dict], hidden: list[_Hidden], hints: Callable[[dict], dict]
) -> tuple[list[dict], list[dict]]:
    """Merge shadowed-builtin warnings into matching ty call errors and apply ``hints`` to remaining errors.

    When ty already reports an error on a shadowed call, the shadowing explanation is appended
    to that error instead of emitting a duplicate warning or misleading parameter hints.
    """
    by_call = {h.call: h for h in hidden}
    by_argument = {span: h for h in hidden for span in h.arguments}
    told: set[int] = set()
    out = []
    for d in by_ty:
        span = (d["line"], d["col"], d["end_line"], d["end_col"])
        h = None
        if d["severity"] == "error" and d["code"] in _WHOLE_CALL:
            h = by_call.get(span)
        elif d["severity"] == "error" and d["code"] in _ONE_ARGUMENT:
            h = by_argument.get(span)
        if h is None:
            out.append(hints(d))
            continue
        told.add(id(h))
        out.append({**d, "message": f"{d['message'].rstrip('.')}. {h.diagnostic['message']}"})
    return out, [h.diagnostic for h in hidden if id(h) not in told]
