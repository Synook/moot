"""Host-function operations: introspection, match_things, recycle, chparent, chown, and presence."""

from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD, add_verb
from world_helpers import attempts, place

from moot.runtime import objref
from moot.world import permissions
from moot.world import server as server_module
from moot.world.db import INHERIT

# -- introspection: verbs() and properties() ------------------------------------------------------


def test_verbs_and_properties_name_what_the_caller_may_see_and_read(server, db):
    db.add_verb(CLOCK, "wind", "def wind():\n    pass\n", owner=ALICE, perms="")  # private to Alice
    db.add_verb(CLOCK, "chime", "def chime():\n    pass\n", owner=ALICE, perms="x")
    db.add_verb(CLOCK, "tell", "def tell(text):\n    pass\n", owner=ALICE, perms="")  # shadows root.tell
    db.add_prop(CLOCK, "secret", 1, owner=ALICE, perms="")
    db.add_prop(CLOCK, "hands", 2, owner=ALICE, perms="r")
    look = "def look(what):\n    return [verbs(what), properties(what)]\n"
    for oid, owner in ((ROCK, BOB), (ROOM, ALICE)):
        db.add_verb(oid, "look", look, owner=owner, perms="x")
    bob_sees = server.command(BOB, ROCK, "look", [objref(CLOCK)]).detail
    alice_sees = server.command(ALICE, ROOM, "look", [objref(CLOCK)]).detail
    # properties() returns own properties first in insertion order, followed by inherited root properties.
    assert bob_sees == [["chime", "describe"], ["name", "location", "hands", "description", "contents"]]
    assert alice_sees == [
        ["wind", "chime", "tell", "describe"],
        ["name", "location", "secret", "hands", "description", "contents"],
    ]
    # Wizard verbs see all verbs and properties; Alice sees her own private entries.
    db.add_verb(WIZARD, "look", look, owner=WIZARD, perms="x")
    assert server.command(BOB, WIZARD, "look", [objref(CLOCK)]).detail == alice_sees
    assert "notes" in server.command(ALICE, ROOM, "look", [objref(ALICE)]).detail[1]
    assert "notes" not in server.command(BOB, ROCK, "look", [objref(ALICE)]).detail[1]
    attempts(db, CLOCK, "lambda: verbs(3),\nlambda: properties(Obj(99)),\nlambda: _verbs(10 ** 5000),")
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: verbs() needs an object, not int",
        "ValueError: #99 is not a valid object",
        "ValueError: an object id fits in 64 bits",
    ]


def test_delete_verb_removes_an_objects_own_verb_for_its_owner_the_objects_owner_or_a_wizard(server, db):
    # delete_verb() allows the verb owner, the object owner, or a wizard (no programmer grant needed).
    db.add_verb(CLOCK, "wind", "def wind():\n    pass\n", owner=ALICE, perms="rx")
    db.add_verb(CLOCK, "chime", "def chime():\n    pass\n", owner=ALICE, perms="rx")
    db.add_verb(CLOCK, "tick", "def tick():\n    pass\n", owner=BOB, perms="rx")
    db.add_verb(CLOCK, "tock", "def tock():\n    pass\n", owner=BOB, perms="rx")
    db.add_verb(CLOCK, "strike", "def strike():\n    pass\n", owner=WIZARD, perms="rx")
    db.add_verb(ROCK, "roll", "def roll():\n    pass\n", owner=WIZARD, perms="rx")
    remove = "def remove(what, name):\n    delete_verb(what, name)\n"
    for oid, owner in ((ROCK, BOB), (ROOM, ALICE), (WIZARD, WIZARD)):
        db.add_verb(oid, "remove", remove, owner=owner, perms="x")
    # Bob cannot delete verbs when he owns neither the object nor the verb.
    for oid, name in ((CLOCK, "wind"), (ROCK, "roll")):
        kind, text = server.command(BOB, ROCK, "remove", [objref(oid), name])
        refused = f"#{BOB} may not delete #{oid}.{name}, since neither the verb nor #{oid} is theirs"
        assert kind == "error" and f"PermissionError: {refused}" in text
        assert name in db.objects[oid]["verbs"]
    assert server.command(ALICE, ROOM, "remove", [objref(CLOCK), "wind"]) == ("done", None)  # Alice's verb
    assert server.command(BOB, ROCK, "remove", [objref(CLOCK), "tick"]) == ("done", None)  # Bob's own verb
    # Object owner can remove any verb on their object, including Bob's or a wizard's.
    for name in ("tock", "strike"):
        assert server.command(ALICE, ROOM, "remove", [objref(CLOCK), name]) == ("done", None), name
    assert server.command(BOB, WIZARD, "remove", [objref(CLOCK), "chime"]) == (
        "done",
        None,
    )  # wizard verb can remove any verb
    assert not {"wind", "chime", "tick", "tock", "strike"} & set(db.objects[CLOCK]["verbs"])
    # Inherited and nonexistent verbs cannot be deleted.
    kind, text = server.command(ALICE, WIZARD, "remove", [objref(CLOCK), "describe"])
    assert kind == "error" and f"AttributeError: #{CLOCK} has no verb 'describe' of its own" in text
    assert "describe" in db.objects[ROOT]["verbs"]
    attempts(
        db,
        CLOCK,
        "lambda: delete_verb(3, 'x'),\nlambda: delete_verb(this, 3),\nlambda: delete_verb(Obj(99), 'x'),"
        "\nlambda: _delete_verb(this.id, 'x' * 101),",
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: delete_verb() needs an object, not int",
        "TypeError: delete_verb() needs a verb's name as a str, not int",
        "ValueError: #99 is not a valid object",
        "ValueError: verb name is 101 characters long, and may be 100 at most",
    ]


def test_add_property_adds_to_what_the_verbs_owner_owns_as_the_editors_add_property_does(server, db):
    # add_property() enforces object ownership (or wizard) and rejects property/verb name collisions across
    # the inheritance hierarchy.
    add = (
        "def add(what, name, value, perms):\n"
        "    add_property(what, name, value, perms)\n"
        "    return getprop(what, name)\n"
    )
    for oid, owner in ((CLOCK, ALICE), (ROCK, BOB), (ROOM, WIZARD)):
        db.add_verb(oid, "add", add, owner=owner, perms="x")
    db.add_verb(CLOCK, "wind", "def wind():\n    pass\n", owner=ALICE, perms="rx")
    assert server.command(ALICE, CLOCK, "add", [objref(CLOCK), "mood", objref(ROCK), "rc"]) == (
        "done",
        objref(ROCK),
    )
    assert db.objects[CLOCK]["props"]["mood"] == {"value": objref(ROCK), "owner": ALICE, "perms": "rc"}
    for who, oid, args, error in [
        (
            BOB,
            ROCK,
            [objref(CLOCK), "x", 1, "r"],
            f"PermissionError: #{BOB} may not add properties to #{CLOCK}",
        ),
        (
            ALICE,
            CLOCK,
            [objref(CLOCK), "mood", 1, "r"],
            f"ValueError: #{CLOCK} has a property 'mood' already",
        ),
        (ALICE, CLOCK, [objref(CLOCK), "name", 1, "r"], f"has a property 'name' already, from #{ROOT}"),
        (ALICE, CLOCK, [objref(CLOCK), "wind", 1, "r"], "wind is a verb of this object already"),
        (ALICE, CLOCK, [objref(CLOCK), "class", 1, "r"], "a property's name is a Python identifier"),
        (ALICE, CLOCK, [objref(CLOCK), "x", 1, "rq"], "a property's perms are letters of 'rwc'"),
        (ALICE, CLOCK, [objref(CLOCK), "x", "x" * 70000, "r"], "that value is too large for #5.x"),
    ]:
        kind, text = server.command(who, oid, "add", args)
        assert kind == "error" and error in text, (args, text)
    assert "x" not in db.objects[CLOCK]["props"]
    # Wizard verbs can add properties to any object and own the new property.
    assert server.command(BOB, ROOM, "add", [objref(BOB), "score", 3, "r"]) == ("done", 3)
    assert db.objects[BOB]["props"]["score"]["owner"] == WIZARD
    attempts(
        db,
        CLOCK,
        "lambda: add_property(3, 'x', 1),\nlambda: add_property(this, 3, 1),\n"
        "lambda: add_property(this, 'nan', float('nan')),\n"
        "lambda: _add_property(this.id, 'x' * 101, 1, 'r'),",
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: add_property() needs an object, not int",
        "TypeError: add_property() needs a property's name as a str, not int",
        "ValueError: nan is not a value a property can hold",
        "ValueError: property name is 101 characters long, and may be 100 at most",
    ]


