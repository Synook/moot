"""Tests for package export and import (``moot.world.packages``) across worlds."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass

import pytest

from moot.core import build_world, make_player
from moot.runtime import objref
from moot.world import DB, Server, Store, editing, packages
from moot.world.errors import InvalidValue, PermissionDenied, QuotaExceeded
from moot.world.server import objects_owned

SYS, ROOT, WIZARD = 0, 1, 2


def CLOCK() -> float:
    return 1793000000.0


RUB = """
def rub():
    this.lit = not this.lit
    player.tell(this.name + (' glows.' if this.lit else ' goes dark.'))
"""
POLISH = "def polish():\n    pass\n"


def sys_ref(db: DB, key: str) -> int:
    return db.get_value(SYS, key)["__obj__"]


def make(db: DB, parent: int, owner: int, name: str | None = None, **flags) -> int:
    oid = db.create(parent, owner=owner, **flags)
    if name is not None:
        db.set_value(oid, "name", name)
    return oid


def put(db: DB, what: int, where: int) -> None:
    db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(what)])
    db.set_value(what, "location", objref(where))


@dataclass
class Source:
    """Source world fixture containing Alice's generic lamp, brass lamp instance, and contained wick."""

    db: DB
    alice: int
    bob: int
    lamp: int
    brass: int
    wick: int
    spoon: int  # Bob's object, referenced by Alice's lamp


@pytest.fixture
def a() -> Source:
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    thing = sys_ref(db, "thing")
    lamp = make(db, thing, alice, "generic lamp", fertile=True)
    db.set_value(lamp, "description", "A lamp, to make lamps from.")
    db.set_value(lamp, "gallery", True)
    db.add_prop(lamp, "lit", False, owner=alice, perms="rc")
    lit = {"type": "bool", "description": "Whether it is lit.", "default": False}
    db.set_value(lamp, "declarations", {"lit": lit})
    db.add_prop(lamp, "diary", "Rubbed it twice.", owner=alice, perms="")  # readable only by Alice
    db.add_verb(lamp, "rub", RUB.lstrip(), owner=alice, perms="rx", commands=["rub <this>"])
    db.add_verb(lamp, "polish", POLISH, owner=alice, perms="x")  # source readable only by Alice
    brass = make(db, lamp, alice, "a brass lamp")
    db.set_value(brass, "lit", True)
    wick = make(db, thing, alice, "a wick")
    put(db, brass, alice)
    put(db, wick, brass)
    spoon = make(db, thing, bob, "Bob's spoon")
    links = {"wick": objref(wick), "home": objref(sys_ref(db, "start_room")), "spoon": objref(spoon)}
    db.add_prop(lamp, "links", links, owner=alice, perms="rc")
    return Source(db, alice, bob, lamp, brass, wick, spoon)


@pytest.fixture
def b() -> tuple[DB, int]:
    """Destination world fixture with Carol as the sole player."""
    db = DB()
    build_world(db)
    return db, make_player(db, "Carol")


def package_of(a: Source, **kwargs) -> dict:
    return packages.export(a.db, a.lamp, contents=True, clock=CLOCK, **kwargs)


# -- export -------------------------------------------------------------------------------


