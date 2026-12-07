"""Tests for the verb AST rewriter: generated code structure, line maps, and execution in Monty."""

import ast
import re

import pytest

from moot.runtime.rewriter import rewrite, rewrite_with_map

TEMP = re.compile(r"_t\d+")


def bound_temporaries(code: str) -> list[str]:
    """Return all ``_tN`` temporary names bound via walrus, assignment, or lambda parameters."""
    names = []
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.NamedExpr):
            names.append(node.target.id)
        elif isinstance(node, ast.Assign):
            names += [
                n.id
                for t in node.targets
                for n in ast.walk(t)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
            ]
        elif isinstance(node, ast.Lambda):
            names += [a.arg for a in node.args.args]
    return [n for n in names if TEMP.fullmatch(n)]


def nested_calls(depth: int) -> str:
    """Build ``o1.m1(o2.m2(...(leaf())...))`` nested to ``depth``."""
    code = "leaf()"
    for i in range(depth, 0, -1):
        code = f"o{i}.m{i}({code})"
    return code


# Representative verb snippets that must survive rewriting and compile cleanly.
CORPUS = [
    "y = x.a",
    "this.tell(this.location.describe(this.name))",
    "x.m(*args, 'c', key=f(), **opts)",
    "this.location.name = this.name.upper()",
    "f().a += g()",
    "first = this.name = 'zed'",
    "this.name, *this.rest = items",
    "this.items[0] = this.items[1]",
    "r = [c.name for c in this.location.contents if c.visible]",
    "r = {c.id: [d.name for d in c.contents] for c in this.location.contents}",
    "r = sum(x.weight for x in this.contents)",
    "class C:\n    title = this.location.name.upper()\n    def m(self, x=this.name):\n        self.x = x\n",
    "class C:\n    names = [c.location.name for c in this.contents]\n    s = f'{this.location.name}!'",
    "d[this.key]: int = this.location.size",
    "def verb(this):\n    if this.location.lit:\n        return [o.name for o in this.location.contents]\n",
    "f = lambda o: o.location.name",
    "s = f'{this.name} is in {this.location.name}'",
    "while this.location.busy():\n    this.wait(this.location.delay)",
    "try:\n    this.go()\nexcept KeyError as e:\n    this.tell(e.args)",
    "with this.lock() as held:\n    held.release()",
    "', '.join(words).upper()",
    "this.items.append(this.d.pop('k'))",
    "y = this.items.pop() + this.items[0]",
    "this.d[f()]['j'] += g()",
    "this.location.contents[0].tags.extend(*more, **opts)",
    "class C:\n    n = this.d[f()][1].pop(k, *a)\n    m = [c for c in this.q.pop(0)]\n    this.d['k'] = n",
    "r = [c for c in this.q.pop(f())]",
]


# -- Rewritten output shape ---------------------------------------------------


@pytest.mark.parametrize("source", CORPUS)
def test_output_compiles(source):
    # compile() also enforces walrus-placement rules that ast.parse does not check.
    compile(rewrite(source), "<verb>", "exec")


def test_attribute_read():
    assert rewrite("y = x.a") == "y = x._get('a') if isinstance(x, Obj) else x.a"


def test_attribute_read_binds_a_complex_receiver():
    assert rewrite("y = f().a") == "y = _t1._get('a') if isinstance((_t1 := f()), Obj) else _t1.a"


def test_chained_attribute_read():
    assert rewrite("y = this.location.name") == (
        "y = _t1._get('name') if isinstance((_t1 := "
        "(this._get('location') if isinstance(this, Obj) else this.location)), Obj) else _t1.name"
    )


def test_method_call():
    assert rewrite("x.m(a, k=v)") == "x._call('m', a, k=v) if isinstance(x, Obj) else x.m(a, k=v)"


def test_method_call_keeps_starred_and_double_starred_arguments():
    assert rewrite("x.m(a, *s, k=1, **d)") == (
        "x._call('m', a, *s, k=1, **d) if isinstance(x, Obj) else x.m(a, *s, k=1, **d)"
    )


