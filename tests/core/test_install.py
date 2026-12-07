"""Tests for installing the core library and upgrading worlds in place (``moot.core.upgrade``)."""

from __future__ import annotations

import re

import pytest

import moot.core.upgrade as upgrading
from moot.bundled import BUNDLED
from moot.core import build_world, make_player
from moot.core.upgrade import (
    OLD_LAST,
    OLD_LINE,
    OLDEST,
    RETIRED,
    SHIPPED,
    VERSIONS,
    Outdated,
    check_world,
    core_fingerprint,
    core_line,
    pending,
    upgrade,
    world_version,
)
from moot.core.world import CORE_LINE, CORE_VERSION, core_package, fingerprint
from moot.runtime import objref
from moot.world import DB, Server, Store, packages

SYS, ROOT, WIZARD = 0, 1, 2

OLD_READ_AS = "def read_as(who, thing, name: str):\n    return getprop(thing, name)\n"
LOOK = "def look(thing: Obj | str = ''):\n    player.tell('Look all you like.')\n"
OLD_TELL = (
    "def tell(text):\n"
    "    # Most things cannot hear. A player's tell sends the text to them; a thing that\n"
    "    # should listen to what is said around it overrides this.\n"
    "    pass\n"
)


def sys_ref(db: DB, key: str) -> int:
    return db.get_value(SYS, key)["__obj__"]


def new_world(core: dict | None = None, bundled=None) -> DB:
    db = DB()
    build_world(db, core, bundled)
    return db


def named(core: dict, key: str) -> dict:
    [entry] = [e for e in core["objects"] if e["sys"] == key]
    return entry


def record(records: list[dict], name: str) -> dict:
    [found] = [r for r in records if r["name"] == name]
    return found


def previous_core() -> tuple[dict, dict]:
    """Build a synthetic earlier core missing exits, some properties/verbs, and an older sys:read_as."""
    core = core_package()
    core["objects"] = [e for e in core["objects"] if e["sys"] != "exit"]
    system, thing = named(core, "sys"), named(core, "thing")
    kinds = record(system["props"], "kinds")["value"]
    del kinds["thing"]
    thing["props"] = [p for p in thing["props"] if p["name"] != "odrop_msg"]
    del record(thing["props"], "declarations")["value"]["aliases"]
    system["verbs"] = [v for v in system["verbs"] if v["name"] != "check_quota"]
    older = record(system["verbs"], "read_as")
    older["code"] = OLD_READ_AS
    return core, {**SHIPPED, "sys:read_as": (fingerprint(older), *SHIPPED["sys:read_as"])}


def next_core() -> dict:
    """Return a copy of the current core bumped to CORE_VERSION + 1."""
    core = core_package()
    core["core_version"] = {"line": CORE_LINE, "version": CORE_VERSION + 1}
    return core


def keyed(db: DB) -> dict:
    """Normalize a world's core objects by sys name so two worlds can be compared independent of IDs."""
    names = {SYS: "sys", WIZARD: "wizard", **packages.sys_names(db)}

    def name(oid):
        return names.get(oid, oid)

    def value(v):
        if isinstance(v, list):
            return [value(item) for item in v]
        if isinstance(v, dict):
            return (
                {"__obj__": name(v["__obj__"])}
                if set(v) == {"__obj__"}
                else {k: value(i) for k, i in v.items()}
            )
        return v

    return {
        names[oid]: {
            "parent": name(o["parent"]),
            "owner": name(o["owner"]),
            "flags": (o["wizard"], o["fertile"]),
            "props": {
                n: {**r, "value": value(r["value"]), "owner": name(r["owner"])} for n, r in o["props"].items()
            },
            "verbs": {n: {**r, "owner": name(r["owner"])} for n, r in o["verbs"].items()},
        }
        for oid, o in db.objects.items()
        if oid in names
    }


@pytest.fixture
def earlier() -> tuple[DB, dict]:
    core, known = previous_core()
    db = new_world(core, bundled=())
    with db.writing_core():
        db.remove_prop(SYS, "root")
    return db, known


