"""End-to-end attribute syntax tests across the rewriter, runtime, server, and permissions."""

import json

from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, WIZARD, add_verb

from moot.runtime import Runtime, objref
from moot.world import Server


def host_calls(server):
    """Wrap ``server.call`` to record every ``(fn, args)`` host call."""
    calls = []
    answer = server.call

    def call(fn, frame, args):
        calls.append((fn, args))
        return answer(fn, frame, args)

    server.call = call
    return calls


def test_property_reads_and_writes_are_permission_checked(server, db):
    db.add_prop(CLOCK, "label", "brass", owner=ALICE)
    add_verb(
        db,
        CLOCK,
        """
        def tamper(rock):
            this.label = 'polished ' + this.label
            out = [this.label, rock.description]
            try:
                rock.description = 'covered in graffiti'
                out.append('written')
            except PermissionError as e:
                out.append('denied: ' + str(e))
            return out
        """,
    )
    assert server.command(ALICE, CLOCK, "tamper", [objref(ROCK)]) == (
        "done",
        ["polished brass", "Smooth and unremarkable.", "denied: #4.description is not writable by #3"],
    )
    assert db.get_value(CLOCK, "label") == "polished brass"
    assert db.get_value(ROCK, "description") == "Smooth and unremarkable."

    # Uncaught denied write ends the verb with PermissionError.
    add_verb(db, CLOCK, "def deface(rock):\n    rock.description = 'x'\n")
    kind, text = server.command(ALICE, CLOCK, "deface", [objref(ROCK)])
    assert kind == "error"
    assert text.endswith("PermissionError: #4.description is not writable by #3")

    # Reads are also permission-checked: Alice's notes are private and this verb runs as Bob.
    bobs = db.create(ROCK, owner=BOB)
    add_verb(db, bobs, "def peek(whom):\n    return whom.notes\n", owner=BOB)
    kind, text = server.command(BOB, bobs, "peek", [objref(ALICE)])
    assert kind == "error"
    assert text.endswith("PermissionError: #3.notes is not readable by #6")


def test_augmented_assignment_persists(server, db):
    db.add_prop(CLOCK, "count", 0, owner=ALICE)
    db.add_prop(CLOCK, "log", [], owner=ALICE)
    add_verb(
        db,
        CLOCK,
        """
        def tick():
            this.count += 1
            this.log += ['tick ' + str(this.count)]
            return this.count
        """,
    )
    assert server.command(ALICE, CLOCK, "tick") == ("done", 1)
    assert server.command(ALICE, CLOCK, "tick") == ("done", 2)
    assert db.get_value(CLOCK, "count") == 2
    assert db.get_value(CLOCK, "log") == ["tick 1", "tick 2"]

    # Read succeeds but write-back is denied, leaving the property unchanged.
    add_verb(
        db,
        CLOCK,
        """
        def shout(rock):
            try:
                rock.description += '!'
            except PermissionError:
                return rock.description
        """,
    )
    assert server.command(ALICE, CLOCK, "shout", [objref(ROCK)]) == ("done", "Smooth and unremarkable.")


def test_changes_through_a_property_persist(server, db):
    db.add_prop(CLOCK, "items", [1, 2], owner=ALICE)
    db.add_prop(CLOCK, "d", {"log": []}, owner=ALICE)
    add_verb(
        db,
        CLOCK,
        """
        def stash():
            out = [this.items.append(5), this.items]
            this.items[0] = 5
            out.append(this.items)
            this.d['k'] = 1
            this.d['log'].append(1)
            y = this.items.pop()
            return out + [y, this.d]
        """,
    )
    assert server.command(ALICE, CLOCK, "stash") == (
        "done",
        [None, [1, 2, 5], [5, 2, 5], 5, {"log": [1], "k": 1}],
    )
    assert db.get_value(CLOCK, "items") == [5, 2]
    assert db.get_value(CLOCK, "d") == {"log": [1], "k": 1}


