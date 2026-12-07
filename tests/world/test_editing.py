"""Tests for out-of-band editing permissions (``moot.world.editing``) and verb type-checking on save."""

from __future__ import annotations

import ast
import statistics
import time
from dataclasses import dataclass

import pytest
from pydantic_monty import MontyRuntimeError

from moot.core import build_world, make_player
from moot.runtime import Runtime, make_check_pool, make_pool, objref
from moot.runtime.pool import CHECKS_PER_WORKER
from moot.runtime.prelude import PRELUDE
from moot.runtime.rewriter import rewrite_with_map
from moot.world import DB, Server, Store, editing, typecheck
from moot.world.commands import PatternError, commands_of
from moot.world.db import INHERIT, Change
from moot.world.errors import (
    AlreadyDefined,
    CoreLocked,
    InUse,
    InvalidObject,
    InvalidValue,
    PermissionDenied,
    PropertyNotFound,
    ReadOnlyProperty,
    VerbNotFound,
)

SYS, ROOT, WIZARD = 0, 1, 2
LOOK = "def look_closer():\n    player.tell(this.description)\n"


@dataclass
class World:
    db: DB
    alice: int
    bob: int
    lamp: int  # owned and held by Alice

    def sys(self, key: str) -> int:
        return self.db.get_value(SYS, key)["__obj__"]


@pytest.fixture
def w() -> World:
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    lamp = db.create(db.get_value(SYS, "thing")["__obj__"], owner=alice)
    db.set_value(lamp, "name", "brass lamp")
    db.set_value(lamp, "aliases", ["lantern"])
    db.set_value(lamp, "location", objref(alice))
    db.set_value(alice, "contents", [objref(lamp)])
    db.drain_changes()
    return World(db, alice, bob, lamp)


@pytest.fixture
def server(w, runtime) -> Server:
    return Server(w.db, runtime)


# -- finding objects ----------------------------------------------------------------


def test_search_finds_names_and_aliases_ignoring_case_exact_names_first(w):
    found = editing.search(w.db, w.bob, "LAMP")
    assert [(o["id"], o["name"], o["location"]) for o in found] == [
        (w.lamp, "brass lamp", {"id": w.alice, "name": "Alice"})
    ]
    assert [o["id"] for o in editing.search(w.db, w.bob, "lantern")] == [w.lamp]
    room = w.sys("room")
    # Exact match ranks first, followed by substring matches ordered by ID.
    rooms = editing.search(w.db, w.bob, "generic room")
    assert rooms[0]["id"] == room and rooms[0]["location"] is None
    names = [o["name"] for o in editing.search(w.db, w.bob, "room")]
    assert names[0] == "generic room"  # prefix match first, then substring matches by ID
    assert names[1:] == ["The First Room", "generic detailed room"]


def test_search_puts_the_object_a_number_names_first_and_stops_at_the_limit(w):
    assert editing.search(w.db, w.bob, f"#{w.lamp}")[0]["id"] == w.lamp
    assert editing.search(w.db, w.bob, "#999") == []
    assert len(editing.search(w.db, w.bob, "", limit=5)) == 5
    assert len(editing.search(w.db, w.bob, "")) == min(editing.SEARCH_LIMIT, len(w.db.objects))
    assert [o["id"] for o in editing.search(w.db, w.bob, "#1", limit=1)] == [ROOT]


def test_search_says_whose_each_is_whether_the_actor_may_make_things_from_it_and_how_many_were(w):
    thing = w.sys("thing")
    [lamp] = editing.search(w.db, w.bob, "lamp")
    assert lamp == {
        "id": w.lamp,
        "name": "brass lamp",
        "location": {"id": w.alice, "name": "Alice"},
        "owner": {"id": w.alice, "name": "Alice"},
        "fertile": False,
        "can_create": False,
        "children": 0,
    }
    assert editing.search(w.db, w.alice, "lamp")[0]["can_create"] is True  # owned by Alice
    [entry] = [e for e in editing.search(w.db, w.bob, "generic thing") if e["id"] == thing]
    assert (entry["fertile"], entry["can_create"]) == (True, True)
    assert entry["children"] == len(w.db.children(thing)) > 0  # includes at least the lamp
    assert editing.entry(w.db, w.bob, thing) == entry


def test_search_filters_to_what_the_actor_may_make_children_of_or_owns_by_number_with_no_text(w):
    db = w.db
    box = db.create(w.sys("thing"), owner=w.alice)
    db.set_value(box, "name", "brass box")
    db.set_fertile(box, True)
    ids = lambda found: [e["id"] for e in found]  # noqa: E731
    mine = ids(editing.search(db, w.alice, "", filters=["mine"]))
    assert mine == sorted(o for o in db.objects if db.owner(o) == w.alice) and w.lamp in mine
    creatable = ids(editing.search(db, w.bob, "", filters=["creatable"]))
    assert creatable == sorted(o for o in db.objects if db.is_fertile(o) or db.owner(o) == w.bob)
    assert box in creatable and w.lamp not in creatable
    assert ids(editing.search(db, w.bob, "brass", filters=["creatable"])) == [box]
    assert ids(editing.search(db, w.bob, "brass", filters=["mine"])) == []
    assert ids(editing.search(db, w.alice, "brass", filters=["creatable", "mine"])) == [w.lamp, box]
    assert ids(editing.search(db, w.bob, f"#{w.lamp}", filters=["creatable"])) == []
    assert ids(editing.search(db, WIZARD, "", filters=["creatable"])) == sorted(db.objects)  # wizard: all
    with pytest.raises(InvalidValue, match="there is no filter 'all': the filters are creatable and mine"):
        editing.search(db, w.bob, "", filters=["all"])


def test_search_keeps_what_is_made_from_an_object_at_any_remove_or_all_else(w):
    db = w.db
    thing, exit_ = w.sys("thing"), w.sys("exit")
    # Build a 3-level chain below sys.thing: lamp -> fertile lamp -> Bob's tiny lamp.
    lamp = db.create(w.lamp, owner=w.alice)
    db.set_value(lamp, "name", "brass lamp, a small one")
    db.set_fertile(lamp, True)
    tiny = db.create(lamp, owner=w.bob)
    db.set_value(tiny, "name", "tiny brass lamp")
    door = db.create(exit_, owner=w.bob)
    db.set_value(door, "name", "brass door")
    ids = lambda found: [e["id"] for e in found]  # noqa: E731
    everything = 10_000

    def search(text="", actor=w.bob, **kw):
        return ids(editing.search(db, actor, text, limit=everything, **kw))

    things = search(made_from=[thing])
    assert things == sorted(o for o in db.objects if thing in db.ancestors(o))
    assert {thing, w.lamp, lamp, tiny} <= set(things)  # includes sys.thing and all 3 descendant levels
    assert door not in things and exit_ not in things
    # not_made_from excludes the ancestor prototype and all of its descendants.
    not_exits = search(not_made_from=[exit_])
    assert not_exits == sorted(o for o in db.objects if exit_ not in db.ancestors(o))
    assert door not in not_exits and exit_ not in not_exits and {thing, tiny} <= set(not_exits)
    assert set(not_exits) | set(search(made_from=[exit_])) == set(db.objects)
    # made_from=[lamp] returns the lamp itself plus all descendants.
    assert search(made_from=[w.lamp]) == [w.lamp, lamp, tiny]
    assert search(made_from=[w.lamp], not_made_from=[lamp]) == [w.lamp]
    assert search(made_from=[thing, exit_]) == []  # multiple made_from values are ANDed
    # Text queries combine with made_from, mine, and creatable filters.
    assert search("brass", made_from=[thing]) == [w.lamp, lamp, tiny]
    assert search("brass", not_made_from=[thing]) == [door]
    assert search("brass", made_from=[thing], filters=["mine"]) == [tiny]
    assert search("brass", actor=w.alice, made_from=[thing], filters=["mine"]) == [w.lamp, lamp]
    assert search("brass", made_from=[thing], filters=["creatable"]) == [lamp, tiny]  # fertile or owned
    assert search("brass", made_from=[w.lamp], filters=["creatable", "mine"]) == [tiny]
    assert search("brass", not_made_from=[exit_], filters=["mine"]) == [tiny]
    # Direct #N lookup still enforces ancestor filters.
    assert search(f"#{tiny}", made_from=[w.lamp]) == [tiny]
    assert search(f"#{door}", made_from=[w.lamp]) == []
    assert search(f"#{door}", not_made_from=[thing]) == [door]
    # Unknown object IDs in ancestor filters raise InvalidValue.
    with pytest.raises(InvalidValue, match=r"^#999 is not a valid object$"):
        search(made_from=[999])
    db.recycle(tiny)
    with pytest.raises(InvalidValue, match=rf"^#{tiny} is not a valid object$"):
        search(not_made_from=[tiny])
    for given in ("5", None, True, 2.0):
        with pytest.raises(InvalidValue, match="^narrow a search by an object's number$"):
            search(made_from=[given])


# -- describing objects -------------------------------------------------------------


def test_describe_shows_an_object_its_family_and_what_it_holds(w):
    view = editing.describe(w.db, w.bob, w.alice)
    assert {k: view[k] for k in ("id", "name", "fertile", "wizard")} == {
        "id": w.alice,
        "name": "Alice",
        "fertile": False,
        "wizard": False,
    }
    assert view["parent"] == {"id": w.sys("player"), "name": "generic player"}
    assert view["owner"] == {"id": w.alice, "name": "Alice"}
    assert view["location"] == {"id": w.sys("start_room"), "name": "The First Room"}
    assert view["contents"] == [{"id": w.lamp, "name": "brass lamp"}]
    assert editing.describe(w.db, w.bob, w.sys("thing"))["children"][-1] == {
        "id": w.lamp,
        "name": "brass lamp",
    }
    assert editing.describe(w.db, w.bob, WIZARD)["wizard"] is True
    with pytest.raises(InvalidObject):
        editing.describe(w.db, w.bob, 999)