def test_method_call_binds_receiver_and_each_argument_once():
    out = rewrite("x.m(f(), *g(), 'lit', k=h(), **d())")
    assert out == (
        "_t1._call('m', _t2, *_t3, 'lit', k=_t4, **_t5) "
        "if isinstance(((_t1 := x), (_t2 := f()), (_t3 := g()), (_t4 := h()), (_t5 := d()))[0], Obj) "
        "else _t1.m(_t2, *_t3, 'lit', k=_t4, **_t5)"
    )
    for call in ("f()", "g()", "h()", "d()"):
        assert out.count(call) == 1


def test_method_call_on_a_call():
    out = rewrite("this.find('lab').describe()")
    assert out.count("this._call('find', 'lab')") == 1
    assert out.count("this.find('lab')") == 1
    assert "_t1._call('describe')" in out and "_t1.describe()" in out


def test_attribute_assignment():
    assert rewrite("x.a = v") == "if isinstance(x, Obj):\n    x._set('a', v)\nelse:\n    x.a = v"


def test_attribute_assignment_evaluates_value_then_receiver_once():
    assert rewrite("f().a = g()") == (
        "_t1 = g()\n_t2 = f()\nif isinstance(_t2, Obj):\n    _t2._set('a', _t1)\nelse:\n    _t2.a = _t1"
    )


def test_augmented_assignment():
    assert rewrite("x.a += 1") == (
        "_t1 = x._get('a') if isinstance(x, Obj) else x.a\n"
        "_t1 += 1\n"
        "if isinstance(x, Obj):\n    x._set('a', _t1)\nelse:\n    x.a = _t1"
    )


def test_augmented_assignment_evaluates_receiver_and_value_once():
    out = rewrite("f().a -= g()")
    assert out.count("f()") == 1
    assert out.count("g()") == 1
    assert "-= g()" in out


def test_multiple_targets():
    assert rewrite("a = x.b = c()") == (
        "_t1 = c()\na = _t1\nif isinstance(x, Obj):\n    x._set('b', _t1)\nelse:\n    x.b = _t1"
    )


def test_tuple_unpacking_with_attributes():
    assert rewrite("a, *x.b = v") == (
        "_t1 = v\n_t2, *_t3 = _t1\na = _t2\n"
        "if isinstance(x, Obj):\n    x._set('b', _t3)\nelse:\n    x.b = _t3"
    )


def test_nested_unpacking_with_attributes():
    out = rewrite("(a, [x.b, c]), d.e = v")
    compile(out, "<verb>", "exec")
    assert "x._set('b'," in out and "d._set('e'," in out


# -- Mutations through properties -------------------------------------------------


def test_item_assignment_writes_the_property_back():
    assert rewrite("this.items[0] = 5") == (
        "_t1 = this._get('items') if isinstance(this, Obj) else this.items\n"
        "_t1[0] = 5\n"
        "if isinstance(this, Obj):\n    this._set('items', _t1)"
    )


def test_augmented_item_assignment_writes_the_property_back():
    assert rewrite("this.items[i] += v") == (
        "_t1 = this._get('items') if isinstance(this, Obj) else this.items\n"
        "_t1[i] += v\n"
        "if isinstance(this, Obj):\n    this._set('items', _t1)"
    )


def test_nested_item_assignment_writes_the_property_back():
    assert rewrite("x.d['k']['j'] = v") == (
        "_t1 = x._get('d') if isinstance(x, Obj) else x.d\n"
        "_t1['k']['j'] = v\n"
        "if isinstance(x, Obj):\n    x._set('d', _t1)"
    )


def test_item_assignment_evaluates_value_receiver_and_key_once_in_order():
    # Receiver is saved to a temporary because the key call runs before the write-back check.
    assert rewrite("x.a[f()] = g()") == (
        "_t1 = g()\n"
        "_t2 = x\n"
        "_t3 = _t2._get('a') if isinstance(_t2, Obj) else _t2.a\n"
        "_t3[f()] = _t1\n"
        "if isinstance(_t2, Obj):\n    _t2._set('a', _t3)"
    )


