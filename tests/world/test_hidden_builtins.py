"""Tests for the ``builtin-hidden`` diagnostic warning when a local binding shadows a called builtin.

Covers Python scoping rules, merging guidance into ty call errors, matching Monty's callable builtins,
and ensuring no core or bundled verb triggers the warning.
"""

from __future__ import annotations

import builtins
import re
import textwrap

import pytest

from moot.bundled import PROVIDERS
from moot.core import build_world, make_player
from moot.runtime import objref
from moot.world import DB, Server, typecheck

SYS = 0
HIDDEN = "builtin-hidden"


@pytest.fixture
def world() -> tuple[DB, int, int]:
    """Create a core world with Alice carrying a brass lamp; return ``(db, alice_id, lamp_id)``."""
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    lamp = db.create(db.get_value(SYS, "thing")["__obj__"], owner=alice)
    db.set_value(lamp, "name", "brass lamp")
    db.set_value(lamp, "location", objref(alice))
    db.set_value(alice, "contents", [objref(lamp)])
    db.drain_changes()
    return db, alice, lamp


@pytest.fixture
def server(world, runtime) -> Server:
    return Server(world[0], runtime)


@pytest.fixture
def lamp(world) -> int:
    return world[2]


def check(server: Server, oid: int, source: str) -> list[dict]:
    """Type-check ``source`` on ``lamp`` using its first ``def`` name and return diagnostics."""
    source = textwrap.dedent(source).lstrip()
    verb = re.search(r"^def (\w+)", source, re.M)[1]
    return server.check_verb(oid, verb, source, [])


def told(found: list[dict]) -> list[str]:
    """Extract the ``builtin-hidden`` explanation suffix from each diagnostic in ``found``."""
    out = []
    for d in found:
        at = d["message"].find(" hides the builtin ")
        if at >= 0:
            out.append(d["message"][d["message"].rfind("The ", 0, at) :])
    return out


# -- binding forms and Python scoping rules -------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "words"),
    [
        (
            """
            def rub(owner):
                return owner(this)
            """,
            "The parameter owner on line 1 hides the builtin owner(), so owner(...) here calls the "
            "parameter. Rename it.",
        ),
        (
            """
            def rub():
                owner = this
                return owner(this)
            """,
            "The local owner on line 2 hides the builtin owner(), so owner(...) here calls the local. "
            "Rename it.",
        ),
        (
            """
            def rub():
                for str in ['a', 'b']:
                    player.tell(str(1))
            """,
            "The loop variable str on line 2 hides the builtin str(), so str(...) here calls the loop "
            "variable. Rename it.",
        ),
        (
            """
            def rub():
                _show(this)

            def _show(box):
                with box as len:
                    return len(box)
            """,
            "The local len on line 5 hides the builtin len(), so len(...) here calls the local. Rename it.",
        ),
        (
            """
            def rub():
                def sorted(things):
                    return things
                return sorted([2, 1])
            """,
            "The function sorted on line 2 hides the builtin sorted(), so sorted(...) here calls the "
            "function. Rename it.",
        ),
        (
            """
            from math import pow

            def rub():
                return pow(2, 3)
            """,
            "The import pow on line 1 hides the builtin pow(), so pow(...) here calls the import. Rename it.",
        ),
        (
            """
            def rub():
                return [str(1) for str in ['a', 'b']]
            """,
            "The loop variable str hides the builtin str(), so str(...) here calls the loop variable. "
            "Rename it.",
        ),
        (
            """
            def rub():
                try:
                    pass
                except ValueError as str:
                    return str('x')
            """,
            "The local str on line 4 hides the builtin str(), so str(...) here calls the local. Rename it.",
        ),
        (
            """
            def rub():
                if (len := 3) > 2:
                    return len('abc')
            """,
            "The local len on line 2 hides the builtin len(), so len(...) here calls the local. Rename it.",
        ),
        (
            """
            def rub():
                _remember()
                return sorted([2, 1])

            def _remember():
                global sorted
                sorted = 1
            """,
            "The global sorted on line 7 hides the builtin sorted(), so sorted(...) here calls the global. "
            "Rename it.",
        ),
        (
            """
            def move():
                move(this, player)
            """,
            "The verb move hides the builtin move(), so move(...) here calls the verb itself. Rename it.",
        ),
    ],
    ids=[
        "parameter",
        "local",
        "for",
        "with",
        "def",
        "import",
        "comprehension",
        "except",
        "walrus",
        "global",
        "verb",
    ],
)
def test_each_kind_of_binding_hides_a_builtin_from_a_call_of_it(server, lamp, source, words):
    found = check(server, lamp, source)
    assert told(found) == [words], found


