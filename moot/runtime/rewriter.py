"""AST rewriter converting attribute syntax on MOO `Obj` instances into host calls.

Because Monty does not support `__getattr__` or host calls inside dunder methods,
`rewrite()` and `rewrite_with_map()` rewrite attribute reads, assignments,
augmented assignments, subscript mutations, and mutating collection method calls
into runtime `isinstance(x, Obj)` dispatches while preserving a source line map.

See `docs/architecture/sandbox.md` for rewrite rules and examples.
"""

import ast
import copy
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

OBJ_CLASS = "Obj"
# Private Obj methods emitted by the rewriter (defined in prelude_source.py).
# Prefixed with '_' so they never collide with player-defined verb names.
GET, SET, CALL = "_get", "_set", "_call"

_TEMP = re.compile(r"\b_t\d+\b")

# In-place list/dict mutators; calling one on a property (or subscripted property)
# writes the mutated container back to the object.
MUTATING_METHODS = frozenset(
    ("append", "extend", "insert", "pop", "remove", "clear", "sort", "reverse")  # list
    + ("update", "setdefault", "popitem")  # dict, which also has pop and clear
)

# Literal expressions can never evaluate to an Obj, so their attributes stay native.
_LITERALS = (
    ast.Constant,
    ast.JoinedStr,
    ast.List,
    ast.Tuple,
    ast.Set,
    ast.Dict,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


def rewrite(source: str) -> str:
    """Rewrite attribute accesses on ``Obj`` instances in ``source`` into host calls.

    Raises ``SyntaxError`` for invalid syntax and ``NotImplementedError`` for
    unsupported assignment targets.
    """
    return rewrite_with_map(source)[0]


def rewrite_with_map(source: str) -> tuple[str, list[int]]:
    """Like ``rewrite()``, returning ``(code, line_map)``.

    ``line_map[i]`` is the 1-based source line corresponding to output line ``i + 1``.
    """
    tree = ast.parse(source)
    reserved = set(_TEMP.findall(source))
    # Synthesized statements copy their source location from the replaced statement;
    # fix_missing_locations fills in locations for newly generated child nodes.
    tree = ast.fix_missing_locations(_Rewriter(reserved).visit(tree))
    emitter = _Emitter()
    emitter.block(tree.body, 0)
    return "\n".join(emitter.lines), emitter.line_map


def _load(name: str) -> ast.Name:
    return ast.Name(name, ast.Load())


def _store(name: str) -> ast.Name:
    return ast.Name(name, ast.Store())


def _is_atomic(node: ast.expr) -> bool:
    return isinstance(node, (ast.Name, ast.Constant))


def _is_plain_key(node: ast.expr) -> bool:
    """Return ``True`` if ``node`` is an atomic expression or a slice with atomic bounds."""
    if isinstance(node, ast.Slice):
        return all(part is None or _is_atomic(part) for part in (node.lower, node.upper, node.step))
    return _is_atomic(node)


def _fresh(node: ast.expr) -> ast.expr:
    """Shallow-copy an atomic AST node so it is not shared across two tree positions."""
    return copy.copy(node)


def _is_obj(value: ast.expr) -> ast.Call:
    return ast.Call(_load("isinstance"), [value, _load(OBJ_CLASS)], [])


def _method(receiver: ast.expr, name: str, args: list[ast.expr], keywords=()) -> ast.Call:
    return ast.Call(ast.Attribute(receiver, name, ast.Load()), args, list(keywords))


def _lambda(params: list[str], body: ast.expr) -> ast.Lambda:
    args = ast.arguments(
        posonlyargs=[], args=[ast.arg(name) for name in params], kwonlyargs=[], kw_defaults=[], defaults=[]
    )
    return ast.Lambda(args, body)


def _subscripts(value: ast.expr, keys: list[ast.expr]) -> ast.expr:
    """Build nested subscript reads ``value[k1][k2]...``."""
    for key in keys:
        value = ast.Subscript(value, _fresh(key) if _is_atomic(key) else key, ast.Load())
    return value


def _property_chain(node: ast.expr) -> tuple[ast.Attribute, list[ast.expr]] | None:
    """Extract ``(attr_node, keys)`` from ``recv.attr[k1][k2]...`` in evaluation order.

    Returns ``None`` if ``node`` is not a non-literal property chain or if any subscript
    is a slice (slices return copies, so mutating them never alters the property).
    """
    keys = []
    while isinstance(node, ast.Subscript):
        if isinstance(node.slice, ast.Slice):
            return None
        keys.append(node.slice)
        node = node.value
    if not isinstance(node, ast.Attribute) or isinstance(node.value, _LITERALS):
        return None
    return node, keys[::-1]


def _item_target(target: ast.expr) -> tuple[ast.Attribute, list[ast.expr]] | None:
    """For a store target ``recv.attr[k1]...[key]``, return the container's property chain."""
    if isinstance(target, ast.Subscript) and isinstance(target.ctx, ast.Store):
        return _property_chain(target.value)
    return None


def _assigns_through_attribute(target: ast.expr) -> bool:
    """Return ``True`` if ``target`` assigns to any attribute or subscripted property."""
    return any(
        (isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store))
        or (isinstance(n, ast.expr) and _item_target(n) is not None)
        for n in ast.walk(target)
    )