def test_slice_assignment_writes_the_property_back():
    assert rewrite("this.items[1:n] = v") == (
        "_t1 = this._get('items') if isinstance(this, Obj) else this.items\n"
        "_t1[1:n] = v\n"
        "if isinstance(this, Obj):\n    this._set('items', _t1)"
    )


def test_item_targets_in_unpacking_and_multiple_targets():
    out = rewrite("a, this.items[0] = 1, 2\nb = this.d['k'] = c()")
    compile(out, "<verb>", "exec")
    assert out.count("this._set('items', ") == 1
    assert out.count("this._set('d', ") == 1
    assert out.count("c()") == 1


def test_annotated_item_assignment_writes_the_property_back():
    assert rewrite("this.items[0]: int = 5") == rewrite("this.items[0] = 5")


def test_mutating_method_writes_the_property_back():
    assert rewrite("this.items.append(5)") == (
        "_t1._call('append', 5) "
        "if isinstance((_t1 := (this._get('items') if isinstance(this, Obj) else this.items)), Obj) "
        "else (_t1.append(5), this._set('items', _t1))[0] if isinstance(this, Obj) "
        "else _t1.append(5)"
    )


def test_mutating_method_keeps_its_value():
    assert rewrite("y = this.items.pop()") == (
        "y = _t1._call('pop') "
        "if isinstance((_t1 := (this._get('items') if isinstance(this, Obj) else this.items)), Obj) "
        "else (_t1.pop(), this._set('items', _t1))[0] if isinstance(this, Obj) "
        "else _t1.pop()"
    )


def test_mutating_method_on_an_item_of_a_property():
    assert rewrite("this.d['k'].append(v)") == (
        "_t2._call('append', v) "
        "if isinstance(((_t1 := (this._get('d') if isinstance(this, Obj) else this.d)), "
        "(_t2 := _t1['k']))[1], Obj) "
        "else (_t2.append(v), this._set('d', _t1))[0] if isinstance(this, Obj) "
        "else _t2.append(v)"
    )


def test_mutating_method_binds_receiver_and_arguments_once():
    out = rewrite("f().a.append(g())")
    assert out == (
        "_t2._call('append', _t3) "
        "if isinstance(((_t1 := f()), (_t2 := (_t1._get('a') if isinstance(_t1, Obj) else _t1.a)), "
        "(_t3 := g()))[1], Obj) "
        "else (_t2.append(_t3), _t1._set('a', _t2))[0] if isinstance(_t1, Obj) "
        "else _t2.append(_t3)"
    )


def test_mutating_method_on_a_chained_property_writes_the_last_object_back():
    out = rewrite("this.location.contents.sort(key=k)")
    assert out.count("this._get('location')") == 1
    assert "_t1._set('contents', _t2)" in out
    assert "this.set(" not in out


@pytest.mark.parametrize(
    "source",
    ["this.name.upper()", "this.items.index(x)", "this.d._get('k')", "this.items[1:2].append(3)", "x.pop()"],
)
def test_other_calls_do_not_write_back(source):
    assert ".set(" not in rewrite(source)


def test_mutating_method_without_walrus():
    out = rewrite("class C:\n    n = this.d[f()][1].pop(k, *a)\nr = [c for c in this.q.pop(0)]")
    assert ":=" not in out
    compile(out, "<verb>", "exec")
    # Without walrus, subexpressions become arguments to immediately invoked lambdas evaluated in place.
    assert "(*(lambda _t2, _t3, _t4: (_t2, _t3, _t3[_t4][1]))(*(lambda _t1: (_t1, " in out
    assert "_t1.d))(this), f()), k, a)" in out


@pytest.mark.parametrize(
    "source",
    ["for x.a in items:\n    pass", "with lock() as x.a:\n    pass", "r = [1 for x.a in items]"],
)
def test_unsupported_attribute_targets_raise(source):
    with pytest.raises(NotImplementedError, match=r"line 1: .*'x\.a'"):
        rewrite(source)