def test_describe_says_what_an_object_is_made_from_by_the_names_sys_gives_it(w):
    def kinds(oid: int) -> list[str]:
        return editing.describe(w.db, w.bob, oid)["kinds"]

    door = w.db.create(w.sys("locked_door"), owner=w.alice)
    assert kinds(w.lamp) == ["thing"] and kinds(w.alice) == ["player"]
    assert kinds(w.sys("start_room")) == ["room"] and kinds(w.sys("container")) == ["thing"]
    assert kinds(door) == ["locked_door", "exit"]
    # Objects exclude themselves and ROOT from their kinds list.
    assert kinds(w.sys("exit")) == [] and kinds(ROOT) == [] and kinds(SYS) == []
    # Only sys references readable by the actor appear in kinds.
    with w.db.writing_core():
        w.db.set_prop_perms(SYS, "exit", "")
    assert kinds(door) == ["locked_door"]
    assert editing.describe(w.db, WIZARD, door)["kinds"] == ["locked_door", "exit"]


def test_describe_and_the_gallery_say_whether_it_is_a_room_the_generic_room_too(w):
    # is_room is True for sys.room itself and all room descendants so create forms place them at None.
    rooms = [w.sys(key) for key in ("room", "start_room", "nowhere", "echoing_hall", "detailed_room")]
    others = [w.sys(key) for key in ("thing", "exit", "player", "container")] + [w.lamp, w.alice, ROOT, SYS]
    assert [editing.describe(w.db, w.bob, oid)["room"] for oid in rooms] == [True] * len(rooms)
    assert [editing.describe(w.db, w.bob, oid)["room"] for oid in others] == [False] * len(others)
    offered = {entry["name"]: entry["room"] for entry in editing.gallery(w.db, w.bob)}
    rooms = {"generic echoing hall", "generic detailed room"}
    assert {name for name, room in offered.items() if room} == rooms


def test_describe_says_whether_the_actor_may_make_things_from_it(w):
    # can_create is True for fertile objects, or for the owner and wizards.
    assert editing.describe(w.db, w.bob, w.sys("thing"))["can_create"] is True
    assert editing.describe(w.db, w.bob, w.lamp)["can_create"] is False
    assert editing.describe(w.db, w.alice, w.lamp)["can_create"] is True
    assert editing.describe(w.db, WIZARD, w.lamp)["can_create"] is True
    w.db.set_fertile(w.lamp, True)
    assert editing.describe(w.db, w.bob, w.lamp)["can_create"] is True


def test_a_declared_propertys_view_gives_the_default_it_is_declared_with(w):
    props = {p["name"]: p for p in editing.describe(w.db, w.bob, w.lamp)["props"]}
    assert props["aliases"]["declared"] == {
        "type": "list",
        "description": "Other words for it, such as lamp for a brass lamp.",
        "default": [],
    }
    assert "default" not in props["description"]["declared"]  # no declared default
    assert editing.prop_view(w.db, w.bob, w.lamp, "aliases")["declared"] == props["aliases"]["declared"]


def test_describe_lists_inherited_properties_with_the_value_this_object_sees(w):
    w.db.add_prop(w.lamp, "secret", "wick", owner=w.alice, perms="")
    props = {p["name"]: p for p in editing.describe(w.db, w.bob, w.lamp)["props"]}
    # Properties are ordered own first, then prototype, then root.
    assert list(props)[:2] == ["secret", "take_msg"] and list(props)[-1] == "contents"
    assert props["name"] == {
        "name": "name",
        "value": "brass lamp",
        "owner": {"id": w.alice, "name": "Alice"},  # rc property owned by lamp's owner
        "perms": "rc",
        "defined_on": ROOT,
        "readable": True,
        "writable": False,  # Bob cannot write
        "locked": False,  # non-core object
        "declared": {"type": "str", "description": props["name"]["declared"]["description"]},  # on thing
    }
    assert props["take_msg"]["defined_on"] == w.sys("thing")
    assert props["take_msg"]["value"] == "You take {thing}."
    # Unreadable properties omit their value and set readable=False.
    assert props["secret"] == {
        "name": "secret",
        "owner": {"id": w.alice, "name": "Alice"},
        "perms": "",
        "defined_on": w.lamp,
        "readable": False,
        "writable": False,
        "locked": False,
        "declared": None,
    }
    mine = {p["name"]: p for p in editing.describe(w.db, w.alice, w.lamp)["props"]}
    assert mine["secret"]["value"] == "wick" and mine["name"]["writable"] is True
    assert {p["name"] for p in editing.describe(w.db, w.bob, w.lamp)["props"]} == set(props)


def test_describe_lists_the_verbs_an_object_answers_to(w):
    look = "def look_self():\n    player.tell('a lamp')\n"
    w.db.add_verb(w.lamp, "look_self", look, owner=w.alice)
    verbs = {v["name"]: v for v in editing.describe(w.db, w.bob, w.lamp)["verbs"]}
    assert verbs["look_self"] == {
        "name": "look_self",
        "owner": {"id": w.alice, "name": "Alice"},
        "perms": "x",
        "commands": [],
        "inherits": False,
        "commands_from": None,
        "defined_on": w.lamp,  # nearest override shadows root's definition
        "readable": False,
        "editable": False,
    }
    assert verbs["tell"]["defined_on"] == ROOT
    assert (verbs["tell"]["readable"], verbs["tell"]["editable"]) == (True, False)
    w.db.set_core_locked(False)  # unlock core so wizard can edit root verbs
    assert editing.describe(w.db, WIZARD, w.lamp)["verbs"][0]["editable"] is True


def test_describe_lists_the_verbs_by_name_ignoring_case_whichever_object_defines_each(w):
    db = w.db
    for name in ("zap", "Lift", "alpha", "lift", "tell"):  # tell overrides root and sorts alphabetically
        db.add_verb(w.lamp, name, f"def {name}():\n    pass\n", owner=w.alice)
    names = [v["name"] for v in editing.describe(db, w.alice, w.lamp)["verbs"]]
    assert names == sorted(names, key=lambda n: (n.casefold(), n))
    assert names.index("alpha") < names.index("Lift") < names.index("lift") < names.index("look_self")
    assert names.index("look_self") < names.index("tell") < names.index("zap") == len(names) - 1
    assert names.count("tell") == 1  # deduplicated to nearest override
    [tell] = [v for v in editing.describe(db, w.alice, w.lamp)["verbs"] if v["name"] == "tell"]
    assert tell["defined_on"] == w.lamp
    # Own and inherited verbs merge in sorted order.
    thing = editing.describe(db, w.alice, w.sys("thing"))["verbs"]
    assert [v["name"] for v in thing] == sorted((v["name"] for v in thing), key=lambda n: (n.casefold(), n))
    assert {v["defined_on"] for v in thing} == {ROOT, w.sys("thing")}


# -- verbs: reading -----------------------------------------------------------------


def test_anyone_may_read_a_core_verb_and_only_its_owner_or_a_wizard_one_without_r(w):
    view = editing.verb_view(w.db, w.bob, w.alice, "inventory")
    assert view["defined_on"] == w.sys("player") and view["perms"] == "rx"
    assert view["source"].startswith("def inventory():")
    assert view["commands"][0] == "i" and view["editable"] is False and view["history"] == []
    assert view["owner"] == {"id": WIZARD, "name": "Wizard"}
    w.db.add_verb(w.lamp, "rub", "def rub():\n    pass\n", owner=w.alice, perms="x")
    with pytest.raises(PermissionDenied, match=f"#{w.lamp}.rub is not readable by #{w.bob}"):
        editing.verb_view(w.db, w.bob, w.lamp, "rub")
    for reader in (w.alice, WIZARD):
        assert editing.verb_view(w.db, reader, w.lamp, "rub")["editable"] is True
    with pytest.raises(VerbNotFound):
        editing.verb_view(w.db, w.bob, w.lamp, "polish")


def test_a_verbs_history_comes_from_the_store(w):
    with Store(":memory:") as store:
        store.save_db(w.db)
        editing.save_verb(w.db, w.alice, w.lamp, "look_closer", LOOK)
        editing.save_verb(w.db, w.alice, w.lamp, "look_closer", LOOK + "    pass\n")
        store.apply(w.db.drain_changes())
        history = editing.verb_view(w.db, w.bob, w.lamp, "look_closer", store)["history"]
        alice = {"id": w.alice, "name": "Alice"}
        assert [(h["version"], h["author"]) for h in history] == [(1, alice), (2, alice)]
        assert editing.version_view(w.db, w.bob, w.lamp, "look_closer", 1, store)["source"] == LOOK
        first = editing.verb_view(w.db, w.bob, w.sys("player"), "inventory", store)["history"]
        assert [(h["version"], h["author"]) for h in first] == [(1, None)]  # initial install version
        with pytest.raises(VerbNotFound, match="has no version 3"):
            editing.version_view(w.db, w.bob, w.lamp, "look_closer", 3, store)


# -- verbs: saving and deleting -------------------------------------------------------


def test_an_owner_adds_a_verb_to_their_object_and_owns_it(w):
    assert editing.save_verb(w.db, w.alice, w.lamp, "look_closer", LOOK, ["examine <this> closely"])
    record = w.db.objects[w.lamp]["verbs"]["look_closer"]
    assert record == {"code": LOOK, "owner": w.alice, "perms": "rx", "commands": ["examine <this> closely"]}
    [change] = w.db.drain_changes()
    assert change == Change("add_verb", w.lamp, "look_closer", record, w.alice)  # author recorded as Alice


def test_nobody_else_but_a_wizard_adds_a_verb_to_an_object(w):
    with pytest.raises(PermissionDenied, match=f"#{w.bob} may not add verbs to #{w.lamp}"):
        editing.save_verb(w.db, w.bob, w.lamp, "look_closer", LOOK)
    assert "look_closer" not in w.db.objects[w.lamp]["verbs"]
    editing.save_verb(w.db, WIZARD, w.lamp, "look_closer", LOOK)
    assert w.db.objects[w.lamp]["verbs"]["look_closer"]["owner"] == WIZARD