def test_property_info_says_who_owns_a_property_its_perms_and_its_definer_to_whoever_may_read_it(server, db):
    # property_info() returns owner (child owner for 'c' props), perms, and definer; raises PermissionError
    # if unreadable and AttributeError if undefined.
    db.add_prop(ROCK, "weight", 3, owner=WIZARD, perms="rc")
    db.add_prop(ROCK, "colour", "grey", owner=WIZARD, perms="r")
    db.add_prop(ROCK, "secret", "x", owner=WIZARD, perms="")
    pebble = db.create(ROCK, owner=ALICE)
    info_verb = "def info(what, name):\n    return property_info(what, name)\n"
    db.add_verb(CLOCK, "info", info_verb, owner=ALICE)

    def asked(oid: int, name: str):
        return server.command(ALICE, CLOCK, "info", [objref(oid), name])

    def info(owner: int, perms: str, definer: int) -> tuple[str, dict]:
        return "done", {"owner": objref(owner), "perms": perms, "definer": objref(definer)}

    assert asked(pebble, "weight") == info(ALICE, "rc", ROCK)
    assert asked(ROCK, "weight") == info(WIZARD, "rc", ROCK)
    assert asked(pebble, "colour") == info(WIZARD, "r", ROCK)  # without 'c', owner remains WIZARD
    assert asked(CLOCK, "name") == info(ALICE, "r", ROOT)
    for oid, name, error in [
        (ROCK, "secret", f"PermissionError: #{ROCK}.secret is not readable by #{ALICE}"),
        (pebble, "secret", f"PermissionError: #{pebble}.secret is not readable by #{ALICE}"),
        (ROCK, "nothing", f"AttributeError: #{ROCK} has no property 'nothing'"),
        (ROCK, "id", f"AttributeError: #{ROCK} has no property 'id'"),  # built-in .id is not a property
    ]:
        kind, text = asked(oid, name)
        assert kind == "error" and text.endswith(error), (name, text)
    # Wizard verbs can inspect any property.
    db.add_verb(ROOM, "info", info_verb, owner=WIZARD)
    assert server.command(ALICE, ROOM, "info", [objref(ROCK), "secret"]) == info(WIZARD, "", ROCK)
    attempts(
        db,
        CLOCK,
        "lambda: property_info(3, 'x'),\nlambda: property_info(this, 3),\n"
        "lambda: _property_info(this.id, 'x' * 101),",
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: property_info() needs an object, not int",
        "TypeError: property_info() needs a property's name as a str, not int",
        "ValueError: property name is 101 characters long, and may be 100 at most",
    ]


def test_add_verb_gives_an_override_with_no_commands_those_of_the_verb_it_overrides(server, db):
    # add_verb() on an inherited verb defaults to inheriting commands (commands=None).
    db.add_prop(ALICE, "grants", ["programmer"], owner=WIZARD, perms="r")
    db.add_verb(
        ROOT,
        "rub",
        "def rub():\n    pass\n",
        owner=WIZARD,
        commands=["rub <this>", "polish <this>"],
    )
    make = "def make(what, name, source):\n    add_verb(what, name, source)\n"
    db.add_verb(CLOCK, "make", make, owner=ALICE, perms="x")
    rub = "def rub():\n    player.tell('It shines.')\n    inherited()\n"
    assert server.command(ALICE, CLOCK, "make", [objref(CLOCK), "rub", rub]) == ("done", None)
    assert db.objects[CLOCK]["verbs"]["rub"]["commands"] is None
    assert server.run_command(ALICE, "polish clock") == ("done", None)
    assert server.drain() == [(ALICE, "It shines.")]
    db.set_verb(ROOT, "rub", commands=["rub <this>", "buff <this>"])
    assert server.run_command(ALICE, "buff clock") == ("done", None)
    assert server.drain() == [(ALICE, "It shines.")]


def test_verb_info_says_who_owns_a_verb_its_perms_and_its_definer_to_whoever_may_see_it(server, db):
    # verb_info() returns metadata for readable, callable, or owned verbs; raises PermissionError or
    # AttributeError otherwise.
    db.add_verb(ROCK, "chip", "def chip():\n    pass\n", owner=WIZARD, perms="rx")
    db.add_verb(ROCK, "hide", "def hide():\n    pass\n", owner=WIZARD, perms="")
    db.add_verb(ROCK, "call", "def call():\n    pass\n", owner=WIZARD, perms="x")
    pebble = db.create(ROCK, owner=ALICE)
    info_verb = "def info(what, name):\n    return verb_info(what, name)\n"
    db.add_verb(CLOCK, "info", info_verb, owner=ALICE)

    def asked(oid: int, name: str):
        return server.command(ALICE, CLOCK, "info", [objref(oid), name])

    def info(owner: int, perms: str, definer: int, source: int | None = None) -> tuple[str, dict]:
        said = {"owner": objref(owner), "perms": perms, "definer": objref(definer)}
        inherits = {
            "inherits": source is not None,
            "commands_from": None if source is None else objref(source),
        }
        return "done", {**said, **inherits}

    assert asked(pebble, "chip") == info(WIZARD, "rx", ROCK)
    assert asked(pebble, "call") == info(WIZARD, "x", ROCK)
    assert asked(CLOCK, "info") == info(ALICE, "x", CLOCK)
    for oid, name, error in [
        (pebble, "hide", f"PermissionError: #{ROCK}.hide is hidden from #{ALICE}"),
        (ROCK, "nothing", f"AttributeError: #{ROCK} has no verb 'nothing'"),
    ]:
        kind, text = asked(oid, name)
        assert kind == "error" and text.endswith(error), (name, text)
    db.add_verb(ROOM, "info", info_verb, owner=WIZARD)  # wizard verb inspects any verb
    assert server.command(ALICE, ROOM, "info", [objref(pebble), "hide"]) == info(WIZARD, "", ROCK)
    # Inherited command patterns report inherits=True and the effective patterns.
    db.set_verb(ROCK, "chip", commands=["chip <this>"])
    db.add_verb(pebble, "chip", "def chip():\n    pass\n", owner=ALICE, commands=INHERIT)
    assert asked(pebble, "chip") == info(ALICE, "x", pebble, ROCK)
    attempts(db, CLOCK, "lambda: verb_info(3, 'x'),\nlambda: verb_info(this, 3),\n")
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: verb_info() needs an object, not int",
        "TypeError: verb_info() needs a verb's name as a str, not int",
    ]


def test_add_verb_with_no_source_overrides_an_inherited_verb_with_one_that_passes_everything_on(server, db):
    # override_verb() creates a pass-through stub for an inherited readable verb on an owned object.
    db.add_prop(ALICE, "grants", ["programmer"], owner=WIZARD, perms="r")
    rub = 'def rub(how: str = "gently"):\n    """Rub it."""\n'
    rub += '    player.tell("Rubbed " + how + ".")\n'
    db.add_verb(ROOT, "rub", rub, owner=WIZARD, perms="rx", commands=["rub <this>", "rub <this> <how>"])
    db.add_verb(ROOT, "hush", "def hush():\n    pass\n", owner=WIZARD, perms="x")
    make = "def make(what, name):\n    add_verb(what, name, None)\n"
    db.add_verb(CLOCK, "make", make, owner=ALICE, perms="x")
    assert server.command(ALICE, CLOCK, "make", [objref(CLOCK), "rub"]) == ("done", None)
    record = db.objects[CLOCK]["verbs"]["rub"]
    assert (record["owner"], record["perms"], record["commands"]) == (ALICE, "rx", None)  # inherits commands
    assert record["code"].startswith('def rub(how: str = \'gently\'):\n    """Rub it."""\n')
    assert record["code"].endswith("    return inherited(how)\n")
    assert server.run_command(ALICE, "rub clock hard") == ("done", None)  # command still dispatches
    assert server.drain() == [(ALICE, "Rubbed hard.")]
    for who, args, error in [
        (ALICE, [objref(CLOCK), "rub"], f"ValueError: #{CLOCK} defines a verb 'rub' already"),
        (ALICE, [objref(CLOCK), "polish"], f"AttributeError: #{CLOCK} has no verb 'polish'"),
        (ALICE, [objref(CLOCK), "hush"], f"PermissionError: #{ROOT}.hush is not readable by #{ALICE}"),
        (
            ALICE,
            [objref(ROCK), "rub"],
            f"PermissionError: #{ALICE} may not add verbs to #{ROCK}, which is #{WIZARD}'s",
        ),
    ]:
        kind, text = server.command(who, CLOCK, "make", args)
        assert kind == "error" and text.endswith(error), (args, text)
    db.set_value(ALICE, "grants", [])
    kind, text = server.command(ALICE, CLOCK, "make", [objref(CLOCK), "hush"])
    assert kind == "error" and f"PermissionError: #{ALICE} needs the programmer grant" in text
    assert set(db.objects[CLOCK]["verbs"]) == {"make", "rub"}