@pytest.mark.parametrize("source", ["for x.a[0] in items:\n    pass", "r = [1 for x.a['k'] in items]"])
def test_unsupported_item_targets_raise(source):
    with pytest.raises(NotImplementedError, match=r"line 1: .*x\.a\[.*\].* to the item"):
        rewrite(source)


def test_temporaries_are_unique():
    source = "\n".join(CORPUS + [nested_calls(6)])
    temps = bound_temporaries(rewrite(source))
    assert len(temps) > 20
    assert len(temps) == len(set(temps))


def test_temporaries_avoid_names_in_the_source():
    out = rewrite("_t1 = 5\n_t3 = 6\ny = f().a + g().b")
    assert bound_temporaries(out) == ["_t1", "_t3", "_t2", "_t4"]
    assert "_t2 := f()" in out and "_t4 := g()" in out


def test_nested_calls_grow_linearly():
    sizes = [len(rewrite(nested_calls(depth))) for depth in range(1, 31)]
    steps = [b - a for a, b in zip(sizes, sizes[1:], strict=False)]
    # Each nesting level adds a constant overhead (plus 1-2 digits for temporary numbers).
    assert max(steps) <= min(steps) + 20
    assert sizes[-1] < 30 * sizes[0] * 2
    assert rewrite(nested_calls(12)).count("leaf()") == 1


@pytest.mark.parametrize(
    "template",
    ["f(x.a(X))", "x.a(k=X)", "x.a(*X)", "x.a(**X)", "X.a.b", "X.a()", "X.a.append(1)", "x.a[X].pop()"]
    + ["x.a[0].pop(X)"],
)
def test_every_nesting_position_grows_linearly(template):
    code = "leaf()"
    for _ in range(20):
        code = template.replace("X", code)
    out = rewrite(code)
    assert out.count("leaf()") == 1
    assert len(out) < 300 * 20


@pytest.mark.parametrize(
    "context",
    [
        "y = E",
        "x.a = E",
        "E.a = y",
        "x.a += E",
        "E.a += 1",
        "[c for c in E]",
        "class C:\n    v = E",
        "x.a[E] = 1",
        "x.a[0] = E",
        "E.a[0] += 1",
        "x.a[0] += E",
        "E.a.pop(1)",
        "x.a.pop(E)",
        "[c for c in E.a.pop()]",
        "class C:\n    v = x.a[E].pop()",
    ],
)
def test_nesting_grows_linearly_in_every_context(context):
    out = rewrite(context.replace("E", nested_calls(20)))
    compile(out, "<verb>", "exec")
    assert out.count("leaf()") == 1
    assert len(out) < 300 * 20


def test_no_walrus_where_monty_or_cpython_forbids_it():
    out = rewrite(
        "class C:\n    title = this.location.name.upper()\n"
        "r = [c for c in this.location.contents]\n"
        "r = [c for c in (lambda: this.location.contents)()]\n"
    )
    assert ":=" not in out
    compile(out, "<verb>", "exec")


ATTRIBUTE_FREE = [
    "x = 1\ny = [i * 2 for i in range(10) if i % 3]\n",
    "def f(a, *args, b=2, **kw):\n    return a + b\n",
    "while True:\n    break\nelse:\n    pass\n",
    "try:\n    f()\nexcept (KeyError, ValueError) as e:\n    g(e)\nfinally:\n    h()\n",
    "class C:\n    k = {1: 'a'}\n    def m(self, x):\n        return x[1:2]\n",
    "t = f'{a!r:>{w}}'\na, *b = c\nd[e] += 1\n",
]


@pytest.mark.parametrize("source", ATTRIBUTE_FREE)
def test_code_without_attributes_is_unchanged(source):
    assert ast.dump(ast.parse(rewrite(source))) == ast.dump(ast.parse(source))


def test_decorators_and_annotations_are_left_alone():
    out = rewrite("@deco.wrap(x.y)\ndef f(a: t.T = x.d) -> t.R:\n    b: t.U = a\n    return b")
    assert out.startswith("@deco.wrap(x.y)\ndef f(a: t.T=x._get('d') if isinstance(x, Obj) else x.d) -> t.R:")
    assert "b: t.U = a" in out