def _simple_target(target: ast.expr) -> bool:
    """Return ``True`` if every receiver and key in ``target`` is a plain name, constant, or simple slice."""
    if isinstance(target, ast.Attribute):
        return isinstance(target.value, ast.Name)
    if not isinstance(target, ast.Subscript):
        return False
    chain = _item_target(target)
    if chain is None:
        return False
    prop, keys = chain
    return isinstance(prop.value, ast.Name) and all(_is_plain_key(k) for k in [*keys, target.slice])


class _Rewriter(ast.NodeTransformer):
    def __init__(self, reserved: set[str]):
        self._reserved = reserved
        self._count = 0
        self._class_scope = False  # directly in a class body: Monty rejects walrus there
        self._comp_iter = False  # inside a comprehension iterable: CPython rejects walrus there

    def _tmp(self) -> str:
        while True:
            self._count += 1
            name = f"_t{self._count}"
            if name not in self._reserved:
                return name

    @contextmanager
    def _state(self, *, class_scope: bool | None = None, comp_iter: bool | None = None) -> Iterator[None]:
        saved = self._class_scope, self._comp_iter
        if class_scope is not None:
            self._class_scope = class_scope
        if comp_iter is not None:
            self._comp_iter = comp_iter
        try:
            yield
        finally:
            self._class_scope, self._comp_iter = saved

    def _visit_stmts(self, stmts: list[ast.stmt]) -> list[ast.stmt]:
        out: list[ast.stmt] = []
        for stmt in stmts:
            result = self.visit(stmt)
            if isinstance(result, list):
                out.extend(result)
            elif result is not None:
                out.append(result)
        return out

    # -- attribute and method dispatch -----------------------------------------

    def _site(self, receiver, attr, args=None, keywords=None) -> ast.expr:
        """Build a dispatch expression for ``receiver.attr`` or ``receiver.attr(*args, **keywords)``.

        Expects ``receiver``, ``args``, and ``keywords`` to be already rewritten.
        """
        is_call = args is not None
        args, keywords = args or [], keywords or []
        # Evaluate subexpressions in Python order: receiver, positional/starred args, keyword values.
        parts = [receiver]
        parts += [a.value if isinstance(a, ast.Starred) else a for a in args]
        parts += [k.value for k in keywords]

        bindings: list[tuple[str, ast.expr]] = []
        if all(_is_atomic(p) for p in parts):
            held = parts
        else:
            held = []
            for part in parts:
                if isinstance(part, ast.Constant):
                    held.append(part)
                else:
                    name = self._tmp()
                    bindings.append((name, part))
                    held.append(_load(name))

        def rebuild():
            """Return fresh copies of ``(receiver, args, keywords)`` referencing the bound temporaries."""
            rest = iter(held[1:])
            new_args = []
            for a in args:
                part = _fresh(next(rest))
                new_args.append(ast.Starred(part, ast.Load()) if isinstance(a, ast.Starred) else part)
            new_keywords = [ast.keyword(k.arg, _fresh(next(rest))) for k in keywords]
            return _fresh(held[0]), new_args, new_keywords

        if is_call:
            r, a, k = rebuild()
            moo = _method(r, CALL, [ast.Constant(attr), *a], k)
            r, a, k = rebuild()
            native = _method(r, attr, a, k)
        else:
            moo = _method(_fresh(held[0]), GET, [ast.Constant(attr)])
            native = ast.Attribute(_fresh(held[0]), attr, ast.Load())

        if not bindings:
            return ast.IfExp(_is_obj(_fresh(held[0])), moo, native)
        if not (self._class_scope or self._comp_iter):
            walruses: list[ast.expr] = [ast.NamedExpr(_store(name), value) for name, value in bindings]
            if len(walruses) == 1:
                probe = walruses[0]
            else:
                probe = ast.Subscript(ast.Tuple(walruses, ast.Load()), ast.Constant(0), ast.Load())
            return ast.IfExp(_is_obj(probe), moo, native)
        # Walrus is disallowed here; bind subexpressions via an immediately invoked lambda.
        body = ast.IfExp(_is_obj(_fresh(held[0])), moo, native)
        return ast.Call(_lambda([name for name, _ in bindings], body), [value for _, value in bindings], [])

    def _hold(self, parts: list[ast.expr], bindings: list[tuple[str, ast.expr]]) -> list[ast.expr]:
        """Keep constants inline and bind non-constant expressions to temporaries in ``bindings``."""
        held = []
        for part in parts:
            if isinstance(part, ast.Constant):
                held.append(part)
            else:
                name = self._tmp()
                bindings.append((name, part))
                held.append(_load(name))
        return held

    def _mutation(self, prop, keys, method, args, keywords) -> ast.expr:
        """Rewrite mutating method call ``recv.attr[k1]...method(*args, **keywords)``.

        Reads ``recv.attr`` once, calls ``method`` on the target (or nested item), and
        writes the property back if ``recv`` is an ``Obj``. If the target itself is an
        ``Obj``, dispatches ``method`` as a verb call without writing back. Expects raw
        (unrewritten) ``args`` and ``keywords``.
        """
        root = self.visit(prop.value)
        keys = [self.visit(k) for k in keys]
        args = [self.visit(a) for a in args]
        keywords = [self.visit(k) for k in keywords]
        parts = [a.value if isinstance(a, ast.Starred) else a for a in args] + [k.value for k in keywords]

        def dispatch(probe, recv, value, receiver, held):
            """Emit ``Obj`` vs native dispatch for ``method`` on ``receiver``, writing ``value`` back."""

            def call(name, *first):
                rest = iter(held)
                new_args = []
                for a in args:
                    part = _fresh(next(rest))
                    new_args.append(ast.Starred(part, ast.Load()) if isinstance(a, ast.Starred) else part)
                new_keywords = [ast.keyword(k.arg, _fresh(next(rest))) for k in keywords]
                return _method(_fresh(receiver), name, [*first, *new_args], new_keywords)

            write = _method(_fresh(recv), SET, [ast.Constant(prop.attr), _fresh(value)])
            mutate = ast.Subscript(ast.Tuple([call(method), write], ast.Load()), ast.Constant(0), ast.Load())
            native = ast.IfExp(_is_obj(_fresh(recv)), mutate, call(method))
            return ast.IfExp(_is_obj(probe), call(CALL, ast.Constant(method)), native)

        if not (self._class_scope or self._comp_iter):
            # Bind receiver (if needed), property value, subscripted target, and args in
            # evaluation order using walrus expressions inside the isinstance() test.
            bindings: list[tuple[str, ast.expr]] = []
            direct = isinstance(root, ast.Name) and all(_is_atomic(p) for p in [*keys, *parts])
            recv = root if direct else self._hold([root], bindings)[0]
            value = self._hold([self._site(_fresh(recv), prop.attr)], bindings)[0]
            receiver = self._hold([_subscripts(_fresh(value), keys)], bindings)[0] if keys else value
            at = len(bindings) - 1
            held = parts if direct else self._hold(parts, bindings)
            walruses: list[ast.expr] = [ast.NamedExpr(_store(name), part) for name, part in bindings]
            if len(walruses) == 1:
                probe = walruses[0]
            else:
                probe = ast.Subscript(ast.Tuple(walruses, ast.Load()), ast.Constant(at), ast.Load())
            return dispatch(probe, recv, value, receiver, held)

        # Walrus is disallowed here. Chain immediately invoked lambdas so each source
        # subexpression evaluates in the enclosing scope (lambda bodies cannot see
        # class-body locals) and intermediate results unpack into the next stage.
        r = self._tmp()
        read = ast.Tuple([_load(r), self._site(_load(r), prop.attr)], ast.Load())
        stage = ast.Call(_lambda([r], read), [root], [])
        if keys:
            r, v = self._tmp(), self._tmp()
            key_bindings: list[tuple[str, ast.expr]] = []
            item = _subscripts(_load(v), self._hold(keys, key_bindings))
            carried = ast.Tuple([_load(r), _load(v), item], ast.Load())
            stage = ast.Call(
                _lambda([r, v, *(name for name, _ in key_bindings)], carried),
                [ast.Starred(stage, ast.Load()), *(part for _, part in key_bindings)],
                [],
            )
        # Final lambda receives (recv, value[, item], *bound_args).
        names = [self._tmp(), self._tmp(), *([self._tmp()] if keys else [])]
        recv, value, receiver = _load(names[0]), _load(names[1]), _load(names[-1])
        bindings = []
        held = self._hold(parts, bindings)
        body = dispatch(_fresh(receiver), recv, value, receiver, held)
        return ast.Call(
            _lambda([*names, *(name for name, _ in bindings)], body),
            [ast.Starred(stage, ast.Load()), *(part for _, part in bindings)],
            [],
        )

    def visit_Attribute(self, node: ast.Attribute) -> ast.expr:
        if not isinstance(node.ctx, ast.Load):
            # Assignment statements are handled before their targets are reached.
            raise NotImplementedError(
                f"line {node.lineno}: cannot rewrite assignment to {ast.unparse(node)!r} in this position; "
                "assign to a plain name and then to the attribute"
            )
        receiver = self.visit(node.value)
        if isinstance(node.value, _LITERALS):
            node.value = receiver
            return node
        return self._site(receiver, node.attr)

    def visit_Call(self, node: ast.Call) -> ast.expr:
        func = node.func
        if not isinstance(func, ast.Attribute) or isinstance(func.value, _LITERALS):
            return cast(ast.expr, self.generic_visit(node))
        chain = _property_chain(func.value) if func.attr in MUTATING_METHODS else None
        if chain is not None:
            return self._mutation(*chain, func.attr, node.args, node.keywords)
        receiver = self.visit(func.value)
        args = [self.visit(a) for a in node.args]
        keywords = [self.visit(k) for k in node.keywords]
        return self._site(receiver, func.attr, args, keywords)

    def visit_Subscript(self, node: ast.Subscript) -> ast.expr:
        if isinstance(node.ctx, ast.Store) and _property_chain(node.value) is not None:
            # Assignment statements are handled before their targets are reached.
            raise NotImplementedError(
                f"line {node.lineno}: cannot rewrite assignment to {ast.unparse(node)!r} in this position; "
                "assign to a plain name and then to the item"
            )
        return cast(ast.expr, self.generic_visit(node))

    # -- assignment statements -------------------------------------------------

    def _set_attribute(self, target: ast.Attribute, value: ast.expr) -> list[ast.stmt]:
        """Emit statements assigning an atomic ``value`` to attribute ``target``."""
        receiver = self.visit(target.value)
        stmts: list[ast.stmt] = []
        if not isinstance(receiver, ast.Name):
            name = self._tmp()
            stmts.append(ast.Assign([_store(name)], receiver))
            receiver = _load(name)
        stmts.append(
            ast.If(
                _is_obj(_fresh(receiver)),
                [ast.Expr(_method(_fresh(receiver), SET, [ast.Constant(target.attr), _fresh(value)]))],
                [ast.Assign([ast.Attribute(_fresh(receiver), target.attr, ast.Store())], _fresh(value))],
            )
        )
        return stmts

    def _through_property(
        self,
        target: ast.Subscript,
        chain: tuple[ast.Attribute, list[ast.expr]],
        value: ast.expr,
        store,
    ) -> list[ast.stmt]:
        """Rewrite store to ``recv.attr[k1]...[key]`` as read-modify-write of ``recv.attr``.

        ``store(item)`` builds the assignment statement targeting ``item`` (the subscript
        expression rebuilt on the temporary holding the property value).
        """
        prop, keys = chain
        root = self.visit(prop.value)
        keys = [self.visit(k) for k in keys]
        key = self.visit(target.slice)
        stmts: list[ast.stmt] = []
        # Hold recv in a temporary if evaluating keys or value could rebind it before the Obj check.
        if not (isinstance(root, ast.Name) and _is_atomic(value) and all(map(_is_plain_key, [*keys, key]))):
            name = self._tmp()
            stmts.append(ast.Assign([_store(name)], root))
            root = _load(name)
        current = self._tmp()
        stmts.append(ast.Assign([_store(current)], self._site(_fresh(root), prop.attr)))
        stmts.append(store(ast.Subscript(_subscripts(_load(current), keys), key, ast.Store())))
        write = _method(_fresh(root), SET, [ast.Constant(prop.attr), _load(current)])
        stmts.append(ast.If(_is_obj(_fresh(root)), [ast.Expr(write)], []))
        return stmts

    def _assign_to(self, target: ast.expr, value: ast.expr) -> list[ast.stmt]:
        """Emit statements assigning an atomic ``value`` to ``target`` (supporting attribute targets)."""
        if not _assigns_through_attribute(target):
            return [ast.Assign([self.visit(target)], _fresh(value))]
        if isinstance(target, ast.Attribute):
            return self._set_attribute(target, value)
        if isinstance(target, ast.Subscript) and (chain := _item_target(target)) is not None:
            return self._through_property(
                target, chain, value, lambda item: ast.Assign([item], _fresh(value))
            )
        if isinstance(target, (ast.Tuple, ast.List)):
            # Unpack everything into temporaries, then assign each element in order,
            # as Python does: unpack first, then store left to right.
            elements: list[ast.expr] = []
            stmts: list[ast.stmt] = []
            for element in target.elts:
                name = self._tmp()
                if isinstance(element, ast.Starred):
                    elements.append(ast.Starred(_store(name), ast.Store()))
                    element = element.value
                else:
                    elements.append(_store(name))
                stmts += self._assign_to(element, _load(name))
            return [ast.Assign([ast.Tuple(elements, ast.Store())], _fresh(value)), *stmts]
        raise NotImplementedError(
            f"line {target.lineno}: cannot rewrite assignment to {ast.unparse(target)!r}"
        )

    def visit_Assign(self, node: ast.Assign) -> ast.stmt | list[ast.stmt]:
        if not any(_assigns_through_attribute(t) for t in node.targets):
            return cast(ast.stmt, self.generic_visit(node))
        value = self.visit(node.value)
        simple = len(node.targets) == 1 and _simple_target(node.targets[0])
        stmts: list[ast.stmt] = []
        # The value is evaluated before any target, and must be read only once.
        if not (isinstance(value, ast.Constant) or (simple and isinstance(value, ast.Name))):
            name = self._tmp()
            stmts.append(ast.Assign([_store(name)], value))
            value = _load(name)
        for target in node.targets:
            stmts += self._assign_to(target, value)
        return [ast.copy_location(s, node) for s in stmts]

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.stmt | list[ast.stmt]:
        target = node.target
        if node.value is not None and (isinstance(target, ast.Attribute) or _item_target(target)):
            return self.visit_Assign(ast.copy_location(ast.Assign([target], node.value), node))
        if isinstance(target, ast.Attribute):
            # ``x.a: T`` only evaluates ``x``.
            return ast.copy_location(ast.Expr(self.visit(target.value)), node)
        # The annotation is left alone; ``x.a[k]: T`` only evaluates ``x.a`` and ``k``.
        node.target = cast(
            ast.Name | ast.Attribute | ast.Subscript,
            self.generic_visit(target) if _item_target(target) else self.visit(target),
        )
        if node.value is not None:
            node.value = self.visit(node.value)
        return node

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.stmt | list[ast.stmt]:
        target = node.target
        if isinstance(target, ast.Subscript) and (chain := _item_target(target)) is not None:
            # Python evaluates x.a, then k, reads x.a[k], evaluates v, and stores x.a[k].
            value = self.visit(node.value)
            stmts = self._through_property(
                target, chain, value, lambda item: ast.AugAssign(item, node.op, value)
            )
            return [ast.copy_location(s, node) for s in stmts]
        if not isinstance(target, ast.Attribute):
            return cast(ast.stmt, self.generic_visit(node))
        # Python evaluates x once, reads x.a, evaluates v, applies the operator, writes x.a.
        receiver = self.visit(target.value)
        value = self.visit(node.value)
        stmts: list[ast.stmt] = []
        if not (isinstance(receiver, ast.Name) and _is_atomic(value)):
            name = self._tmp()
            stmts.append(ast.Assign([_store(name)], receiver))
            receiver = _load(name)
        current = self._tmp()
        read = ast.IfExp(
            _is_obj(_fresh(receiver)),
            _method(_fresh(receiver), GET, [ast.Constant(target.attr)]),
            ast.Attribute(_fresh(receiver), target.attr, ast.Load()),
        )
        stmts.append(ast.Assign([_store(current)], read))
        # The in-place operator runs on the value itself, so a list is extended in place
        # exactly as ``x.a += v`` would extend it.
        stmts.append(ast.AugAssign(_store(current), node.op, value))
        stmts += self._set_attribute(ast.Attribute(receiver, target.attr, ast.Store()), _load(current))
        return [ast.copy_location(s, node) for s in stmts]

    def visit_Delete(self, node: ast.Delete) -> ast.Delete:
        return node

    # -- scopes ------------------------------------------------------------------

    def _visit_defaults(self, args: ast.arguments) -> ast.arguments:
        # Defaults are evaluated where the function is defined; annotations are left alone.
        args.defaults = [self.visit(d) for d in args.defaults]
        args.kw_defaults = [None if d is None else self.visit(d) for d in args.kw_defaults]
        return args

    def _visit_function[F: (ast.FunctionDef, ast.AsyncFunctionDef)](self, node: F) -> F:
        # Decorators, annotations and type parameters are left alone.
        node.args = self._visit_defaults(node.args)
        with self._state(class_scope=False, comp_iter=False):
            node.body = self._visit_stmts(node.body)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        return self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        return self._visit_function(node)

    def visit_Lambda(self, node: ast.Lambda) -> ast.Lambda:
        node.args = self._visit_defaults(node.args)
        # A lambda is a new scope, but CPython still rejects a walrus anywhere inside a
        # comprehension iterable, so only the class-body restriction is lifted.
        with self._state(class_scope=False):
            node.body = self.visit(node.body)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        if node.name == OBJ_CLASS:
            return node
        node.bases = [self.visit(b) for b in node.bases]
        node.keywords = [self.visit(k) for k in node.keywords]
        with self._state(class_scope=True, comp_iter=False):
            node.body = self._visit_stmts(node.body)
        return node

    def _visit_comprehension(self, node):
        for generator in node.generators:
            with self._state(comp_iter=True):
                generator.target = self.visit(generator.target)
                generator.iter = self.visit(generator.iter)
            generator.ifs = [self.visit(i) for i in generator.ifs]
        if isinstance(node, ast.DictComp):
            node.key = self.visit(node.key)
            node.value = self.visit(node.value)
        else:
            node.elt = self.visit(node.elt)
        return node

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _visit_comprehension

    def visit_match_case(self, node: ast.match_case) -> ast.match_case:
        # Value patterns such as ``case Color.RED:`` must stay dotted names.
        if node.guard is not None:
            node.guard = self.visit(node.guard)
        node.body = self._visit_stmts(node.body)
        return node