def test_add_verb_adds_a_new_verb_for_a_programmer_who_owns_the_object_as_the_editor_does(server, db):
    # add_verb() requires programmer grant + ownership (or wizard), allows overriding inherited verbs, and
    # rejects overwriting existing own verbs.
    db.add_prop(ALICE, "grants", ["programmer"], owner=WIZARD, perms="r")
    make = "def make(what, name, source, commands):\n    add_verb(what, name, source, commands)\n"
    for oid, owner in ((CLOCK, ALICE), (ROCK, BOB), (ROOM, WIZARD)):
        db.add_verb(oid, "make", make, owner=owner, perms="x")
    db.add_prop(CLOCK, "mood", None, owner=ALICE)
    wind = "def wind():\n    player.tell('Tick.')\n"
    assert server.command(ALICE, CLOCK, "make", [objref(CLOCK), "wind", wind, ["wind <this>"]]) == (
        "done",
        None,
    )
    record = db.objects[CLOCK]["verbs"]["wind"]
    assert (record["owner"], record["perms"], record["commands"]) == (ALICE, "rx", ["wind <this>"])
    assert server.run_command(ALICE, "wind clock") == ("done", None)
    assert server.drain() == [(ALICE, "Tick.")]
    # Overriding an inherited verb succeeds; trying to add over an existing own verb fails.
    describe = "def describe():\n    return 'A clock.'\n"
    assert server.command(ALICE, CLOCK, "make", [objref(CLOCK), "describe", describe, []]) == ("done", None)
    assert db.objects[CLOCK]["verbs"]["describe"]["code"] == describe
    db.add_prop(BOB, "grants", ["programmer"], owner=WIZARD, perms="r")
    for who, oid, args, error in [
        (ALICE, CLOCK, [objref(CLOCK), "wind", wind, []], f"ValueError: #{CLOCK} has a verb 'wind' already"),
        (
            BOB,
            ROCK,
            [objref(CLOCK), "chime", wind, []],
            f"PermissionError: #{BOB} may not add verbs to #{CLOCK}",
        ),
        (ALICE, CLOCK, [objref(CLOCK), "mood", wind, []], "mood is a property of this object already"),
        (ALICE, CLOCK, [objref(CLOCK), "chime", wind, ["<x> chime"]], "must start with a command word"),
        (ALICE, CLOCK, [objref(CLOCK), "class", wind, []], "Python keeps class for itself"),
        (ALICE, CLOCK, [objref(CLOCK), "chime", "x" * 70000, []], "a verb's source is 70000 characters long"),
    ]:
        kind, text = server.command(who, oid, "make", args)
        assert kind == "error" and error in text, (args, text)
    assert db.objects[CLOCK]["verbs"]["wind"]["code"] == wind and "chime" not in db.objects[CLOCK]["verbs"]
    # Non-programmers cannot call add_verb() even on owned objects; wizard verbs can add anywhere.
    db.set_value(ALICE, "grants", [])
    kind, text = server.command(ALICE, CLOCK, "make", [objref(CLOCK), "chime", wind, []])
    assert kind == "error" and f"PermissionError: #{ALICE} needs the programmer grant" in text
    assert server.command(BOB, ROOM, "make", [objref(CLOCK), "chime", wind, []]) == ("done", None)
    assert db.objects[CLOCK]["verbs"]["chime"]["owner"] == WIZARD
    attempts(
        db,
        CLOCK,
        "lambda: add_verb(3, 'x', ''),\nlambda: add_verb(this, 3, ''),\n"
        "lambda: add_verb(this, 'x', 'def x(): pass', 'x <this>'),\n"
        "lambda: _add_verb(this.id, 'x', 3, []),\nlambda: _add_verb(this.id, 'x', '', [3]),",
        owner=WIZARD,
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: add_verb() needs an object, not int",
        "TypeError: add_verb() needs a verb's name as a str, not int",
        "TypeError: add_verb() takes its commands as a list of patterns, not one str",
        "TypeError: a verb's source must be a str, not int",
        "TypeError: a verb's commands are a list of patterns, each a str",
    ]


def test_set_verb_perms_changes_an_objects_own_verb_for_its_owner_or_a_wizard_who_programs(server, db):
    # set_verb_perms() requires programmer + verb ownership (or wizard), accepts only 'r'/'x' on own verbs.
    for who in (ALICE, BOB):
        db.add_prop(who, "grants", ["programmer"], owner=WIZARD, perms="r")
    wind = "def wind():\n    player.tell('Tick.')\n"
    db.add_verb(CLOCK, "wind", wind, owner=ALICE, perms="rx", commands=["wind <this>"])
    db.add_verb(CLOCK, "tick", "def tick():\n    pass\n", owner=BOB, perms="rx")
    hide = "def hide(what, name, perms):\n    set_verb_perms(what, name, perms)\n"
    for oid, owner in ((ROCK, BOB), (ROOM, ALICE), (WIZARD, WIZARD)):
        db.add_verb(oid, "hide", hide, owner=owner, perms="x")
    # Setting perms='x' hides source from other players while keeping the verb callable.
    assert server.command(ALICE, ROOM, "hide", [objref(CLOCK), "wind", "x"]) == ("done", None)
    record = db.objects[CLOCK]["verbs"]["wind"]
    assert (record["perms"], record["code"], record["owner"]) == ("x", wind, ALICE)
    assert record["commands"] == ["wind <this>"]
    assert server.command(BOB, CLOCK, "wind") == ("done", None)
    assert server.drain() == [(BOB, "Tick.")]
    assert not permissions.can_read_verb(db, BOB, record) and permissions.can_read_verb(db, ALICE, record)
    # Only the verb's owner (not even the object's owner) or a wizard can change verb perms.
    for who, at, name in ((BOB, ROCK, "wind"), (ALICE, ROOM, "tick")):
        kind, text = server.command(who, at, "hide", [objref(CLOCK), name, ""])
        assert kind == "error" and f"PermissionError: #{who} may not change #{CLOCK}.{name}" in text
    assert [db.objects[CLOCK]["verbs"][n]["perms"] for n in ("wind", "tick")] == ["x", "rx"]
    # Wizard verbs can change perms on any verb.
    assert server.command(BOB, WIZARD, "hide", [objref(CLOCK), "tick", "r"]) == ("done", None)
    assert db.objects[CLOCK]["verbs"]["tick"]["perms"] == "r"
    # Rejects inherited verbs, missing verbs, and invalid permission characters.
    for name, perms, error in [
        ("describe", "x", f"AttributeError: #{CLOCK} has no verb 'describe' of its own"),
        ("chime", "x", f"AttributeError: #{CLOCK} has no verb 'chime' of its own"),
        ("wind", "rw", "ValueError: a verb's perms are letters of 'rx'"),
        ("wind", "xx", "ValueError: a verb's perms are letters of 'rx'"),
    ]:
        kind, text = server.command(ALICE, ROOM, "hide", [objref(CLOCK), name, perms])
        assert kind == "error" and error in text, (name, perms, text)
    assert "describe" not in db.objects[CLOCK]["verbs"] and "chime" not in db.objects[CLOCK]["verbs"]
    # Requires the programmer grant even for own verbs.
    db.set_value(ALICE, "grants", [])
    kind, text = server.command(ALICE, ROOM, "hide", [objref(CLOCK), "wind", "rx"])
    assert kind == "error" and f"PermissionError: #{ALICE} needs the programmer grant" in text
    assert db.objects[CLOCK]["verbs"]["wind"]["perms"] == "x"
    attempts(
        db,
        CLOCK,
        "lambda: set_verb_perms(3, 'x', 'r'),\nlambda: set_verb_perms(this, 3, 'r'),\n"
        "lambda: set_verb_perms(this, 'wind', 3),\nlambda: set_verb_perms(Obj(99), 'x', 'r'),\n"
        "lambda: _set_verb_perms(this.id, 'wind', 'r' * 101),",
        owner=WIZARD,
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: set_verb_perms() needs an object, not int",
        "TypeError: set_verb_perms() needs a verb's name as a str, not int",
        "TypeError: set_verb_perms() takes the perms as a str of r and x, not int",
        "ValueError: #99 is not a valid object",
        "ValueError: perms is 101 characters long, and may be 100 at most",
    ]