def test_other_methods_on_a_property_do_not_write(server, db):
    # Non-mutating methods on readable properties only read and never attempt a write-back.
    add_verb(
        db,
        CLOCK,
        """
        def shout(rock):
            return [rock.name.upper(), rock.description.split()[0], this.location.contents.index(rock)]
        """,
    )
    calls = host_calls(server)
    assert server.command(ALICE, CLOCK, "shout", [objref(ROCK)]) == ("done", ["A GREY ROCK", "Smooth", 2])
    assert [fn for fn, _ in calls] == ["_getprop"] * 4


def test_a_change_through_a_property_is_a_permission_checked_write(server, db):
    db.add_prop(ROCK, "tags", ["grey"], owner=WIZARD, perms="r")
    add_verb(
        db,
        CLOCK,
        """
        def tag(rock):
            out = []
            for change in [lambda: rock.tags.append('x'), lambda: rock.tags.sort()]:
                try:
                    change()
                except PermissionError as e:
                    out.append(str(e))
            try:
                rock.tags[0] = 'x'
            except PermissionError as e:
                out.append(str(e))
            return out + [rock.tags]
        """,
    )
    denied = "#4.tags is not writable by #3"
    assert server.command(ALICE, CLOCK, "tag", [objref(ROCK)]) == ("done", [denied, denied, denied, ["grey"]])
    assert db.get_value(ROCK, "tags") == ["grey"]


def test_a_list_held_by_a_player_defined_object_changes_natively(server, db):
    add_verb(
        db,
        CLOCK,
        """
        class Bag:
            def __init__(self):
                self.items = []

        def bag():
            b = Bag()
            b.items.append(this.name)
            b.items[0] = b.items[0].upper()
            b.items += ['x']
            return [b.items, b.items.pop()]
        """,
        name="bag",
    )
    calls = host_calls(server)
    # Plain Python object attributes mutate in place without copying, so pop() updates the returned list.
    assert server.command(ALICE, CLOCK, "bag") == ("done", [["A BRASS CLOCK"], "x"])
    assert calls == [("_getprop", [CLOCK, "name"])]


def test_chained_attributes(server, db):
    db.add_prop(ROOM, "visits", 0, owner=ALICE)  # Alice-owned property on the wizard's room.
    add_verb(
        db,
        CLOCK,
        """
        def where():
            this.location.visits += 1
            return [this.location.name, this.location.contents[0].name, player.location.location,
                    this.location.visits]
        """,
    )
    assert server.command(ALICE, CLOCK, "where") == ("done", ["The Lab", "Alice", None, 1])
    assert db.get_value(ROOM, "visits") == 1


def test_verb_call_with_keyword_arguments(server, db):
    add_verb(
        db,
        ROCK,
        """
        def weigh(unit='kg', *, precise=False):
            return [caller, unit, precise]
        """,
        owner=WIZARD,
    )
    add_verb(
        db,
        CLOCK,
        """
        def ask(rock):
            opts = {'precise': True}
            here = this.location
            return [rock.weigh('lb', precise=True), here.contents[2].weigh(), rock.weigh(*['g'], **opts)]
        """,
    )
    assert server.command(ALICE, CLOCK, "ask", [objref(ROCK)]) == (
        "done",
        [[objref(CLOCK), "lb", True], [objref(CLOCK), "kg", False], [objref(CLOCK), "g", True]],
    )


def test_native_str_list_and_dict_methods_are_untouched(server, db):
    add_verb(
        db,
        CLOCK,
        """
        def natives():
            name = this.name
            words = name.split()
            words.append('x-y'.replace('-', '+'))
            d = {'get': 1, 'call': 2}
            d.update({'set': 3})
            return [' '.join(words).upper(), words.index('brass'), d.get('get'), d.get('nope', 0),
                    sorted(d.keys()), list(d.items())[0], name.title(), d.pop('call'), d]
        """,
    )
    calls = host_calls(server)
    assert server.command(ALICE, CLOCK, "natives") == (
        "done",
        [
            "A BRASS CLOCK X+Y",
            1,
            1,
            0,
            ["call", "get", "set"],
            ["get", 1],
            "A Brass Clock",
            2,
            {"get": 1, "set": 3},
        ],
    )
    assert calls == [("_getprop", [CLOCK, "name"])]


