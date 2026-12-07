"""Tests for bundled packages: installation, versioning, upgrades, retirement, containers, detailed rooms,
and running a core-only world with no bundled packages."""

from __future__ import annotations

import dataclasses
import functools
import re

import pytest
from conftest import REPO_ROOT
from game import Game, new_game
from website import Browser, running

from moot import __main__ as cli
from moot.bundled import BUNDLED, PROVIDERS, containers, doors, named
from moot.core import build_world, make_player, root
from moot.core.prototype import Prototype
from moot.core.upgrade import PackageReport, core_fingerprint, package_version, upgrade
from moot.core.world import CORE_VERSION, PROTOTYPES, bundled_package, fingerprint, install_package
from moot.runtime import objref
from moot.world import DB, Server, Store, editing, packages
from moot.world.errors import InvalidValue

SYS, ROOT, WIZARD = 0, 1, 2
KEYS = ["containers", "notes", "doors", "poses", "examples", "details"]
# Current containers package version and a synthetic next version for upgrade tests.
NOW = containers.VERSION
NEXT = NOW + 1
# Kinds registered for @create in a fresh world: core thing plus bundled kinds in install order.
KINDS = ["thing", "container", "note", "sign", "chatterbox"]


def sys_ref(db: DB, key: str) -> int:
    return db.get_value(SYS, key)["__obj__"]


def new_world(bundled=None) -> DB:
    db = DB()
    build_world(db, bundled=bundled)
    return db


def entries(package) -> list[tuple[str, str]]:
    """Return ``(sys_key, verb_name)`` pairs for all verbs in ``package`` in install order."""
    return [(proto.key, v.name) for proto in package.prototypes for v in proto.verbs]


@pytest.fixture
def game(runtime):
    return new_game(runtime)


# -- Package registration in a fresh world ----------------------------------------------------------


def test_bundled_lists_each_package_once_in_the_order_a_new_world_installs_them():
    assert [p.key for p in BUNDLED] == KEYS
    assert named("doors") is BUNDLED[2]
    with pytest.raises(KeyError):
        named("lamps")
    core = {proto.key for proto in PROTOTYPES} | {"sys", "root", "start_room", "nowhere"}
    assert PROVIDERS == {
        "container": "containers",
        "note": "notes",
        "sign": "notes",
        "locked_door": "doors",
        "pose_feature": "poses",
        "chatterbox": "examples",
        "donation_box": "examples",
        "echoing_hall": "examples",
        "detailed_room": "details",
    }
    assert not set(PROVIDERS) & core  # Bundled sys keys must not collide with core sys keys.
    for package in BUNDLED:
        assert package.version == max(package.versions)
        assert set(package.kinds) <= {p.key for p in package.prototypes}
    # Pin expected bundled package versions so version bumps are deliberate.
    assert {package.key: package.version for package in BUNDLED} == {
        "notes": 6,
        "details": 7,
        "containers": 12,
        "doors": 9,
        "poses": 8,
        "examples": 7,
    }


def test_each_package_registers_its_sys_names_its_kinds_and_its_gallery_entries():
    db = new_world()
    # Core prototypes take the lowest IDs; bundled prototypes follow in install order.
    core = ("thing", "room", "exit", "player", "start_room", "nowhere", "building", "programming", "admin")
    assert [sys_ref(db, key) for key in core] == list(range(3, 12))
    assert [sys_ref(db, key) for key in PROVIDERS] == list(range(12, 21)) and db.next_id == 21
    for package in BUNDLED:
        oids = [sys_ref(db, proto.key) for proto in package.prototypes]
        assert db.meta["packages"][package.key] == {"version": package.version, "objects": oids}
        for proto, oid in zip(package.prototypes, oids, strict=True):
            o = db.objects[oid]
            assert (o["owner"], o["fertile"], db.name(oid)) == (WIZARD, True, proto.name)
            assert o["parent"] == sys_ref(db, proto.parent or "root")
            assert o["props"]["gallery"]["value"] is True
            assert {name: v["code"] for name, v in o["verbs"].items()} == {
                v.name: v.code for v in proto.verbs
            }
    kinds = db.get_value(SYS, "kinds")
    assert list(kinds) == KINDS and all(kinds[k] == objref(sys_ref(db, k)) for k in KINDS)
    # Installing bundled packages incrementally onto a bare core yields the exact same DB as build_world.
    bare = new_world(bundled=())
    assert bare.next_id == 12 and "packages" not in bare.meta
    assert "container" not in bare.objects[SYS]["props"]
    assert list(bare.get_value(SYS, "kinds")) == ["thing"]
    for package in BUNDLED:
        install_package(bare, bundled_package(package))
    assert bare.objects == db.objects and bare.meta == db.meta
    # Gallery lists generic thing plus every bundled prototype.
    alice = make_player(db, "Alice")
    offered = {entry["name"] for entry in editing.gallery(db, alice)}
    assert offered == {
        "generic thing",
        "generic container",
        "generic note",
        "generic sign",
        "generic chatterbox",
        "generic locked door",
        "social poses",
        "generic donation box",
        "generic echoing hall",
        "generic detailed room",
    }


def test_a_new_world_creates_the_kinds_it_created_before_the_packages_left_the_core(game):
    assert game.do("Alice", "@create lamp called a brass lamp") == (
        "failed",
        'There is no kind "lamp". You can create chatterbox, container, note, sign or thing.',
    )
    for kind in KINDS:
        assert game.do("Alice", f"@create {kind} called a {kind} of Alice's") == ("done", None)
        assert game.db.obj(game.named(f"a {kind} of Alice's"))["parent"] == game.sys(kind)


def test_each_package_is_written_as_a_package_that_refers_to_the_core_by_sys_name():
    known = {proto.key for proto in PROTOTYPES} | {"root"}
    for package in BUNDLED:
        made = bundled_package(package)
        assert (made["moot_package"], made["name"], made["version"]) == (
            packages.FORMAT,
            package.key,
            package.version,
        )
        assert made["kinds"] == {kind: {"__obj__": {"sys": kind}} for kind in package.kinds}
        for entry in made["objects"]:
            assert entry["fertile"] is True and entry["gallery"] is True
            assert entry["parent"]["sys"] in known  # Parent must be in core or earlier in this package.
            known.add(entry["sys"])
        # Aside from sys keys, version, and kinds, each bundled package conforms to standard package format.
        plain = {k: v for k, v in made.items() if k not in ("version", "kinds")}
        plain["objects"] = [{k: v for k, v in e.items() if k != "sys"} for e in made["objects"]]
        assert packages.check_package(plain) == plain["objects"]
        assert bundled_package(package) == made and bundled_package(package) is not made