def test_a_verb_is_changed_by_its_owner_or_a_wizard_only(w):
    w.db.add_verb(w.lamp, "rub", "def rub():\n    pass\n", owner=WIZARD, perms="rx")
    w.db.drain_changes()
    # Object ownership does not grant edit permission on a wizard-owned verb.
    for actor in (w.alice, w.bob):
        with pytest.raises(PermissionDenied, match=f"may not change #{w.lamp}.rub, which is #{WIZARD}'s"):
            editing.save_verb(w.db, actor, w.lamp, "rub", "def rub():\n    fail('no')\n")
    assert w.db.drain_changes() == []
    editing.save_verb(w.db, w.alice, w.lamp, "look_closer", LOOK)
    new = LOOK.replace("description", "name")
    assert not editing.save_verb(w.db, w.alice, w.lamp, "look_closer", new, ["peer at <this>"], "x")
    assert w.db.objects[w.lamp]["verbs"]["look_closer"] == {
        "code": new,
        "owner": w.alice,
        "perms": "x",
        "commands": ["peer at <this>"],
    }
    # Wizards can edit any verb, preserving original verb owner while recording wizard as author.
    w.db.drain_changes()
    editing.save_verb(w.db, WIZARD, w.lamp, "look_closer", LOOK)
    [change] = w.db.drain_changes()
    assert (change.kind, change.author, change.value["owner"]) == ("set_verb", WIZARD, w.alice)
    assert change.value["commands"] == ["peer at <this>"]  # omitted commands stay unchanged


def test_only_a_programmer_or_a_wizard_adds_or_changes_a_verb_but_an_owner_still_deletes_one(w):
    editing.save_verb(w.db, w.alice, w.lamp, "look_closer", LOOK)  # Alice has default programmer grant
    assert editing.verb_view(w.db, w.alice, w.lamp, "look_closer")["editable"]
    w.db.set_value(w.alice, "grants", [])  # revoke programmer grant
    w.db.drain_changes()
    refused = f"#{w.alice} needs the programmer grant to add or change verbs"
    for save in (
        lambda: editing.save_verb(w.db, w.alice, w.lamp, "look_closer", LOOK.replace("description", "name")),
        lambda: editing.save_verb(w.db, w.alice, w.lamp, "rub", "def rub():\n    pass\n"),
        lambda: editing.set_verb_perms(w.db, w.alice, w.lamp, "look_closer", "x"),
    ):
        with pytest.raises(PermissionDenied, match=refused):
            save()
    assert w.db.drain_changes() == []
    view = editing.describe(w.db, w.alice, w.lamp)
    assert not next(v for v in view["verbs"] if v["name"] == "look_closer")["editable"]
    assert not editing.verb_view(w.db, w.alice, w.lamp, "look_closer")["editable"]
    assert editing.verb_view(w.db, WIZARD, w.lamp, "look_closer")["editable"]  # wizards bypass grant
    editing.save_verb(w.db, WIZARD, w.lamp, "look_closer", LOOK)
    editing.delete_verb(w.db, w.alice, w.lamp, "look_closer")  # deleting own verb needs no grant
    w.db.set_value(w.alice, "grants", ["programmer"])
    assert editing.save_verb(w.db, w.alice, w.lamp, "look_closer", LOOK)


def test_saving_a_verb_an_object_inherits_overrides_it_on_that_object(w):
    player = w.sys("player")
    source = "def inventory():\n    player.tell('Alice looks.')\n"
    assert editing.save_verb(w.db, w.alice, w.alice, "inventory", source)
    definer, record = w.db.find_verb(w.alice, "inventory")
    assert (definer, record["code"], record["owner"]) == (w.alice, source, w.alice)
    assert w.db.objects[player]["verbs"]["inventory"]["code"] != source  # prototype verb left intact
    # Bob cannot override a verb on Alice's player even if the parent verb is readable.
    with pytest.raises(PermissionDenied):
        editing.save_verb(w.db, w.bob, w.alice, "who", "def who():\n    pass\n")


def test_an_override_saved_without_commands_inherits_those_of_the_verb_it_overrides(w):
    # New override verbs saved without explicit commands inherit parent commands (commands=None); passing
    # explicit commands uses them, and non-override verbs start with [].
    db = w.db
    room = db.create(w.sys("room"), owner=w.alice)
    say = "def say(text, person: Person | None = None):\n    inherited(text, person)\n"
    assert editing.save_verb(db, w.alice, room, "say", say)
    assert db.objects[room]["verbs"]["say"]["commands"] is None
    patterns = ["say <text...>", "say to <person> <text...>", '"<text...>']
    assert commands_of(db, room, "say") == (patterns, w.sys("room"))
    look = "def look(thing=None):\n    inherited(thing)\n"
    assert editing.save_verb(db, w.alice, room, "look", look, [])
    assert db.objects[room]["verbs"]["look"]["commands"] is None
    go = "def go(direction: str):\n    inherited(direction)\n"
    assert editing.save_verb(db, w.alice, room, "go", go, ["leave <direction>"])
    assert db.objects[room]["verbs"]["go"]["commands"] == ["leave <direction>"]
    assert editing.save_verb(db, w.alice, room, "hum", "def hum():\n    pass\n")
    assert db.objects[room]["verbs"]["hum"]["commands"] == []
    with pytest.raises(InvalidValue, match="overrides no verb, so it has no commands to inherit"):
        editing.save_verb(db, w.alice, room, "hum", "def hum():\n    pass\n", INHERIT)
    # Subsequent saves preserve existing commands when omitted, clear them on [], and restore inheritance
    # when INHERIT is passed.
    assert not editing.save_verb(db, w.alice, room, "say", say + "# again\n")
    assert db.objects[room]["verbs"]["say"]["commands"] is None
    assert not editing.save_verb(db, w.alice, room, "say", say, [])
    assert db.objects[room]["verbs"]["say"]["commands"] == []
    assert not editing.save_verb(db, w.alice, room, "say", say, INHERIT)
    assert db.objects[room]["verbs"]["say"]["commands"] is None
    # editing.add_verb follows the same inheritance rule for new overrides.
    editing.add_verb(db, w.alice, room, "emote", "def emote(text):\n    inherited(text)\n", [])
    assert db.objects[room]["verbs"]["emote"]["commands"] is None


def test_an_override_starts_as_one_that_passes_everything_on_to_the_verb_it_overrides(w):
    # override_verb copies parameters, annotations, defaults, docstring, and perms, inherits commands, and
    # forwards all arguments to inherited().
    db = w.db
    room, generic = db.create(w.sys("room"), owner=w.alice), w.sys("room")
    source = editing.override_verb(db, w.alice, room, "look")
    assert source == (
        "def look(thing=None):\n"
        '    """Look around, or at something.\n'
        "\n"
        "    - The thing can be here, in your hands, or anywhere by its number, such as #12.\n"
        "    - Out of reach, you see only its name and description.\n"
        '    """\n'
        f"    # This passes every argument on to #{generic}.look, which it overrides.\n"
        "    # Write what it does differently before or after the call, or in its place.\n"
        "    return inherited(thing)\n"
    )
    # Overriding detailed_room.look preserves its Obj | str annotation and default.
    detailed = w.sys("detailed_room")
    study = db.create(detailed, owner=w.alice)
    assert editing.override_verb(db, w.alice, study, "look") == (
        "def look(thing: Obj | str | None = None):\n"
        '    """Look around, or at something.\n'
        "\n"
        "    - The thing can be here, in your hands, or anywhere by its number, such as #12.\n"
        "    - Out of reach, you see only its name and description.\n"
        "    - This room shows more of what you name, such as a window.\n"
        '    """\n'
        f"    # This passes every argument on to #{detailed}.look, which it overrides.\n"
        "    # Write what it does differently before or after the call, or in its place.\n"
        "    return inherited(thing)\n"
    )
    mine, core = db.objects[room]["verbs"]["look"], db.objects[generic]["verbs"]["look"]
    assert (mine["code"], mine["owner"], mine["perms"], mine["commands"]) == (
        source,
        w.alice,
        core["perms"],
        None,
    )
    # Passing explicit commands to override_verb stores them instead of inheriting.
    editing.override_verb(db, w.alice, room, "go", ["leave <direction>"])
    assert db.objects[room]["verbs"]["go"]["commands"] == ["leave <direction>"]
    assert db.objects[room]["verbs"]["go"]["code"].endswith("    return inherited(direction)\n")


def test_a_pass_through_passes_each_kind_of_parameter_on_as_it_came():
    def through(signature: str) -> tuple[str, str]:
        lines = editing.pass_through(f"def f({signature}):\n    pass\n", "f", "#9.f").split("\n")
        return lines[0], lines[-2].strip()

    # pass_through forwards only explicit parameters (this and player are implicit globals).
    assert through("") == ("def f():", "return inherited()")
    assert through("a, b=2, *rest, c, d: int = -1, **more") == (
        "def f(a, b=2, *rest, c, d: int = -1, **more):",
        "return inherited(a, b, *rest, c=c, d=d, **more)",
    )
    assert through("a, /, b, *, c=None") == (
        "def f(a, /, b, *, c=None):",
        "return inherited(a, b, c=c)",
    )
    assert through("*args, **kwargs") == ("def f(*args, **kwargs):", "return inherited(*args, **kwargs)")
    assert through("d={'a': [1, (2, 'x')]}, e=-1.5") == (
        "def f(d={'a': [1, (2, 'x')]}, e=-1.5):",
        "return inherited(d, e)",
    )
    # Non-type call expressions in annotations are stripped so they cannot run during checking; valid type
    # annotations are preserved.
    assert through("a: evil() = 1, b: list[Obj] | None = None") == (
        "def f(a=1, b: list[Obj] | None = None):",
        "return inherited(a, b)",
    )
    # Single-line docstrings stay single-line, and missing docstrings are omitted.
    one = editing.pass_through('def f():\n    """Do it."""\n', "f", "#9.f")
    assert one.split("\n")[1] == '    """Do it."""'
    # Non-literal default expressions, parameters named 'inherited', and non-function sources are rejected.
    for source, refused in (
        ("def f(x=sys.secret()):\n    pass\n", "#9.f has a default that is no plain value"),
        ("def f(*, x=[y]):\n    pass\n", "#9.f has a default that is no plain value"),
        ("def f(inherited):\n    pass\n", "#9.f has a parameter called inherited"),
        ("def g():\n    pass\n", "#9.f has no function f"),
        ("def f()\n", "#9.f has no function f"),
    ):
        with pytest.raises(InvalidValue, match=refused):
            editing.pass_through(source, "f", "#9.f")
    # Generated stubs properly escape triple quotes and backslashes in docstrings.
    tricky = 'def f():\n    """Quotes \\"\\"\\" and a backslash \\\\ too.\n\n    - A rule."""\n'
    made = editing.pass_through(tricky, "f", "#9.f")
    assert ast.get_docstring(ast.parse(made).body[0]) == ast.get_docstring(ast.parse(tricky).body[0])