def test_build_world_records_the_line_and_version_of_the_core_and_names_the_root():
    db = new_world()
    assert (CORE_LINE, CORE_VERSION) == (1, 32)
    assert db.meta["core_version"] == {"line": CORE_LINE, "version": CORE_VERSION}
    keys = [e["sys"] for e in core_package()["objects"] if e["sys"] not in ("start_room", "nowhere")]
    core = sorted(SYS if key == "sys" else sys_ref(db, key) for key in keys)
    assert db.meta["core"] == {"objects": core, "locked": True}
    assert (core_line(db), world_version(db)) == (CORE_LINE, CORE_VERSION)
    assert db.get_value(SYS, "root") == objref(ROOT)
    assert pending(db) is None
    check_world(db)
    report = upgrade(db)
    assert report.steps == [] and report.packages == []


def test_build_world_makes_each_object_of_the_core_with_what_its_entry_gives_it():
    core = core_package()
    db = new_world(core)
    for entry in core["objects"]:
        oid = SYS if entry["sys"] == "sys" else sys_ref(db, entry["sys"])
        o = db.objects[oid]
        assert o["owner"] == WIZARD and o["fertile"] == entry["fertile"]
        assert o["parent"] == (None if entry["parent"] is None else sys_ref(db, entry["parent"]["sys"]))
        for given in packages.entry_props(entry):
            assert given["name"] in o["props"], f"{entry['sys']}.{given['name']}"
        assert {name: (v["code"], v["perms"], v["commands"]) for name, v in o["verbs"].items()} == {
            v["name"]: (v["code"], v["perms"], v["commands"]) for v in entry["verbs"]
        }
    assert db.get_value(SYS, "kinds")["thing"] == objref(sys_ref(db, "thing"))


def test_the_core_is_written_as_a_package_that_refers_to_itself_by_sys_name():
    core = core_package()
    assert (core["moot_package"], core["name"], core["core_version"]) == (
        packages.FORMAT,
        "core",
        {"line": CORE_LINE, "version": CORE_VERSION},
    )
    keys = [e["sys"] for e in core["objects"]]
    assert keys == [
        "sys",
        "root",
        "thing",
        "room",
        "exit",
        "player",
        "start_room",
        "nowhere",
        "building",
        "programming",
        "admin",
    ]
    plain = {k: v for k, v in core.items() if k != "core_version"}
    plain["objects"] = [{k: v for k, v in e.items() if k != "sys"} for e in core["objects"]]
    assert packages.check_package(plain) == plain["objects"]
    refs: list = []
    packages.resolve([p["value"] for e in core["objects"] for p in e["props"]], lambda r: refs.append(r) or 0)
    assert refs == [{"sys": "thing"}]
    for e in core["objects"]:
        assert e["parent"] is None or e["parent"]["sys"] in keys[: keys.index(e["sys"])]
    assert core_package() == core and core_package() is not core


def test_the_record_of_what_the_core_shipped_is_up_to_date():
    core = core_package()
    now = core_fingerprint(core)
    assert min(VERSIONS) == OLDEST and max(VERSIONS) == CORE_VERSION and VERSIONS[CORE_VERSION] == now, (
        f"The core has changed: increment CORE_VERSION in moot/core/world.py, record {now!r} in "
        "VERSIONS in moot/core/upgrade.py, and append changed verb fingerprints to SHIPPED."
    )
    verbs = {f"{e['sys']}:{v['name']}": fingerprint(v) for e in core["objects"] for v in e["verbs"]}
    stale = {key: fp for key, fp in verbs.items() if SHIPPED.get(key, ())[-1:] != (fp,)}
    assert not stale, f"Append to SHIPPED in moot/core/upgrade.py, keeping existing entries: {stale}"
    retired = {f"{key}:{name}" for key, names in RETIRED.items() for name in names}
    assert set(SHIPPED) == set(verbs) | retired and not retired & set(verbs)