def test_name_of_is_the_name_as_written_unless_a_get_name_below_the_root_gives_another(server, db):
    names = "def names(things):\n    return [name_of(t) for t in things]\n"
    for oid, owner in ((ALICE, ALICE), (BOB, BOB)):
        db.add_verb(oid, "names", names, owner=owner, perms="x")
    things = [objref(ROCK), objref(CLOCK)]
    stats = server.runtime.stats

    def asked(who):
        frames = stats["frames"]
        outcome = server.command(who, who, "names", [things])
        return outcome.detail, stats["frames"] - frames

    # Fast path: without a non-root get_display_name override, name_of() reads the DB without spawning frames.
    assert asked(ALICE) == (["a grey rock", "a brass clock"], 1)
    db.add_verb(
        ROOT, "get_display_name", "def get_display_name():\n    return 'root'\n", owner=WIZARD, perms="rx"
    )
    assert asked(ALICE) == (["a grey rock", "a brass clock"], 1)
    # Custom get_display_name overrides below root are called normally.
    db.add_verb(
        CLOCK,
        "get_display_name",
        "def get_display_name():\n    return this.name + ', ticking for ' + caller.name\n",
        owner=ALICE,
        perms="rx",
    )
    assert asked(ALICE) == (["a grey rock", "a brass clock, ticking for Alice"], 2)
    # Raising, non-str, or non-callable get_display_name falls back to the raw DB name.
    db.add_verb(
        ROCK, "get_display_name", "def get_display_name():\n    return 1 / 0\n", owner=WIZARD, perms="rx"
    )
    assert asked(BOB)[0] == ["a grey rock", "a brass clock, ticking for Bob"]
    db.set_verb(CLOCK, "get_display_name", perms="r")  # non-x: callable only by Alice or wizard
    assert asked(BOB)[0] == ["a grey rock", "a brass clock"]
    assert asked(ALICE)[0] == ["a grey rock", "a brass clock, ticking for Alice"]
    db.set_verb(CLOCK, "get_display_name", code="def get_display_name():\n    return 5\n")
    assert asked(ALICE)[0] == ["a grey rock", "a brass clock"]
    attempts(db, CLOCK, "lambda: name_of(3),\nlambda: name_of(Obj(99)),\nlambda: _name_of(10 ** 5000),")
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: name_of() needs an object, not int",
        "ValueError: #99 is not a valid object",
        "ValueError: an object id fits in 64 bits",
    ]
    # Explicit fail() inside get_display_name propagates Failure to the caller.
    db.set_verb(
        ROCK, "get_display_name", code="def get_display_name():\n    fail('The rock will not say.')\n"
    )
    assert server.command(BOB, BOB, "names", [things]) == ("failed", "The rock will not say.")
    db.add_verb(
        BOB,
        "named",
        "def named(thing):\n    try:\n        return name_of(thing)\n"
        "    except Failure as e:\n        return 'no name: ' + str(e)\n",
        owner=BOB,
    )
    assert server.command(BOB, BOB, "named", [objref(ROCK)]) == ("done", "no name: The rock will not say.")


def test_exits_of_and_notify_location_check_what_they_are_given_and_who_asks(server, db):
    # notify_location() works only for wizard verbs or the target player's own verbs.
    tries = [
        "exits_of(Obj(2))",
        "exits_of('north')",
        "exits_of(Obj(99))",
        "_exits_of(10 ** 5000)",
        "notify_location('the Lab')",
        "notify_location(Obj(99))",
        "_notify_location(10 ** 5000)",
        "notify_location(Obj(2))",
        "notify_location(player)",
    ]
    attempts(db, CLOCK, "".join(f"lambda: {each},\n" for each in tries))
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "ok",
        "TypeError: exits_of() needs an object, not str",
        "ValueError: #99 is not a valid object",
        "ValueError: an object id fits in 64 bits",
        "TypeError: notify_location() needs an object, not str",
        "ValueError: #99 is not a valid object",
        "ValueError: an object id fits in 64 bits",
        f"PermissionError: #{ALICE} may not tell #{ROOM} where anyone is: only a wizard's verb may",
        "ok",  # Alice's verb targeting herself succeeds
    ]


def test_name_of_remembers_the_name_a_get_name_gave_the_tasks_player_while_they_are_present(
    server, db, monkeypatch
):
    # name_of() caches valid custom display names per connected player for command parsing; invalid, blank,
    # unchanged, or errored results clear any previously cached name.
    names = "def names(things):\n    return [name_of(t) for t in things]\n"
    for oid in (ALICE, BOB):
        db.add_verb(oid, "names", names, owner=oid, perms="x")
    present = {ALICE, BOB}
    server.presence = lambda oid: (0.0, 0.0) if oid in present else None
    db.add_prop(ROCK, "shows", "a pebble", owner=WIZARD)
    hook = "def get_display_name():\n    return this.shows if player == Obj(3) else this.name\n"
    db.add_verb(ROCK, "get_display_name", hook, owner=WIZARD, perms="rx")

    def shown(who, *things):
        server.command(who, who, "names", [[objref(t) for t in things]])
        return server.shown_names(who)

    assert server.shown_names(ALICE) == {}  # cache starts empty
    assert shown(ALICE, ROCK, CLOCK) == {ROCK: "a pebble"}  # raw name is not cached
    assert shown(BOB, ROCK) == {}  # Bob got raw name, so not cached
    db.set_value(ROCK, "shows", "a stone")
    assert shown(ALICE, ROCK) == {ROCK: "a stone"}  # newer display name replaces older
    # Blank, oversized, raw, or non-str results clear any cached display name.
    for value in ["  ", "x" * (server_module.SHOWN_NAME_MOST + 1), "a grey rock", 5]:
        db.set_value(ROCK, "shows", value)
        assert shown(ALICE, ROCK) == {}, value
        db.set_value(ROCK, "shows", "a stone")
        assert shown(ALICE, ROCK) == {ROCK: "a stone"}
    # Errors, fail(), permission denial, or removing get_display_name also clear the cache.
    for code, perms in [
        ("def get_display_name():\n    return 1 / 0\n", "rx"),
        ("def get_display_name():\n    fail('No.')\n", "rx"),
        (hook, "r"),
    ]:
        db.set_verb(ROCK, "get_display_name", code=code, perms=perms)
        assert shown(ALICE, ROCK) == {}, code
        db.set_verb(ROCK, "get_display_name", code=hook, perms="rx")
        assert shown(ALICE, ROCK) == {ROCK: "a stone"}
    db.remove_verb(ROCK, "get_display_name")
    assert shown(ALICE, ROCK) == {}
    db.add_verb(ROCK, "get_display_name", hook, owner=WIZARD, perms="rx")
    # Offline players do not accumulate cached display names.
    present.discard(ALICE)
    assert shown(ALICE, ROCK) == {}
    present.add(ALICE)
    assert shown(ALICE, ROCK) == {ROCK: "a stone"}
    # shown_names() returns a defensive copy and clears on player disconnect.
    server.shown_names(ALICE)[ROCK] = "a forgery"
    assert server.shown_names(ALICE) == {ROCK: "a stone"}
    server.disconnected(ALICE)
    assert server.shown_names(ALICE) == {}
    # Cached display names per player use LRU eviction capped at SHOWN_KEPT.
    from moot.world.server import dispatch as dispatch_module

    assert 100 <= server_module.SHOWN_KEPT <= 1000
    monkeypatch.setattr(dispatch_module, "SHOWN_KEPT", 3)
    marked = db.create(ROOT, owner=WIZARD)
    db.add_verb(
        marked, "get_display_name", "def get_display_name():\n    return 'a ' + this.name\n", owner=WIZARD
    )
    beads = []
    for word in ("red", "blue", "green", "gold"):
        bead = db.create(marked, owner=WIZARD)
        db.add_prop(bead, "name", word + " bead", owner=WIZARD)
        beads.append(bead)
    red, blue, green, gold = beads
    assert shown(ALICE, red, blue, green, red, gold) == {
        green: "a green bead",
        red: "a red bead",  # refreshed more recently than blue
        gold: "a gold bead",
    }
    # Recycling an object removes it from every player's display-name cache.
    shown(BOB, red)
    server.recycle(WIZARD, red)
    assert red not in server.shown_names(ALICE) and server.shown_names(BOB) == {}