def test_the_record_of_what_each_package_shipped_is_up_to_date():
    for package in BUNDLED:
        now = core_fingerprint(bundled_package(package))
        assert max(package.versions) == package.version and package.versions[package.version] == now, (
            f"The {package.key} package has changed: add one to VERSION in moot/bundled/{package.key}.py, "
            f"record {now!r} for it in VERSIONS, and append there to SHIPPED the fingerprint of each verb "
            "that changed, as the next assertion lists them."
        )
        made = bundled_package(package)
        verbs = {f"{e['sys']}:{v['name']}": fingerprint(v) for e in made["objects"] for v in e["verbs"]}
        stale = {key: fp for key, fp in verbs.items() if package.shipped.get(key, ())[-1:] != (fp,)}
        assert not stale, (
            f"Append to SHIPPED in moot/bundled/{package.key}.py, keeping what is there: {stale}"
        )
        # SHIPPED tracks only current verbs and retired verbs; retired names cannot still exist on prototypes.
        retired = {f"{key}:{name}" for key, names in package.retired.items() for name in names}
        assert set(package.shipped) == set(verbs) | (set(package.shipped) & retired)
        props = {f"{e['sys']}:{p['name']}" for e in made["objects"] for p in e["props"]}
        assert not retired & (set(verbs) | props)
        assert set(package.retired) <= {proto.key for proto in package.prototypes}


def test_each_packages_record_starts_at_its_baseline_version_and_matches_current_verbs():
    for package in BUNDLED:
        made = bundled_package(package)
        assert list(package.versions) == [package.version], package.key
        assert package.versions[package.version] == core_fingerprint(made), package.key
        for entry in made["objects"]:
            for verb in entry["verbs"]:
                key = f"{entry['sys']}:{verb['name']}"
                assert package.shipped[key] == (fingerprint(verb),), (package.key, key)
        assert package.retired == {}, package.key


def test_meta_packages_survives_a_store_reload(tmp_path):
    db = new_world()
    with Store(tmp_path / "world.sqlite") as store:
        store.save_db(db)
        loaded = store.load()
        assert loaded.meta["packages"] == db.meta["packages"]
        assert {key: package_version(loaded, key) for key in KEYS} == {p.key: p.version for p in BUNDLED}
        # Package version updates also persist through incremental change-log application.
        db.drain_changes()
        upgrade(db, packages=["containers"], bundled=[chest_version(NEXT)])
        store.apply(db.drain_changes())
        assert store.load().meta["packages"] == db.meta["packages"]
        assert store.load().meta["packages"]["containers"]["version"] == NEXT


# -- Package versioning and upgrades ---------------------------------------------------------------------


@pytest.mark.parametrize("package", [p for p in BUNDLED if len(entries(p)) > 1], ids=lambda p: p.key)
def test_each_package_brings_a_verb_it_shipped_up_to_date_and_keeps_one_someone_changed(package):
    db = new_world()
    [(first, name), (second, other)] = entries(package)[:2]
    a, b = sys_ref(db, first), sys_ref(db, second)
    code = db.objects[a]["verbs"][name]["code"]
    db.set_verb(a, name, code=code + "    # as an earlier version of the package shipped it\n")
    shipped = dict(db.objects[a]["verbs"][name])
    db.set_verb_code(b, other, f"def {other}(*args):\n    pass\n", author=WIZARD)  # Custom edit.
    mine = dict(db.objects[b]["verbs"][other])
    label = f"the {package.key} package"
    kept = [
        {"change": "kept", "what": "verb", "object": a, "name": name},
        {"change": "kept", "what": "verb", "object": b, "name": other},
    ]
    # Unrecognized verb fingerprints are treated as local edits and kept.
    [found] = upgrade(db, packages=[package.key], bundled=[package]).packages
    assert found.installed and found.kept == kept and found.updated == []
    assert db.objects[a]["verbs"][name] == shipped and db.objects[b]["verbs"][other] == mine
    # Once the earlier fingerprint is in SHIPPED, upgrade updates that verb while keeping custom edits.
    key = f"{first}:{name}"
    known = dataclasses.replace(
        package, shipped={**package.shipped, key: (fingerprint(shipped), *package.shipped[key])}
    )
    [found] = upgrade(db, packages=[package.key], bundled=[known]).packages
    assert found.updated == [{"change": "updated", "what": "verb", "object": a, "name": name}]
    assert found.kept == kept[1:] and found.added == []
    assert db.objects[a]["verbs"][name]["code"] == code and db.objects[b]["verbs"][other] == mine
    assert found.lines(db) == [
        f"brought the verb {name} on #{a} ({db.name(a)}) up to date",
        f"kept the verb {other} on #{b} ({db.name(b)}) as it is, since someone has changed it from {label}'s",
    ]


@pytest.mark.parametrize("package", BUNDLED, ids=lambda p: p.key)
def test_each_package_keeps_its_first_verb_as_someone_changed_it_and_brings_it_up_to_date_once_known(package):
    # Single-verb version of the keep/update test so one-verb packages (e.g. details) are covered too.
    db = new_world()
    (key, name), *_ = entries(package)
    a = sys_ref(db, key)
    code = db.objects[a]["verbs"][name]["code"]
    db.set_verb_code(a, name, f"def {name}(*args):\n    pass\n", author=WIZARD)  # Custom edit.
    mine = dict(db.objects[a]["verbs"][name])
    kept = {"change": "kept", "what": "verb", "object": a, "name": name}
    [found] = upgrade(db, packages=[package.key], bundled=[package]).packages
    assert found.installed and found.updated == [] and kept in found.kept
    assert db.objects[a]["verbs"][name] == mine
    assert (
        f"kept the verb {name} on #{a} ({db.name(a)}) as it is, since someone has changed it from the "
        f"{package.key} package's"
    ) in found.lines(db)
    # A verb matching a known historical fingerprint in SHIPPED is updated cleanly.
    db.set_verb(a, name, code=code + "    # as an earlier version of the package shipped it\n")
    shipped = dict(db.objects[a]["verbs"][name])
    sig = f"{key}:{name}"
    known = dataclasses.replace(
        package, shipped={**package.shipped, sig: (fingerprint(shipped), *package.shipped[sig])}
    )
    [found] = upgrade(db, packages=[package.key], bundled=[known]).packages
    assert found.updated == [{"change": "updated", "what": "verb", "object": a, "name": name}]
    assert kept not in found.kept and found.added == []
    assert db.objects[a]["verbs"][name]["code"] == code
    assert found.lines(db)[0] == f"brought the verb {name} on #{a} ({db.name(a)}) up to date"


# Synthetic next version of the containers package: updated put verb plus a new chest prototype.
NEW_PUT = dataclasses.replace(
    containers.PUT,
    code=containers.PUT.code.replace("def put(", "# put, as version 2 has it\ndef put(", 1),
)


