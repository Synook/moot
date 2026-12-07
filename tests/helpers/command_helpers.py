"""Shared test helpers for command parsing, resolution, and dispatch tests."""

from __future__ import annotations

import re
import textwrap

from conftest import ALICE, BOB, ROOM, ROOT, WIZARD

from moot.runtime import objref
from moot.world.commands import FEATURES, explain, location, resolve


def verb(db, oid, source, commands, owner=WIZARD, perms="x"):
    """Add a verb named after the first ``def`` in ``source``, bound to ``commands``."""
    source = textwrap.dedent(source)
    name = re.search(r"^def (\w+)\(", source, re.M).group(1)
    db.add_verb(oid, name, source, owner=owner, perms=perms, commands=commands)
    return name


def put(db, what, where):
    """Move ``what`` into ``where``, updating ``location`` and ``contents``."""
    old = location(db, what)
    if old is not None:
        db.set_value(old, "contents", [r for r in db.get_value(old, "contents") if r != objref(what)])
    if where is not None:
        db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(what)])
    db.set_value(what, "location", None if where is None else objref(where))


def thing(db, name, parent=ROOT, where=ROOM, aliases=None):
    oid = db.create(parent, owner=WIZARD)
    db.add_prop(oid, "name", name, owner=WIZARD)
    if aliases is not None:
        db.add_prop(oid, "aliases", aliases, owner=WIZARD)
    put(db, oid, where)
    return oid


def outcome(db, line, player=ALICE):
    """Return ``(verb label, this, kwargs)`` for the winning command, or the refusal message."""
    res = resolve(db, player, line)
    if res.winner is None:
        return res.message
    return res.winner.label, res.winner.this, res.winner.kwargs


def kwargs(db, line, player=ALICE):
    res = resolve(db, player, line)
    assert res.winner is not None, res.message
    return res.winner.kwargs


def statuses(db, line, player=ALICE):
    return {(c.label, c.pattern): c.status for c in explain(db, player, line)}


def featuring(db, player, *oids):
    """Set ``player``'s ``features`` property to ``oids``, matching ``@add-feature``."""
    db.add_prop(player, FEATURES, [objref(o) for o in oids], owner=player, perms="rc")


# Bell verb that counts get_display_name calls and shows Alice (#3) a custom name.
COUNTED_BELL = """
def get_display_name():
    this.asked = this.asked + 1
    return 'a bronze bell' if player == Obj(3) else this.name
"""

# Room verb that lists contents via name_of(), matching the core room card.
GLANCE = "def glance():\n    return [name_of(t) for t in this.contents]\n"


def counted_bell(server, world) -> int:
    """Create a bell tracking ``get_display_name`` calls, add a room ``glance`` command, and mark
    Alice and Bob online."""
    bell = thing(world, "venibek lukol", aliases=["ven"])
    world.add_prop(bell, "asked", 0, owner=WIZARD)
    world.add_verb(bell, "get_display_name", COUNTED_BELL, owner=WIZARD, perms="x")
    verb(world, ROOM, GLANCE, ["glance"])
    server.presence = lambda oid: (0.0, 0.0) if oid in (ALICE, BOB) else None
    return bell


def people(db, **pronouns):
    """Set up a shared ``sys.player`` prototype with default ``they`` pronouns and apply overrides."""
    person = db.create(ROOT, owner=WIZARD)
    db.add_prop(ROOT, "player", objref(person), owner=WIZARD)  # Root (#0) acts as sys here.
    db.add_prop(person, "pronouns", "they", owner=WIZARD, perms="rc")
    for name, who in (("Alice", ALICE), ("Bob", BOB)):
        db.set_parent(who, person)
        if name in pronouns:
            db.set_value(who, "pronouns", pronouns[name])


def build_command_world(db):
    """Add core-like commands to the base fixture world and place Bob in the room."""
    look = db.objects[ROOM]["verbs"]["look"]
    db.add_verb(ROOM, "look", look["code"], owner=WIZARD, commands=["look", "l"])
    verb(
        db,
        ROOT,
        """
        def examine():
            player.tell(this.describe())
        """,
        ["look at <this>", "look <this>", "examine <this>"],
    )
    verb(
        db,
        ROOM,
        """
        def say(text):
            player.tell('You say, "' + text + '"')
            return [text, argstr, verb]
        """,
        ["say <text...>", '"<text...>'],
    )
    player_class = db.create(ROOT, owner=WIZARD)
    db.add_prop(player_class, "name", "generic player", owner=WIZARD)
    db.set_parent(ALICE, player_class)
    db.set_parent(BOB, player_class)
    verb(
        db,
        player_class,
        """
        def give(thing, person):
            return [this, thing, person, argstr, verb]
        """,
        ["give <thing> to <person>", "hand <person> <thing>"],
    )
    put(db, BOB, ROOM)
    return db