def test_a_player_defined_class(server, db):
    add_verb(
        db,
        CLOCK,
        """
        class Tally:
            kind = 'tally'

            def __init__(self, start):
                self.n = start
                self.seen = []

            def add(self, thing):
                self.n += 1
                self.seen.append(thing.name)
                return self

        def tally():
            t = Tally(10)
            for thing in this.location.contents:
                t.add(thing)
            t.label = this.name
            t.n *= 2
            return [t.n, t.seen, t.label, t.kind.upper(), Tally.kind]
        """,
        name="tally",
    )
    calls = host_calls(server)
    assert server.command(ALICE, CLOCK, "tally") == (
        "done",
        [28, ["Alice", "Wizard", "a grey rock", "a brass clock"], "a brass clock", "TALLY", "tally"],
    )
    # Only MOO object accesses reach the host; Tally's attributes stay inside the sandbox.
    assert calls == [
        ("_getprop", [CLOCK, "location"]),
        ("_getprop", [ROOM, "contents"]),
        *[("_getprop", [oid, "name"]) for oid in (ALICE, WIZARD, ROCK, CLOCK)],
        ("_getprop", [CLOCK, "name"]),
    ]


def test_get_set_call_and_parent_written_in_a_verb_are_verb_calls(server, db):
    add_verb(db, ROCK, "def get(name):\n    return 'the get verb: ' + name\n", owner=WIZARD)
    add_verb(
        db,
        CLOCK,
        """
        def explicit(rock):
            out = [rock.get('name'), this('describe')]
            for attempt in [lambda: this.set('name', 'x'), lambda: this.call('tell'), lambda: this.parent()]:
                try:
                    attempt()
                except AttributeError as e:
                    out.append(str(e))
            return out
        """,
    )
    assert server.command(ALICE, CLOCK, "explicit", [objref(ROCK)]) == (
        "done",
        [
            "the get verb: name",
            "a brass clock. You see nothing special.",
            "#5 has no verb 'set'",
            "#5 has no verb 'call'",
            "#5 has no verb 'parent'",
        ],
    )


BROKEN = """
def broken():
    # Find the room first.
    here = this.location

    return here.nmae.upper()
"""


def test_a_traceback_from_attribute_syntax_names_the_verb(server, db):
    add_verb(db, CLOCK, BROKEN)
    kind, text = server.command(ALICE, CLOCK, "broken")
    assert kind == "error"
    assert ", in broken\n" in text
    assert 'File "#5.broken", line ' in text
    assert text.endswith("AttributeError: #2 has no property 'nmae'")


def test_a_traceback_gives_the_line_in_the_original_source(server, db):
    add_verb(db, CLOCK, BROKEN)
    kind, text = server.command(ALICE, CLOCK, "broken")
    assert 'File "#5.broken", line 6, in broken' in text
    # Runtime entry call wrapper is stripped from tracebacks.
    assert "in <module>" not in text and "__entry__" not in text


NESTED = """
def count(things, this):
    total = 0
    # Skip ourselves.

    for thing in things:
        if thing != this:

            # Only the a-things.
            if thing.name.startswith('a'):
                total += len(thing.nmae)
    return total

def nested():
    # Delegate.
    return count(this.location.contents, this)
"""


def test_a_traceback_from_nested_blocks_gives_the_source_lines(server, db):
    add_verb(db, CLOCK, NESTED, name="nested")
    kind, text = server.command(ALICE, CLOCK, "nested")
    assert kind == "error"
    assert 'File "#5.nested", line 16, in nested' in text
    assert 'File "#5.nested", line 11, in count' in text
    assert text.endswith("AttributeError: #4 has no property 'nmae'")


EXPANDED = """
def expanded(rock):
    # Each of these assignments becomes several statements.
    this.label = this.count = 1
    this.count += 1

    rock.description = 'try ' + str(this.count)
"""