# -- match_things() --------------------------------------------------------------------------------

# Helper verb returning matched object IDs from match_things().
MATCH = "def match(text, things):\n    return [t.id for t in match_things(text, things)]\n"


def matcher(server, db, *owners):
    """Install ``match`` on each owner in ``owners`` and return a helper calling ``match_things()``."""
    for oid in owners:
        db.add_verb(oid, "match", MATCH, owner=oid, perms="x")

    def match(player, on, text, things):
        outcome = server.command(player, on, "match", [text, [objref(t) for t in things]])
        assert outcome.kind == "done", outcome
        return outcome.detail

    return match


def test_match_things_names_by_name_or_alias_in_full_before_the_start_of_one_and_checks_its_arguments(
    server, db
):
    match = matcher(server, db, ALICE)
    db.add_prop(ROCK, "aliases", ["stone", 7, " "], owner=WIZARD, perms="r")
    pebble = db.create(ROOT, owner=ALICE)
    db.add_prop(pebble, "name", "a grey pebble", owner=ALICE, perms="r")
    things = [ROCK, CLOCK, pebble]
    for text, found in [
        ("a grey rock", [ROCK]),
        ("A  Grey ROCK", [ROCK]),  # case- and spacing-insensitive
        ("grey", [ROCK, pebble]),  # ambiguous word prefix returns all matches
        ("gr ro", [ROCK]),  # multi-word prefix match
        ("stone", [ROCK]),  # an alias
        ("st", [ROCK]),
        ("a grey pebble", [pebble]),
        ("clock", [CLOCK]),
        ("", []),
        ("   ", []),
        ("rock clock", []),
        ("7", []),  # non-str aliases are ignored
        ("the stone", [ROCK]),  # strips leading article when needed
        ("an pebble", [pebble]),
        ("the", []),
    ]:
        assert match(ALICE, ALICE, text, things) == found, text
    # Exact full-name match takes precedence over prefix match on another object.
    db.add_prop(CLOCK, "aliases", ["a grey rocking clock"], owner=ALICE, perms="r")
    assert match(ALICE, ALICE, "a grey rock", things) == [ROCK]
    assert match(ALICE, ALICE, "a grey rocki", things) == [CLOCK]
    # Recycled objects never match; duplicate inputs are returned as provided.
    db.recycle(pebble)
    assert match(ALICE, ALICE, "grey", [pebble, ROCK, ROCK]) == [ROCK, ROCK]
    attempts(
        db,
        CLOCK,
        """
        lambda: match_things('rock', [3]),
        lambda: match_things('rock', 3),
        lambda: _match_things(5, []),
        lambda: _match_things('rock', 5),
        lambda: _match_things('rock', ['a']),
        lambda: _match_things('rock', [10 ** 5000]),
        lambda: _match_things('x' * 5000, []),
        """,
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: match_things() needs a list of objects, not of int",
        "TypeError: 'int' object is not iterable",
        "TypeError: match_things()'s text must be a str, not int",
        "TypeError: match_things() takes a list of objects, not int",
        "TypeError: expected an object id, not str",
        "ValueError: an object id fits in 64 bits",
        "ValueError: match_things()'s text is 5000 characters long, and may be 1000 at most",
    ]


REACHED = "def reached(who, thing):\n    return in_reach(who, thing)\n"


def test_in_reach_answers_by_the_parsers_rule_for_anyone_and_checks_its_arguments(server, db):
    # in_reach() mirrors command-slot reachability (self, inventory, room, room items, and visible container
    # contents), requires no special perms, and executes zero extra verb frames.
    db.add_verb(BOB, "reached", REACHED, owner=BOB, perms="x")
    tray = db.create(ROOT, owner=ALICE)
    db.add_prop(tray, "shows_contents", True, owner=ALICE, perms="rc")
    pin = db.create(ROOT, owner=ALICE)
    for what, where in ((tray, ROOM), (pin, tray)):
        db.set_value(what, "location", objref(where))
        db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(what)])

    def reached(who, thing):
        outcome = server.command(BOB, BOB, "reached", [objref(who), objref(thing)])
        assert outcome.kind == "done", outcome
        return outcome.detail

    frames = server.runtime.stats["frames"]
    assert [reached(ALICE, t) for t in (ALICE, ROOM, ROCK, CLOCK, tray, pin)] == [True] * 6
    assert reached(BOB, ROCK) is False  # at location None, only self is in reach
    db.set_value(tray, "shows_contents", False)
    assert reached(ALICE, pin) is False and reached(ALICE, tray) is True
    assert server.runtime.stats["frames"] - frames == 9  # zero extra frames from in_reach()
    attempts(
        db,
        CLOCK,
        """
        lambda: in_reach(3, this),
        lambda: in_reach(player, 'rock'),
        lambda: _in_reach(3, 'x'),
        lambda: _in_reach(10 ** 5000, 3),
        lambda: _in_reach(999, 3),
        lambda: _in_reach(3, 999),
        """,
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: in_reach() needs objects, not int",
        "TypeError: in_reach() needs objects, not str",
        "TypeError: expected an object id, not str",
        "ValueError: an object id fits in 64 bits",
        "ok",  # recycled object returns False without error
        "ok",
    ]


def test_match_things_matches_no_name_or_alias_the_calling_verb_may_not_read(server, db):
    # match_things() respects property read permissions so callers cannot probe unreadable names or aliases.
    match = matcher(server, db, ALICE, BOB, WIZARD)
    box = db.create(ROOT, owner=BOB)
    db.add_prop(box, "name", "a secret box", owner=BOB, perms="")
    db.add_prop(box, "aliases", ["hoard"], owner=BOB, perms="")
    for text in ("a secret box", "secret", "a s b", "hoard", "ho"):
        assert match(ALICE, ALICE, text, [box]) == [], text
        assert match(ALICE, BOB, text, [box]) == [box], text  # Bob's verb reads Bob's private box
        assert match(ALICE, WIZARD, text, [box]) == [box], text
    db.set_prop_perms(box, "aliases", "r")  # aliases readable, name still private
    assert match(ALICE, ALICE, "hoard", [box]) == [box]
    assert match(ALICE, ALICE, "secret", [box]) == []