def test_an_override_is_made_only_by_the_rules_a_new_verb_is_and_of_a_verb_the_actor_may_read(w):
    db = w.db
    room = db.create(w.sys("room"), owner=w.alice)
    db.drain_changes()
    with pytest.raises(PermissionDenied, match=f"#{w.bob} may not add verbs to #{room}"):
        editing.override_verb(db, w.bob, room, "say")
    with pytest.raises(VerbNotFound):
        editing.override_verb(db, w.alice, room, "hum")  # no inherited verb named 'hum'
    secret = "def peek():\n    player.tell('secret')\n"
    hidden = db.create(w.sys("room"), owner=w.bob)
    db.add_verb(hidden, "peek", secret, owner=w.bob, perms="x")
    db.set_fertile(hidden, True)
    copy = db.create(hidden, owner=w.alice)
    db.drain_changes()
    with pytest.raises(PermissionDenied, match=f"#{hidden}.peek is not readable by #{w.alice}"):
        editing.override_verb(db, w.alice, copy, "peek")  # unreadable parent verb cannot be overridden
    w.db.set_value(w.alice, "grants", [])
    w.db.drain_changes()
    with pytest.raises(PermissionDenied, match="needs the programmer grant"):
        editing.override_verb(db, w.alice, room, "say")
    w.db.set_value(w.alice, "grants", ["programmer"])
    editing.override_verb(db, w.alice, room, "say")
    with pytest.raises(AlreadyDefined, match=f"#{room} defines a verb 'say' already"):
        editing.override_verb(db, w.alice, room, "say")  # already defined locally
    # Failed override_verb calls write no changes.
    assert [c.name for c in db.drain_changes() if c.kind == "add_verb"] == ["say"]
    # Locked core objects refuse override_verb even for wizards.
    thing = w.sys("thing")
    inherited = next(name for name in db.objects[ROOT]["verbs"] if name not in db.objects[thing]["verbs"])
    with pytest.raises(CoreLocked):
        editing.override_verb(db, WIZARD, thing, inherited)
    assert db.drain_changes() == []
    # verb_view reports override metadata and generated pass-through source.
    view = editing.verb_view(db, w.alice, room, "say")
    assert view["overrides"] == {
        "object": editing.ref(db, w.sys("room")),
        "readable": True,
        "pass_through": db.objects[room]["verbs"]["say"]["code"],
    }
    assert editing.verb_view(db, w.alice, w.sys("room"), "say")["overrides"] is None  # root definition
    db.add_verb(copy, "peek", "def peek():\n    pass\n", owner=w.alice)
    assert editing.verb_view(db, w.alice, copy, "peek")["overrides"] == {
        "object": editing.ref(db, hidden),
        "readable": False,
        "pass_through": None,
    }


def test_a_verb_that_will_not_do_is_refused_and_nothing_changes(w):
    editing.save_verb(w.db, w.alice, w.lamp, "look_closer", LOOK)
    w.db.drain_changes()
    for kwargs in [
        {"commands": ["<this> rub"]},  # pattern must begin with a literal command word
        {"commands": "rub <this>"},
        {"perms": "rwx"},
        {"name": "look closer"},
        {"source": 5},
    ]:
        args = {"name": "look_closer", "source": LOOK, **kwargs}
        with pytest.raises(ValueError):
            editing.save_verb(
                w.db, w.alice, w.lamp, args["name"], args["source"], args.get("commands"), args.get("perms")
            )
    with pytest.raises(PatternError):
        editing.save_verb(w.db, w.alice, w.lamp, "rub", "def rub():\n    pass\n", ["<this>"])
    assert w.db.drain_changes() == []
    # Unparseable work-in-progress source is still saved so players do not lose drafts.
    editing.save_verb(w.db, w.alice, w.lamp, "look_closer", "def look_closer()\n")
    assert w.db.objects[w.lamp]["verbs"]["look_closer"]["code"] == "def look_closer()\n"


RUB = "def rub():\n    player.tell('It glows.')\n"


def test_a_verb_is_deleted_by_its_owner_the_objects_owner_or_a_wizard_only(w):
    db = w.db
    editing.save_verb(db, w.alice, w.lamp, "look_closer", LOOK)
    db.drain_changes()
    # Bob owns neither the verb nor the object, so deletion is refused.
    refused = f"#{w.bob} may not delete #{w.lamp}.look_closer, since neither the verb nor #{w.lamp} is theirs"
    with pytest.raises(PermissionDenied, match=refused):
        editing.delete_verb(db, w.bob, w.lamp, "look_closer")
    assert db.drain_changes() == [] and "look_closer" in db.objects[w.lamp]["verbs"]
    editing.delete_verb(db, w.alice, w.lamp, "look_closer")  # owner deletes own verb
    assert "look_closer" not in db.objects[w.lamp]["verbs"]
    # Object owners can delete any verb on their object (even Bob's or a wizard's) without programmer grant.
    db.set_value(w.alice, "grants", [])
    for owner in (WIZARD, w.bob):
        db.add_verb(w.lamp, "rub", RUB, owner=owner)
        editing.delete_verb(db, w.alice, w.lamp, "rub")
        assert "rub" not in db.objects[w.lamp]["verbs"]
    # A verb's owner can delete their own verb from someone else's object.
    db.add_verb(w.lamp, "rub", RUB, owner=w.bob)
    editing.delete_verb(db, w.bob, w.lamp, "rub")
    assert "rub" not in db.objects[w.lamp]["verbs"]
    # Wizards can delete any verb from any unlocked object.
    db.add_verb(w.lamp, "rub", RUB, owner=w.alice)
    editing.delete_verb(db, WIZARD, w.lamp, "rub")
    with pytest.raises(VerbNotFound):
        editing.delete_verb(db, w.alice, w.lamp, "rub")
    # Inherited verbs cannot be deleted from child objects, even by a wizard.
    for actor in (w.alice, WIZARD):
        with pytest.raises(VerbNotFound):
            editing.delete_verb(db, actor, w.lamp, "tell")
    assert "tell" in db.objects[ROOT]["verbs"]
    # Non-wizards cannot delete verbs from core prototypes.
    with pytest.raises(PermissionDenied):
        editing.delete_verb(db, w.alice, w.sys("player"), "inventory")
    assert "inventory" in db.objects[w.sys("player")]["verbs"]
    # Deleting a local override reveals the inherited verb again.
    db.add_verb(w.lamp, "tell", "def tell(text):\n    pass\n", owner=WIZARD)
    editing.delete_verb(db, w.alice, w.lamp, "tell")
    assert db.find_verb(w.lamp, "tell")[0] == ROOT


def test_a_verbs_view_says_whether_the_actor_may_delete_it_from_the_object_asked_for(w):
    db = w.db
    db.set_core_locked(False)  # unlock core so wizard can edit/delete root verbs
    db.add_verb(w.lamp, "rub", RUB, owner=WIZARD, perms="rx")  # wizard-owned verb on Alice's lamp
    db.add_verb(w.lamp, "polish", RUB.replace("rub", "polish"), owner=w.bob, perms="rx")  # Bob-owned verb

    def may(actor: int, oid: int, name: str) -> tuple[bool, bool]:
        view = editing.verb_view(db, actor, oid, name)
        return view["editable"], view["deletable"]

    # Object owner can delete (but not edit) other owners' verbs on her object.
    assert may(w.alice, w.lamp, "rub") == may(w.alice, w.lamp, "polish") == (False, True)
    # Bob can edit and delete his own verb, but neither on the wizard's verb.
    assert may(w.bob, w.lamp, "polish") == (True, True)
    assert may(w.bob, w.lamp, "rub") == (False, False)
    # Wizards can edit and delete any verb on unlocked objects.
    assert may(WIZARD, w.lamp, "rub") == may(WIZARD, w.lamp, "polish") == (True, True)
    # Inherited verbs are not deletable on children, only on their defining object.
    assert may(w.alice, w.lamp, "tell") == (False, False)
    assert may(WIZARD, w.lamp, "tell") == (True, False)
    assert may(WIZARD, ROOT, "tell") == (True, True)
    assert may(w.alice, ROOT, "tell") == (False, False)
    # Revoking programmer blocks editing while preserving deletion rights.
    db.set_value(w.alice, "grants", [])
    db.add_verb(w.lamp, "dim", RUB.replace("rub", "dim"), owner=w.alice, perms="rx")
    assert may(w.alice, w.lamp, "dim") == (False, True)
    assert may(w.alice, w.lamp, "rub") == (False, True)


# -- properties -----------------------------------------------------------------------