def test_del_is_left_alone():
    assert rewrite("del x.a") == "del x.a"


def test_match_value_patterns_are_left_alone():
    out = rewrite("match v.kind:\n    case Color.RED if v.lit:\n        v.go()")
    compile(out, "<verb>", "exec")
    assert "case Color.RED if v._get('lit') if isinstance(v, Obj) else v.lit:" in out
    assert "v._call('go')" in out


def test_attributes_of_literals_stay_native():
    assert rewrite("s = ', '.join(xs)") == "s = ', '.join(xs)"
    assert rewrite("n = [1, 2].count(1) + 'abc'.find('b')") == "n = [1, 2].count(1) + 'abc'.find('b')"


def test_the_obj_class_is_left_alone():
    assert ast.dump(ast.parse(rewrite(PRELUDE))) == ast.dump(ast.parse(PRELUDE))


def test_syntax_errors_propagate():
    with pytest.raises(SyntaxError):
        rewrite("this.name =")


# -- Line mapping -----------------------------------------------------------------

# Attribute-free sample containing comments, blank lines, and a multi-line return statement that
# disappear or collapse during unparsing.
LAYOUT = """
# A comment before anything.
import math

@decorate
@decorate(2)
def f(a, b=1):
    'A docstring.'

    # A comment.
    for i in range(a):
        if i == 1:
            continue
        elif i == 2:
            pass
        elif i == 3:
            break
        else:
            b += i
    else:
        b = 0
    while b:
        b -= 1
    else:
        pass
    try:
        g()
    except (KeyError, ValueError) as e:
        h(e)
    except Exception:
        raise
    else:
        pass
    finally:
        k()
    with open(a) as fh, lock():
        pass
    match b:
        case [1, *rest] if rest:
            return rest
        case {'k': v}:
            return v
    return [b,
        math]


class C(Base):
    x = 1

    def m(self):
        return self
"""


def test_the_line_map_points_each_line_at_its_source_line():
    out, line_map = rewrite_with_map(LAYOUT)
    assert ast.dump(ast.parse(out)) == ast.dump(ast.parse(LAYOUT))
    lines, source = out.split("\n"), LAYOUT.split("\n")
    assert len(line_map) == len(lines)
    for i, line in enumerate(lines):
        if line.strip() in ("else:", "finally:"):
            # Synthetic block headers map to the first line of their body.
            assert line_map[i] == line_map[i + 1]
        elif line.strip() == "return [b, math]":
            assert source[line_map[i] - 1] == "    return [b,"
        else:
            assert source[line_map[i] - 1].strip() == line.strip()
    # Line numbers stay monotonic across all surviving non-comment, non-blank lines.
    assert line_map == sorted(line_map)
    assert len(lines) == len([s for s in source if s.strip() and not s.strip().startswith("#")]) - 1


def test_every_line_of_an_expanded_statement_maps_to_it():
    source = "def f(this):\n    # Comment.\n\n    x = this.a\n    if x:\n        f().b = x\n    return x\n"
    out, line_map = rewrite_with_map(source)
    assert out.split("\n") == [
        "def f(this):",
        "    x = this._get('a') if isinstance(this, Obj) else this.a",
        "    if x:",
        "        _t1 = x",
        "        _t2 = f()",
        "        if isinstance(_t2, Obj):",
        "            _t2._set('b', _t1)",
        "        else:",
        "            _t2.b = _t1",
        "    return x",
    ]
    assert line_map == [1, 4, 5, 6, 6, 6, 6, 6, 6, 7]
    # Property item assignment also maps all expanded lines to its original source line.
    assert rewrite_with_map("x = 1\n\nthis.items[0] = x\n")[1] == [1, 3, 3, 3, 3]


@pytest.mark.parametrize("source", [*CORPUS, *ATTRIBUTE_FREE, LAYOUT])
def test_rewrite_is_the_code_of_rewrite_with_map(source):
    out, line_map = rewrite_with_map(source)
    assert rewrite(source) == out
    assert len(line_map) == out.count("\n") + 1
    assert all(1 <= n <= source.count("\n") + 1 for n in line_map)