def test_an_export_is_versioned_json_with_its_keys_in_order_and_an_entry_for_each_object(a):
    package = package_of(a)
    assert list(package) == ["moot_package", "name", "description", "exported_at", "warnings", "objects"]
    assert package["moot_package"] == packages.FORMAT == 2
    assert (package["name"], package["description"]) == ("generic lamp", "A lamp, to make lamps from.")
    assert package["exported_at"] == "2026-10-26T07:33:20Z"
    lamp, brass, wick = package["objects"]  # root object first, then remaining objects by ID
    assert [e["ref"] for e in package["objects"]] == ["p:1", "p:2", "p:3"]
    assert list(lamp) == ["ref", "name", "parent", "fertile", "gallery", "props", "verbs"]
    assert {k: lamp[k] for k in ("name", "parent", "fertile", "gallery")} == {
        "name": "generic lamp",
        "parent": {"sys": "thing"},  # core parent referenced by sys name
        "fertile": True,
        "gallery": True,
    }
    assert lamp["props"] == [
        {"name": "description", "value": "A lamp, to make lamps from.", "perms": "rc"},
        {"name": "lit", "value": False, "perms": "rc"},
        {
            "name": "declarations",
            "value": {"lit": {"type": "bool", "description": "Whether it is lit.", "default": False}},
            "perms": "rc",
        },
        {"name": "diary", "value": "Rubbed it twice.", "perms": ""},
        {
            "name": "links",
            "value": {"wick": {"__obj__": "p:3"}, "home": {"__obj__": {"sys": "start_room"}}, "spoon": None},
            "perms": "rc",
        },
    ]
    assert lamp["verbs"] == [
        {"name": "rub", "code": RUB.lstrip(), "perms": "rx", "commands": ["rub <this>"]},
        {"name": "polish", "code": POLISH, "perms": "x", "commands": []},
    ]
    assert brass == {
        "ref": "p:2",
        "name": "a brass lamp",
        "parent": "p:1",
        "fertile": False,
        "props": [{"name": "lit", "value": True, "perms": "rc"}],  # excludes location and contents
        "verbs": [],
    }
    assert wick["location"] == "p:2" and wick["parent"] == {"sys": "thing"}
    # Exported packages never include owner IDs.
    assert "owner" not in json.dumps(package)
    assert package["warnings"] == [
        f"p:1 (generic lamp).links refers to #{a.spoon} (Bob's spoon), which is neither in the package "
        "nor in sys: it is exported as null"
    ]
    text = packages.dumps(package)
    assert text.endswith("}\n") and '\n  "objects": [\n' in text
    assert json.loads(text) == package


def test_without_contents_or_descendants_an_export_is_smaller(a):
    alone = packages.export(a.db, a.lamp, include_descendants=False)
    assert [e["name"] for e in alone["objects"]] == ["generic lamp"]
    assert alone["objects"][0]["props"][-1]["value"]["wick"] is None  # excluded wick becomes null
    made = packages.export(a.db, a.lamp)
    assert [e["name"] for e in made["objects"]] == ["generic lamp", "a brass lamp"]
    # Exporting with contents=True includes contained objects.
    held = packages.export(a.db, a.brass, contents=True)
    assert [(e["name"], e["parent"], e.get("location")) for e in held["objects"]] == [
        ("a brass lamp", {"sys": "thing"}, None),  # external parent falls back to nearest core ancestor
        ("a wick", {"sys": "thing"}, "p:1"),
    ]
    assert held["warnings"][0] == (
        f"p:1 (a brass lamp) is made from #{a.lamp} (generic lamp), which is neither in the package nor "
        "in sys: it is made from sys.thing, its nearest ancestor that is"
    )


def test_what_the_actor_may_not_read_is_left_out_and_said(a):
    package = package_of(a, actor=a.bob)
    lamp = package["objects"][0]
    assert "diary" not in [p["name"] for p in lamp["props"]]
    assert [v["name"] for v in lamp["verbs"]] == ["rub"]
    assert f"p:1 (generic lamp).diary is not readable by #{a.bob}, and is left out" in package["warnings"]
    assert f"p:1 (generic lamp).polish is not readable by #{a.bob}, and is left out" in package["warnings"]
    assert len(package_of(a, actor=a.alice)["warnings"]) == 1  # Alice can read her own props/verbs


def test_players_are_left_out_of_a_contents_tree(a):
    db = a.db
    start = sys_ref(db, "start_room")
    package = packages.export(db, start, contents=True, include_descendants=False)
    assert [e["name"] for e in package["objects"]] == ["The First Room"]
    assert package["warnings"] == [
        f"#{a.alice} (Alice) is a player, and is left out",
        f"#{a.bob} (Bob) is a player, and is left out",
    ]  # and contained objects
    assert package["objects"][0]["parent"] == {"sys": "room"}


# -- import -------------------------------------------------------------------------------