def test_properties_are_read_and_written_with_the_actors_permissions(w):
    assert editing.read_prop(w.db, w.bob, w.lamp, "name")["value"] == "brass lamp"
    w.db.add_prop(w.lamp, "secret", "wick", owner=w.alice, perms="")
    with pytest.raises(PermissionDenied, match="not readable"):
        editing.read_prop(w.db, w.bob, w.lamp, "secret")
    assert editing.read_prop(w.db, w.alice, w.lamp, "secret")["value"] == "wick"
    assert editing.read_prop(w.db, WIZARD, w.lamp, "secret")["value"] == "wick"
    # 'rc' properties are writable by the child's owner (Alice), not by others.
    assert editing.write_prop(w.db, w.alice, w.lamp, "name", "lamp of brass")["value"] == "lamp of brass"
    with pytest.raises(PermissionDenied, match="not writable"):
        editing.write_prop(w.db, w.bob, w.lamp, "name", "Bob's lamp")
    # Read-only wizard-owned properties like location are writable only by wizards.
    with pytest.raises(PermissionDenied):
        editing.write_prop(w.db, w.alice, w.lamp, "location", None)
    view = editing.write_prop(w.db, WIZARD, w.lamp, "location", objref(w.bob))
    assert view["value"] == objref(w.bob)
    with pytest.raises(PropertyNotFound):
        editing.write_prop(w.db, w.alice, w.lamp, "colour", "red")  # must define property first
    with pytest.raises(ReadOnlyProperty):
        editing.write_prop(w.db, w.alice, w.lamp, "id", 3)
    with pytest.raises(InvalidValue):
        editing.write_prop(w.db, w.alice, w.lamp, "name", {"__obj__": "lamp"})


def test_a_property_is_added_by_the_objects_owner_or_a_wizard(w):
    view = editing.add_prop(w.db, w.alice, w.lamp, "fuel", 3, "rw")
    assert view == {
        "name": "fuel",
        "value": 3,
        "owner": {"id": w.alice, "name": "Alice"},
        "perms": "rw",
        "defined_on": w.lamp,
        "readable": True,
        "writable": True,
        "locked": False,
        "declared": None,
    }
    [change] = w.db.drain_changes()
    assert change == Change("add_prop", w.lamp, "fuel", {"value": 3, "owner": w.alice, "perms": "rw"})
    with pytest.raises(PermissionDenied, match=f"#{w.bob} may not add properties to #{w.lamp}"):
        editing.add_prop(w.db, w.bob, w.lamp, "wick", "long")
    assert editing.add_prop(w.db, WIZARD, w.lamp, "wick", "long")["owner"]["id"] == WIZARD


def test_a_property_name_that_is_taken_is_refused(w):
    # Cannot redefine a property already defined on the object or any ancestor.
    for name in ("location", "take_msg"):
        with pytest.raises(AlreadyDefined, match="already, from #"):
            editing.add_prop(w.db, w.alice, w.lamp, name, "mine")
    editing.add_prop(w.db, w.alice, w.lamp, "fuel", 3)
    with pytest.raises(AlreadyDefined, match=f"#{w.lamp} has a property 'fuel' already$"):
        editing.add_prop(w.db, w.alice, w.lamp, "fuel", 4)
    # Cannot add a property on a prototype if a descendant already defines it.
    with pytest.raises(AlreadyDefined, match=f"#{w.lamp} descends from #{w.sys('thing')} and has"):
        editing.add_prop(w.db, WIZARD, w.sys("thing"), "fuel", 0)
    for name in ("id", "two words", "class", 5):
        with pytest.raises((ValueError, InvalidValue)):
            editing.add_prop(w.db, w.alice, w.lamp, name, 1)
    with pytest.raises(ValueError, match="letters of 'rwc'"):
        editing.add_prop(w.db, w.alice, w.lamp, "oil", 1, "x")
    with pytest.raises(InvalidValue):
        editing.add_prop(w.db, w.alice, w.lamp, "oil", float("nan"))


BOTH = "a name is a property or a verb, not both"


def test_a_name_is_a_property_or_a_verb_not_both(w):
    db = w.db
    box = db.create(w.sys("container"), owner=w.alice)
    db.drain_changes()
    # Cannot add a property with the same name as an own or inherited verb.
    with pytest.raises(AlreadyDefined, match=f"^open is a verb of this object already, and {BOTH}$"):
        editing.add_prop(db, w.alice, box, "open", True)
    with pytest.raises(AlreadyDefined, match=f"^look_self is a verb of this object already, and {BOTH}$"):
        editing.add_prop(db, w.alice, w.lamp, "look_self", "A lamp.")
    # Cannot add a property on a prototype if a descendant defines a verb with that name.
    editing.save_verb(db, w.alice, w.lamp, "rub", "def rub():\n    pass\n")
    made_from = f"of #{w.lamp}, which is made from this object"
    with pytest.raises(AlreadyDefined, match=f"^rub is a verb {made_from}, and {BOTH}$"):
        editing.add_prop(db, WIZARD, w.sys("thing"), "rub", 0)
    # Cannot add a verb with the same name as a property on self, an ancestor, or a descendant.
    editing.add_prop(db, w.alice, w.lamp, "fuel", 3)
    db.drain_changes()
    for actor, oid, name, where in [
        (w.alice, w.lamp, "fuel", "of this object already"),
        (w.alice, w.lamp, "location", "of this object already"),
        (w.alice, box, "opened", "of this object already"),
        (WIZARD, w.sys("thing"), "fuel", made_from),
    ]:
        with pytest.raises(AlreadyDefined, match=f"^{name} is a property {where}, and {BOTH}$"):
            editing.save_verb(db, actor, oid, name, f"def {name}():\n    pass\n")
    assert db.drain_changes() == []  # failed checks wrote no DB changes
    # Overriding an inherited verb does not collide with the namespace check.
    assert editing.save_verb(db, w.alice, w.lamp, "look_self", "def look_self():\n    pass\n")


def test_deleting_a_property_where_it_is_defined_takes_its_values_below_with_it(w):
    thing = w.sys("thing")
    w.db.set_core_locked(False)  # unlock core so wizard can add/delete prop on sys.thing
    editing.add_prop(w.db, WIZARD, thing, "weight", 1, "rc")
    editing.write_prop(w.db, w.alice, w.lamp, "weight", 5)  # Alice overrides rc property on lamp
    assert w.db.objects[w.lamp]["props"]["weight"]["owner"] == w.alice
    with pytest.raises(PermissionDenied, match=f"#{thing} is #{WIZARD}'s"):
        editing.delete_prop(w.db, w.alice, thing, "weight")
    editing.delete_prop(w.db, WIZARD, thing, "weight")
    assert "weight" not in w.db.objects[thing]["props"] and "weight" not in w.db.objects[w.lamp]["props"]
    with pytest.raises(PropertyNotFound):
        editing.delete_prop(w.db, WIZARD, thing, "weight")
    # Object owner can delete properties defined on her object even if wizard-owned.
    editing.add_prop(w.db, WIZARD, w.lamp, "blessing", "a wizard's", "")
    editing.delete_prop(w.db, w.alice, w.lamp, "blessing")
    assert "blessing" not in w.db.objects[w.lamp]["props"]


def test_deleting_an_inherited_propertys_value_lets_the_inherited_one_show_through(w):
    editing.write_prop(w.db, w.alice, w.lamp, "take_msg", "You lift {thing}.")
    with pytest.raises(PermissionDenied, match="not writable"):
        editing.delete_prop(w.db, w.bob, w.lamp, "take_msg")
    editing.delete_prop(w.db, w.alice, w.lamp, "take_msg")
    assert w.db.get_value(w.lamp, "take_msg") == "You take {thing}."
    with pytest.raises(InvalidValue, match=f"inherits 'take_msg' from #{w.sys('thing')}"):
        editing.delete_prop(w.db, w.alice, w.lamp, "take_msg")
    with pytest.raises(PropertyNotFound):
        editing.delete_prop(w.db, w.alice, w.lamp, "colour")


def test_a_propertys_perms_are_changed_with_its_value_where_it_is_defined(w):
    editing.add_prop(w.db, w.alice, w.lamp, "fuel", 3, "r")
    kid = w.db.create(w.lamp, owner=w.bob)
    w.db.set_value(kid, "fuel", 5)
    w.db.drain_changes()
    view = editing.write_prop(w.db, w.alice, w.lamp, "fuel", 4, "rw")
    assert (view["value"], view["perms"]) == (4, "rw")
    assert w.db.objects[kid]["props"]["fuel"] == {
        "value": 5,
        "owner": w.alice,
        "perms": "rw",
    }  # propagates to descendants
    assert {c.kind for c in w.db.drain_changes()} == {"set_value"}
    assert editing.write_prop(w.db, w.bob, w.lamp, "fuel", 1)["value"] == 1  # 'w' lets Bob write it
    for actor, oid, perms, error in [
        (w.bob, w.lamp, "r", PermissionDenied),  # Bob does not own lamp
        (w.bob, kid, "r", InvalidValue),  # perms can only change on defining object
        (w.alice, w.lamp, "x", ValueError),
    ]:
        with pytest.raises(error):
            editing.write_prop(w.db, actor, oid, "fuel", 2, perms)
    assert w.db.objects[w.lamp]["props"]["fuel"] == {"value": 1, "owner": w.alice, "perms": "rw"}
    # Object owner can edit perms on a wizard-owned property defined on her object, not write its value.
    editing.add_prop(w.db, WIZARD, w.lamp, "blessing", "none", "")
    with pytest.raises(PermissionDenied, match="not writable"):
        editing.write_prop(w.db, w.alice, w.lamp, "blessing", "mine", "r")
    assert editing.write_prop(w.db, w.alice, w.lamp, "blessing", "mine", "rw")["owner"]["id"] == WIZARD
    assert editing.write_prop(w.db, WIZARD, w.lamp, "fuel", 0, "")["perms"] == ""


def test_recycling_puts_what_an_object_held_where_it_was_and_removes_it(w):
    box = w.db.create(w.sys("container"), owner=w.alice)
    w.db.set_value(box, "location", objref(w.alice))
    w.db.set_value(w.alice, "contents", [objref(w.lamp), objref(box)])
    w.db.set_value(box, "contents", [objref(w.bob)])  # place Bob inside Alice's box
    w.db.set_value(w.bob, "location", objref(box))
    w.db.drain_changes()
    with pytest.raises(PermissionDenied, match=f"#{w.bob} may not recycle #{box}, which is #{w.alice}'s"):
        editing.recycle(w.db, w.bob, box)
    editing.recycle(w.db, w.alice, box)
    assert not w.db.valid(box)
    assert w.db.get_value(w.alice, "contents") == [objref(w.lamp), objref(w.bob)]
    assert w.db.get_value(w.bob, "location") == objref(w.alice)
    assert w.db.drain_changes()[-1] == Change("recycle", box)
    # SYS, players, and objects with children cannot be recycled, even by wizards.
    for actor, oid, error in [
        (WIZARD, SYS, "the system object"),
        (w.alice, w.alice, "may not recycle itself"),
        (WIZARD, w.sys("thing"), "is the parent of"),
    ]:
        with pytest.raises(InUse, match=error):
            editing.recycle(w.db, actor, oid)
    editing.recycle(w.db, WIZARD, w.lamp)
    assert w.db.get_value(w.alice, "contents") == [objref(w.bob)]