# -- Execution inside Monty ---------------------------------------------------

PRELUDE = """
class Obj:
    def __init__(self, id):
        self.id = id
    def _get(self, name):
        return _wrap(_getprop(self.id, name))
    def _set(self, name, value):
        _setprop(self.id, name, value)
    def _call(self, verb, *args, **kwargs):
        return _wrap(_callverb(self.id, verb, list(args), kwargs))
    def __repr__(self):
        return '#' + str(self.id)
def _wrap(v):
    if isinstance(v, dict) and len(v) == 1 and '__obj__' in v:
        return Obj(v['__obj__'])
    if isinstance(v, list):
        return [_wrap(x) for x in v]
    return v
"""


def ref(oid):
    return {"__obj__": oid}


class World:
    """In-memory mock DB backing the prelude host functions, logging all calls."""

    def __init__(self):
        self.db = {
            1: {
                "name": "rock",
                "location": ref(2),
                "count": 1,
                "items": [1, 2],
                "d": {"k": [1]},
                "stack": [[1, 2], [3, 4]],
            },
            2: {"name": "The Lab", "contents": [ref(1), ref(3)], "visits": 0},
            3: {"name": "key", "location": ref(2)},
        }
        self.verbs = {
            "find": lambda oid, what: ref(2),
            "describe": lambda oid, *args: f"#{oid} described {list(args)}",
        }
        self.log = []

    def getprop(self, oid, name):
        self.log.append(("get", oid, name))
        return self.db[oid][name]

    def setprop(self, oid, name, value):
        self.log.append(("set", oid, name, value))
        self.db[oid][name] = value

    def callverb(self, oid, verb, args, kwargs):
        self.log.append(("call", oid, verb, args, kwargs))
        if verb in self.verbs:
            return self.verbs[verb](oid, *args, **kwargs)
        return [verb, args, kwargs]

    def run(self, pool, code):
        ext = {"_getprop": self.getprop, "_setprop": self.setprop, "_callverb": self.callverb}
        with pool.checkout() as session:
            session.feed_run(PRELUDE)
            return session.feed_run("this = Obj(1)\n" + rewrite(code) + "\nresult", external_lookup=ext)


@pytest.fixture
def world():
    return World()


def test_property_read(pool, world):
    assert world.run(pool, "result = this.name") == "rock"
    assert world.log == [("get", 1, "name")]


def test_chained_property_read(pool, world):
    assert world.run(pool, "result = this.location.name") == "The Lab"
    assert world.log == [("get", 1, "location"), ("get", 2, "name")]


def test_property_write(pool, world):
    assert world.run(pool, "this.name = 'pebble'\nresult = this.name") == "pebble"
    assert world.db[1]["name"] == "pebble"


def test_property_write_through_a_chain(pool, world):
    world.run(pool, "this.location.name = this.name.upper()\nresult = None")
    assert world.db[2]["name"] == "ROCK"
    assert world.log == [("get", 1, "name"), ("get", 1, "location"), ("set", 2, "name", "ROCK")]


def test_augmented_assignment_in_monty(pool, world):
    world.run(pool, "this.count += 2\nthis.items += [3]\nresult = None")
    assert world.db[1]["count"] == 3
    assert world.db[1]["items"] == [1, 2, 3]
    assert world.log == [
        ("get", 1, "count"),
        ("set", 1, "count", 3),
        ("get", 1, "items"),
        ("set", 1, "items", [1, 2, 3]),
    ]


def test_augmented_assignment_through_a_chain_reads_the_receiver_once(pool, world):
    world.run(pool, "this.location.visits += 1\nresult = None")
    assert world.db[2]["visits"] == 1
    assert world.log == [("get", 1, "location"), ("get", 2, "visits"), ("set", 2, "visits", 1)]