def test_a_prelude_builtin_and_a_python_builtin_each_warn(server, lamp):
    # Untyped helper parameters trigger standalone builtin-hidden warnings (no ty error to merge into).
    found = check(
        server,
        lamp,
        """
        def rub():
            _f(this, [])

        def _f(owner, list):
            player.tell(name_of(owner(this)))
            return list(range(3))
        """,
    )
    assert told(found) == [
        "The parameter owner on line 4 hides the builtin owner(), so owner(...) here calls the parameter. "
        "Rename it.",
        "The parameter list on line 4 hides the builtin list(), so list(...) here calls the parameter. "
        "Rename it.",
    ]
    assert [d["code"] for d in found] == [HIDDEN, HIDDEN]


@pytest.mark.parametrize(
    "source",
    [
        # Reading a shadowing variable without calling it emits no warning.
        """
        def rub(owner):
            player.tell(name_of(owner))
            list = [1]
            return list
        """,
        # Separate function scopes do not shadow each other.
        """
        def rub():
            list = [3]
            return _count(list)

        def _count(items):
            return len(list(items)) + len(children(this))

        def _other(children):
            return children
        """,
        # Unbound 'global' declaration still resolves to the builtin.
        """
        def rub():
            global sorted
            return sorted([2, 1])
        """,
        # A local in one function does not shadow a 'global' reference in a sibling helper.
        """
        def rub():
            sorted = [2, 1]
            return _sort(sorted)

        def _sort(items):
            global sorted
            return sorted(items)
        """,
        # Attribute method calls (obj.owner()) are not builtin calls.
        """
        def rub(owner):
            thing = owner
            return thing.owner(owner)
        """,
        # Calling a non-builtin local emits no warning.
        """
        def rub(glow):
            return glow('brightly')
        """,
        # Class-body assignments are not enclosing scopes for methods.
        """
        class Box:
            def list(self):
                return []

            def all(self):
                return list(range(2))

        def rub():
            return Box().all()
        """,
        # Type annotations are not runtime calls, so they do not trigger builtin-hidden.
        """
        def rub():
            return _f('a')

        def _f(str, n: str(1) = 0) -> str(2):
            return str
        """,
        # Lambda parameters and comprehension targets stay scoped to their expression.
        """
        def rub():
            f = lambda str: str
            names = [str for str in ['a']]
            return str(f(1)) + str(names)
        """,
    ],
    ids=[
        "read",
        "another-function",
        "global",
        "global-elsewhere",
        "attribute",
        "no-builtin",
        "class",
        "annotation",
        "lambda",
    ],
)
def test_a_binding_hides_a_builtin_only_from_a_call_its_scope_reaches(server, lamp, source):
    found = check(server, lamp, source)
    assert not told(found) and HIDDEN not in [d["code"] for d in found], found


def test_a_comprehensions_first_iterable_is_read_in_the_scope_around_it(server, lamp):
    # Outermost comprehension iterable runs in the enclosing scope; body runs in comprehension scope.
    found = check(server, lamp, "def rub():\n    return [len(1) for len in len(['a'])]\n")
    assert [(d["line"], d["col"]) for d in found if told([d])] == [(2, 13)]


# -- diagnostic spans and merging with ty errors --------------------------------------------------------


def test_the_warning_is_at_the_called_name_and_names_the_binding(server, lamp):
    source = "def rub():\n    _f(this)\n\ndef _f(owner):\n"
    source += "    player.tell('☃ é'); player.tell(name_of(owner(this)))\n"
    assert check(server, lamp, source) == [
        {
            "line": 5,
            "col": 45,  # 1-based Unicode code-point column of 'owner' in owner(this)
            "end_line": 5,
            "end_col": 50,
            "message": "The parameter owner on line 4 hides the builtin owner(), so owner(...) here calls "
            "the parameter. Rename it.",
            "severity": "warning",
            "code": HIDDEN,
        }
    ]