def test_recycling_makes_no_property_and_reads_contents_that_are_no_list_as_empty(w):
    # Defensive recycle handling when parent container has no contents property or non-list contents.
    box = w.db.create(w.sys("container"), owner=w.alice)
    w.db.set_value(box, "location", objref(SYS))
    w.db.set_value(box, "contents", 5)
    w.db.set_value(w.lamp, "location", objref(box))
    editing.recycle(w.db, w.alice, w.lamp)  # handles non-list contents safely
    assert w.db.get_value(box, "contents") == []
    editing.recycle(w.db, w.alice, box)  # handles missing contents prop on SYS
    assert not w.db.valid(box) and "contents" not in w.db.objects[SYS]["props"]


@pytest.mark.parametrize(
    "value",
    [None, True, 3, 2.5, "s", [1, [2]], {"a": {"b": None}}, objref(4), {"__event__": {"name": "x"}}],
)
def test_a_value_a_property_can_hold(value):
    assert editing.check_value(value) is value


@pytest.mark.parametrize(
    "value",
    [float("inf"), {"__obj__": "4"}, {"__obj__": True}, {1: "a"}, (1, 2), {1, 2}, b"x", [object()]],
)
def test_a_value_a_property_cannot_hold(value):
    with pytest.raises(InvalidValue):
        editing.check_value(value)


def test_a_value_is_checked_without_recursion_and_stops_at_its_size():
    deep = []
    for _ in range(100_000):  # deeper than Python recursion limit
        deep = [deep]
    with pytest.raises(InvalidValue, match="nested more than 100 deep"):
        editing.check_value(deep)
    with pytest.raises(InvalidValue, match="too large for #4.text, which holds 100 characters at most"):
        editing.check_value(["x" * 60, {"k": "y" * 60}], 100, "#4.text")
    assert editing.check_value(["x" * 60], 100) == ["x" * 60]
    with pytest.raises(InvalidValue, match="fits in 64 bits"):
        editing.check_value({"a": [2**63]})
    with pytest.raises(InvalidValue, match="fits in 64 bits"):
        editing.check_value(objref(2**64))


def test_an_edit_to_subscriptions_reaches_the_index_once_it_is_written(w, server):
    assert server._subscription_index()("ring") == []
    editing.add_prop(w.db, w.alice, w.lamp, "subscriptions", ["ring"])
    server.persist()
    assert server._subscription_index()("ring") == [w.lamp]
    editing.delete_prop(w.db, w.alice, w.lamp, "subscriptions")
    server.persist()
    assert server._subscription_index()("ring") == []


# -- the stub -------------------------------------------------------------------------


def stub_names(text: str) -> set[str]:
    """Return top-level function, class, and variable names declared in ``stub``."""
    names = set()
    for node in ast.parse(text).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.AnnAssign):
            names.add(node.target.id)
    return names


def stub_classes(text: str) -> dict[str, ast.ClassDef]:
    return {n.name: n for n in ast.parse(text).body if isinstance(n, ast.ClassDef)}


def class_members(cls: ast.ClassDef) -> dict[str, str]:
    """Return a mapping of attribute annotations and method signatures declared on ``cls``."""
    out = {}
    for node in cls.body:
        if isinstance(node, ast.AnnAssign):
            out[node.target.id] = ast.unparse(node.annotation)
        elif isinstance(node, ast.FunctionDef):
            out[node.name] = ast.unparse(node).split("\n")[0]
    return out


def test_every_builtin_the_prelude_offers_is_in_the_stub(w):
    public = set()
    for node in ast.parse(PRELUDE).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            public.add(node.name)
        elif isinstance(node, ast.Assign):
            public.update(t.id for t in node.targets if isinstance(t, ast.Name))
    public = {name for name in public if not name.startswith("_")}
    assert {"notify", "is_wizard", "fork", "Obj", "Event", "sys"} <= public
    declared = stub_names(typecheck.make_stub(w.db, w.lamp).text)
    assert public - declared == set()
    assert {"this", "player", "caller", "argstr", "verb"} <= declared


def test_the_stub_has_a_class_for_each_object_on_the_chains_typed_from_values(w):
    w.db.add_prop(w.lamp, "fuel", 3, owner=w.alice)
    w.db.add_prop(w.lamp, "brightness", 0.5, owner=w.alice)
    w.db.add_prop(w.lamp, "lit", False, owner=w.alice)
    w.db.add_prop(w.lamp, "owners", [], owner=w.alice)
    w.db.add_prop(w.lamp, "notes", {}, owner=w.alice)
    w.db.add_prop(w.lamp, "maker", objref(w.bob), owner=w.alice)
    w.db.add_prop(w.lamp, "last", {"__event__": {"name": "rub"}}, owner=w.alice)
    w.db.add_prop(w.lamp, "spare", None, owner=w.alice)
    w.db.add_prop(w.lamp, "secret", "wick", owner=w.alice, perms="")
    stub = typecheck.make_stub(w.db, w.lamp)
    lamp, thing, root = f"BrassLamp_{w.lamp}", f"GenericThing_{w.sys('thing')}", f"GenericObject_{ROOT}"
    player, system = f"GenericPlayer_{w.sys('player')}", f"TheSystemObject_{SYS}"
    assert (stub.this, stub.player) == (lamp, player)
    classes = stub_classes(stub.text)
    assert set(classes) >= {"Obj", root, thing, lamp, player, system, "Event"}
    bases = {name: ast.unparse(c.bases[0]) for name, c in classes.items() if c.bases}
    assert (bases[lamp], bases[thing], bases[root], bases[player], bases[system]) == (
        thing,
        root,
        "Obj",
        root,
        "Obj",
    )
    members = class_members(classes[lamp])
    assert members == {
        "fuel": "int",
        "brightness": "float",
        "lit": "bool",
        "owners": "list[Any]",
        "notes": "dict[str, Any]",
        "maker": "Obj",
        "last": "Event",
        "spare": "Any",  # None defaults to Any
        "secret": "Any",  # private property typed as Any to avoid leaking type
    }
    # Root properties and verbs populate the base Obj stub class.
    obj = class_members(classes["Obj"])
    assert (obj["name"], obj["location"], obj["contents"]) == ("str", "Any", "list[Any]")
    assert obj["announce"] == "def announce(self, text: Any, exclude: Any=...) -> Any:"
    assert "take_msg" in class_members(classes[thing]) and "take_msg" not in obj
    # Known object classes override Obj.__getattr__ with Never for strict attribute checking.
    assert class_members(classes[root])["__getattr__"] == "def __getattr__(self, name: Never) -> Never:"
    assert "__getattr__" in class_members(classes[system]) and "__getattr__" not in members
    assert f"sys: {system}" in stub.text.split("\n")


def test_the_stub_declares_verbs_as_methods_after_this_and_player(w):
    w.db.add_verb(
        w.lamp,
        "rub",
        "def rub(times: int, how='gently', *more, hard: bool = False, **rest) -> str:\n    return ''\n",
        owner=w.alice,
        perms="rx",
    )
    w.db.add_verb(w.lamp, "spell", "def spell(word: Lamp):\n    pass\n", owner=w.alice, perms="rx")
    w.db.add_verb(w.lamp, "hidden", "def hidden(x: int):\n    pass\n", owner=w.alice, perms="x")
    w.db.add_verb(w.lamp, "broken", "def broken(thing\n", owner=w.alice, perms="rx")
    w.db.add_verb(w.lamp, "fuel", "def fuel():\n    pass\n", owner=w.alice, perms="rx")
    w.db.add_prop(w.lamp, "fuel", 3, owner=w.alice)
    members = class_members(stub_classes(typecheck.make_stub(w.db, w.lamp).text)[f"BrassLamp_{w.lamp}"])
    assert members["rub"] == (
        "def rub(self, times: int, how: Any=..., *more: Any, hard: bool=..., **rest: Any) -> str:"
    )
    assert members["spell"] == "def spell(self, word: Any) -> Any:"  # unknown annotation falls back to Any
    assert members["hidden"] == "def hidden(self, *args: Any, **kwargs: Any) -> Any:"  # unreadable: generic
    assert members["broken"] == "def broken(self, *args: Any, **kwargs: Any) -> Any:"
    assert members["fuel"] == "Any"  # legacy prop/verb collision resolves to Any


def test_nothing_a_player_names_or_writes_can_break_the_stub(w):
    w.db.set_value(w.lamp, "name", 'lamp"):\n    import os #')
    w.db.add_verb(w.lamp, "rub", 'def rub(x: "):\\n" = 1):\n    pass\n', owner=w.alice, perms="rx")
    w.db.objects[w.lamp]["props"]["two words"] = {"value": 1, "owner": w.alice, "perms": "r"}
    w.db.objects[w.lamp]["props"]["class"] = {"value": 1, "owner": w.alice, "perms": "r"}
    stub = typecheck.make_stub(w.db, w.lamp)
    ast.parse(stub.text)  # generated stub remains valid Python
    assert stub.this == f"LampImportOs_{w.lamp}"
    members = class_members(stub_classes(stub.text)[stub.this])
    assert members == {"rub": "def rub(self, x: Any=...) -> Any:"}


def test_the_server_keeps_an_objects_stub_until_the_db_changes(w, server):
    first = server.stub(w.lamp)
    assert server.stub(w.lamp) is first
    w.db.set_value(w.lamp, "description", "Dented.")
    second = server.stub(w.lamp)
    assert second is not first and second == first  # rebuilt when db.version advances
    with w.db.writing_core():
        w.db.add_prop(w.sys("thing"), "weight", 1, owner=WIZARD)
    assert "weight: int" in server.stub(w.lamp).text