def test_multiple_targets_and_unpacking(pool, world):
    code = (
        "first = this.name = 'zed'\n"
        "this.name, this.location.name, *rest = ['a', 'b', 'c', 'd']\n"
        "result = [first, rest]"
    )
    assert world.run(pool, code) == ["zed", ["c", "d"]]
    assert world.db[1]["name"] == "a"
    assert world.db[2]["name"] == "b"


def test_verb_call_with_positional_and_keyword_arguments(pool, world):
    result = world.run(pool, "result = this.location.announce('hi', 2, loud=True)")
    assert result == ["announce", ["hi", 2], {"loud": True}]
    assert world.log[-1] == ("call", 2, "announce", ["hi", 2], {"loud": True})


def test_verb_call_with_starred_arguments(pool, world):
    code = "args = ['a', 'b']\nopts = {'loud': False}\nresult = this.tell(*args, 'c', **opts)"
    assert world.run(pool, code) == ["tell", ["a", "b", "c"], {"loud": False}]


def test_verb_call_on_the_result_of_a_verb_call(pool, world):
    assert world.run(pool, "result = this.find('lab').describe()") == "#2 described []"
    assert world.log == [("call", 1, "find", ["lab"], {}), ("call", 2, "describe", [], {})]


def test_nested_verb_calls_evaluate_each_argument_once(pool, world):
    result = world.run(pool, "result = this.tell(this.location.describe(this.name), mood=this.name)")
    assert result == ["tell", ["#2 described ['rock']"], {"mood": "rock"}]
    assert world.log == [
        ("get", 1, "location"),
        ("get", 1, "name"),
        ("call", 2, "describe", ["rock"], {}),
        ("get", 1, "name"),
        ("call", 1, "tell", ["#2 described ['rock']"], {"mood": "rock"}),
    ]


def test_receiver_that_is_a_call_is_evaluated_once(pool, world):
    code = "picks = []\ndef pick():\n    picks.append(1)\n    return this\npick().poke()\nresult = len(picks)"
    assert world.run(pool, code) == 1


def test_native_methods_are_untouched(pool, world):
    code = (
        "words = 'a b c'.split()\n"
        "items = []\n"
        "items.append(this.name)\n"
        "items.extend(words)\n"
        "d = {'k': 1}\n"
        "result = [', '.join(words).upper(), items, 'x-y'.replace('-', '+'), d.get('k'), d.get('z', 0)]"
    )
    assert world.run(pool, code) == ["A, B, C", ["rock", "a", "b", "c"], "x+y", 1, 0]
    assert world.log == [("get", 1, "name")]


def test_player_defined_class(pool, world):
    code = """
class Counter:
    label = 'counter'
    def __init__(self, start):
        self.n = start
        self.history = []
    def bump(self, by=1):
        self.n += by
        self.history += [self.n]
        return self.n
c = Counter(this.count)
c.bump()
c.bump(by=5)
c.n = c.n * 10
result = [c.n, c.bump(), c.history, Counter.label, c.label.upper()]
"""
    assert world.run(pool, code) == [70, 71, [2, 7, 71], "counter", "COUNTER"]
    assert world.log == [("get", 1, "count")]


def test_attributes_inside_a_verb_function(pool, world):
    code = """
def look(this):
    here = this.location
    names = [o.name for o in here.contents if o.location.name == here.name]
    return here.name + ': ' + ', '.join(names)
result = look(this)
"""
    assert world.run(pool, code) == "The Lab: rock, key"


def test_comprehension_over_a_chained_property(pool, world):
    assert world.run(pool, "result = [c.name for c in this.location.contents]") == ["rock", "key"]


def test_class_body_reading_properties(pool, world):
    code = (
        "class Info:\n"
        "    title = this.location.name.upper()\n"
        "    owner = this.name\n"
        "    names = [c.location.name for c in this.location.contents]\n"
        "    where = f'in {this.location.name}'\n"
        "result = [Info.title, Info.owner, Info.names, Info.where]"
    )
    assert world.run(pool, code) == ["THE LAB", "rock", ["The Lab", "The Lab"], "in The Lab"]


