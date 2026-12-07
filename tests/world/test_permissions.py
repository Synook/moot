"""Unit tests for database permission checks without verb execution."""

import pytest
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD

from moot.world import DB
from moot.world import permissions as p
from moot.world.errors import InvalidObject, PermissionDenied, PropertyNotFound, VerbNotFound


def test_allowed_is_owner_or_wizard(db):
    assert p.allowed(db, ALICE, ALICE)
    assert p.allowed(db, WIZARD, ALICE)
    assert not p.allowed(db, ALICE, WIZARD)
    assert not p.allowed(db, ALICE, BOB)


def test_flags_open_a_property_or_verb_to_everyone(db):
    assert p.can_read(db, BOB, {"owner": ALICE, "perms": "r"})
    assert not p.can_read(db, BOB, {"owner": ALICE, "perms": ""})
    assert p.can_read(db, ALICE, {"owner": ALICE, "perms": ""})
    assert p.can_write(db, BOB, {"owner": ALICE, "perms": "rw"})
    assert not p.can_write(db, BOB, {"owner": ALICE, "perms": "r"})
    assert p.can_execute(db, BOB, {"owner": ALICE, "perms": "x"})
    assert not p.can_execute(db, BOB, {"owner": ALICE, "perms": ""})
    assert p.can_execute(db, WIZARD, {"owner": ALICE, "perms": ""})
    assert p.can_read_verb(db, BOB, {"owner": ALICE, "perms": "r"})
    assert not p.can_read_verb(db, BOB, {"owner": ALICE, "perms": "x"})
    assert p.can_read_verb(db, ALICE, {"owner": ALICE, "perms": ""})
    assert p.can_read_verb(db, WIZARD, {"owner": ALICE, "perms": ""})


def test_read_and_write_property(db):
    assert p.read_property(db, BOB, ROCK, "name") == "a grey rock"
    with pytest.raises(PermissionDenied):
        p.read_property(db, BOB, ALICE, "notes")
    assert p.read_property(db, ALICE, ALICE, "notes") == []
    with pytest.raises(PermissionDenied):
        p.write_property(db, ALICE, ROCK, "description", "x")
    with pytest.raises(PropertyNotFound):
        p.read_property(db, WIZARD, ROCK, "nope")
    with pytest.raises(InvalidObject):
        p.read_property(db, WIZARD, 999, "name")


def test_writing_an_inherited_property_copies_the_definitions_owner_and_perms(db):
    db.add_prop(ROOT, "graffiti", "", owner=WIZARD, perms="rw")
    p.write_property(db, BOB, ROCK, "graffiti", "Bob was here")
    assert db.objects[ROCK]["props"]["graffiti"] == {"value": "Bob was here", "owner": WIZARD, "perms": "rw"}
    assert db.objects[ROOT]["props"]["graffiti"]["value"] == ""


def test_find_executable(db):
    db.add_verb(CLOCK, "wind", "def wind():\n    pass\n", owner=ALICE, perms="")
    assert p.find_executable(db, ALICE, CLOCK, "wind")[0] == CLOCK
    with pytest.raises(PermissionDenied):
        p.find_executable(db, BOB, CLOCK, "wind")
    assert p.find_executable(db, BOB, ROOM, "tell")[0] == ROOT
    with pytest.raises(VerbNotFound):
        p.find_executable(db, BOB, ROOM, "nope")


def test_find_verb_can_start_above_the_object(db):
    db.add_verb(ROCK, "describe", "def describe():\n    pass\n", owner=WIZARD)
    assert db.find_verb(ROCK, "describe")[0] == ROCK
    assert db.find_verb(ROCK, "describe", start=ROOT)[0] == ROOT


def test_verb_names_must_be_identifiers(db):
    with pytest.raises(ValueError):
        db.add_verb(ROOT, "l*ook", "", owner=WIZARD)
    with pytest.raises(ValueError):
        db.add_verb(ROOT, "class", "", owner=WIZARD)


def test_db_round_trips_through_json(db, tmp_path):
    db.tasks.append({"player": ALICE, "resume_at": 1.0, "frames": []})
    path = tmp_path / "db.json"
    db.save(path)
    loaded = DB.load(path)
    assert loaded.objects == db.objects
    assert loaded.next_id == db.next_id
    assert loaded.tasks == db.tasks
    assert loaded.name(ROCK) == "a grey rock"
    assert loaded.name(999) == "#999"


# -- the c (copy-owner) permission flag -----------------------------------------