def test_a_traceback_after_expanded_assignments_gives_the_source_line(server, db):
    db.add_prop(CLOCK, "label", "brass", owner=ALICE)
    db.add_prop(CLOCK, "count", 0, owner=ALICE)
    add_verb(db, CLOCK, EXPANDED)
    kind, text = server.command(ALICE, CLOCK, "expanded", [objref(ROCK)])
    assert kind == "error"
    assert 'File "#5.expanded", line 7, in expanded' in text
    assert text.endswith("PermissionError: #4.description is not writable by #3")
    assert db.get_value(CLOCK, "count") == 2


NAPPER = """
def napper():
    # Sleep first.

    suspend(0)

    # Then fail.
    return this.nmae
"""


def test_a_traceback_from_a_restored_task_gives_the_source_line(pool, server, db):
    add_verb(db, CLOCK, NAPPER)
    assert server.command(ALICE, CLOCK, "napper") == ("suspended", 0.0)
    record = json.loads(json.dumps(db.tasks[0]))
    assert record["frames"][0]["line_map"][:3] == [2, 5, 8]

    db.tasks = [record]
    fresh = Server(db, Runtime(pool))
    [(_task, (kind, text))] = fresh.run_pending(now=record["resume_at"])
    assert kind == "error"
    assert 'File "#5.napper", line 8, in napper' in text
    assert text.endswith("AttributeError: #5 has no property 'nmae'")


def test_a_traceback_quotes_each_line_of_a_verb_as_its_author_wrote_it(pool, server, db):
    # Tracebacks substitute original source lines instead of rewritten isinstance(...) code and drop
    # caret underlines that pointed into rewritten column offsets.
    add_verb(db, CLOCK, BROKEN)
    kind, text = server.command(ALICE, CLOCK, "broken")
    assert kind == "error"
    assert text.split("\n") == [
        "Traceback (most recent call last):",
        '  File "#5.broken", line 6, in broken',
        "    return here.nmae.upper()",
        "AttributeError: #2 has no property 'nmae'",
    ]
    # Works across nested frames and blocks.
    add_verb(db, CLOCK, NESTED, name="nested")
    kind, text = server.command(ALICE, CLOCK, "nested")
    assert "    return count(this.location.contents, this)\n" in text
    assert "    total += len(thing.nmae)\n" in text and "isinstance" not in text
    # Restored suspended tasks preserve original source lines via the saved "written" map.
    add_verb(db, CLOCK, NAPPER)
    assert server.command(ALICE, CLOCK, "napper") == ("suspended", 0.0)
    record = json.loads(json.dumps(db.tasks[0]))
    assert record["frames"][0]["written"] == {"8": "return this.nmae"}  # Only rewritten lines are saved.
    db.tasks = [record]
    fresh = Server(db, Runtime(pool))
    [(_task, (kind, text))] = fresh.run_pending(now=record["resume_at"])
    assert text.split("\n")[1:3] == ['  File "#5.napper", line 8, in napper', "    return this.nmae"]
    # Legacy serialized tasks without "written" fall back to showing rewritten source.
    assert server.command(ALICE, CLOCK, "napper") == ("suspended", 0.0)
    record = json.loads(json.dumps(db.tasks[0]))
    del record["frames"][0]["written"]
    db.tasks = [record]
    [(_task, (kind, text))] = Server(db, Runtime(pool)).run_pending(now=record["resume_at"])
    assert "isinstance" in text and text.endswith("AttributeError: #5 has no property 'nmae'")


LOOKER = """
def looker():
    return [look(#23)]
"""


def test_a_verb_that_does_not_parse_with_an_object_number_in_it_says_to_write_obj(server, db):
    # '#' starts a Python comment, so look(#23) leaves '(' unclosed; surface a hint to use Obj(23).
    add_verb(db, CLOCK, LOOKER)
    kind, text = server.command(ALICE, CLOCK, "looker")
    assert kind == "error"
    assert text.split("\n")[-1] == (
        "SyntaxError: '(' was never closed. #23 starts a comment in code, so write Obj(23) instead."
    )