def test_an_import_makes_every_object_afresh_with_references_remapped(a, b):
    db, carol = b
    first = db.next_id
    result = packages.import_package(db, package_of(a), owner=carol)
    mapping = result["mapping"]
    assert list(mapping) == ["p:1", "p:2", "p:3"]
    assert list(mapping.values()) == list(range(first, first + 3)) == list(range(first, db.next_id))
    assert list(mapping.values()) != [a.lamp, a.brass, a.wick]  # allocates fresh IDs in destination world
    lamp, brass, wick = mapping.values()
    assert result["root"] == lamp and result["warnings"] == []
    # Core parents resolve by sys name; intra-package parents resolve to newly allocated IDs.
    assert db.obj(lamp)["parent"] == sys_ref(db, "thing")
    assert db.obj(brass)["parent"] == lamp and db.obj(wick)["parent"] == sys_ref(db, "thing")
    assert db.is_fertile(lamp) and not db.is_fertile(brass)
    # Object references inside property values are remapped.
    assert db.get_value(lamp, "links") == {
        "wick": objref(wick),
        "home": objref(sys_ref(db, "start_room")),
        "spoon": None,
    }
    assert db.get_value(brass, "lit") is True and db.get_value(wick, "name") == "a wick"
    assert editing.declarations(db, lamp)["lit"]["type"] == "bool"
    # All imported objects, properties, and verbs belong to the importing owner.
    assert {db.owner(oid) for oid in mapping.values()} == {carol}
    assert db.objects[lamp]["props"]["lit"] == {"value": False, "owner": carol, "perms": "rc"}
    assert db.objects[lamp]["props"]["diary"] == {"value": "Rubbed it twice.", "owner": carol, "perms": ""}
    assert db.effective_owner(brass, "lit", *db.find_prop(brass, "lit")) == carol
    assert {v["owner"] for v in db.objects[lamp]["verbs"].values()} == {carol}
    assert db.objects[lamp]["verbs"]["rub"]["commands"] == ["rub <this>"]
    # Uncontained imported objects go to the owner's inventory; contained objects stay inside.
    assert db.get_value(carol, "contents") == [objref(lamp), objref(brass)]
    assert db.get_value(brass, "contents") == [objref(wick)]
    assert [db.get_value(oid, "location") for oid in (lamp, brass, wick)] == [
        objref(carol),
        objref(carol),
        objref(brass),
    ]
    assert "generic lamp" in [entry["name"] for entry in editing.gallery(db, carol)]


def test_what_is_imported_works_and_exports_again_as_it_was(a, b, runtime):
    db, carol = b
    package = package_of(a)
    made = packages.import_package(db, package, owner=carol)["mapping"]
    server = Server(db, runtime)
    assert server.run_command(carol, "rub brass") == ("done", None)
    assert server.drain() == [(carol, "a brass lamp goes dark.")]
    db.set_value(made["p:2"], "lit", True)
    again = packages.export(db, made["p:1"], contents=True, clock=CLOCK)
    assert again["objects"] == package["objects"]
    assert again["warnings"] == []  # external reference was already nulled on first export


def test_an_import_is_stored_through_the_change_log(a, b):
    db, carol = b
    with Store(":memory:") as store:
        store.save_db(db)
        made = packages.import_package(db, package_of(a), owner=carol)["mapping"]
        store.apply(db.drain_changes())
        loaded = store.load()
        assert loaded.to_json() == db.to_json()
        [first] = store.verb_history(made["p:1"], "rub")
        assert first["author"] == carol


def test_an_object_without_a_name_of_its_own_inherits_one(a, b):
    db, carol = b
    nameless = make(a.db, a.lamp, a.alice)
    package = packages.export(a.db, nameless, include_descendants=False)
    assert package["objects"][0]["name"] is None
    assert package["objects"][0]["parent"] == {"sys": "thing"}  # external parent resolved to core ancestor
    oid = packages.import_package(db, package, owner=carol)["root"]
    assert db.name(oid) == "generic thing" and "name" not in db.objects[oid]["props"]


def test_an_owner_a_wizard_names_owns_it_all_and_no_one_else_may_name_one(a, b):
    db, carol = b
    dave = make_player(db, "Dave")
    with pytest.raises(PermissionDenied, match=f"#{carol} may not make objects for #{dave}"):
        packages.import_package(db, package_of(a), owner=dave, actor=carol)
    made = packages.import_package(
        db, package_of(a), owner=dave, actor=WIZARD, where=sys_ref(db, "start_room")
    )
    assert {db.owner(oid) for oid in made["mapping"].values()} == {dave}
    assert db.get_value(made["root"], "location") == objref(sys_ref(db, "start_room"))
    with pytest.raises(InvalidValue, match="#0 cannot hold things"):
        packages.import_package(db, package_of(a), owner=dave, where=SYS)