def test_an_upgrade_gives_a_world_what_it_lacks_of_the_core_and_says_what_it_did(earlier):
    db, known = earlier
    later = next_core()
    assert keyed(db) != keyed(new_world(later, bundled=()))
    report = upgrade(db, later, known=known)
    assert keyed(db) == keyed(new_world(later, bundled=()))
    assert list(db.get_value(sys_ref(db, "thing"), "declarations"))[:3] == ["name", "description", "aliases"]
    assert db.meta["core_version"] == {"line": CORE_LINE, "version": CORE_VERSION + 1}
    exit_, thing = sys_ref(db, "exit"), sys_ref(db, "thing")
    assert set(db.meta) == {"core_version", "core"} and db.meta["core"]["locked"] is True
    keys = [e["sys"] for e in later["objects"] if e["sys"] not in ("start_room", "nowhere")]
    assert db.meta["core"]["objects"] == sorted(SYS if key == "sys" else sys_ref(db, key) for key in keys)
    assert exit_ in db.meta["core"]["objects"]
    offered = [
        {"name": p.key, "from_version": None, "to_version": p.version, "installed": False}
        | {"added": [], "updated": [], "kept": [], "removed": []}
        for p in BUNDLED
    ]
    assert report.to_json() == {
        "from_version": CORE_VERSION,
        "to_version": CORE_VERSION + 1,
        "added": [
            {"change": "added", "what": "object", "object": exit_, "name": "exit"},
            {"change": "added", "what": "key", "object": SYS, "name": "kinds", "key": "thing"},
            {"change": "added", "what": "verb", "object": SYS, "name": "check_quota"},
            {"change": "added", "what": "key", "object": thing, "name": "declarations", "key": "aliases"},
            {"change": "added", "what": "property", "object": thing, "name": "odrop_msg"},
            {"change": "added", "what": "property", "object": SYS, "name": "root"},
            {"change": "added", "what": "property", "object": SYS, "name": "exit"},
        ],
        "updated": [{"change": "updated", "what": "verb", "object": SYS, "name": "read_as"}],
        "kept": [],
        "removed": [],
        "packages": offered,
    }
    assert report.lines(db) == [
        f"made #{exit_} (generic exit), the core's exit",
        "added 'thing' to kinds on sys",
        "added the verb check_quota to sys",
        "brought the verb read_as on sys up to date",
        f"added 'aliases' to declarations on #{thing} (generic thing)",
        f"added the property odrop_msg to #{thing} (generic thing)",
        "added sys.root",
        "added sys.exit",
    ]
    again = upgrade(db, later, known=known)
    assert again.nothing_to_do and again.steps == []
    assert (again.from_version, again.to_version) == (CORE_VERSION + 1, CORE_VERSION + 1)


def test_the_players_of_an_upgraded_world_have_what_the_new_core_gives(earlier, runtime):
    db, known = earlier
    alice = make_player(db, "Alice")
    start = sys_ref(db, "start_room")
    upgrade(db, known=known)
    server = Server(db, runtime)
    assert server.run_command(alice, "@dig north to The Garden") == ("done", None)
    [way] = db.get_value(start, "exits")
    assert db.obj(way["__obj__"])["parent"] == sys_ref(db, "exit")
    assert db.get_value(start, "contents") == [objref(alice)]


def test_an_upgrade_is_stored_through_the_change_log_as_code_from_no_player(earlier):
    db, known = earlier
    with Store(":memory:") as store:
        store.save_db(db)
        upgrade(db, next_core(), known=known)
        store.apply(db.drain_changes())
        assert store.load().to_json() == db.to_json()
        history = store.verb_history(SYS, "read_as")
        assert [(h["version"], h["code"] == OLD_READ_AS, h["author"]) for h in history] == [
            (1, True, None),
            (2, False, None),
        ]