def test_match_things_matches_the_name_a_thing_showed_the_player_for_their_verbs_and_a_wizards_alone(
    server, db
):
    # match_things() uses a player's cached display names only for that player's own verbs or wizard verbs
    # during that player's task, never leaking seen names to other builders' verbs or invoking hooks.
    match = matcher(server, db, ALICE, BOB, WIZARD)
    present = {ALICE, BOB}
    server.presence = lambda oid: (0.0, 0.0) if oid in present else None
    db.add_prop(ROCK, "asked", 0, owner=WIZARD, perms="r")
    db.add_prop(ROCK, "aliases", ["stone"], owner=WIZARD, perms="r")
    hook = (
        "def get_display_name():\n    this.asked = this.asked + 1\n"
        "    return 'a pebble' if player == Obj(3) else this.name\n"
    )
    db.add_verb(ROCK, "get_display_name", hook, owner=WIZARD, perms="rx")
    names = "def names(things):\n    return [name_of(t) for t in things]\n"
    db.add_verb(ALICE, "names", names, owner=ALICE, perms="x")
    db.add_verb(
        WIZARD,
        "as_player",
        "def as_player(text, things):\n    set_task_perms(player)\n"
        "    return [t.id for t in match_things(text, things)]\n",
        owner=WIZARD,
        perms="x",
    )

    def asked():
        return db.get_value(ROCK, "asked")

    # Before Alice sees the custom name, only raw name and aliases match.
    assert match(ALICE, ALICE, "pebble", [ROCK]) == []
    assert match(ALICE, ALICE, "grey rock", [ROCK]) == match(ALICE, ALICE, "stone", [ROCK]) == [ROCK]
    assert asked() == 0
    assert server.command(ALICE, ALICE, "names", [[objref(ROCK)]]).detail == ["a pebble"]
    assert server.shown_names(ALICE) == {ROCK: "a pebble"} and asked() == 1
    # Once seen, Alice's verb and wizard verbs match the seen name in Alice's task.
    assert match(ALICE, ALICE, "pebble", [ROCK]) == [ROCK]
    assert match(ALICE, WIZARD, "a pebble", [ROCK]) == [ROCK]
    assert server.command(ALICE, WIZARD, "as_player", ["peb", [objref(ROCK)]]).detail == [ROCK]
    # Bob's verb in Alice's task and any verb in Bob's task cannot match Alice's seen name.
    assert match(ALICE, BOB, "pebble", [ROCK]) == []
    assert match(BOB, ALICE, "pebble", [ROCK]) == []
    assert match(BOB, WIZARD, "pebble", [ROCK]) == []
    assert server.command(BOB, WIZARD, "as_player", ["pebble", [objref(ROCK)]]).detail == []
    # Raw names and aliases still work everywhere without invoking get_display_name.
    assert match(ALICE, BOB, "grey rock", [ROCK]) == match(BOB, ALICE, "stone", [ROCK]) == [ROCK]
    assert asked() == 1
    # Disconnecting clears cached display names for match_things() as well.
    server.disconnected(ALICE)
    assert match(ALICE, ALICE, "pebble", [ROCK]) == []


# -- recycle() ------------------------------------------------------------------------------------

RECYCLE = """
def scrap(what):
    recycle(what)
    return valid(what)
"""


def test_recycle_is_the_owners_with_its_events_and_puts_what_it_held_where_it_was(server, db):
    box = db.create(ROOT, owner=ALICE)
    db.add_prop(box, "name", "a box", owner=ALICE)
    gem = db.create(ROOT, owner=BOB)
    for oid, where in ((box, ROOM), (gem, box)):
        db.set_value(oid, "location", objref(where))
        db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(oid)])
    db.add_verb(ALICE, "scrap", RECYCLE, owner=ALICE, perms="x")
    # recycle() fires before_recycle (vetoable) and on_recycle on the object's room.
    db.add_verb(
        ROOM,
        "before_recycle",
        "def before_recycle(event):\n"
        "    if this.vetoing:\n        fail('Not in here.')\n"
        "    this.heard = this.heard + ['before ' + repr(event.subject) + ' in ' + repr(event.location)]\n",
        owner=WIZARD,
    )
    db.add_verb(
        ROOM,
        "on_recycle",
        "def on_recycle(event):\n"
        "    gone = 'on ' + str(valid(event.subject))\n"
        "    this.heard = this.heard + [gone + ' from ' + repr(event.location)]\n",
        owner=WIZARD,
    )
    db.add_prop(ROOM, "heard", [], owner=WIZARD)
    db.add_prop(ROOM, "vetoing", True, owner=WIZARD)
    assert server.command(ALICE, ALICE, "scrap", [objref(box)]) == ("failed", "Not in here.")
    assert db.valid(box)
    db.set_value(ROOM, "vetoing", False)
    assert server.command(ALICE, ALICE, "scrap", [objref(box)]) == ("done", False)
    assert not db.valid(box)
    assert db.get_value(ROOM, "heard") == [f"before #{box} in #{ROOM}", f"on False from #{ROOM}"]
    assert db.get_value(gem, "location") == objref(ROOM) and objref(gem) in db.get_value(ROOM, "contents")
    assert objref(box) not in db.get_value(ROOM, "contents")


def test_recycle_refuses_what_is_anothers_sys_oneself_and_what_others_are_made_from(server, db):
    parent = db.create(ROOT, owner=ALICE)
    db.create(parent, owner=BOB)
    db.add_verb(ALICE, "scrap", RECYCLE, owner=ALICE, perms="x")
    attempts(
        db,
        CLOCK,
        f"""
        lambda: recycle(Obj({ROCK})),
        lambda: recycle(Obj({ROOT})),
        lambda: recycle(player),
        lambda: recycle(Obj({parent})),
        lambda: recycle(Obj(99)),
        lambda: recycle({ROCK}),
        lambda: _emit('recycle', {{}}),
        """,
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        f"PermissionError: #{ALICE} may not recycle #{ROCK}, which is #{WIZARD}'s",
        f"PermissionError: #{ALICE} may not recycle #{ROOT}, which is #{WIZARD}'s",
        f"ValueError: #{ALICE} may not recycle itself",
        f"ValueError: #{parent} is the parent of 1 object, so it cannot be recycled",
        "ValueError: #99 is not a valid object",
        "TypeError: recycle() needs an object, not int",
        "PermissionError: only the server emits 'recycle' events",
    ]
    # Wizard verbs can recycle any unlocked non-SYS object.
    db.add_verb(WIZARD, "scrap", RECYCLE, owner=WIZARD, perms="x")
    assert server.command(WIZARD, WIZARD, "scrap", [objref(ROCK)]) == ("done", False)
    kind, text = server.command(WIZARD, WIZARD, "scrap", [objref(ROOT)])
    assert kind == "error" and text.endswith(
        f"ValueError: #{ROOT} is the system object, which the world needs"
    )


# -- chparent() ------------------------------------------------------------------------------------

CHPARENT = """
def adopt(what, parent):
    return chparent(what, parent)
"""


def test_chparent_keeps_as_its_own_what_the_old_parents_gave_and_the_new_do_not(server, db):
    lamp = db.create(ROOT, owner=ALICE)  # Alice's first prototype
    db.add_prop(lamp, "glow", "faint", owner=ALICE, perms="rc")
    db.add_prop(lamp, "fuel", {"oil": [1, 2]}, owner=ALICE, perms="r")
    db.add_prop(lamp, "wick", "cotton", owner=ALICE, perms="")
    db.add_verb(lamp, "rub", "def rub():\n    return 'glows'\n", owner=ALICE, perms="x")
    lantern = db.create(ROOT, owner=ALICE)  # second prototype also defining glow
    db.add_prop(lantern, "glow", "bright", owner=ALICE, perms="rc")
    thing = db.create(ROOT, owner=ALICE)
    db.add_verb(ALICE, "adopt", CHPARENT, owner=ALICE, perms="x")
    assert server.command(ALICE, ALICE, "adopt", [objref(thing), objref(lamp)]) == ("done", [])
    db.set_value(thing, "glow", "warm")  # local override on thing
    assert db.obj(thing)["parent"] == lamp and db.get_value(thing, "fuel") == {"oil": [1, 2]}
    # Reparenting to lantern preserves local 'glow' value and retains unique old-parent properties.
    assert server.command(ALICE, ALICE, "adopt", [objref(thing), objref(lantern)]) == (
        "done",
        ["fuel", "wick"],
    )
    assert db.obj(thing)["parent"] == lantern
    props = db.objects[thing]["props"]
    assert {name: (r["value"], r["owner"], r["perms"]) for name, r in props.items()} == {
        "glow": ("warm", ALICE, "rc"),
        "fuel": ({"oil": [1, 2]}, ALICE, "r"),
        "wick": ("cotton", ALICE, ""),
    }
    assert props["fuel"]["value"] is not db.objects[lamp]["props"]["fuel"]["value"]  # deep-copied list
    assert db.definer(thing, "glow") == lantern and db.definer(thing, "fuel") == thing
    # Verbs come from the new parent chain (old parent's 'rub' is gone).
    assert "rub" not in [name for a in db.ancestors(thing) for name in db.objects[a]["verbs"]]
    # Reparenting back to ROOT preserves 'glow'; reparenting to the same parent is a no-op.
    assert server.command(ALICE, ALICE, "adopt", [objref(thing), objref(ROOT)]) == ("done", ["glow"])
    assert server.command(ALICE, ALICE, "adopt", [objref(thing), objref(ROOT)]) == ("done", [])
    assert db.get_value(thing, "glow") == "warm" and db.definer(thing, "glow") == thing