def test_an_import_over_the_owners_quota_is_refused_and_a_wizard_has_none(a, b):
    db, carol = b
    before = dict(db.objects)
    used = objects_owned(db, carol)  # Carol's existing home room
    with pytest.raises(QuotaExceeded, match=f"#{carol} owns {used} objects, and may own at most {used + 2}"):
        packages.import_package(db, package_of(a), owner=carol, max_objects=used + 2)
    assert db.objects == before
    packages.import_package(db, package_of(a), owner=carol, max_objects=used + 3)
    packages.import_package(db, package_of(a), owner=WIZARD, max_objects=0)


def test_an_import_is_checked_as_the_actors_own_verb_would_be(b):
    db, carol = b
    clone = {"moot_package": 2, "objects": [entry("p:1", {"sys": "player"}, name="a clone")]}
    with pytest.raises(PermissionDenied, match=f"#{carol} may not create children of #"):
        packages.import_package(db, clone, owner=carol)
    assert packages.import_package(db, clone, owner=carol, actor=WIZARD)["warnings"] == []
    # Values for non-writable inherited properties are skipped and remain inherited.
    room = entry("p:1", {"sys": "room"}, name="A Hall", props=[prop("buildable", True, "r")])
    hall = packages.import_package(db, {"moot_package": 2, "objects": [room]}, owner=carol)
    assert db.get_value(hall["root"], "buildable") is False
    assert hall["warnings"] == [
        f"p:1.buildable is #{WIZARD}'s to write, not #{carol}'s: it is left as it inherits"
    ]
    hall = packages.import_package(db, {"moot_package": 2, "objects": [room]}, owner=carol, actor=WIZARD)
    assert db.get_value(hall["root"], "buildable") is True and hall["warnings"] == []


def test_a_package_with_verbs_is_a_programmers_to_import(a, b):
    db, carol = b
    db.set_value(carol, "grants", [])  # Carol lacks programmer grant
    before = dict(db.objects)
    with pytest.raises(PermissionDenied, match=f"#{carol} needs the programmer grant to add or change verbs"):
        packages.import_package(db, package_of(a), owner=carol)
    assert db.objects == before
    plain = {"moot_package": 2, "objects": [entry("p:1", {"sys": "thing"}, name="a plain box")]}
    assert packages.import_package(db, plain, owner=carol)["warnings"] == []  # no verbs, no grant needed
    made = packages.import_package(db, package_of(a), owner=carol, actor=WIZARD)  # wizards bypass grants
    assert db.objects[made["root"]]["verbs"]["rub"]["owner"] == carol


def entry(ref: str, parent, *, name: str | None = None, props=(), verbs=(), **more) -> dict:
    return {
        "ref": ref,
        "name": name,
        "parent": parent,
        "fertile": False,
        **more,
        "props": list(props),
        "verbs": list(verbs),
    }


def prop(name: str, value, perms: str = "rc") -> dict:
    return {"name": name, "value": value, "perms": perms}


def verb(name: str, code: str, *commands: str, perms: str = "rx") -> dict:
    return {"name": name, "code": code, "perms": perms, "commands": list(commands)}


THING = {"sys": "thing"}
POKE = "def poke():\n    pass\n"


def pkg(*entries: dict, **top) -> dict:
    """Build a minimal package dict containing ``entries`` (or a single default thing)."""
    return {"moot_package": 2, **top, "objects": list(entries) or [entry("p:1", THING)]}


def one(**kwargs) -> dict:
    """Build a single-object package dict with placeholder ID ``p:1``."""
    return pkg(entry("p:1", THING, **kwargs))