def test_a_ty_error_in_the_call_says_why_after_its_own_words_in_place_of_the_warning(server, lamp):
    # Calling a shadowing str merges the hint into ty's call error and preserves error severity.
    found = check(server, lamp, "def rub():\n    for str in ['a']:\n        player.tell(str(1))\n")
    assert found == [
        {
            "line": 3,
            "col": 21,
            "end_line": 3,
            "end_col": 27,
            "message": 'Object of type `Literal["a"]` is not callable. The loop variable str on line 2 hides '
            "the builtin str(), so str(...) here calls the loop variable. Rename it.",
            "severity": "error",
            "code": "call-non-callable",
        }
    ]
    # Calling a shadowing Obj with an Obj merges the hint into ty's argument-type error.
    [d] = check(server, lamp, "def rub(owner):\n    return owner(this)\n")
    assert (d["code"], d["severity"]) == ("invalid-argument-type", "error")
    assert (d["line"], d["col"], d["end_col"]) == (2, 18, 22)  # span points to 'this' in owner(this)
    assert d["message"] == (
        f"Argument to bound method `Obj.__call__` is incorrect: Expected `str`, found `brass lamp #{lamp}`. "
        "The parameter owner on line 1 hides the builtin owner(), so owner(...) here calls the parameter. "
        "Rename it."
    )
    # Builtin-hidden hint replaces the generic 'annotate as str' hint when the callee is shadowed.
    [d] = check(server, lamp, "def rub(thing, owner):\n    return owner(thing)\n")
    assert d["message"] == (
        "Argument to bound method `Obj.__call__` is incorrect: Expected `str`, found `Obj`. The parameter "
        "owner on line 1 hides the builtin owner(), so owner(...) here calls the parameter. Rename it."
    )
    # Errors inside nested argument calls remain separate diagnostics.
    found = check(server, lamp, "def rub(owner):\n    return owner(this, len(1, 2))\n")
    assert [d["code"] for d in found if told([d])] == ["invalid-argument-type"]
    assert "too-many-positional-arguments" in [d["code"] for d in found if not told([d])]
    # Calling a shadowing Obj with a str passes ty (verb call syntax), so a standalone warning is emitted.
    [d] = check(server, lamp, "def rub(owner):\n    return owner('describe')\n")
    assert (d["code"], d["severity"], d["line"], d["col"]) == (HIDDEN, "warning", 2, 12)


def test_the_verb_saves_with_the_warning(server, world):
    db, alice, lamp = world
    source = "def rub():\n    return _f(this)\n\ndef _f(owner):\n    return owner('describe')\n"
    [d] = server.save_verb(alice, lamp, "rub", source)
    assert (d["code"], d["severity"]) == (HIDDEN, "warning")
    assert db.objects[lamp]["verbs"]["rub"]["code"] == source


# -- callable builtins list consistency ---------------------------------------------------------------


def test_python_builtins_are_those_monty_provides_and_its_checker_knows(pool, server, lamp):
    # Probe Monty directly for every callable Python builtin it provides.
    callables = sorted(n for n in dir(builtins) if not n.startswith("_") and callable(getattr(builtins, n)))
    probe = "had = []\n"
    for name in callables:
        probe += f"try:\n    {name}\n    had.append({name!r})\nexcept NameError:\n    pass\n"
    with pool.checkout() as session:
        provided = set(session.feed_run(probe + "had\n"))
    assert {"len", "str", "getattr", "open"} <= provided and not {"input", "callable"} & provided
    # Intersect with builtins recognized by the type checker.
    source = "def probe():\n    return [" + ", ".join(sorted(provided)) + "]\n"
    found = server.check_verb(lamp, "probe", source)
    assert {d["code"] for d in found} == {"unresolved-reference"}
    unknown = {re.search(r"`(\w+)`", d["message"])[1] for d in found}
    assert "open" not in unknown
    assert typecheck.PYTHON_BUILTINS == provided - unknown


def test_the_builtins_are_the_preludes_and_pythons_but_what_only_types_a_slot():
    names = typecheck.BUILTIN_NAMES
    assert {"owner", "parent", "make_text", "fill", "Text", "Failure", "getattr", "format"} <= names
    assert typecheck.PYTHON_BUILTINS <= names
    assert not {"Re", "Person", "Player", "Annotated", "this", "player", "sys", "Obj"} & names


# -- core and bundled verbs ---------------------------------------------------------------------------


def test_no_verb_of_the_core_or_of_a_bundled_package_hides_a_builtin_it_calls(server, world):
    db = world[0]
    checked = []
    for oid, o in db.objects.items():
        for name, record in o["verbs"].items():
            found = server.check_verb(oid, name, record["code"])
            assert not told(found) and HIDDEN not in [d["code"] for d in found], f"#{oid}.{name}"
            checked.append(oid)
    bundled = {db.get_value(SYS, key)["__obj__"] for key in PROVIDERS}
    assert {oid for oid in bundled if db.objects[oid]["verbs"]} <= set(checked)  # includes bundled verbs
    assert len(checked) > 130