# -- checking -------------------------------------------------------------------------


def check(server, oid, source, verb=None, commands=()):
    verb = verb or next(n.name for n in ast.parse(source).body if isinstance(n, ast.FunctionDef))
    return server.check_verb(oid, verb, source, list(commands))


def where(diagnostics):
    return [(d["code"], d["line"], d["col"], d["end_col"]) for d in diagnostics]


def test_every_core_verb_checks_clean(w, server):
    checked = 0
    for oid, o in w.db.objects.items():
        for name, record in o["verbs"].items():
            assert server.check_verb(oid, name, record["code"]) == [], f"#{oid}.{name}"
            checked += 1
    assert checked >= 39


def test_a_misspelled_builtin_and_a_typo_on_this_are_found(w, server):
    source = "def rub():\n    notfy(player, 'hi')\n    player.tell(this.nme)\n"
    assert check(server, w.lamp, source) == [
        {
            "line": 2,
            "col": 5,
            "end_line": 2,
            "end_col": 10,
            "message": "Name `notfy` used when not defined",
            "severity": "error",
            "code": "unresolved-reference",
        },
        {
            "line": 3,
            "col": 17,
            "end_line": 3,
            "end_col": 25,
            "message": f"There is no property or verb `nme` on brass lamp #{w.lamp}.",
            "severity": "error",
            "code": "unresolved-attribute",
        },
    ]


def test_the_shared_helpers_check_as_builtins_and_no_longer_as_verbs_of_sys(w, server):
    # fill, english_list, and match_things type-check as prelude builtins; calling them on sys errors.
    source = """\
def rub(words):
    found = match_things(words, [this, player])
    names = english_list([name_of(t) for t in found], 'or')
    player.tell(fill('{Name} rubs {thing}.', {'thing': names}, player))
    return found[0].name if found else ''
"""
    assert check(server, w.lamp, source, commands=["rub <words...>"]) == []
    for line, called in [
        ("    player.tell(sys.fill('{name}', {}, player))\n", "fill"),
        ("    player.tell(sys.english_list(['a', 'b']))\n", "english_list"),
        ("    player.tell(sys.match_things('lamp', [this]))\n", "match_things"),
    ]:
        [d] = check(server, w.lamp, "def rub():\n" + line)
        assert (d["code"], d["line"]) == ("unresolved-attribute", 2)
        assert d["message"] == f"There is no property or verb `{called}` on The System Object #0.", d[
            "message"
        ]
    # Missing required arguments to prelude builtins produce diagnostics.
    [d] = check(server, w.lamp, "def rub():\n    player.tell(fill())\n")
    assert d["code"] == "missing-argument"


def test_a_missing_property_named_like_a_builtin_of_one_object_says_to_call_it(w, server):
    # Unresolved attribute reads matching single-object builtins (e.g. this.owner) append a hint suggesting
    # the builtin call, formatting object names cleanly instead of internal stub class names.
    source = "def rub():\n    thing = this\n    return [this.owner, thing.parent, this.colour]\n"
    lamp = f"brass lamp #{w.lamp}"
    assert [(d["code"], d["col"], d["message"]) for d in check(server, w.lamp, source)] == [
        (
            "unresolved-attribute",
            13,
            f"There is no property or verb `owner` on {lamp}. Write owner(this) instead.",
        ),
        (
            "unresolved-attribute",
            25,
            f"There is no property or verb `parent` on {lamp}. Write parent(thing) instead.",
        ),
        ("unresolved-attribute", 39, f"There is no property or verb `colour` on {lamp}."),
    ]
    # Attribute writes do not get a builtin-read hint; valid builtin calls check cleanly.
    [d] = check(server, w.lamp, "def rub():\n    this.owner = player\n")
    assert d["message"] == f"There is no property `owner` on {lamp}."
    assert check(server, w.lamp, "def rub():\n    return owner(this), parent(this), valid(this)\n") == []


def test_a_value_of_another_type_assigned_to_a_property_typed_by_its_value_says_how_to_change_it(w, server):
    # Type mismatch on an undeclared property explains that its type comes from its current value (whereas
    # declared properties and local variables report standard type errors).
    db = w.db
    db.add_prop(w.lamp, "flag", "", owner=w.alice, perms="rw")
    db.add_prop(w.lamp, "count", 0, owner=w.alice, perms="rw")
    [flag] = check(server, w.lamp, "def rub():\n    this.flag = True\n")
    assert (flag["code"], flag["line"], flag["col"]) == ("invalid-assignment", 2, 5)
    assert flag["message"] == (
        "Object of type `Literal[True]` is not assignable to attribute `flag` of type `str`. flag holds text "
        "now, so the check reads it as a str. To keep true or false in it, set its value to false in the "
        "objects pane."
    )
    [count] = check(server, w.lamp, "def rub():\n    this.count = 'many'\n")
    assert count["message"].endswith(
        "count holds a whole number now, so the check reads it as an int. To keep text in it, set its value "
        'to "" in the objects pane.'
    )
    for source in (
        "def rub():\n    this.name = 4\n",  # declared str property on sys.thing
        "def rub():\n    n: int = 0\n    n = 'many'\n",  # typed local variable
    ):
        [d] = check(server, w.lamp, source)
        assert d["code"] == "invalid-assignment" and "objects pane" not in d["message"], source
    # Once the property holds a bool, assigning bool checks cleanly.
    db.set_value(w.lamp, "flag", False)
    assert check(server, w.lamp, "def rub():\n    this.flag = True\n") == []


def test_a_verb_that_imports_pythons_modules_checks_clean_and_one_that_does_not_is_marked(w, server):
    # Stdlib modules must be imported explicitly (not globals); imported functions are type-checked
    # against stdlib stubs, while unimported names and removed builtins raise unresolved-reference.
    source = """\
import random
import re
import time

def roll(words: str):
    import datetime
    found = re.fullmatch(r'(\\d*)d(\\d+)', words, re.IGNORECASE)
    if found is None:
        return random.choice(['a', 'b']) + time.ctime(time.time()) + str(datetime.date.today())
    count, sides = found.groups()
    rolls = [random.randint(1, int(sides)) for _ in range(int(count or 1))]
    return found.group(0) + str(rolls) + str(found.start()) + str(re.findall('a', words))
"""
    assert check(server, w.lamp, source, commands=["roll <words...>"]) == []
    for line, code, message in [
        ("return random.randint(1, 6)", "unresolved-reference", "Name `random` used when not defined"),
        ("return random(6)", "unresolved-reference", "Name `random` used when not defined"),
        ("return choice([1])", "unresolved-reference", "Name `choice` used when not defined"),
        ("return ctime()", "unresolved-reference", "Name `ctime` used when not defined"),
        ("return re_search('a', 'b')", "unresolved-reference", "Name `re_search` used when not defined"),
    ]:
        [d] = check(server, w.lamp, f"def roll():\n    {line}\n")
        assert (d["code"], d["line"], d["message"]) == (code, 2, message), line
    # Stdlib function argument types and optional return values (e.g. re.search) are checked.
    for line, code in [
        ("random.randint(1)", "missing-argument"),
        ("random.randint('a', 6)", "invalid-argument-type"),
        ("re.search(5, 'a')", "no-matching-overload"),
        ("re.search('a', 'b').group(0)", "unresolved-attribute"),  # re.search can return None
    ]:
        found = check(server, w.lamp, f"import random\nimport re\n\ndef roll():\n    {line}\n")
        assert [(d["code"], d["line"]) for d in found] == [(code, 5)], (line, found)
    # Importing a stdlib module unavailable in Monty reports an import diagnostic.
    [d] = check(server, w.lamp, "import string\n\ndef roll():\n    return string.digits\n")
    assert (d["code"], d["line"]) == ("unresolved-import", 1)


def test_this_player_and_sys_are_known_exactly_and_other_objects_loosely(w, server):
    source = """\
def rub(other):
    a = this.take_msg
    b = player.home
    c = other.anything_at_all
    other.anything_at_all = 1
    d = player.hoem
    e = sys.thing
    f = sys.thnig
    this.nme = 'x'
    this.name = 5
"""
    assert [(d["code"], d["line"]) for d in check(server, w.lamp, source)] == [
        ("unresolved-attribute", 6),
        ("unresolved-attribute", 8),
        ("unresolved-attribute", 9),
        ("invalid-assignment", 10),
    ]
    [typo] = check(server, w.lamp, "def rub():\n    this.nme += 1\n")  # augmented assign reports once
    assert (typo["code"], typo["line"]) == ("unresolved-attribute", 2) and "`nme`" in typo["message"]


def test_an_object_made_from_its_number_checks_as_an_obj(w, server):
    # Obj(id) constructor calls check cleanly.
    source = "def peek():\n    thing = Obj(12)\n"
    source += "    if valid(thing):\n        player.tell(thing.name)\n"
    assert check(server, w.lamp, source) == []
    [wrong] = check(server, w.lamp, "def peek():\n    Obj('twelve')\n")
    assert wrong["code"] == "invalid-argument-type"


def test_parameters_are_typed_by_what_binds_them(w, server):
    # Rest-of-line slots type as str; event handler parameters type as Event.
    source = "def scribble(text, thing):\n    player.tell(text + '!')\n    thing.tell(text)\n"
    assert check(server, w.lamp, source, commands=["scribble on <thing> that <text...>"]) == []
    assert [d["code"] for d in check(server, w.lamp, source)] == ["unsupported-operator"]  # typed as Obj
    handler = "def on_rub(event):\n    player.tell(event.subject.name + event.how)\n"
    assert check(server, w.lamp, handler) == []
    called = "def on_enter(who):\n    move(who, this)\n    who.tell(who.whatever)\n"
    assert check(server, w.lamp, called) == []
    defaults = "def rub(other=None, times=2):\n    if other is not None:\n        other.tell(times)\n"
    assert check(server, w.lamp, defaults) == []