@pytest.mark.parametrize(
    "package, error",
    [
        ([], "a package is a JSON object with a 'moot_package' version"),
        (pkg(moot_package=3), "a package of version 3, and this Moot reads version 2"),
        (pkg(moot_package=True), "a package of version True"),
        ({"moot_package": 2, "objects": []}, "'objects' are a list of one object or more"),
        (pkg(extra=1), "has 'extra', which is not one of"),
        (pkg({**entry("p:1", THING), "sys": "x"}), "has 'sys', which is not one"),
        (pkg(entry("#5", THING)), "'ref' is 'p:' and a number"),
        (pkg(entry("p:1", THING), entry("p:1", THING)), "two objects of the package are p:1"),
        (pkg({"ref": "p:1", "parent": None, "props": [], "verbs": []}), "p:1 has no 'fertile'"),
        (pkg(entry("p:1", "p:9")), "p:1's parent refers to 'p:9'"),
        (pkg(entry("p:1", 5)), "p:1's parent refers to 5"),
        (pkg(entry("p:1", {"sys": "nonesuch"})), "sys.nonesuch, which this world has not: its core"),
        (pkg(entry("p:1", "p:2"), entry("p:2", "p:1")), "would be its own ancestor"),
        (
            pkg(
                entry("p:1", THING), entry("p:2", THING, location="p:3"), entry("p:3", THING, location="p:2")
            ),
            "would be inside itself",
        ),
        (one(location="p:7"), "p:1 is in p:7, which is not an object"),
        (one(props=[prop("id", 5)]), "a property 'id'"),
        (one(props=[prop("two words", 5)]), "named by a Python identifier"),
        (one(props=[prop("a", 1), prop("a", 2)]), "two property records called 'a'"),
        (one(props=[prop("lamp", {"__obj__": 5})]), "p:1.lamp refers to 5"),
        (one(props=[prop("lamp", {"__obj__": "p:4"})]), "refers to 'p:4'"),
        (one(props=[prop("odd", 1, "rwx")]), "p:1.odd: a property's perms are letters"),
        (one(props=[prop("aliases", "lamp")]), "p:1.aliases: 'aliases' takes a list"),
        (one(props=[prop("declarations", {"x": 1})]), "p:1.declarations: 'x' is declared"),
        (one(verbs=[verb("poke", 5)]), "p:1.poke has 'code' that is a str"),
        (one(verbs=[verb("poke", POKE, "<this> poke")]), "p:1.poke: '<this> poke' must start with a command"),
        (one(verbs=[verb("poke", POKE, perms="w")]), "p:1.poke: a verb's perms"),
        (one(props=[{"name": "lit", "value": 1}]), "p:1.lit has a 'value', and 'perms' that are a str"),
        (  # second object's verb fails after first object was created; whole import rolls back
            pkg(entry("p:1", THING), entry("p:2", "p:1", verbs=[verb("poke", POKE, "poke <this> <this>")])),
            "p:2.poke: 'poke <this> <this>' has more than one <this>",
        ),
    ],
)
def test_a_package_that_will_not_do_is_refused_with_why_and_nothing_is_left_of_it(b, package, error):
    db, carol = b
    before = copy.deepcopy(db.objects)
    with pytest.raises((InvalidValue, PermissionDenied), match=error):
        packages.import_package(db, package, owner=carol)
    assert db.objects == before


@pytest.mark.parametrize(
    "package, error",
    [
        (
            one(props=[prop("rub", 1)], verbs=[verb("rub", RUB)]),
            "p:1 would have rub as a property, of p:1, and",
        ),
        (  # property on parent and verb on child
            pkg(entry("p:1", THING, props=[prop("rub", 1)]), entry("p:2", "p:1", verbs=[verb("rub", RUB)])),
            "p:2 would have rub as a property, of p:1, and as a verb, of p:2: a name is a property or a verb",
        ),
        (  # inherited core container verb and root location property
            pkg(entry("p:1", {"sys": "container"}, props=[prop("open", True)])),
            r"p:1 would have open as a property, of p:1, and as a verb, of #\d+ \(generic container\)",
        ),
        (
            one(verbs=[verb("location", "def location():\n    pass\n")]),
            r"p:1 would have location as a property, of #1 \(generic object\), and as a verb, of p:1",
        ),
    ],
)
def test_a_package_whose_objects_would_have_a_name_both_a_property_and_a_verb_is_refused(b, package, error):
    db, carol = b
    before = copy.deepcopy(db.objects)
    with pytest.raises(InvalidValue, match=error):
        packages.import_package(db, package, owner=carol)
    assert db.objects == before


def test_the_root_goes_where_it_is_put_whatever_the_package_says(b):
    db, carol = b
    made = packages.import_package(db, one(location="p:1"), owner=carol)
    assert db.get_value(made["root"], "location") == objref(carol)