# -- code emission -------------------------------------------------------------

# AST child-list fields on compound statements that hold statements, handlers, or cases.
_BLOCKS = ("body", "orelse", "handlers", "finalbody", "cases")

# Compound statements consisting of a header, a body, and an optional else clause.
_SIMPLE_COMPOUND = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
)


def _header(node: ast.AST) -> str:
    """Unparse the header line of a compound statement, handler, or match case without its body."""
    shallow = copy.copy(node)
    for name in (*_BLOCKS, "decorator_list"):
        if hasattr(shallow, name):
            setattr(shallow, name, [])
    if not hasattr(node, "body"):  # match statements have no body attribute; cases are emitted separately
        return ast.unparse(shallow)
    cast(Any, shallow).body = [ast.Pass()]
    return ast.unparse(shallow).removesuffix("\n    pass")


class _Emitter:
    """Emit unparsed statements line by line while tracking original source line numbers."""

    def __init__(self):
        self.lines: list[str] = []
        self.line_map: list[int] = []

    def chunk(self, text: str, depth: int, lineno: int) -> None:
        # ast.unparse writes a statement or header on one line, so any further
        # line is inside a string literal, and is kept exactly as it is.
        first, *rest = text.split("\n")
        self.lines += ["    " * depth + first, *rest]
        self.line_map += [lineno] * (1 + len(rest))

    def block(self, stmts: list[ast.stmt], depth: int) -> None:
        for stmt in stmts:
            self.stmt(stmt, depth)

    def branch(self, keyword: str, stmts: list[ast.stmt], depth: int) -> None:
        """Emit an ``else:`` or ``finally:`` clause and its body if non-empty."""
        if stmts:
            self.chunk(keyword, depth, stmts[0].lineno)
            self.block(stmts, depth + 1)

    def stmt(self, node: ast.stmt, depth: int) -> None:
        if isinstance(node, ast.If):
            self.chunk(_header(node), depth, node.lineno)
            self.block(node.body, depth + 1)
            # Emit a single nested If in orelse as elif, matching ast.unparse.
            while len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
                node = node.orelse[0]
                self.chunk("el" + _header(node), depth, node.lineno)
                self.block(node.body, depth + 1)
            self.branch("else:", node.orelse, depth)
        elif isinstance(node, (ast.Try, ast.TryStar)):
            self.chunk("try:", depth, node.lineno)
            self.block(node.body, depth + 1)
            for handler in node.handlers:
                text = _header(handler)
                if isinstance(node, ast.TryStar):
                    text = "except*" + text.removeprefix("except")
                self.chunk(text, depth, handler.lineno)
                self.block(handler.body, depth + 1)
            self.branch("else:", node.orelse, depth)
            self.branch("finally:", node.finalbody, depth)
        elif isinstance(node, ast.Match):
            self.chunk(_header(node), depth, node.lineno)
            for case in node.cases:
                self.chunk(_header(case), depth + 1, case.pattern.lineno)
                self.block(case.body, depth + 2)
        elif isinstance(node, _SIMPLE_COMPOUND):
            for decorator in getattr(node, "decorator_list", ()):
                self.chunk("@" + ast.unparse(decorator), depth, decorator.lineno)
            self.chunk(_header(node), depth, node.lineno)
            self.block(node.body, depth + 1)
            self.branch("else:", getattr(node, "orelse", []), depth)
        else:
            self.chunk(ast.unparse(node), depth, node.lineno)