def test_chparent_refuses_a_cycle_and_what_its_caller_may_not_do(server, db):
    proto = db.create(ROOT, owner=ALICE)
    kid = db.create(proto, owner=ALICE)
    grandkid = db.create(kid, owner=ALICE)
    bobs = db.create(ROOT, owner=BOB)  # non-fertile object owned by Bob
    attempts(
        db,
        CLOCK,
        f"""
        lambda: chparent(Obj({kid}), Obj({kid})),
        lambda: chparent(Obj({proto}), Obj({grandkid})),
        lambda: chparent(Obj({kid}), Obj({bobs})),
        lambda: chparent(Obj({ROCK}), Obj({proto})),
        lambda: chparent(Obj({kid}), None),
        lambda: chparent(Obj({ROOT}), Obj({proto})),
        lambda: chparent(Obj({proto}), Obj({ROOT})),
        lambda: chparent(Obj({grandkid}), {proto}),
        lambda: _chparent({grandkid}, 99),
        """,
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        f"ValueError: #{kid} is #{kid} or made from it, so it cannot be the parent of #{kid}",
        f"ValueError: #{grandkid} is #{proto} or made from it, so it cannot be the parent of #{proto}",
        f"PermissionError: #{ALICE} may not make #{kid} a child of #{bobs}, which is not fertile",
        f"PermissionError: #{ALICE} may not change the parent of #{ROCK}, which is #{WIZARD}'s",
        f"PermissionError: #{ALICE} may not give #{kid} no parent: only a wizard may",
        f"PermissionError: #{ALICE} may not change the parent of #{ROOT}, which is #{WIZARD}'s",
        f"ValueError: #{proto} is the parent of 1 object, so only a wizard may change its parent",
        "TypeError: chparent() needs an object as the parent, not int",
        "ValueError: #99 is not a valid object",
    ]
    assert db.obj(kid)["parent"] == proto and db.obj(proto)["parent"] == ROOT
    # Wizards can reparent objects with children and set parent to None.
    db.add_verb(WIZARD, "adopt", CHPARENT, owner=WIZARD, perms="x")
    assert server.command(WIZARD, WIZARD, "adopt", [objref(kid), objref(bobs)]) == ("done", [])
    assert db.obj(kid)["parent"] == bobs and db.obj(grandkid)["parent"] == kid
    kind, text = server.command(WIZARD, WIZARD, "adopt", [objref(kid), objref(grandkid)])
    assert kind == "error" and "cannot be the parent" in text
    assert server.command(WIZARD, WIZARD, "adopt", [objref(grandkid), None]) == (
        "done",
        ["name", "description", "location", "contents"],  # retains properties previously inherited from root
    )
    assert (
        db.obj(grandkid)["parent"] is None
        and db.get_value(grandkid, "description") == "You see nothing special."
    )


def test_chparent_refuses_a_parent_that_would_make_a_name_both_a_property_and_a_verb(server, db):
    def named(name, parent=ROOT):
        oid = db.create(parent, owner=ALICE)
        db.set_value(oid, "name", name)
        return oid

    lamp, candle, oil = named("a lamp"), named("a candle"), named("an oil")
    db.add_verb(lamp, "glow", "def glow():\n    pass\n", owner=ALICE, perms="rx")
    db.add_prop(candle, "wick", "cotton", owner=ALICE, perms="rc")
    db.add_prop(oil, "glow", "faint", owner=ALICE, perms="rc")
    thing = named("a thing", oil)  # inherits 'glow' property from oil
    flame = named("a flame")
    db.add_verb(flame, "wick", "def wick():\n    pass\n", owner=ALICE, perms="rx")
    db.add_verb(ALICE, "adopt", CHPARENT, owner=ALICE, perms="x")
    both = "a name is a property or a verb, not both"
    for what, parent, name, prop, verb in [
        (thing, lamp, "glow", thing, lamp),  # kept prop 'glow' collides with lamp's verb
        (flame, candle, "wick", candle, flame),  # own verb 'wick' collides with candle's prop
    ]:
        kind, text = server.command(ALICE, ALICE, "adopt", [objref(what), objref(parent)])
        assert kind == "error", text
        made = f"#{what} cannot be made from #{parent}"
        where = f"a property of #{prop} ({db.name(prop)}) and a verb of #{verb} ({db.name(verb)})"
        assert text.endswith(f"ValueError: {made}: {name} would be {where}, and {both}")
    assert db.obj(thing)["parent"] == oil and db.obj(flame)["parent"] == ROOT  # parents unchanged on error
    assert "glow" not in db.objects[thing]["props"]
    # Collision check also catches conflicts between a new ancestor's property and a descendant's verb.
    spark = named("a spark", flame)
    db.add_verb(WIZARD, "adopt", CHPARENT, owner=WIZARD, perms="x")
    db.remove_verb(flame, "wick")
    db.add_verb(spark, "wick", "def wick():\n    pass\n", owner=ALICE, perms="rx")
    kind, text = server.command(WIZARD, WIZARD, "adopt", [objref(flame), objref(candle)])
    assert kind == "error" and text.endswith(
        f": wick would be a property of #{candle} (a candle) and a verb of #{spark} (a spark), and {both}"
    )
    # Pre-existing prop/verb collisions on the same object do not block unrelated reparenting.
    db.add_prop(flame, "wick", "hemp", owner=ALICE, perms="rc")
    assert server.command(WIZARD, WIZARD, "adopt", [objref(flame), objref(candle)]) == ("done", [])


# -- chown() ---------------------------------------------------------------------------------------

CHOWN = """
def give(what, who, contents):
    return chown(what, who, contents)
"""


def _lamp(db):
    """Create Alice's lamp with mixed-owner props/verbs and nested contents (genie, moth, speck)."""
    proto = db.create(ROOT, owner=ALICE)
    db.add_prop(proto, "glow", "faint", owner=ALICE, perms="rc")  # child-owned ('rc')
    db.add_prop(proto, "fuel", "oil", owner=ALICE, perms="r")  # prototype-owned ('r')
    db.add_prop(proto, "shade", "green", owner=ALICE, perms="r")  # inherited without local override
    db.add_verb(proto, "rub", "def rub():\n    return 'glows'\n", owner=ALICE, perms="x")
    lamp = db.create(proto, owner=ALICE)
    db.add_prop(lamp, "wick", "cotton", owner=ALICE, perms="")  # private own property
    db.add_prop(lamp, "tag", "Bob was here", owner=BOB, perms="r")  # Bob-owned own property
    db.set_value(lamp, "glow", "warm")  # local value of 'rc' prop (owned by lamp owner)
    db.set_value(lamp, "fuel", "kerosene")  # local value of 'r' prop (owned by Alice)
    db.add_verb(lamp, "polish", "def polish():\n    this.wick = 'trimmed'\n", owner=ALICE)
    db.add_verb(lamp, "spy", "def spy():\n    return this.wick\n", owner=BOB)
    genie = place(db, "a genie", ALICE, lamp)
    db.add_verb(genie, "grant", "def grant():\n    return 'a wish'\n", owner=ALICE)
    moth = place(db, "a moth", BOB, lamp)
    speck = place(db, "a speck", ALICE, moth)
    return proto, lamp, genie, moth, speck


def records(db, oid):
    """Return ``(prop_owners, verb_owners)`` maps for own properties and verbs on ``oid``."""
    o = db.objects[oid]
    return {name: r["owner"] for name, r in o["props"].items()}, {
        n: v["owner"] for n, v in o["verbs"].items()
    }