def test_a_verb_the_core_shipped_is_brought_up_to_date_and_one_someone_changed_is_kept_and_said():
    db = new_world()
    player, room, root = sys_ref(db, "player"), sys_ref(db, "room"), ROOT
    with db.writing_core():
        db.set_verb_code(room, "look", LOOK, author=WIZARD)
        db.set_verb(player, "show_who", perms="r", author=WIZARD)
        db.set_verb(root, "tell", code=OLD_TELL, perms="x")
    tell = dict(db.objects[root]["verbs"]["tell"])
    report = upgrade(db)
    kept = [
        {"change": "kept", "what": "verb", "object": root, "name": "tell"},
        {"change": "kept", "what": "verb", "object": room, "name": "look"},
        {"change": "kept", "what": "verb", "object": player, "name": "show_who"},
    ]
    assert report.kept == kept and report.updated == [] and report.nothing_to_do
    assert db.objects[root]["verbs"]["tell"] == tell
    known = {**SHIPPED, "root:tell": (fingerprint(tell), *SHIPPED["root:tell"])}
    report = upgrade(db, known=known)
    assert report.kept == kept[1:]
    assert report.updated == [{"change": "updated", "what": "verb", "object": root, "name": "tell"}]
    assert db.objects[room]["verbs"]["look"]["code"] == LOOK
    assert db.objects[player]["verbs"]["show_who"]["perms"] == "r"
    assert db.objects[root]["verbs"]["tell"]["perms"] == "rx"
    assert report.lines(db) == [
        f"brought the verb tell on #{root} (generic object) up to date",
        f"kept the verb look on #{room} (generic room) as it is, since someone has changed it from the "
        "core's",
        f"kept the verb show_who on #{player} (generic player) as it is, since someone has changed it from "
        "the core's",
    ]
    again = upgrade(db, known=known)
    assert again.nothing_to_do and again.kept == report.kept


def test_what_someone_set_is_kept_and_a_dict_of_the_cores_gains_only_the_keys_it_lacks():
    db = new_world()
    thing, start, exit_ = sys_ref(db, "thing"), sys_ref(db, "start_room"), sys_ref(db, "exit")
    db.set_value(start, "name", "The Lobby")
    with db.writing_core():
        db.set_value(thing, "gallery", False)
        declared = db.get_value(thing, "declarations")
        colour = {"type": "str", "description": "Its colour."}
        db.set_value(
            thing, "declarations", {"colour": colour, "name": {**declared["name"], "description": "Mine."}}
        )
        kinds = {k: v for k, v in db.get_value(SYS, "kinds").items() if k != "thing"}
        db.set_value(SYS, "kinds", {**kinds, "lamp": objref(thing)})
        db.set_prop_perms(exit_, "direction", "r")
    report = upgrade(db)
    assert db.name(start) == "The Lobby" and db.get_value(thing, "gallery") is False
    declarations = db.get_value(thing, "declarations")
    assert list(declarations) == [*declared, "colour"]
    assert declarations["name"]["description"] == "Mine." and declarations["colour"] == colour
    assert list(db.get_value(SYS, "kinds")) == ["thing", "container", "note", "sign", "chatterbox", "lamp"]
    assert [(s["change"], s["what"], s["name"], s.get("key")) for s in report.steps] == [
        ("added", "key", "kinds", "thing"),
        *[("added", "key", "declarations", name) for name in declared if name != "name"],
        ("kept", "perms", "direction", None),
    ]
    assert report.kept[0] == {
        "change": "kept",
        "what": "perms",
        "object": exit_,
        "name": "direction",
        "perms": "r",
        "core": "rc",
    }
    assert db.objects[exit_]["props"]["direction"]["perms"] == "r"
    assert (
        report.lines(db)[-1]
        == f"kept the perms of direction on #{exit_} (generic exit), 'r', where the core's are 'rc'"
    )


def test_pending_says_whether_a_worlds_core_is_older_or_newer_than_this_moots(monkeypatch):
    db = new_world()
    assert pending(db) is None
    monkeypatch.setattr(upgrading, "CORE_VERSION", CORE_VERSION + 1)
    assert (
        pending(db)
        == f"this world's core is version {CORE_VERSION}, older than this Moot's, {CORE_VERSION + 1}"
    )
    monkeypatch.undo()
    db.set_meta("core_version", {"line": CORE_LINE, "version": CORE_VERSION + 1})
    assert (
        pending(db)
        == f"this world's core is version {CORE_VERSION + 1}, newer than this Moot's, {CORE_VERSION}"
    )
    db.set_meta("core_version", {"line": CORE_LINE + 1, "version": 1})
    assert pending(db) == (
        f"this world's core is version 1 of line {CORE_LINE + 1}, newer than this Moot's, {CORE_VERSION}"
    )