def test_positions_are_in_the_source_as_written_in_code_points(w, server):
    # Synthesized parameter annotations preserve column positions of defaults and body.
    source = "def rub(a, b=nope):\n    pass\n"
    [d] = check(server, w.lamp, source)
    assert (d["code"], d["line"], d["col"], d["end_col"]) == ("unresolved-reference", 1, 14, 18)
    # Non-BMP characters count as 1 column (Unicode code points) in diagnostics.
    [d] = check(server, w.lamp, "def rub():\n    s = '\U0001d11e'; notfy(s)\n")
    assert (d["line"], d["col"], d["end_col"]) == (2, 14, 19)
    source = "def rub():\r\n    notfy(1)\r\n"
    assert where(check(server, w.lamp, source)) == [("unresolved-reference", 2, 5, 10)]


def test_what_would_stop_a_verb_running_is_an_error(w, server):
    [d] = check(server, w.lamp, "def rub()\n    pass\n", "rub")
    assert (d["code"], d["line"], d["severity"]) == ("invalid-syntax", 1, "error")
    [d] = check(server, w.lamp, "def rub():\n    for this.name in ['a']:\n        pass\n")
    assert (d["code"], d["line"], d["col"], d["end_col"]) == ("rewriter", 2, 1, 28)
    assert d["message"].startswith("Cannot rewrite assignment to 'this.name'")
    [d] = check(server, w.lamp, "def rub():\n    x = 1\n    yield x\n")
    assert (d["code"], d["line"], d["col"]) == ("unsupported-syntax", 3, 5)
    assert "does not yet support yield" in d["message"]
    [d] = check(server, w.lamp, "def polish():\n    pass\n", "rub")
    assert (d["code"], d["line"]) == ("missing-entry", 1)
    [d] = check(server, w.lamp, "    def rub():\n        pass\n", "rub")
    assert (d["code"], d["line"]) == ("invalid-syntax", 1)  # caught before feeding into guarded ty wrapper
    [d] = check(server, w.lamp, "def rub(thing):\n    pass\n", commands=["rub <this> with <cloth>"])
    assert (d["code"], d["line"]) == ("command-slot", 1)
    assert "the verb has no parameter cloth" in d["message"]
    assert check(server, w.lamp, "# nothing yet\n", "rub")[0]["code"] == "missing-entry"


def test_an_object_number_in_source_that_does_not_parse_says_to_write_obj(w, server):
    # Syntax errors involving #N comments emit an additional warning suggesting Obj(N).
    source = "def rub():\n    look(#23)\n"
    found = check(server, w.lamp, source, "rub")
    assert "invalid-syntax" in [d["code"] for d in found]
    [hint] = [d for d in found if d["code"] == "object-number"]
    assert (hint["line"], hint["col"], hint["end_line"], hint["end_col"]) == (2, 10, 2, 13)
    assert hint["severity"] == "warning"
    assert hint["message"] == "#23 starts a comment in code, so write Obj(23) instead."
    # Valid comments and #N inside strings do not trigger the Obj(N) warning.
    assert check(server, w.lamp, "def rub():\n    pass  # 23 times\n") == []
    clean = "def rub():\n    x = = '#23'\n"
    assert "object-number" not in [d["code"] for d in check(server, w.lamp, clean, "rub")]


def test_a_warning_is_a_warning(w, server):
    source = "from typing import cast\ndef rub(n: int):\n    return cast(int, n)\n"
    [d] = check(server, w.lamp, source, "rub")
    assert (d["code"], d["severity"]) == ("redundant-cast", "warning")


def test_save_verb_saves_then_checks_and_saves_errors_too(w, server):
    source = "def rub():\n    notfy(player, 'hi')\n"
    [d] = server.save_verb(w.alice, w.lamp, "rub", source, ["rub <this>"])
    assert d["code"] == "unresolved-reference"
    assert w.db.objects[w.lamp]["verbs"]["rub"] == {
        "code": source,
        "owner": w.alice,
        "perms": "rx",
        "commands": ["rub <this>"],
    }
    with pytest.raises(PermissionDenied):
        server.save_verb(w.bob, w.lamp, "rub", source)
    assert server.save_verb(w.alice, w.lamp, "rub", source.replace("notfy", "notify")) == []


def test_a_check_costs_a_few_milliseconds(w, server):
    source = w.db.find_verb(w.alice, "give")[1]["code"]
    commands = ["give <things> to <person>"]
    assert server.check_verb(w.alice, "give", source, commands) == []  # warm typeshed on worker's first check
    times = []
    for i in range(10):
        w.db.set_value(w.lamp, "description", f"Dented {i} times.")  # rebuild stub after each mutation
        start = time.perf_counter()
        assert server.check_verb(w.alice, "give", source + f"# {i}\n", commands) == []
        times.append(time.perf_counter() - start)
    assert statistics.median(times) < 0.1  # typically ~3 ms per warm check


def test_check_needs_a_verb_name_and_source(server, w):
    with pytest.raises(InvalidValue):
        server.check_verb(w.lamp, "two words", "pass\n")
    with pytest.raises(InvalidValue):
        server.check_verb(w.lamp, "rub", None)
    with pytest.raises(InvalidObject):
        server.check_verb(999, "rub", "pass\n")


def test_runtime_has_what_the_stub_adds_to_the_checkers_builtins(pool):
    added = ["PermissionError", "FileNotFoundError", "ImportError", "ModuleNotFoundError"]
    added += ["UnicodeDecodeError", "UnboundLocalError", "getattr", "setattr", "hasattr", "map", "filter"]
    added += ["format"]
    with pool.checkout() as session:
        for name in added:
            session.feed_run(f"x = {name}")  # verify builtin exists in Monty


@pytest.mark.parametrize(
    "source",
    [
        "def rub():\n    pass\n\fwhile True:\n    pass\n",  # form feed breaks indentation
        "def rub():\n    pass\rwhile True:\r    pass\n",  # bare CR splits lines
        "\fwhile True:\n    pass\n",
    ],
)
def test_nothing_in_the_source_runs_when_it_is_checked(w, server, source):
    start = time.perf_counter()
    found = check(server, w.lamp, source, "rub")
    assert time.perf_counter() - start < 0.5  # escaped loop never executed
    assert not any("TimeoutError" in d["message"] for d in found)
    assert typecheck._contained(typecheck.guarded(source))
    # _contained() detects control characters that would escape the `if False:` guard before feeding.
    assert not typecheck._contained(typecheck.GUARD + "    pass\n\fwhile True:\n    pass\n")


def test_a_saved_verb_is_rewritten_once_for_its_check_and_its_first_run(w, pool, check_pool):
    rewritten = []

    def counting(source):
        rewritten.append(source)
        if "refuse me" in source:
            raise NotImplementedError("line 2: not this one")
        return rewrite_with_map(source)

    server = Server(w.db, Runtime(pool, rewrite=counting, check_pool=check_pool))
    source = "def rub():\n    return this.name\n"
    assert server.save_verb(w.alice, w.lamp, "rub", source) == []
    assert server.command(w.alice, w.lamp, "rub") == ("done", "brass lamp")
    assert rewritten == [source]
    # check_verb surfaces errors from the runtime's AST rewriter.
    [d] = server.check_verb(w.lamp, "rub", "def rub():\n    pass  # refuse me\n")
    assert (d["code"], d["line"], d["message"]) == ("rewriter", 2, "Not this one.")


# -- isolated type-checker worker pool ------------------------------------------------------
#
# Monty 1.3.0 retains type-checker memory on a worker across subsequent sessions, causing
# tight-budget sessions (<2 MiB) to OOM. Type checks therefore run on a dedicated worker pool.

TYPO = "def rub():\n    notfy(player, 'hi')\n"


def one_in_two_mib(pool) -> int:
    """Evaluate ``1`` in ``pool`` under a 2 MiB memory limit (raises MemoryError on a dirty check worker)."""
    with pool.checkout(limits={"max_memory": 2 << 20}) as session:
        return session.feed_run("1")


@pytest.fixture
def lone_worker(w, check_pool):
    """Server fixture with a single-worker runtime pool to detect any cross-pool type-check leakage."""
    with make_pool(max_processes=1) as world:
        yield Server(w.db, Runtime(world, check_pool=check_pool))


@pytest.fixture
def lone_checker(w, pool):
    """Server fixture with a single-worker check pool to test worker recycling after ``CHECKS_PER_WORKER``."""
    with make_check_pool(max_processes=1) as checks:
        yield Server(w.db, Runtime(pool, check_pool=checks))


def test_a_check_leaves_the_worlds_workers_as_they_were(w, lone_worker):
    [saved] = lone_worker.save_verb(w.alice, w.lamp, "rub", TYPO)  # save runs type check
    [checked] = lone_worker.check_verb(w.lamp, "rub", TYPO)
    assert saved["code"] == checked["code"] == "unresolved-reference"  # checked on check pool
    assert one_in_two_mib(lone_worker.runtime.pool) == 1  # world worker stays clean under 2 MiB


def test_a_runtime_without_a_check_pool_checks_nothing_rather_than_check_on_the_worlds(w, lone_worker):
    world = lone_worker.runtime.pool
    with pytest.raises(RuntimeError, match="no check_pool"):
        Server(w.db, Runtime(world)).check_verb(w.lamp, "rub", TYPO)
    assert one_in_two_mib(world) == 1


def test_the_check_pool_replaces_each_worker_after_its_checks_and_checks_on(w, lone_checker):
    checks = lone_checker.runtime.check_pool

    def check_times(n: int) -> None:
        for _ in range(n):
            [d] = lone_checker.check_verb(w.lamp, "rub", TYPO)
            assert d["code"] == "unresolved-reference"

    check_times(CHECKS_PER_WORKER)  # exhaust single check worker's lifetime
    assert one_in_two_mib(checks) == 1  # fresh replacement worker is clean
    check_times(CHECKS_PER_WORKER - 1)  # consume remaining checks on replacement
    assert one_in_two_mib(checks) == 1  # second replacement worker is clean
    check_times(1)  # run one check to dirty the replacement worker
    with pytest.raises(MontyRuntimeError, match=r"^MemoryError: "):
        one_in_two_mib(checks)  # dirty worker now fails under 2 MiB