def chest_version(version: int):
    """Build a synthetic newer ``containers`` package with an updated ``put`` verb and a ``chest`` kind."""
    old = containers.PACKAGE
    container = dataclasses.replace(
        containers.CONTAINER,
        verbs=tuple(NEW_PUT if v.name == "put" else v for v in containers.CONTAINER.verbs),
    )
    chest = Prototype("chest", "generic chest", "A heavy chest.", parent="container", gallery=True)
    put = bundled_package(dataclasses.replace(old, prototypes=(container,)))["objects"][0]["verbs"][0]
    return dataclasses.replace(
        old,
        version=version,
        prototypes=(container, chest),
        kinds=("container", "chest"),
        shipped={**old.shipped, "container:put": (*old.shipped["container:put"], fingerprint(put))},
    )


def test_a_newer_version_of_a_package_is_offered_and_installed_only_when_asked():
    db = new_world()
    later = [chest_version(NEXT), *BUNDLED[1:]]
    box = sys_ref(db, "container")
    before = db.objects[box]["verbs"]["put"]["code"]
    db.drain_changes()
    report = upgrade(db, bundled=later)
    assert report.nothing_to_do and report.packages == [PackageReport("containers", NOW, NEXT)]
    assert report.offered == report.packages and report.to_json()["packages"] == [
        {
            "name": "containers",
            "from_version": NOW,
            "to_version": NEXT,
            "installed": False,
            "added": [],
            "updated": [],
            "kept": [],
            "removed": [],
        }
    ]
    assert db.drain_changes() == []  # Offered only; nothing mutated without --packages.
    assert db.objects[box]["verbs"]["put"]["code"] == before and package_version(db, "containers") == NOW
    report = upgrade(db, packages=["containers"], bundled=later)
    [found] = report.packages
    chest = sys_ref(db, "chest")
    assert (found.name, found.from_version, found.to_version, found.installed) == (
        "containers",
        NOW,
        NEXT,
        True,
    )
    assert report.offered == [] and not found.nothing_to_do
    assert found.lines(db) == [
        f"made #{chest} (generic chest), the containers package's chest",
        f"brought the verb put on #{box} (generic container) up to date",
        "added sys.chest",
        "added 'chest' to kinds on sys",
    ]
    assert db.objects[box]["verbs"]["put"]["code"] == NEW_PUT.code
    assert db.obj(chest)["parent"] == box and db.is_fertile(chest)
    assert list(db.get_value(SYS, "kinds")) == [*KINDS, "chest"]
    assert db.meta["packages"]["containers"] == {"version": NEXT, "objects": [box, chest]}
    assert upgrade(db, bundled=later).packages == []  # Already up to date.
    [again] = upgrade(db, packages=["all"], bundled=later).packages[:1]
    assert again.nothing_to_do and again.steps == []


def test_an_upgrade_refuses_a_package_it_has_not_or_one_the_world_has_newer_before_changing_anything():
    db = new_world()
    with db.writing_core():  # Unlock core to introduce a pending core upgrade step.
        db.remove_prop(SYS, "root")  # Core upgrade would re-add this if validation did not run first.
    db.drain_changes()
    keys = ", ".join(KEYS)
    with pytest.raises(
        ValueError, match=f"^there is no bundled package called lamps: the bundled packages are {keys}$"
    ):
        upgrade(db, packages=["containers", "lamps"])
    install_package(db, bundled_package(chest_version(NEXT)))  # Simulate a newer package version in DB.
    db.drain_changes()
    said = f"this world's containers package is version {NEXT}, newer than this Moot's, {NOW}"
    for asked in (["containers"], ["all"]):
        with pytest.raises(ValueError, match=f"^{re.escape(said)}$"):
            upgrade(db, packages=asked)
    assert db.drain_changes() == []
    report = upgrade(db)  # Unrequested newer package is ignored without error.
    assert report.packages == [] and package_version(db, "containers") == NEXT


def test_a_world_with_no_record_of_its_packages_is_offered_each_and_records_it_once_installed():
    db = new_world()
    del db.meta["packages"]  # Simulate a world missing package metadata.
    report = upgrade(db)
    assert [(p.name, p.from_version, p.offered) for p in report.packages] == [
        (key, None, True) for key in KEYS
    ]
    report = upgrade(db, packages="all")
    assert all(p.installed and p.steps == [] for p in report.packages)  # All objects already exist.
    assert db.meta["packages"] == new_world().meta["packages"]


# -- python -m moot upgrade --packages -------------------------------------------------------------------