def test_a_world_newer_than_this_core_or_one_the_core_cannot_be_found_in_is_refused():
    for recorded, newer in [
        ({"line": CORE_LINE, "version": CORE_VERSION + 1}, f"version {CORE_VERSION + 1}"),
        ({"line": CORE_LINE + 1, "version": 1}, f"version 1 of line {CORE_LINE + 1}"),
    ]:
        db = new_world()
        db.set_meta("core_version", recorded)
        db.drain_changes()
        said = f"this world's core is {newer}, newer than this Moot's, {CORE_VERSION}"
        with pytest.raises(ValueError, match=f"^{re.escape(said)}$"):
            upgrade(db)
        assert db.drain_changes() == []
    db = new_world()
    with db.writing_core():
        db.set_value(SYS, "exit", "an exit")
    with pytest.raises(
        ValueError, match="sys.exit is not an object, so the core's exit can be neither found"
    ):
        upgrade(db)
    for recorded in (
        "one",
        True,
        1.0,
        -1,
        OLD_LAST + 1,
        {"line": CORE_LINE},
        {"line": CORE_LINE, "version": 0},
        {"line": 0, "version": 1},
        {"line": "1", "version": 1},
        {"line": CORE_LINE, "version": CORE_VERSION, "more": True},
        [CORE_LINE, CORE_VERSION],
    ):
        db = new_world()
        db.set_meta("core_version", recorded)
        problem = f"this world's core_version is {recorded!r}, which is no version"
        for asked in (core_line, world_version, pending, upgrade):
            with pytest.raises(ValueError, match=f"^{re.escape(problem)}$"):
                asked(db)


def test_outdated_cores_and_packages_are_refused_before_anything_changes():
    # Legacy line (bare int or unversioned) and cores before OLDEST are refused.
    for recorded, expected_line, expected_ver in [
        (28, OLD_LINE, 28),
        (None, OLD_LINE, 0),
        ({"line": CORE_LINE, "version": OLDEST - 1}, CORE_LINE, OLDEST - 1),
    ]:
        db = new_world()
        if recorded is None:
            del db.meta["core_version"]
        else:
            db.set_meta("core_version", recorded)
        db.drain_changes()
        before = db.to_json()
        assert (core_line(db), world_version(db)) == (expected_line, expected_ver)
        assert pending(db) == str(Outdated(core=True))
        with pytest.raises(Outdated) as refused:
            upgrade(db)
        assert str(refused.value) == (
            f"This world uses an older core before version {OLDEST}. This version of Moot can't open it."
        )
        with pytest.raises(Outdated, match=r"^world\.sqlite uses an older core"):
            check_world(db, "world.sqlite")
        assert db.drain_changes() == [] and db.to_json() == before

    # Bundled packages older than the baseline are also refused.
    db = new_world()
    pkgs = {**db.meta["packages"]}
    pkgs["containers"] = {**pkgs["containers"], "version": min(BUNDLED[0].versions) - 1}
    db.set_meta("packages", pkgs)
    db.drain_changes()
    with pytest.raises(Outdated) as refused:
        upgrade(db)
    assert str(refused.value) == (
        "This world has an older containers package that this version of Moot can't upgrade."
    )
    assert db.drain_changes() == []

    # Multiple outdated packages are listed together.
    pkgs["notes"] = {**pkgs["notes"], "version": min(BUNDLED[1].versions) - 1}
    db.set_meta("packages", pkgs)
    with pytest.raises(Outdated) as refused:
        check_world(db, "world.sqlite")
    assert str(refused.value) == (
        "world.sqlite has older packages that this version of Moot can't upgrade: containers and notes."
    )
    assert core_line(DB()) == CORE_LINE
