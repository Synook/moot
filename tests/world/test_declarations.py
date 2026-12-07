"""Tests for prototype property declarations: core coverage, inheritance, object views, and type checks."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from moot.bundled import BUNDLED
from moot.bundled.containers import CONTAINER_MESSAGES
from moot.bundled.poses import POSE_MESSAGES
from moot.core import build_world, make_player
from moot.core.things import THING_MESSAGES
from moot.core.world import PROTOTYPES
from moot.runtime import objref
from moot.world import DB, editing
from moot.world.errors import InvalidValue, PermissionDenied

SYS, ROOT, WIZARD = 0, 1, 2
# Properties declared on sys.thing (inherited first by all thing subtypes).
THING = ["name", "description", "aliases", *THING_MESSAGES, "feature", "shows_contents", "obvious"]


@dataclass
class World:
    db: DB
    alice: int
    bob: int

    def sys(self, key: str) -> int:
        return self.db.get_value(SYS, key)["__obj__"]

    def make(self, parent: int, owner: int, name: str) -> int:
        oid = self.db.create(parent, owner=owner)
        self.db.set_value(oid, "name", name)
        return oid


@pytest.fixture
def w() -> World:
    db = DB()
    build_world(db)
    return World(db, make_player(db, "Alice"), make_player(db, "Bob"))


def declare(kind: str, description: str = "", **default) -> dict:
    return {"type": kind, "description": description, **default}


# -- core and bundled prototype declarations ------------------------------------------


def test_every_core_declaration_has_its_shape_and_names_a_property_its_prototype_has(w):
    declaring = 0
    prototypes = [*PROTOTYPES, *(proto for package in BUNDLED for proto in package.prototypes)]
    for proto in prototypes:
        oid = w.sys(proto.key)
        own = w.db.objects[oid]["props"].get("declarations", {"value": {}})["value"]
        assert editing.check_declarations(own) == own
        for name, declaration in editing.declarations(w.db, oid).items():
            assert editing.has_prop(w.db, oid, name), f"{proto.key} declares {name}, which it has not"
            assert declaration["description"], f"{proto.key} declares {name} with no description"
            if "default" in declaration:  # declared default must match inherited property value
                assert declaration["default"] == w.db.get_value(oid, name), f"{proto.key}.{name}"
        declaring += bool(own)
    assert declaring == len(prototypes) == 13  # all 13 core and bundled prototypes
    assert editing.declarations(w.db, ROOT) == {} and editing.declarations(w.db, SYS) == {}


# Properties declared on sys.room (including eject messages).
ROOM = ["description", "arrive_msg", "leave_msg", "locked", "eject_msg", "oeject_msg", "ejected_msg"]
ROOM += ["eject_thing_msg", "oeject_thing_msg", "ejected_thing_msg"]


def test_a_kind_declares_what_its_parent_does_first_then_its_own(w):
    keys = ("thing", "container", "note", "sign", "chatterbox", "room", "exit", "locked_door", "player")
    keys = (*keys, "pose_feature", "detailed_room")
    names = {key: list(editing.declarations(w.db, w.sys(key))) for key in keys}
    exit_ = ["direction", "destination", "aliases", "use_msg", "leave_msg", "arrive_msg", "obvious"]
    exit_.append("description")  # description declared last on exits
    assert names == {
        "thing": THING,
        "container": [*THING, "opened", "transparent", *CONTAINER_MESSAGES],
        "note": [*THING, "text"],
        "sign": [*THING, "text"],
        "chatterbox": [*THING, "replies", "greeting"],
        "room": ROOM,
        "exit": exit_,
        "locked_door": [*exit_, "locked", "key", "locked_msg"],
        "player": ["pronouns", "connect_msg", "disconnect_msg"],
        "pose_feature": [*THING, *POSE_MESSAGES],  # keeps feature in place with default True
        "detailed_room": [*ROOM, "details"],  # bundled package addition
    }
    assert editing.declarations(w.db, w.sys("pose_feature"))["feature"]["default"] is True
    assert editing.declarations(w.db, w.sys("container"))["opened"] == {
        "type": "bool",
        "description": "Whether it is open, so that things can go in and out.",
        "default": False,
    }
    # Instances inherit their prototype's declarations without copying the property.
    rock = w.make(w.sys("thing"), w.alice, "a grey rock")
    assert editing.declarations(w.db, rock) == editing.declarations(w.db, w.sys("thing"))
    assert w.db.objects[rock]["props"].get("declarations") is None  # inherited from prototype


# -- merging -------------------------------------------------------------------------------


def test_a_nearer_declaration_replaces_a_farther_one_in_its_place(w):
    lamp = w.make(w.sys("thing"), w.alice, "generic lamp")
    editing.add_prop(w.db, w.alice, lamp, "fuel", 3)
    editing.add_prop(w.db, w.alice, lamp, "lit", False, "rc")
    declared = {
        "lit": declare("bool", "Whether it gives light."),
        "description": declare("text", "How the lamp looks, lit or not."),
        "fuel": declare("int", "How many hours it burns.", default=3),
    }
    editing.write_prop(w.db, w.alice, lamp, "declarations", declared)  # Alice owns declarations on her lamp
    merged = editing.declarations(w.db, lamp)
    assert list(merged) == [*THING, "lit", "fuel"]
    assert merged["description"] == declare("text", "How the lamp looks, lit or not.")
    assert merged["fuel"] == declare("int", "How many hours it burns.", default=3)
    # Child prototypes inherit ancestor declarations and can append their own.
    brass = w.make(lamp, w.bob, "a brass lamp")
    assert editing.declarations(w.db, brass) == merged
    editing.write_prop(w.db, w.bob, brass, "declarations", {"name": declare("str", "Its name.")})
    assert editing.declarations(w.db, brass)["name"]["description"] == "Its name."
    assert list(editing.declarations(w.db, brass)) == list(merged)
    assert editing.declarations(w.db, lamp)["name"]["description"] != "Its name."


def test_a_declaration_that_is_not_of_its_shape_is_left_out(w):
    # Malformed declaration entries written by verbs are ignored safely instead of raising.
    box = w.make(w.sys("container"), w.alice, "a box")
    w.db.set_value(
        box,
        "declarations",
        {
            "opened": "a bool",
            "colour": declare("colour"),
            "two words": declare("str"),
            "weight": {"type": "int", "unit": "kg"},
            "label": {"type": "str", "description": 5},
            "lid": declare("bool", "Whether it has a lid.", default="yes"),
            "size": {"type": "int"},  # description field is optional
        },
    )
    merged = editing.declarations(w.db, box)
    assert list(merged) == [*THING, "opened", "transparent", *CONTAINER_MESSAGES, "size"]
    assert merged["opened"]["type"] == "bool"  # falls back to container's valid declaration
    assert merged["size"] == {"type": "int", "description": ""}
    w.db.set_value(box, "declarations", ["opened"])
    assert list(editing.declarations(w.db, box)) == [*THING, "opened", "transparent", *CONTAINER_MESSAGES]


@pytest.mark.parametrize(
    ("value", "error"),
    [
        (["name"], "declarations are a dict"),
        ({"__obj__": 3}, "declarations are a dict"),
        ({"two words": declare("str")}, "a Python identifier"),
        ({"id": declare("int")}, "a Python identifier"),
        ({"class": declare("str")}, "a Python identifier"),
        ({"x": "str"}, "as a dict of 'type', 'description' and 'default'"),
        ({"x": {"type": "str", "help": "?"}}, "as a dict of 'type', 'description' and 'default'"),
        ({"x": declare("colour")}, "with a type, one of str, text, int, float, bool, list, dict, obj"),
        ({"x": {"type": "str", "description": None}}, "with a description that is a str"),
        ({"x": declare("int", default=True)}, "'x' takes a whole number, not a bool"),
        ({"x": declare("obj", default="#3")}, "'x' takes an object"),
    ],
)
def test_declarations_written_through_the_api_must_be_of_their_shape(w, value, error):
    thing = w.make(w.sys("thing"), w.alice, "generic gadget")
    with pytest.raises(InvalidValue, match=error):
        editing.write_prop(w.db, w.alice, thing, "declarations", value)
    assert "declarations" not in w.db.objects[thing]["props"]


# -- the object view ---------------------------------------------------------------------


def test_the_view_lists_the_declared_names_it_has_and_how_each_prop_is_declared(w):
    note = w.make(w.sys("note"), w.alice, "a scrap of paper")
    editing.write_prop(
        w.db,
        w.alice,
        note,
        "declarations",
        {"ink": declare("str", "The colour of the ink."), "text": declare("text", "The words.")},
    )
    view = editing.describe(w.db, w.bob, note)
    assert view["declared"] == [*THING, "text"]  # undeclared property omitted
    props = {p["name"]: p for p in view["props"]}
    assert props["text"]["declared"] == {"type": "text", "description": "The words."}
    assert props["key"]["declared"] is None and props["location"]["declared"] is None
    editing.add_prop(w.db, w.alice, note, "ink", "blue")
    assert editing.describe(w.db, w.bob, note)["declared"][-1] == "ink"
    assert editing.read_prop(w.db, w.bob, note, "ink")["declared"]["type"] == "str"


# -- writing a declared property ------------------------------------------------------------


@pytest.fixture
def gadget(w) -> int:
    """Create an object owned by Alice declaring one property of each supported type."""
    oid = w.make(w.sys("thing"), w.alice, "a gadget")
    values = {
        "label": ("str", ""),
        "notes": ("text", ""),
        "count": ("int", 0),
        "weight": ("float", 0.5),
        "on": ("bool", False),
        "parts": ("list", []),
        "settings": ("dict", {}),
        "partner": ("obj", None),
    }
    for name, (_kind, value) in values.items():
        editing.add_prop(w.db, w.alice, oid, name, value, "rc")
    declared = {name: declare(kind, f"The {name}.") for name, (kind, _value) in values.items()}
    editing.write_prop(w.db, w.alice, oid, "declarations", declared)
    return oid


@pytest.mark.parametrize(
    ("name", "value", "stored"),
    [
        ("label", "a widget", "a widget"),
        ("notes", "line one\nline two", "line one\nline two"),
        ("count", 3, 3),
        ("weight", 2, 2.0),  # JSON integer promotes cleanly to float
        ("weight", 2.5, 2.5),
        ("on", True, True),
        ("parts", ["a", 1], ["a", 1]),
        ("settings", {"speed": 2}, {"speed": 2}),
        ("partner", objref(3), objref(3)),
        ("partner", "#3", objref(3)),
        ("partner", " #3 ", objref(3)),
        ("partner", None, None),
    ],
)
def test_a_declared_property_takes_a_value_of_its_type(w, gadget, name, value, stored):
    view = editing.write_prop(w.db, w.alice, gadget, name, value)
    assert view["value"] == stored and w.db.get_value(gadget, name) == stored
    assert type(w.db.get_value(gadget, name)) is type(stored)


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("label", 3, "'label' takes a str, not an int"),
        ("notes", None, "'notes' takes text, a str, not null"),
        ("count", 2.5, "'count' takes a whole number, not a float"),
        ("count", True, "'count' takes a whole number, not a bool"),
        ("count", "3", "'count' takes a whole number, not a str"),
        ("weight", "heavy", "'weight' takes a number, not a str"),
        ("weight", True, "'weight' takes a number, not a bool"),
        ("weight", 10**400, "an int a property can hold fits in 64 bits"),
        ("on", 1, "'on' takes true or false, not an int"),
        ("parts", {"a": 1}, "'parts' takes a list, not a dict"),
        ("settings", ["a"], "'settings' takes a dict, not a list"),
        ("settings", objref(3), "'settings' takes a dict, not an object"),
        ("partner", 3, "'partner' takes an object"),
        ("partner", "Bob", "'partner' takes an object, as"),
        ("partner", "#999", "'partner' takes an object, and #999 is not one"),
        ("partner", objref(999), "#999 is not one"),
        ("partner", "#" + "9" * 30, "'partner' takes an object, as"),
    ],
)
def test_a_declared_property_refuses_a_value_of_another_type(w, gadget, name, value, error):
    before = w.db.get_value(gadget, name)
    with pytest.raises(InvalidValue, match=error):
        editing.write_prop(w.db, w.alice, gadget, name, value)
    assert w.db.get_value(gadget, name) == before


def test_what_is_not_declared_takes_any_value_and_permissions_still_decide(w, gadget):
    assert editing.write_prop(w.db, w.alice, gadget, "key", 5)["value"] == 5  # undeclared property
    with pytest.raises(PermissionDenied):
        editing.write_prop(w.db, w.bob, gadget, "count", 3)
    # Declared type validation applies to wizards as well.
    with pytest.raises(InvalidValue):
        editing.write_prop(w.db, WIZARD, gadget, "count", "3")


def test_a_property_added_after_it_is_declared_takes_its_type(w):
    lamp = w.make(w.sys("thing"), w.alice, "generic lamp")
    editing.write_prop(w.db, w.alice, lamp, "declarations", {"fuel": declare("int", "Hours of fuel.")})
    with pytest.raises(InvalidValue, match="'fuel' takes a whole number, not a str"):
        editing.add_prop(w.db, w.alice, lamp, "fuel", "lots")
    assert "fuel" not in w.db.objects[lamp]["props"]
    assert editing.add_prop(w.db, w.alice, lamp, "fuel", 3)["declared"]["type"] == "int"