def test_subscript_and_fstring(pool, world):
    code = "result = [this.items[1], f'{this.name} is in {this.location.name}']"
    assert world.run(pool, code) == [2, "rock is in The Lab"]


def test_mutating_methods_write_the_property_back_in_monty(pool, world):
    code = (
        "this.items.append(3)\n"
        "first = this.items.pop(0)\n"
        "this.items.extend([4, 5])\n"
        "this.items.sort(reverse=True)\n"
        "this.d['k'].append(2)\n"
        "this.d.update({'j': 0})\n"
        "result = [first, this.d.setdefault('z', 9), this.name.upper()]"
    )
    assert world.run(pool, code) == [1, 9, "ROCK"]
    assert world.db[1]["items"] == [5, 4, 3, 2]
    assert world.db[1]["d"] == {"k": [1, 2], "j": 0, "z": 9}
    assert world.log == [
        ("get", 1, "items"),
        ("set", 1, "items", [1, 2, 3]),
        ("get", 1, "items"),
        ("set", 1, "items", [2, 3]),
        ("get", 1, "items"),
        ("set", 1, "items", [2, 3, 4, 5]),
        ("get", 1, "items"),
        ("set", 1, "items", [5, 4, 3, 2]),
        ("get", 1, "d"),
        ("set", 1, "d", {"k": [1, 2]}),
        ("get", 1, "d"),
        ("set", 1, "d", {"k": [1, 2], "j": 0}),
        ("get", 1, "d"),
        ("set", 1, "d", {"k": [1, 2], "j": 0, "z": 9}),
        ("get", 1, "name"),
    ]


def test_item_assignment_writes_the_property_back_in_monty(pool, world):
    code = "this.items[0] = 7\nthis.items[1] += 10\nthis.d['k'][0] = 'x'\nthis.d['n'] = 1\nresult = None"
    world.run(pool, code)
    assert world.db[1]["items"] == [7, 12]
    assert world.db[1]["d"] == {"k": ["x"], "n": 1}
    assert [entry[0] for entry in world.log] == ["get", "set"] * 4


def test_a_change_made_while_the_arguments_are_evaluated_is_lost(pool, world):
    # Outer append reads this.items before evaluating the inner pop(0) argument, so write-back drops pop.
    world.run(pool, "this.items.append(this.items.pop(0))\nresult = None")
    assert world.db[1]["items"] == [1, 2, 1]


def test_a_method_called_on_an_object_valued_property_is_a_verb(pool, world):
    # this.location resolves to Obj(2), so .update(1) invokes #2's verb without writing this.location.
    assert world.run(pool, "result = this.location.update(1)") == ["update", [1], {}]
    assert world.log == [("get", 1, "location"), ("call", 2, "update", [1], {})]


def test_changes_through_a_native_receiver_stay_native(pool, world):
    code = (
        "class Bag:\n"
        "    def __init__(self):\n"
        "        self.items = [1]\n"
        "        self.d = {}\n"
        "b = Bag()\n"
        "b.items.append(2)\n"
        "b.items[0] = 0\n"
        "b.d['k'] = [b.items.pop()]\n"
        "b.d['k'].append(3)\n"
        "result = [b.items, b.d]"
    )
    assert world.run(pool, code) == [[0], {"k": [2, 3]}]
    assert world.log == []


def test_changes_in_a_class_body_and_a_comprehension_iterable_in_monty(pool, world):
    # Key and argument reference class-body locals that a lambda cannot close over directly.
    # (Monty only supports ``name = value`` targets in class bodies, not subscript assignment.)
    code = (
        "class Info:\n"
        "    key = 'k'\n"
        "    at = 0\n"
        "    got = this.d[key].pop(at)\n"
        "    more = [x * 2 for x in this.items.copy()]\n"
        "popped = [x for x in this.stack.pop()]\n"
        "result = [Info.got, Info.more, popped]"
    )
    assert world.run(pool, code) == [1, [2, 4], [3, 4]]
    assert world.db[1]["d"] == {"k": []}
    assert world.db[1]["stack"] == [[1, 2]]