def test_chown_gives_a_thing_and_what_on_it_was_its_owners_so_that_it_works_for_them(server, db):
    proto, lamp, genie, moth, speck = _lamp(db)
    db.add_verb(WIZARD, "give", CHOWN, owner=WIZARD, perms="x")
    inside = {oid: records(db, oid) for oid in (proto, genie, moth, speck)}
    assert server.command(WIZARD, WIZARD, "give", [objref(lamp), objref(BOB), False]) == (
        "done",
        [objref(lamp)],
    )
    assert db.owner(lamp) == BOB
    # chown transfers Alice's own properties and verbs to Bob while leaving Bob's and wizard's untouched.
    assert records(db, lamp) == (
        {"wick": BOB, "tag": BOB, "glow": BOB, "fuel": BOB, "contents": WIZARD},
        {"polish": BOB, "spy": BOB},
    )
    wick = db.objects[lamp]["props"]["wick"]
    assert (wick["value"], wick["perms"]) == ("cotton", "")
    # Parent prototype and contained objects stay unchanged when contents=False.
    assert {oid: records(db, oid) for oid in (proto, genie, moth, speck)} == inside
    assert [db.owner(oid) for oid in (proto, genie, moth, speck)] == [ALICE, ALICE, BOB, ALICE]
    # After chown, Bob's verbs can write the transferred properties and Alice can no longer write them.
    assert server.command(BOB, lamp, "polish") == ("done", None)
    assert db.get_value(lamp, "wick") == "trimmed"
    writes = f"""
        lambda: setprop(Obj({lamp}), 'wick', 'waxed'),
        lambda: setprop(Obj({lamp}), 'glow', 'bright'),
        lambda: setprop(Obj({lamp}), 'fuel', 'whale oil'),
        lambda: setprop(Obj({lamp}), 'shade', 'red'),
        """
    attempts(db, CLOCK, writes, owner=BOB)
    assert server.command(BOB, CLOCK, "attempt").detail == [
        "ok",
        "ok",
        "ok",
        f"PermissionError: #{lamp}.shade is not writable by #{BOB}",  # prototype 'r' prop stays Alice's
    ]
    attempts(db, CLOCK, writes, owner=ALICE)
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        f"PermissionError: #{lamp}.wick is not writable by #{ALICE}",
        f"PermissionError: #{lamp}.glow is not writable by #{ALICE}",
        f"PermissionError: #{lamp}.fuel is not writable by #{ALICE}",
        "ok",  # Alice still owns prototype's 'r' prop
    ]
    # Re-chowning to the current owner is a no-op.
    assert server.command(WIZARD, WIZARD, "give", [objref(lamp), objref(BOB), True]) == ("done", [])
    assert db.owner(genie) == ALICE


def test_chown_with_its_things_gives_what_it_holds_that_was_its_owners_too(server, db):
    proto, lamp, genie, moth, speck = _lamp(db)
    db.add_verb(WIZARD, "give", CHOWN, owner=WIZARD, perms="x")
    db.set_value(
        lamp, "contents", [*db.get_value(lamp, "contents"), objref(ROCK)]
    )  # excluded because location != lamp
    assert server.command(WIZARD, WIZARD, "give", [objref(lamp), objref(BOB), True]) == (
        "done",
        [objref(lamp), objref(genie), objref(speck)],  # recursively includes speck inside Bob's moth
    )
    owners = [db.owner(oid) for oid in (lamp, genie, moth, speck, proto, ROCK)]
    assert owners == [BOB, BOB, BOB, BOB, ALICE, WIZARD]
    assert records(db, genie) == ({"name": BOB, "location": WIZARD}, {"grant": BOB})
    assert records(db, speck) == ({"name": BOB, "location": WIZARD}, {})


def test_chown_is_a_wizards_and_held_to_the_new_owners_quota(server, db):
    proto, lamp, genie, moth, speck = _lamp(db)
    attempts(
        db,
        CLOCK,
        f"""
        lambda: chown(Obj({lamp}), Obj({BOB})),
        lambda: chown({lamp}, Obj({BOB})),
        lambda: chown(Obj({lamp}), {BOB}),
        lambda: _chown({lamp}, {BOB}, 1),
        lambda: _chown({lamp}, 99, False),
        """,
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        f"PermissionError: #{ALICE} may not change who owns #{lamp}: only a wizard's verb may",
        "TypeError: chown() needs an object, not int",
        "TypeError: chown() needs an object as the owner, not int",
        "TypeError: chown()'s contents is True or False, not int",
        "ValueError: #99 is not a valid object",
    ]
    assert db.owner(lamp) == ALICE  # non-wizard cannot chown even own objects
    # Wizard chown refuses SYS and enforces the recipient's object quota atomically.
    db.add_prop(BOB, "quota_objects", 2, owner=WIZARD)
    attempts(
        db,
        CLOCK,
        f"""
        lambda: chown(Obj(0), Obj({BOB})),
        lambda: chown(Obj({lamp}), Obj({BOB}), True),
        lambda: chown(Obj({lamp}), Obj({WIZARD}), True),
        """,
        owner=WIZARD,
    )
    assert server.command(WIZARD, CLOCK, "attempt").detail == [
        "ValueError: #0 is the system object, and the core's verbs run as its owner",
        # Bob already owns moth (1); adding lamp, genie, and speck would total 4 > quota 2.
        f"PermissionError: #{BOB} already owns 1 object, and may own at most 2",
        "ok",  # wizards are exempt from object quota
    ]
    assert [db.owner(oid) for oid in (lamp, genie, moth, speck)] == [WIZARD, WIZARD, BOB, WIZARD]
    assert records(db, lamp)[1] == {"polish": WIZARD, "spy": BOB}


# -- presence builtins: connected_players(), connected(), idle_seconds(), connected_seconds() ------


def test_presence_is_the_world_services_and_anyones_to_ask(server, db):
    now = [5000.0]
    server.clock = lambda: now[0]
    server.online = lambda: [BOB, ALICE, 99]  # nonexistent #99 filtered out
    server.presence = lambda oid: {ALICE: (4000.0, 4900.0), BOB: (4500.0, 5000.0)}.get(oid)
    add_verb(
        db,
        CLOCK,
        """
        def who():
            return [[[p, connected(p), idle_seconds(p), connected_seconds(p)] for p in connected_players()],
                    [connected(Obj(4)), idle_seconds(Obj(4)), connected_seconds(Obj(4))]]
        """,
        owner=BOB,
    )
    assert server.command(BOB, CLOCK, "who") == (
        "done",
        [
            [[objref(ALICE), True, 100.0, 1000.0], [objref(BOB), True, 0.0, 500.0]],
            [False, None, None],
        ],
    )
    attempts(
        db, CLOCK, "lambda: idle_seconds(3),\nlambda: connected(Obj(99)),\nlambda: _connected_seconds('x'),"
    )
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: idle_seconds() needs an object, not int",
        "ValueError: #99 is not a valid object",
        "TypeError: expected an object id, not str",
    ]


def test_status_is_the_servers_by_presence_the_grace_and_an_away_message_and_anyones_to_ask(server, db):
    now = [4999.0]
    server.clock = lambda: now[0]
    server.presence = lambda oid: {ALICE: (4000.0, 4400.0), BOB: (4500.0, 4999.0)}.get(oid)
    add_verb(db, CLOCK, "def look_up():\n    return [status(Obj(i)) for i in (3, 6, 4)]\n", owner=BOB)
    assert server.command(BOB, CLOCK, "look_up") == ("done", ["online", "online", "offline"])  # #4 (rock)
    now[0] = 5000.0  # Alice idle for 10 minutes
    assert server.status(ALICE) == "idle" and server.status(BOB) == "online"
    server.graced = lambda oid: oid == BOB  # Bob disconnected within grace window
    db.add_prop(ROOT, "away_msg", "", owner=WIZARD, perms="rc")
    db.set_value(ALICE, "away_msg", "lunch")
    assert server.command(BOB, CLOCK, "look_up") == ("done", ["away", "away", "offline"])
    assert server.away_message(ALICE) == "lunch" and server.away_message(BOB) == ""
    # Any command input clears away_msg before dispatch.
    server.run_command(ALICE, "zebra")
    assert server.away_message(ALICE) == "" and db.get_value(ALICE, "away_msg") == ""
    attempts(db, CLOCK, "lambda: status(3),\nlambda: status(Obj(99)),\nlambda: _status('x'),")
    assert server.command(ALICE, CLOCK, "attempt").detail == [
        "TypeError: status() needs an object, not int",
        "ValueError: #99 is not a valid object",
        "TypeError: expected an object id, not str",
    ]