def c_world():
    """Build a DB with a wizard prototype (``rc`` name/description, ``r`` location/contents) and Alice's
    rock instance; return ``(db, wizard, alice, bob, prototype, rock)``."""
    db = DB()
    wizard = db.create(None, owner=None, wizard=True)
    alice, bob = db.create(None, owner=None), db.create(None, owner=None)
    proto = db.create(None, owner=wizard)
    for name, value in [("name", "generic thing"), ("description", "Nothing special.")]:
        db.add_prop(proto, name, value, owner=wizard, perms="rc")
    for name, value in [("location", None), ("contents", [])]:
        db.add_prop(proto, name, value, owner=wizard, perms="r")
    return db, wizard, alice, bob, proto, db.create(proto, owner=alice)


def test_an_owner_may_write_the_c_properties_its_prototype_declares_and_no_others():
    db, wizard, alice, bob, proto, rock = c_world()
    p.write_property(db, alice, rock, "name", "a grey rock")
    p.write_property(db, alice, rock, "description", "Smooth.")
    # Alice's local values belong to her with the definition's perms; the definition stays wizard-owned.
    assert db.objects[rock]["props"]["name"] == {"value": "a grey rock", "owner": alice, "perms": "rc"}
    assert db.objects[rock]["props"]["description"]["owner"] == alice
    assert db.objects[proto]["props"]["name"] == {"value": "generic thing", "owner": wizard, "perms": "rc"}
    p.write_property(db, alice, rock, "name", "a smooth rock")  # Alice can rewrite her own local record
    assert db.get_value(rock, "name") == "a smooth rock"
    for name in ("location", "contents"):  # 'r' without 'c': wizard-owned on all objects
        with pytest.raises(PermissionDenied):
            p.write_property(db, alice, rock, name, None)
    for name in ("name", "description", "location", "contents"):  # Bob cannot write any property on rock
        with pytest.raises(PermissionDenied):
            p.write_property(db, bob, rock, name, "Bob's now")
    with pytest.raises(PermissionDenied):
        p.write_property(db, alice, proto, "name", "mine")  # prototype's own property is wizard-owned
    # Wizard writes to a 'c' property still keep the object owner as value owner.
    p.write_property(db, wizard, rock, "description", "Polished.")
    assert db.objects[rock]["props"]["description"] == {"value": "Polished.", "owner": alice, "perms": "rc"}
    # A child of Alice's rock gets its own owner (Bob) on 'c' properties despite rock's local override.
    pebble = db.create(rock, owner=bob)
    p.write_property(db, bob, pebble, "name", "a pebble")
    assert db.objects[pebble]["props"]["name"]["owner"] == bob
    with pytest.raises(PermissionDenied):
        p.write_property(db, alice, pebble, "name", "a chip off the old rock")


def test_a_c_property_is_owned_by_whoever_owns_the_object_now():
    db, wizard, alice, bob, proto, rock = c_world()
    p.write_property(db, alice, rock, "name", "a grey rock")
    db.set_owner(rock, bob)
    with pytest.raises(PermissionDenied):
        p.write_property(db, alice, rock, "name", "mine again")
    p.write_property(db, bob, rock, "name", "Bob's rock")
    assert db.objects[rock]["props"]["name"] == {"value": "Bob's rock", "owner": bob, "perms": "rc"}


def test_a_c_property_without_r_is_readable_by_the_objects_owner_alone():
    db, wizard, alice, bob, proto, rock = c_world()
    db.add_prop(proto, "secret", "hidden", owner=wizard, perms="c")
    assert p.read_property(db, alice, rock, "secret") == "hidden"
    assert p.read_property(db, wizard, rock, "secret") == "hidden"
    with pytest.raises(PermissionDenied):
        p.read_property(db, bob, rock, "secret")
    with pytest.raises(PermissionDenied):
        p.read_property(db, alice, proto, "secret")


def test_set_value_gives_a_c_property_the_objects_owner():
    db, wizard, alice, bob, proto, rock = c_world()
    db.set_value(rock, "name", "a grey rock")  # direct DB write bypassing permission checks
    db.set_value(rock, "location", None)
    assert db.objects[rock]["props"]["name"]["owner"] == alice
    assert db.objects[rock]["props"]["location"]["owner"] == wizard


def test_a_propertys_perms_are_letters_of_rwc():
    db = DB()
    oid = db.create(None, owner=None)
    for perms in ("", "r", "w", "c", "rw", "rc", "rwc", "cwr"):
        db.add_prop(oid, f"p{perms}", 0, owner=oid, perms=perms)
    for perms in ("x", "rr", "R", "r c", 5):
        with pytest.raises(ValueError):
            db.add_prop(oid, "bad", 0, owner=oid, perms=perms)
    assert "bad" not in db.objects[oid]["props"]