def test_upgrade_says_which_packages_are_newer_and_installs_those_named(tmp_path, capsys, monkeypatch):
    path = tmp_path / "world.sqlite"
    assert cli.main(["init", "--db", str(path), "--wizard", "Merlin", "--password", "a long password"]) == 0
    capsys.readouterr()
    monkeypatch.setattr("moot.core.upgrade.BUNDLED", (chest_version(NEXT), *BUNDLED[1:]))
    up_to_date = f"The core of {path} is up to date, at version {CORE_VERSION}: nothing to do."
    assert cli.main(["upgrade", "--db", str(path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        up_to_date,
        "Bundled packages newer than the world's, left as they are:",
        f"  containers, version {NEXT}: the world has version {NOW}",
        f"Install one with python -m moot upgrade --db {path} --packages NAME, or every one with "
        "--packages all.",
    ]
    with Store(path) as store:
        box = sys_ref(store.load(), "container")
    assert cli.main(["upgrade", "--db", str(path), "--packages", "containers", "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        up_to_date,
        f"Would bring the containers package of {path} from version {NOW} to {NEXT}:",
        "  made #21 (generic chest), the containers package's chest",
        f"  brought the verb put on #{box} (generic container) up to date",
        "  added sys.chest",
        "  added 'chest' to kinds on sys",
    ]
    with Store(path) as store:
        assert package_version(store.load(), "containers") == NOW  # Dry run leaves DB unchanged.
    assert cli.main(["upgrade", "--db", str(path), "--packages", "all"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [up_to_date, f"Brought the containers package of {path} from version {NOW} to {NEXT}:"]
    assert out[6:] == [
        f"The {p.key} package of {path} is up to date, at version {p.version}: nothing to do."
        for p in BUNDLED[1:]
    ]
    with Store(path) as store:
        assert package_version(store.load(), "containers") == NEXT
    assert cli.main(["upgrade", "--db", str(path), "--packages", "lamps"]) == 1
    assert capsys.readouterr().err == (
        "python -m moot upgrade: there is no bundled package called lamps: the bundled packages are "
        f"{', '.join(KEYS)}\n"
    )


# -- Importing packages that depend on bundled prototypes -------------------------------------------------


def test_importing_a_package_made_from_a_bundled_prototype_the_world_lacks_names_the_package_to_install(
    tmp_path, capsys
):
    db = new_world(bundled=())  # Core-only world.
    lamp = {
        "moot_package": 2,
        "name": "a lamp box",
        "objects": [{"ref": "p:1", "name": "a lamp box", "parent": {"sys": "container"}, "fertile": False,
                     "props": [], "verbs": []}],
    }  # fmt: skip
    said = (
        "p:1's parent is sys.container, which this world lacks. It is in the containers package. A wizard "
        "installs it with python -m moot upgrade --packages containers."
    )
    with pytest.raises(InvalidValue, match=f"^{re.escape(said)}$"):
        packages.import_package(db, lamp, owner=WIZARD, providers=PROVIDERS)
    with pytest.raises(InvalidValue, match="which this world has not: its core may want upgrading"):
        packages.import_package(db, lamp, owner=WIZARD)  # Without providers map, generic error applies.
    unknown = {**lamp, "objects": [{**lamp["objects"][0], "parent": {"sys": "lamp"}}]}
    with pytest.raises(InvalidValue, match="is sys.lamp, which this world has not"):
        packages.import_package(db, unknown, owner=WIZARD, providers=PROVIDERS)  # Unknown sys key.
    # CLI import reports the missing bundled package and succeeds once that package is installed.
    path, file = tmp_path / "world.sqlite", tmp_path / "lamp.json"
    file.write_text(packages.dumps(lamp))
    with Store(path) as store:
        store.save_db(db)
    argv = ["import", "--db", str(path), "--file", str(file), "--owner", str(WIZARD)]
    assert cli.main(argv) == 1
    assert capsys.readouterr().err == f"python -m moot import: {said}\n"
    assert cli.main(["upgrade", "--db", str(path), "--packages", "containers"]) == 0
    assert f"Installed the containers package of {path}, at version {NOW}:" in capsys.readouterr().out
    assert cli.main(argv) == 0


# -- Containers reject players ----------------------------------------------------------------------------


def test_a_container_refuses_a_player_by_move_put_or_at_move_and_still_takes_things(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    start = game.sys("start_room")
    assert game.do("Alice", "@create container called a wooden box") == ("done", None)
    assert game.do("Alice", "@create a gold coin") == ("done", None)
    box, coin = game.named("a wooden box"), game.named("a gold coin")
    assert game.do("Alice", "drop box") == ("done", None)
    assert game.do("Alice", "open box") == ("done", None)
    game.heard()
    # put rejects players.
    assert game.do("Alice", "put Bob in box") == ("failed", "You can't put Bob in anything.")
    # Direct move() by a player's own verb is also rejected by the container's before_move hook.
    game.builder_verb(bob, "def hop(box):\n    move(this, box)\n", owner="Bob")
    assert game.server.command(bob, bob, "hop", [objref(box)]) == (
        "failed",
        "You can't get into a wooden box.",
    )
    # Even wizard @move is rejected whether the container is open or closed.
    game.players["Wizard"] = WIZARD
    for state in ("open", "closed"):
        game.db.set_value(box, "opened", state == "open")
        assert game.do("Wizard", f"@move #{bob} to #{box}") == (
            "failed",
            "You can't put Bob in a wooden box.",
        )
    assert game.where(bob) == start and game.db.get_value(box, "contents") == []
    # The container's owner cannot enter it either.
    game.builder_verb(alice, "def hop(box):\n    move(this, box)\n", owner="Alice")
    game.db.set_value(box, "opened", True)
    assert game.server.command(alice, alice, "hop", [objref(box)]) == (
        "failed",
        "You can't get into a wooden box.",
    )
    assert game.do("Wizard", f"@move #{alice} to #{box}") == (
        "failed",
        "You can't put Alice in a wooden box.",
    )
    # Normal things can still be placed inside via put, move(), and @move.
    assert game.do("Alice", "put coin in box") == ("done", None)
    assert game.where(coin) == box
    assert game.do("Alice", "get coin from box") == ("done", None)
    game.builder_verb(coin, "def hide(box):\n    move(this, box)\n", owner="Alice")
    assert game.server.command(alice, coin, "hide", [objref(box)]) == ("done", None)
    assert game.where(coin) == box
    assert game.do("Alice", "get coin from box") == ("done", None)
    assert game.do("Alice", f"@move coin to #{box}") == ("done", None)
    assert game.where(coin) == box and game.where(alice) == start


def test_the_containers_4_put_says_who_has_a_thing_a_person_here_carries(game):
    # Possessives and object IDs for an item held by someone in the room report who holds it.
    assert game.do("Bob", "@create a red hat") == ("done", None)
    assert game.do("Alice", "@create container called a wooden box") == ("done", None)
    for line in ("drop box", "open box", "@create a gold coin"):
        assert game.do("Alice", line) == ("done", None), line
    hat, box = game.named("a red hat"), game.named("a wooden box")
    game.heard()
    for line in ("put Bob's hat in box", "put Bob's red hat into box", f"put #{hat} in box"):
        assert game.do("Alice", line) == ("failed", "Bob has a red hat."), line
    assert game.where(hat) == game.players["Bob"]
    # In a list command, refusals appear after the items that succeeded.
    game.heard()
    assert game.do("Alice", "put coin and Bob's hat in box") == ("done", None)
    assert game.heard()["Alice"] == ["You put a gold coin in a wooden box.", "Bob has a red hat."]
    # Items held by someone in another room produce the standard not-found message.
    for line in ("@dig east to The Shed", "east"):
        assert game.do("Bob", line) == ("done", None), line
    assert game.do("Alice", f"put #{hat} in box") == ("failed", f'I see no "#{hat}" here.')
    assert game.where(hat) == game.players["Bob"] and game.where(box) == game.sys("start_room")


# -- Container locking, transparency, and status messaging ------------------------------------------------


def done(game: Game, who: str, *lines: str) -> None:
    for line in lines:
        assert game.do(who, line) == ("done", None), (who, line)


def glass_case(game: Game) -> tuple[int, int]:
    """Create Alice's open glass case in the room, locked with a silver key held by Bob."""
    done(game, "Alice", "@create container called a glass case", "@create a small silver key", "drop case")
    done(game, "Alice", "open case", "@lock case with silver key", "give silver key to Bob")
    game.heard()
    return game.named("a glass case"), game.named("a small silver key")


def test_the_containers_6_put_all_leaves_out_its_key_and_a_key_named_goes_in(game):
    # "put all" excludes the container's own key so players don't accidentally lock the key inside.
    alice, bob = game.players["Alice"], game.players["Bob"]
    case, key = glass_case(game)
    done(game, "Bob", "@create a gold medal", "@create a red ball")
    medal, ball = game.named("a gold medal"), game.named("a red ball")
    game.heard()
    done(game, "Bob", "put all but the medal in the case")
    assert game.heard()["Bob"] == ["You put a red ball in a glass case."]  # Key excluded silently.
    assert (game.where(key), game.where(ball), game.where(medal)) == (bob, case, bob)
    # When only the key remains, explain why nothing was moved and how to put it in explicitly.
    only = "You have nothing to put in a glass case but its key. Name it to put it in."
    assert game.do("Bob", "put all but medal in case") == ("failed", only)
    done(game, "Bob", "put medal in case")
    assert game.do("Bob", "put all in case") == ("failed", only)
    assert game.do("Bob", "put all but key in case") == ("failed", "You have nothing to put in a glass case.")
    # A container holding the key is also excluded so the key cannot be locked inside indirectly.
    done(game, "Bob", "@create container called a key ring", "open ring", "put silver key in ring")
    ring = game.named("a key ring")
    assert game.do("Bob", "put all in case") == ("failed", only)
    assert game.where(ring) == bob and game.where(key) == ring
    done(game, "Bob", "take silver key from ring")
    # Multiple keys are all excluded and referred to in the plural.
    done(game, "Alice", "@create a brass key", "give brass key to Bob")
    brass = game.named("a brass key")
    game.db.set_value(case, "key", [objref(key), objref(brass)])
    done(game, "Bob", "put ring in case")
    assert game.do("Bob", "put all in case") == (
        "failed",
        "You have nothing to put in a glass case but its keys. Name one to put it in.",
    )
    # Naming a key explicitly puts it in; non-owners then cannot take it back out.
    game.heard()
    done(game, "Bob", "put silver key in case", "put brass key in case")
    assert game.heard()["Bob"] == [
        "You put a small silver key in a glass case.",
        "You put a brass key in a glass case.",
    ]
    assert game.do("Bob", "take silver key from case") == ("failed", "A glass case is locked.")
    done(game, "Alice", "take silver key from case", "take brass key from case")
    # Builders can still place a key inside via @move or move().
    done(game, "Alice", f"@move silver key to #{case}")
    game.builder_verb(alice, f"def stow():\n    move(Obj({brass}), Obj({case}))\n", "Alice")
    assert game.server.command(alice, alice, "stow") == ("done", None)
    assert (game.where(key), game.where(brass), game.where(medal)) == (case, case, case)


def test_the_containers_6_close_needs_the_key_of_a_locked_container_as_open_does(game):
    # Closing a locked container checks the lock just like opening it, so non-owners cannot close an
    # open locked container and lock everyone else out.
    bob = game.players["Bob"]
    done(
        game,
        "Alice",
        "@create container called an oak desk",
        "drop desk",
        "open desk",
        "@lock desk with here",
    )
    desk = game.named("an oak desk")
    assert game.do("Bob", "close desk") == ("failed", "An oak desk is locked.")
    assert game.db.get_value(desk, "opened") is True
    game.db.set_value(desk, "open_failed_msg", "The desk is bolted open.")  # Reuses open_failed_msg.
    assert game.do("Bob", "close desk") == ("failed", "The desk is bolted open.")
    done(game, "Alice", "close desk", "open desk")  # Owner bypasses the lock.
    # Lock check runs before the "already closed" check; carrying the key permits both open and close.
    case, key = glass_case(game)
    done(game, "Bob", "give silver key to Alice")
    assert game.do("Bob", "close case") == ("failed", "A glass case is locked.")
    assert game.db.get_value(case, "opened") is True
    done(game, "Alice", "close case")
    assert game.do("Bob", "close case") == ("failed", "A glass case is locked.")
    assert game.do("Bob", "open case") == ("failed", "A glass case is locked.")
    done(game, "Alice", "give silver key to Bob")
    assert game.do("Bob", "close case") == ("failed", "A glass case is already closed.")
    done(game, "Bob", "open case")
    assert game.do("Bob", "open case") == ("failed", "A glass case is already open.")
    game.heard()
    done(game, "Bob", "close case")
    assert game.heard() == {"Bob": ["You close a glass case."], "Alice": ["Bob closes a glass case."]}
    assert game.db.get_value(case, "opened") is False and game.where(key) == bob


def test_the_containers_6_transparent_container_shows_what_it_holds_while_it_is_closed(game):
    # Transparent containers keep shows_contents=True across open/close cycles and on creation via set_up.
    db, alice = game.db, game.players["Alice"]
    proto = game.sys("container")
    assert editing.declarations(db, proto)["transparent"] == {
        "type": "bool",
        "description": "Whether people can see what is in it while it is closed, such as a glass case.",
        "default": False,
    }
    names = [d["name"] for d in editing.declared_list(db, proto)]
    assert names[names.index("opened") + 1] == "transparent"  # Appears directly after opened in forms.
    case, _ = glass_case(game)
    done(game, "Alice", "@unlock case", "@create a gold medal", "put medal in case")
    editing.write_prop(db, alice, case, "transparent", True)  # Set via property form.
    for _ in range(2):  # Survives repeated open/close cycles.
        done(game, "Alice", "close case")
        assert (db.get_value(case, "opened"), db.get_value(case, "shows_contents")) == (False, True)
        game.heard()
        done(game, "Bob", "look case", "look medal in case")
        assert game.heard()["Bob"][2:4] == ["It contains a gold medal.", "It is closed."]
        assert game.do("Bob", "take medal in case") == ("failed", "A glass case is closed.")
        done(game, "Alice", "open case")
        assert db.get_value(case, "shows_contents") is True
    # When opaque and closed, contents are hidden and unaddressable.
    editing.write_prop(db, alice, case, "transparent", False)
    done(game, "Alice", "close case")
    assert db.get_value(case, "shows_contents") is False
    assert game.do("Bob", "look medal in case") == ("failed", 'I see no "medal in case" here.')
    # On creation, set_up enables shows_contents iff opened or transparent is true.
    for props, shows in (({"transparent": True}, True), ({"opened": True}, True), ({}, False)):
        made = game.server.make_object(alice, proto, "a display box", props, "inventory")
        assert (db.get_value(made, "opened"), db.get_value(made, "shows_contents")) == (
            props.get("opened", False),
            shows,
        )


def lines_of(game: Game, who: str, line: str) -> list[str]:
    """Run ``line`` as ``who`` and return look output lines after the object's name and description."""
    game.heard()
    assert game.do(who, line) == ("done", None), line
    return game.heard()[game.db.name(game.players[who])][2:]


def test_the_containers_6_status_lines_agree_with_one_another_and_with_open_close_and_put(game):
    # Verify look status lines across every (opened, shows_contents, non-empty, locked) combination, and
    # ensure open/close/put/unlock report the container as locked whenever the caller lacks its key.
    db = game.db
    done(
        game,
        "Alice",
        "@create container called a tin box",
        "drop box",
        "@create a grey rock",
        "@create a key",
    )
    box, rock, key = game.named("a tin box"), game.named("a grey rock"), game.named("a key")
    done(game, "Bob", "@create a pebble")
    reach = "It is locked. Whoever carries its key can reach in."
    shut = "It is closed and locked. Whoever carries its key can open it."
    expected = {
        # (opened, shows_contents, has_item, locked_for_bob) -> expected look status lines
        (True, True, True, False): ["It contains a grey rock."],
        (True, True, True, True): ["It contains a grey rock.", reach],
        (True, True, False, False): ["It is empty."],
        (True, True, False, True): ["It is empty.", reach],
        (True, False, None, False): ["It is open."],  # Owner hid contents.
        (True, False, None, True): [reach],
        (False, True, True, False): ["It contains a grey rock.", "It is closed."],  # Transparent.
        (False, True, True, True): ["It contains a grey rock.", shut],
        (False, True, False, False): ["It is empty.", "It is closed."],
        (False, True, False, True): ["It is empty.", shut],
        (False, False, None, False): ["It is closed."],
        (False, False, None, True): [shut],
    }
    for (opened, shows, holds, locked), said in expected.items():
        state = (opened, shows, holds, locked)
        db.set_value(box, "opened", opened)
        db.set_value(box, "shows_contents", shows)
        editing.relocate(db, rock, box if holds else game.players["Alice"])
        db.set_value(box, "key", objref(key) if locked else None)
        assert lines_of(game, "Bob", "look box") == said, state
        if locked:  # Lock check takes priority over open/closed state.
            for line in ("open box", "close box", "put pebble in box", "unlock box"):
                assert game.do("Bob", line)[1].startswith("A tin box is locked."), (state, line)
        elif opened:
            assert game.do("Bob", "open box") == ("failed", "A tin box is already open."), state
        else:
            assert game.do("Bob", "close box") == ("failed", "A tin box is already closed."), state
            assert game.do("Bob", "put pebble in box") == ("failed", "A tin box is closed."), state


def test_the_containers_6_unlock_and_lock_say_how_its_key_works_and_change_nothing(game):
    # Containers do not have a separate unlocked state (carrying the key suffices), so unlock/lock
    # commands explain how the key works without mutating state.
    db, bob = game.db, game.players["Bob"]
    case, key = glass_case(game)
    done(game, "Bob", "give silver key to Alice", "@create a red ball")
    done(game, "Alice", "close case", "drop silver key")
    before = {name: db.get_value(case, name) for name in ("opened", "key", "shows_contents")}
    for line, said in [
        ("unlock case", "A glass case is locked. Whoever carries its key can open it."),
        ("unlock the case with the silver key", "You are not holding a small silver key."),
        ("unlock case with ball", "A red ball does not fit a glass case."),
        ("lock the case with the red ball", "A red ball does not fit a glass case."),
        ("lock case", "A glass case is already locked. Whoever carries its key can open it."),
    ]:
        assert game.do("Bob", line) == ("failed", said), line
    # Custom open_failed_msg is prefixed before the key explanation.
    db.set_value(case, "open_failed_msg", "{This} is locked. A silver keyhole glints in its door.")
    assert game.do("Bob", "unlock case") == (
        "failed",
        "A glass case is locked. A silver keyhole glints in its door. Whoever carries its key can open it.",
    )
    # Carrying the key (directly or inside a carried container) explains no unlocking is needed.
    done(game, "Bob", "take silver key")
    for line, said in [
        (
            "unlock case with silver key",
            "A glass case needs no unlocking. Whoever carries its key can open it.",
        ),
        ("unlock the case", "A glass case needs no unlocking. Whoever carries its key can open it."),
        ("lock case with key", "A glass case is already locked. Whoever carries its key can open it."),
    ]:
        assert game.do("Bob", line) == ("failed", said), line
    done(game, "Bob", "@create container called a pouch", "open pouch", "put silver key in pouch")
    assert game.do("Bob", "unlock case with silver key in pouch") == (
        "failed",
        "A glass case needs no unlocking. Whoever carries its key can open it.",
    )
    assert {name: db.get_value(case, name) for name in before} == before  # State unchanged.
    done(game, "Bob", "open case")
    assert game.do("Bob", "unlock case") == (
        "failed",
        "A glass case needs no unlocking. Whoever carries its key can reach in.",
    )
    # @commands confirms the container's unlock command matches with a nested key reference.
    ran = game.do("Bob", "@commands unlock case with silver key in pouch")[1]
    assert ran[-1] == f"Result: runs #{game.sys('container')}.unlock on a glass case (#{case})"
    # Unlocked containers report that they have no key and point owners to @lock.
    done(game, "Alice", "@create container called a wooden box", "drop box")
    assert game.do("Bob", "unlock box") == ("failed", "A wooden box is not locked.")
    assert game.do("Bob", "lock box") == (
        "failed",
        "A wooden box has no key. Its owner can give it one with @lock.",
    )
    assert game.where(key) == game.named("a pouch") and game.where(game.named("a pouch")) == bob


# -- Retiring verbs and properties during package upgrades ------------------------------------------------

NEXT_DOORS = doors.VERSION + 1


def doors_retiring(version: int):
    """Build a synthetic newer ``doors`` package that retires ``lock`` and ``locked_msg``."""
    door = dataclasses.replace(
        doors.LOCKED_DOOR,
        props={k: v for k, v in doors.LOCKED_DOOR.props.items() if k != "locked_msg"},
        verbs=tuple(v for v in doors.LOCKED_DOOR.verbs if v.name != "lock"),
        declarations={k: v for k, v in doors.LOCKED_DOOR.declarations.items() if k != "locked_msg"},
    )
    retired = {"locked_door": ("lock", "locked_msg")}
    return dataclasses.replace(doors.PACKAGE, version=version, prototypes=(door,), retired=retired)


def test_an_upgrade_takes_away_what_a_package_retires_and_keeps_a_verb_somebody_changed():
    # Unmodified retired verbs and retired properties (plus instance values and declarations) are removed.
    later = [*BUNDLED[:2], doors_retiring(NEXT_DOORS), *BUNDLED[3:]]
    db = new_world()
    proto = sys_ref(db, "locked_door")
    door = db.create(proto, owner=WIZARD)
    db.set_value(door, "locked_msg", "The hatch is shut.")
    [found] = [p for p in upgrade(db, packages=["doors"], bundled=later).packages if p.name == "doors"]
    assert (found.from_version, found.to_version, found.kept, found.updated) == (
        doors.VERSION,
        NEXT_DOORS,
        [],
        [],
    )
    removed = {"change": "removed", "object": proto}
    assert found.to_json()["removed"] == [
        {**removed, "what": "verb", "name": "lock"},
        {**removed, "what": "property", "name": "locked_msg", "values": [door]},
        {**removed, "what": "key", "name": "declarations", "key": "locked_msg"},
    ]
    where = f"#{proto} (generic locked door)"
    assert found.lines(db) == [
        f"removed the verb lock from {where}, since the doors package has it no more",
        f"removed the property locked_msg from {where} and its value from 1 object made from it, since the "
        "doors package has it no more",
        f"removed 'locked_msg' from declarations on {where}",
    ]
    assert "lock" not in db.objects[proto]["verbs"] and "locked_msg" not in db.objects[door]["props"]
    assert "locked_msg" not in editing.declarations(db, proto)
    [again] = [p for p in upgrade(db, packages=["doors"], bundled=later).packages if p.name == "doors"]
    assert again.nothing_to_do and again.steps == []
    # Locally edited retired verbs are preserved, while retired properties are still removed.
    db = new_world()
    proto = sys_ref(db, "locked_door")
    db.set_verb_code(proto, "lock", "def lock():\n    pass\n", author=WIZARD)
    mine = dict(db.objects[proto]["verbs"]["lock"])
    [found] = [p for p in upgrade(db, packages=["doors"], bundled=later).packages if p.name == "doors"]
    assert found.kept == [{"change": "kept", "what": "verb", "object": proto, "name": "lock"}]
    assert [step["what"] for step in found.removed] == ["property", "key"]
    assert db.objects[proto]["verbs"]["lock"] == mine and "locked_msg" not in db.objects[proto]["props"]


def test_no_code_outside_the_doors_package_names_a_property_of_the_locked_door():
    # Locked-door-only properties must not be referenced outside moot/bundled/doors.py so the package
    # remains free to evolve or retire them independently.
    core = set(root.PROPS).union(*(proto.props for proto in PROTOTYPES))
    own = {name for name in doors.LOCKED_DOOR.props if name not in core}
    assert own == {"locked_msg"}
    repo = REPO_ROOT
    allowed = {repo / "moot" / "bundled" / "doors.py"}
    files = [*repo.glob("moot/**/*.py"), *repo.glob("web/src/**/*.ts"), *repo.glob("web/src/**/*.tsx")]
    word = re.compile(rf"\b(?:{'|'.join(sorted(own))})\b")
    naming = [f.relative_to(repo) for f in files if f not in allowed and word.search(f.read_text("utf-8"))]
    assert len(files) > 100 and naming == []


# -- Detailed rooms (looking at named room details) -------------------------------------------------------


def detailed(game: Game, who: str, name: str) -> int:
    """Dig a room north of the starting room as ``who``, enter it, reparent to detailed_room, return ID."""
    assert game.do(who, f"@dig north to {name}") == ("done", None)
    assert game.do(who, "north") == ("done", None)
    assert game.do(who, f"@chparent here to #{game.sys('detailed_room')}") == ("done", None)
    game.heard()
    return game.named(name)


def test_a_detailed_rooms_details_are_what_look_shows_of_words_that_name_nothing_here(game):
    # Room details match case-insensitively with optional leading articles; real objects take precedence.
    study = detailed(game, "Alice", "The Study")
    look = f"#{game.sys('detailed_room')}.look"
    game.db.set_value(
        study, "details", {"window": "Rain streaks the glass.", "Old  Desk": "Its drawers stick."}
    )
    for line, told in [
        ("look window", "Rain streaks the glass."),
        ("look at the window", "Rain streaks the glass."),
        ("l WINDOW", "Rain streaks the glass."),
        ("look at old desk", "Its drawers stick."),
        ("l an old   desk", "Its drawers stick."),
        # Supports look abbreviations and optional prepositions (at/in/on), matching generic room.
        ("look on the window", "Rain streaks the glass."),
        ("lo in window", "Rain streaks the glass."),
        ("loo at the old desk", "Its drawers stick."),
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard() == {"Alice": [told]}, line
    # Unmatched detail names produce the standard not-found message with leading articles stripped.
    for line, words in [
        ("look sofa", "sofa"),
        ("look at the sofa", "sofa"),
        ("look at windows", "windows"),
        ("look under the window", "under the window"),
    ]:
        assert game.do("Alice", line) == ("failed", f'I see no "{words}" here.'), line
    game.heard()
    # "look at" with no target gives the standard usage hint.
    near = "I don't understand that. Try: l*ook or l*ook [at|in|on] <thing>"
    assert game.do("Alice", "look at") == ("failed", near)
    game.heard()
    assert game.do("Alice", "look at me") == ("done", None)
    assert game.heard()["Alice"][0] == "Alice"
    assert game.do("Alice", "look") == ("done", None)  # Bare look delegates to generic room look.
    assert game.heard()["Alice"][:2] == ["The Study", "A room like any other, with details to look at."]
    # @commands reports that detailed_room.look received the unmatched phrase as a string.
    assert game.do("Alice", "@commands look at the window")[1][1:4] == [
        f"  chosen: {look} 'l*ook [at|in|on] <thing>' on The Study (#{study}): the only command that matches",
        "    with thing='the window'",
        "    The line has the optional word 'at'.",
    ]
    # A real object in the room shadows a detail of the same name; non-look commands ignore details.
    assert game.do("Alice", "@create a stained window") == ("done", None)
    assert game.do("Alice", "drop window") == ("done", None)
    game.heard()
    assert game.do("Alice", "look window") == ("done", None)
    assert game.heard() == {"Alice": ["a stained window", "You see nothing special."]}
    assert game.do("Alice", "take desk") == ("failed", 'I see no "desk" here.')
    assert game.do("Alice", "@examine desk") == ("failed", 'I see no "desk" here.')
    # Details are scoped to the detailed room; generic rooms do not define a details property.
    assert game.do("Alice", "south") == ("done", None)
    assert game.do("Alice", "look at old desk") == ("failed", 'I see no "old desk" here.')
    assert "details" not in game.db.objects[game.sys("room")]["props"]  # Generic room has no details prop.


LOOK_CLOSER = '''
def look(thing: Obj | str = ''):
    """Look closely at something in the room."""
    if isinstance(thing, str) and thing:
        player.tell('You look closely at ' + thing + '.')
        return
    return inherited(thing)
'''


def test_a_detailed_rooms_own_look_shows_words_its_way_and_leaves_a_thing_to_its_look_self(game):
    # A room overriding look() can handle unmatched string targets while delegating real objects to
    # inherited(thing).
    alice = game.players["Alice"]
    study = detailed(game, "Alice", "The Study")
    assert game.server.save_verb(alice, study, "look", LOOK_CLOSER.lstrip()) == []
    for line, told in [("look window", "window"), ("look at the window", "the window"), ("l desk", "desk")]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard() == {"Alice": [f"You look closely at {told}."]}, line
    for line in ("look at me", "look me", "l me"):
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard()["Alice"][:2] == ["Alice", "A person with no description yet."], line
    # @commands confirms "at" is parsed as the optional preposition so "me" resolves to the player.
    look = f"#{study}.look"
    assert game.do("Alice", "@commands look at me") == (
        "done",
        [
            "Commands for 'look at me':",
            f"  chosen: {look} 'l*ook [at|in|on] <thing>' on The Study (#{study}): "
            "the only command that matches",
            f"    with thing=Alice (#{alice})",
            f"    {look} inherits the pattern from #{game.sys('detailed_room')}.look.",
            "    The line has the optional word 'at'.",
            f"  no match: {look} 'l*ook' on The Study (#{study}): the words do not fit the pattern",
            f"Result: runs {look} on The Study (#{study})",
        ],
    )


DECOY = """
def decoy(thing=None):
    player.tell('The decoy catches it.')
"""


def test_a_detailed_room_asks_which_of_two_things_a_name_means_and_takes_no_look_behind_from_a_thing(game):
    # Ambiguous object names still prompt for disambiguation instead of falling through to details, while
    # detailed_room's catch-all <thing: Obj | str> pattern still intercepts "look behind decoy" in that room.
    bob = game.players["Bob"]
    carol = game.join("Carol")
    study = detailed(game, "Alice", "The Study")
    game.db.set_value(study, "details", {"at carol": "A portrait of Carol."})
    for who in ("Bob", "Carol"):
        assert game.do(who, "north") == ("done", None)
    assert game.do("Bob", "@create a decoy") == ("done", None)
    decoy = game.named("a decoy")
    game.db.set_value(decoy, "aliases", ["Carol"])
    game.db.add_verb(decoy, "decoy", DECOY.lstrip(), owner=bob, perms="rx", commands=["look behind <this>"])
    assert game.do("Bob", "drop decoy") == ("done", None)
    game.heard()
    which = f'Which "Carol" do you mean: Carol (#{carol}) or a decoy (#{decoy})?'
    assert game.do("Alice", "look at Carol") == ("failed", which)
    assert game.do("Alice", "look behind decoy") == ("failed", 'I see no "behind decoy" here.')
    # In a generic room, the decoy's "look behind <this>" command wins normally.
    assert game.do("Bob", "take decoy") == ("done", None)
    for who in ("Alice", "Bob"):
        assert game.do(who, "south") == ("done", None)
    assert game.do("Bob", "drop decoy") == ("done", None)
    game.heard()
    assert game.do("Alice", "look behind decoy") == ("done", None)
    assert game.heard() == {"Alice": ["The decoy catches it."]}


def test_a_detailed_room_is_made_from_the_gallery_nowhere_and_offers_its_details_in_its_form(game):
    # Creating from detailed_room starts nowhere, declares details for the form, and updates help look.
    alice = game.players["Alice"]
    proto = game.sys("detailed_room")
    assert game.db.obj(proto)["parent"] == game.sys("room") and game.db.is_fertile(proto)
    assert game.do("Alice", f"@create from #{proto} called The Gallery") == ("done", None)
    gallery = game.named("The Gallery")
    assert game.where(gallery) is None and game.db.obj(gallery)["parent"] == proto
    assert editing.declarations(game.db, gallery)["details"] == {
        "type": "dict",
        "description": "Words someone can look at here, such as window, each with what they see.",
        "default": {},
    }
    editing.write_prop(game.db, alice, gallery, "details", {"easel": "Paint dries on it."})  # Form write.
    game.heard()
    assert game.do("Alice", f"@go #{gallery}") == ("done", None)
    game.heard()
    assert game.do("Alice", "look easel") == ("done", None)
    assert game.heard() == {"Alice": ["Paint dries on it."]}
    assert game.do("Alice", "help look") == ("done", None)
    assert "    - This room shows more of what you name, such as a window." in game.heard()["Alice"]


# -- Core-only world without bundled packages -------------------------------------------------------------


@pytest.fixture
def bare(runtime) -> Game:
    """Create a core-only world with no bundled packages and Alice and Bob in the starting room."""
    db = DB()
    build_world(db, bundled=())
    players = {"Alice": make_player(db, "Alice"), "Bob": make_player(db, "Bob")}
    db.drain_changes()
    return Game(db, Server(db, runtime), players)


def test_the_cores_everyday_commands_work_in_a_world_with_no_bundled_package(bare):
    # Core verbs must not depend on any bundled package being installed.
    game, alice = bare, bare.players["Alice"]
    assert not set(PROVIDERS) & set(game.db.objects[SYS]["props"])
    for who, line in [
        ("Alice", "look"),
        ("Alice", "say hello"),
        ("Bob", "emote waves."),
        ("Alice", "@create a brass lamp"),
        ("Alice", "drop lamp"),
        ("Alice", "take lamp"),
        ("Alice", "give lamp to Bob"),
        ("Bob", "give lamp to Alice"),
        ("Alice", "@lock lamp with me"),
        ("Alice", "@unlock lamp"),
        ("Alice", "@features"),
        ("Alice", "help"),
        ("Alice", "help @lock"),
        ("Alice", "@dig north to The Garden"),
        ("Alice", "north"),
        ("Alice", "@describe here as A quiet garden."),
        ("Alice", "@name lamp as an old lamp"),
        ("Alice", "inventory"),
        ("Alice", "@who"),
        ("Alice", "@examine lamp"),
        ("Alice", "go south"),
        ("Alice", "look"),
    ]:
        assert game.do(who, line) == ("done", None), (who, line)
    heard = game.heard()["Alice"]
    lock = "You lock a brass lamp with Alice (#{}). Only you, wizards and whoever has the key can take it."
    assert lock.format(alice) in heard  # No container prototype, so lock message mentions take only.
    assert "You have no features. @add-feature and a thing adds one." in heard  # No social poses bundled.
    assert game.where(alice) == game.sys("start_room")
    assert game.db.name(game.named("an old lamp")) == "an old lamp"
    assert game.do("Alice", "@create container called a box") == (
        "failed",
        'There is no kind "container". You can create thing.',
    )


def test_the_api_offers_the_cores_commands_and_its_thing_alone_with_no_bundled_package(
    tmp_path, pool, check_pool, monkeypatch
):
    monkeypatch.setattr(cli, "build_world", functools.partial(build_world, bundled=()))  # Init bare core.
    with running(tmp_path / "world.sqlite", pool, check_pool=check_pool) as site:
        assert "packages" not in site.world(lambda server: server.db.meta)
        alice = Browser(site, "Alice")
        reply = alice.get("/api/gallery")
        assert reply.status_code == 200 and [entry["name"] for entry in reply.json()] == ["generic thing"]
        reply = alice.get("/api/commands")
        assert reply.status_code == 200
        patterns = {c["pattern"] for c in reply.json()["commands"]}
        assert {
            "l*ook",
            "l*ook [at|in|on] <thing>",
            "inv*entory",
            "go <direction>",
            "@who",
            "@features",
            "@dig <direction> to <name...>",
        } <= (patterns)
        assert not {"wave", "bow", "hug <person>"} & patterns  # No bundled social poses.
        with alice.connected():
            alice.type("@features")
            assert "You have no features. @add-feature and a thing adds one." in alice.heard()
