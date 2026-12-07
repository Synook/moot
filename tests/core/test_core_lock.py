"""Tests for the core lock protecting core objects from modification unless unlocked or upgraded.

Covers DB operations, wizard verbs and host functions, editing helpers, HTTP API endpoints, multi-object
atomicity, unlocking controls, and unlocked exceptions (start room, nowhere, and creating children).
"""

from __future__ import annotations

import copy
import logging

import pytest
from game import new_game
from website import PASSWORD

from moot import __main__ as cli
from moot.bundled import notes
from moot.core import build_world, make_player
from moot.core.upgrade import upgrade
from moot.core.world import core_package, install
from moot.gateway.admin import ONLY_WIZARDS_CORE
from moot.runtime import objref
from moot.world import DB, Store, editing, packages
from moot.world.errors import CoreLocked, InUse, PermissionDenied

SYS, ROOT, WIZARD = 0, 1, 2
LOCKED = "is part of the locked core. A wizard can unlock the core in the Admin pane."
CORE_KEYS = ("root", "thing", "room", "exit", "player")  # core prototypes always kept in core
UNLOCKED = ("start_room", "nowhere")  # world rooms exempt from the core lock


def sys_ref(db: DB, key: str) -> int:
    return db.get_value(SYS, key)["__obj__"]


def locked(oid: int) -> str:
    """Return the expected core-lock refusal message for ``oid``."""
    return f"#{oid} {LOCKED}"


def core(db: DB) -> dict[int, dict]:
    """Snapshot all core objects so tests can assert none were modified."""
    return {oid: copy.deepcopy(db.objects[oid]) for oid in db.meta["core"]["objects"]}


def put(db: DB, what: int, where: int) -> None:
    """Move ``what`` into ``where`` while temporarily bypassing the core lock."""
    with db.writing_core():
        editing.relocate(db, what, where)


@pytest.fixture
def world() -> tuple[DB, int, int]:
    """Create a core world with Alice holding a described lamp."""
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    lamp = db.create(sys_ref(db, "thing"), owner=alice)
    db.set_value(lamp, "name", "brass lamp")
    db.set_value(lamp, "description", "Dented.")
    editing.relocate(db, lamp, alice)
    db.drain_changes()
    return db, alice, lamp


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.server.set_default_quota(20)
    game.db.drain_changes()
    return game


# -- what is locked -------------------------------------------------------------------------------


def test_a_new_world_locks_what_the_core_installed_but_the_first_room_and_nowhere():
    db = DB()
    build_world(db)
    record = db.meta["core"]
    assert record["locked"] is True and db.core_is_locked
    keys = [e["sys"] for e in core_package()["objects"]]
    objects = sorted(SYS if key == "sys" else sys_ref(db, key) for key in keys if key not in UNLOCKED)
    assert record["objects"] == objects
    for oid in [SYS, *(sys_ref(db, key) for key in CORE_KEYS)]:
        assert db.is_core(oid) and db.core_locked(oid), oid
    # Start room, nowhere, and the wizard player are not locked as core objects.
    for oid in (sys_ref(db, "start_room"), sys_ref(db, "nowhere"), WIZARD):
        assert not db.is_core(oid) and not db.core_locked(oid), oid
    # Objects installed from bundled packages are not locked as core objects.
    bundled = [oid for record in db.meta["packages"].values() for oid in record["objects"]]
    assert bundled and not set(bundled) & set(record["objects"])
    assert not any(db.core_locked(oid) for oid in bundled)


def test_a_wizard_changes_a_bundled_packages_objects_while_the_core_is_locked(game):
    db, container = game.db, game.sys("container")
    assert db.core_is_locked and not db.core_locked(container)
    # Bundled package objects can be edited via editing helpers and wizard verbs.
    editing.write_prop(db, WIZARD, container, "description", "A box, to make boxes from.")
    editing.add_prop(db, WIZARD, container, "capacity", 3)
    editing.set_fertile(db, WIZARD, container, False)
    assert game.server.evaluate(WIZARD, "sys.container.description = 'A chest.'").kind == "done"
    assert game.server.evaluate(WIZARD, "sys.note.aliases = ['paper']").kind == "done"
    assert db.get_value(container, "description") == "A chest." and db.get_value(container, "capacity") == 3
    view = editing.describe(db, WIZARD, container)
    assert view["locked"] is False and {p["name"]: p["writable"] for p in view["props"]}["description"]
    # A bundled object's own verbs are editable; verbs inherited from core remain locked.
    verb = next(iter(db.objects[container]["verbs"]))
    assert editing.verb_view(db, WIZARD, container, verb)["editable"] is True
    assert editing.verb_view(db, WIZARD, container, "tell")["locked"] is True


def test_a_bundled_package_installs_on_a_locked_world_past_the_lock_and_is_not_locked(tmp_path, capsys):
    db = DB()
    build_world(db, bundled=())  # install core without bundled packages
    assert db.core_is_locked and "container" not in db.objects[SYS]["props"]
    record = copy.deepcopy(db.meta["core"])
    # upgrade(packages=...) writes sys.container and sys.kinds even while sys is locked.
    [report] = [p for p in upgrade(db, packages=["containers"]).packages if p.installed]  # others uninstalled
    assert (
        report.name == "containers"
        and sys_ref(db, "container") in db.meta["packages"]["containers"]["objects"]
    )
    assert "container" in db.get_value(SYS, "kinds")
    assert db.meta["core"] == record and not db.core_locked(sys_ref(db, "container"))
    with pytest.raises(CoreLocked):  # sys remains locked afterward
        db.set_value(SYS, "kinds", {})
    # CLI upgrade --packages works the same way on a SQLite world file.
    path = tmp_path / "world.sqlite"
    bare = DB()
    build_world(bare, bundled=())
    with Store(path) as store:
        store.save_db(bare)
    assert cli.main(["upgrade", "--db", str(path), "--packages", "notes"]) == 0
    assert f"Installed the notes package of {path}, at version {notes.VERSION}:" in capsys.readouterr().out
    with Store(path) as store:
        loaded = store.load()
    note = sys_ref(loaded, "note")
    assert loaded.core_is_locked and loaded.meta["core"] == bare.meta["core"]
    assert "note" in loaded.get_value(SYS, "kinds") and not loaded.core_locked(note)
    loaded.set_value(note, "description", "Paper.")  # bundled package objects remain writable


def test_a_world_without_a_core_record_locks_nothing():
    built = DB()
    build_world(built)
    raw = built.to_json()
    raw["meta"].pop("core", None)
    db = DB.from_json(raw)
    assert "core" not in db.meta and not db.core_is_locked
    assert not any(db.core_locked(oid) for oid in db.objects)
    with pytest.raises(ValueError, match="no record of its core"):
        db.set_core_locked(False)


def test_the_record_is_checked_and_the_frozenset_kept_in_step_with_it(world):
    db, alice, lamp = world
    for bad in ({"objects": [1]}, {"objects": [1, "2"], "locked": True}, {"objects": [], "locked": 1}, [1]):
        with pytest.raises(ValueError, match="the core's record"):
            db.set_meta("core", bad)
    db.set_meta("core", {"objects": [lamp], "locked": True})  # core metadata controls which IDs are locked
    assert db.core_locked(lamp) and not db.core_locked(ROOT)
    with pytest.raises(CoreLocked):
        db.set_value(lamp, "name", "a lamp")
    assert DB.from_json(db.to_json()).core_locked(lamp)


# -- DB-level enforcement -------------------------------------------------------------------------


def test_every_method_that_writes_an_object_refuses_one_of_the_locked_core(world):
    db, alice, lamp = world
    thing, room = sys_ref(db, "thing"), sys_ref(db, "room")
    before, version = core(db), db.version
    writes = [
        ("add_prop", lambda: db.add_prop(thing, "weight", 1, owner=WIZARD)),
        ("remove_prop", lambda: db.remove_prop(thing, "description")),
        ("set_prop_perms", lambda: db.set_prop_perms(ROOT, "description", "r")),
        ("set_prop_owner", lambda: db.set_prop_owner(thing, "description", alice)),
        ("set_value", lambda: db.set_value(thing, "description", "Mine.")),
        ("add_verb", lambda: db.add_verb(thing, "zap", "def zap():\n    pass\n", owner=WIZARD)),
        ("set_verb", lambda: db.set_verb(ROOT, "tell", perms="r")),
        (
            "set_verb_code",
            lambda: db.set_verb_code(ROOT, "tell", "def tell(text):\n    pass\n"),
        ),
        ("remove_verb", lambda: db.remove_verb(ROOT, "tell")),
        ("set_parent", lambda: db.set_parent(thing, room)),
        ("set_owner", lambda: db.set_owner(thing, alice)),
        ("set_fertile", lambda: db.set_fertile(thing, False)),
        ("set_wizard", lambda: db.set_wizard(thing, True)),
        ("recycle", lambda: db.recycle(SYS)),  # SYS has no children, so lock triggers first
    ]
    for name, write in writes:
        with pytest.raises(CoreLocked, match=r"^#\d+ is part of the locked core\. "):
            write()
        assert core(db) == before, name
    assert db.version == version and db.drain_changes() == []  # no version bump or change log
    # Child instances can still override values of properties defined on core objects.
    db.set_value(lamp, "description", "Polished.")
    # Creating a child of a core object does not mutate the core object.
    child = db.create(thing, owner=alice)
    assert db.obj(child)["parent"] == thing and core(db) == before


def test_writing_core_writes_past_the_lock_and_nests():
    db = DB()
    build_world(db)
    thing = sys_ref(db, "thing")
    with db.writing_core():
        with db.writing_core():
            db.set_value(thing, "description", "Inner.")
        db.set_value(thing, "description", "Outer.")
    assert db.get_value(thing, "description") == "Outer."
    with pytest.raises(CoreLocked):
        db.set_value(thing, "description", "After.")
    with pytest.raises(RuntimeError), db.writing_core():
        raise RuntimeError("a failure inside")
    with pytest.raises(CoreLocked):  # lock is restored even on exception
        db.set_value(thing, "description", "After.")


# -- wizard verbs and host functions --------------------------------------------------------------


def test_a_wizards_verb_is_refused_by_each_host_function_that_writes_a_core_object(game):
    db, alice = game.db, game.players["Alice"]
    thing, room = game.sys("thing"), game.sys("room")
    # Place a stray object inside generic room as if moved there while unlocked.
    stray = db.create(thing, owner=WIZARD)
    put(db, stray, room)
    # Install a wizard verb on root so it can run with a core object as ``this``.
    with db.writing_core():
        listen = "def listen():\n    subscribe('say')\n"
        db.add_verb(ROOT, "listen", listen, owner=WIZARD, perms="rx")
    before, made = core(db), db.next_id
    for code, oid in [
        ("sys.thing.description = 'Mine.'", thing),
        ("sys.thing.aliases.append('stuff')", thing),  # in-place list mutation writes back
        ("add_property(sys.thing, 'weight', 1, 'rc')", thing),
        ("add_verb(sys.thing, 'zap', 'def zap():\\n    pass\\n', [])", thing),
        ("delete_verb(sys.root, 'tell')", ROOT),
        ("set_verb_perms(sys.root, 'tell', 'r')", ROOT),
        ("chparent(sys.thing, sys.room)", thing),
        (f"chown(sys.thing, Obj({alice}), False)", thing),
        ("set_fertile(sys.thing, False)", thing),
        ("set_wizard(sys.thing, True)", thing),
        ("move(sys.thing, here)", thing),  # moving a core object itself
        (f"move(create(sys.thing), Obj({room}))", room),  # moving into a core object writes contents
        (f"move(Obj({stray}), here)", room),  # moving out of a core object
        (f"create(sys.thing, None, Obj({room}))", room),  # refused before allocating new ID
        (f"recycle(Obj({stray}))", room),  # recycling from inside a core object
    ]:
        outcome = game.server.evaluate(WIZARD, code)
        assert outcome.kind == "error", code
        assert outcome.detail.split("\n")[-1] == f"PermissionError: {locked(oid)}", code
        assert core(db) == before, code
    assert game.server.command(WIZARD, thing, "listen").detail.split("\n")[-1] == (
        f"PermissionError: {locked(thing)}"
    )
    assert core(db) == before
    # Refused operations allocated only the single object created before the failed move().
    assert db.valid(stray) and db.next_id == made + 1
    assert game.server.evaluate(WIZARD, "create(sys.thing)").kind == "done"  # creating a child is allowed


def test_a_core_verb_a_wizard_types_is_refused_and_changes_nothing(game):
    # Core commands write through the same host functions, so the core lock blocks them too.
    game.players["Wizard"] = WIZARD
    db, thing = game.db, game.sys("thing")
    before = core(db)
    game.do("Wizard", f"@describe #{thing} as Mine.")
    assert core(db) == before


def test_a_wizard_is_told_the_core_is_locked_by_each_command_setter_and_put(game):
    # Commands and setters return the core-lock message (rather than "It isn't yours.") when a wizard
    # targets a locked core object.
    game.players["Wizard"] = WIZARD
    db = game.db
    thing, exit_, player = game.sys("thing"), game.sys("exit"), game.sys("player")
    before = core(db)
    for line, oid in [
        (f"@describe #{thing} as Mine.", thing),
        (f"@name #{thing} as stuff", thing),
        (f"@name #{player} as People", player),  # via player.set_name
        (f"@take_msg #{thing} is You grab {{thing}}.", thing),  # via sys.huh and set_message
        (f"@move #{thing} to me", thing),
        (f"@fertile #{ROOT}", ROOT),
        (f"@infertile #{thing}", thing),
        (f"@rmverb #{thing}.take", thing),
        (f"@property #{thing}.weight 1", thing),
        (f"@verb #{thing}.zap", thing),
        (f"@connect #{exit_} to here as up", exit_),
    ]:
        assert game.do("Wizard", line) == ("failed", locked(oid)), line
    # Direct setter calls from a wizard verb also report the core lock.
    for code in [
        "sys.thing.set_name('stuff')",
        "sys.thing.set_description('Mine.')",
        "sys.thing.set_message('take_msg', 'You grab {thing}.')",
    ]:
        outcome = game.server.evaluate(WIZARD, code)
        assert (outcome.kind, outcome.detail) == ("failed", locked(thing)), code
    assert core(db) == before
    # Non-wizards still receive "It isn't yours." on objects they do not own.
    assert game.do("Alice", f"@describe #{thing} as Mine.") == (
        "failed",
        "You can't describe generic thing. It isn't yours.",
    )
    with db.writing_core():
        db.set_core_locked(False)
    assert game.do("Wizard", f"@describe #{thing} as A thing like any other.") == ("done", None)


# -- editing functions (used by the HTTP API) -----------------------------------------------------


def test_each_editing_function_refuses_a_wizard_a_core_object(world):
    db, alice, lamp = world
    thing, room = sys_ref(db, "thing"), sys_ref(db, "room")
    stray = db.create(thing, owner=WIZARD)
    put(db, stray, room)
    db.drain_changes()
    before = core(db)
    source = "def zap():\n    pass\n"
    for name, edit, oid in [
        ("save_verb", lambda: editing.save_verb(db, WIZARD, ROOT, "tell", source), ROOT),
        ("save_verb, new", lambda: editing.save_verb(db, WIZARD, thing, "zap", source), thing),
        ("add_verb", lambda: editing.add_verb(db, WIZARD, thing, "zap", source), thing),
        ("set_verb_perms", lambda: editing.set_verb_perms(db, WIZARD, ROOT, "tell", "r"), ROOT),
        ("delete_verb", lambda: editing.delete_verb(db, WIZARD, ROOT, "tell"), ROOT),
        ("write_prop", lambda: editing.write_prop(db, WIZARD, thing, "description", "Mine."), thing),
        ("write_prop, perms", lambda: editing.write_prop(db, WIZARD, ROOT, "description", "x", "r"), ROOT),
        ("add_prop", lambda: editing.add_prop(db, WIZARD, thing, "weight", 1), thing),
        ("delete_prop", lambda: editing.delete_prop(db, WIZARD, thing, "description"), thing),
        ("set_fertile", lambda: editing.set_fertile(db, WIZARD, thing, False), thing),
        ("recycle", lambda: editing.recycle(db, WIZARD, stray), room),
    ]:
        with pytest.raises(CoreLocked, match=f"^{locked(oid)}$"):
            edit()
        assert core(db) == before, name
    assert db.drain_changes() == []


def test_deleting_a_property_a_core_object_defines_leaves_every_value_below_as_it_was(world):
    db, alice, lamp = world
    with pytest.raises(CoreLocked):  # description is defined on locked root
        editing.delete_prop(db, WIZARD, ROOT, "description")
    assert db.objects[lamp]["props"]["description"]["value"] == "Dented."
    assert db.drain_changes() == []


def test_the_views_say_what_is_locked_so_that_a_client_knows_before_it_tries(world):
    db, alice, lamp = world
    thing = sys_ref(db, "thing")
    view = editing.describe(db, WIZARD, thing)
    assert view["locked"] is True
    assert not any(p["writable"] for p in view["props"])
    assert not any(v["editable"] for v in view["verbs"])
    assert view["can_create"] is True  # creating children remains allowed
    tell = editing.verb_view(db, WIZARD, ROOT, "tell")
    assert (tell["locked"], tell["editable"], tell["deletable"]) == (True, False, False)
    # The lamp itself is unlocked: its own properties are writable and inherited core properties/verbs can
    # be overridden, without modifying definitions on core objects.
    view = editing.describe(db, WIZARD, lamp)
    assert view["locked"] is False
    assert {p["name"]: p["writable"] for p in view["props"]}["description"] is True
    assert {v["name"]: v["editable"] for v in view["verbs"]}["tell"] is False
    tell = editing.verb_view(db, WIZARD, lamp, "tell")
    assert (tell["locked"], tell["editable"], tell["deletable"]) == (True, False, False)
    assert editing.save_verb(db, WIZARD, lamp, "tell", "def tell(text):\n    pass\n")
    assert editing.verb_view(db, WIZARD, lamp, "tell")["locked"] is False  # local override is unlocked
    for place in (sys_ref(db, "start_room"), sys_ref(db, "nowhere")):
        view = editing.describe(db, WIZARD, place)
        assert view["locked"] is False and {p["name"]: p["writable"] for p in view["props"]}["description"]
    # Once unlocked, editing views report locked=False.
    db.set_core_locked(False)
    view = editing.describe(db, WIZARD, thing)
    assert view["locked"] is False and any(v["editable"] for v in view["verbs"])
    assert editing.verb_view(db, WIZARD, ROOT, "tell")["editable"] is True


# -- multi-object operations fail atomically ------------------------------------------------------


def test_recycling_chparent_chown_and_import_stop_before_they_start(game):
    db, alice = game.db, game.players["Alice"]
    thing, room = game.sys("thing"), game.sys("room")
    server = game.server
    # Place a core object inside a wizard-owned box to test recursive chown and recycle checks.
    box = db.create(thing, owner=WIZARD)
    lamp = db.create(thing, owner=WIZARD)
    editing.relocate(db, lamp, box)
    put(db, thing, box)
    db.drain_changes()
    before, objects = core(db), copy.deepcopy(db.objects)
    with pytest.raises(CoreLocked, match=f"^{locked(thing)}$"):  # recursive chown checks contents
        server.chown(WIZARD, box, alice, contents=True)
    with pytest.raises(CoreLocked, match=f"^{locked(thing)}$"):  # recycle would move contained core object
        server.recycle(WIZARD, box)
    with pytest.raises(CoreLocked, match=f"^{locked(thing)}$"):
        server.chparent(WIZARD, thing, room)
    package = packages.export(db, lamp)
    with pytest.raises(CoreLocked, match=f"^{locked(room)}$"):
        packages.import_package(db, package, owner=WIZARD, where=room)
    assert db.objects == objects and core(db) == before and db.drain_changes() == []
    # In-use/parent checks still take precedence over the core lock when recycling.
    with pytest.raises(InUse, match="is the parent of"):
        server.recycle(WIZARD, thing)


# -- HTTP API -------------------------------------------------------------------------------------


def test_the_http_api_refuses_a_wizard_each_change_to_a_core_object(site, wizard):
    thing, room = site.sys("thing"), site.sys("room")
    lamp = site.thing(wizard.player, "brass lamp")
    one = f"/api/objects/{thing}"
    tell = f"/api/objects/{ROOT}/verbs/tell"
    for method, path, body, oid in [
        ("PUT", tell, {"source": "def tell(text):\n    pass\n"}, ROOT),
        ("PATCH", tell, {"perms": "r"}, ROOT),
        ("DELETE", tell, None, ROOT),
        ("PUT", f"{one}/props/description", {"value": "Mine."}, thing),
        ("POST", f"{one}/props", {"name": "weight", "value": 1}, thing),
        ("DELETE", f"{one}/props/description", None, thing),
        ("PATCH", one, {"fertile": False}, thing),
        ("POST", f"{one}/chparent", {"parent": room}, thing),
        ("PUT", f"{one}/owner", {"owner": wizard.player + 1}, thing),
        ("POST", f"{one}/move", {"to": wizard.player}, thing),
        ("POST", f"/api/objects/{lamp}/move", {"to": room}, room),
    ]:
        reply = wizard.client.request(method, path, json=body)
        assert (reply.status_code, reply.json()) == (403, {"error": locked(oid)}), (method, path)
    # Object metadata informs the client that the object is locked before editing.
    view = wizard.get(one).json()
    assert view["locked"] is True and not any(p["writable"] for p in view["props"])
    assert wizard.get(tell).json()["locked"] is True
    assert wizard.get(f"/api/objects/{site.sys('start_room')}").json()["locked"] is False


def test_the_put_of_a_name_description_or_message_says_the_core_is_locked(site, wizard):
    # Setter-backed property PUTs check the core lock first, returning 403 without running the setter.
    thing = site.sys("thing")
    for name, value in [("name", "stuff"), ("description", "Mine."), ("take_msg", "You grab {thing}.")]:
        reply = wizard.put(f"/api/objects/{thing}/props/{name}", {"value": value})
        assert (reply.status_code, reply.json()) == (403, {"error": locked(thing)}), name
    assert site.world(lambda server: server.answers_setter(wizard.player, thing, "take_msg")) is True


def test_deleting_a_player_who_owns_a_core_object_is_refused_before_anything_changes(site, wizard, alice):
    thing = site.sys("thing")
    lamp = site.thing(alice.player, "brass lamp")

    def give(server) -> None:  # simulate core object owned by Alice
        with server.db.writing_core():
            server.db.set_owner(thing, alice.player)

    site.world(give)
    path = f"/api/admin/players/{alice.player}"
    reply = wizard.client.request("DELETE", path, json={"objects": "delete"})
    assert (reply.status_code, reply.json()) == (403, {"error": locked(thing)})
    kept = site.world(
        lambda server: (server.db.valid(lamp), server.db.owner(thing), server.db.valid(alice.player))
    )
    assert kept == (True, alice.player, True)
    assert wizard.get("/api/admin/players").json()[-1]["id"] == alice.player  # deletion aborted cleanly


# -- unlocking via API and CLI --------------------------------------------------------------------


def test_unlocking_lets_a_wizard_change_the_core_and_locking_again_refuses(game):
    db, thing = game.db, game.sys("thing")
    db.set_core_locked(False)
    assert not db.core_is_locked and not db.core_locked(thing) and db.is_core(thing)
    assert game.server.evaluate(WIZARD, "sys.thing.description = 'Mine.'").kind == "done"
    # When unlocked, wizards can modify core objects while non-wizards remain blocked by ownership.
    refused = game.server.evaluate(game.players["Alice"], "sys.thing.description = 'Hers.'")
    assert refused.detail.endswith(
        f"PermissionError: #{thing}.description is not writable by #{game.players['Alice']}"
    )
    db.set_core_locked(True)
    assert game.server.evaluate(WIZARD, "sys.thing.description = 'Again.'").detail.endswith(locked(thing))
    assert db.get_value(thing, "description") == "Mine."


def test_a_wizard_locks_and_unlocks_the_core_in_the_admin_settings(site, wizard, alice, caplog):
    thing = site.sys("thing")
    assert wizard.get("/api/admin/settings").json()["core_locked"] is True
    description = f"/api/objects/{thing}/props/description"
    assert wizard.put(description, {"value": "Mine."}).status_code == 403
    with caplog.at_level(logging.WARNING, logger="moot.gateway.admin"):
        reply = wizard.put("/api/admin/settings", {"core_locked": False})
    assert (reply.status_code, reply.json()["core_locked"]) == (200, False)
    assert f"Wizard (#{WIZARD}) unlocked the core" in caplog.text
    assert wizard.put(description, {"value": "Mine."}).status_code == 200
    with Store(site.path) as other:  # persisted in SQLite
        assert other.load().meta["core"]["locked"] is False
    assert wizard.put("/api/admin/settings", {"core_locked": True}).json()["core_locked"] is True
    assert wizard.put(description, {"value": "Again."}).status_code == 403
    assert site.world(lambda server: server.db.get_value(thing, "description")) == "Mine."
    # Only wizards can toggle core_locked, and non-boolean values are rejected.
    assert wizard.put(f"/api/admin/players/{alice.player}", {"grants": ["admin"]}).status_code == 200
    reply = alice.put("/api/admin/settings", {"core_locked": False, "motd": "Hello."})
    assert (reply.status_code, reply.json()) == (403, {"error": ONLY_WIZARDS_CORE})
    settings = wizard.get("/api/admin/settings").json()
    assert settings["core_locked"] is True and settings["motd"] == ""  # settings unchanged
    reply = wizard.put("/api/admin/settings", {"core_locked": "no"})
    assert (reply.status_code, reply.json()) == (400, {"error": "'core_locked' is true or false."})


def test_who_locked_or_unlocked_the_core_and_when_is_kept_and_every_admin_connected_is_told(
    site, wizard, alice, bob
):
    # Settings record the 20 most recent lock changes (newest first, using current player names) and
    # broadcast each change immediately to connected admins.
    assert wizard.get("/api/admin/settings").json()["core_changes"] == []
    assert wizard.put(f"/api/admin/players/{alice.player}", {"grants": ["admin"]}).status_code == 200
    clock = iter(range(1000, 2000))
    site.world(lambda server: setattr(server.store, "clock", lambda: float(next(clock))))
    with alice.connected() as admin, bob.connected() as player:
        admin.heard()
        player.heard()
        assert wizard.put("/api/admin/settings", {"core_locked": False}).status_code == 200
        [line] = [e for e in admin_events(admin) if e["type"] == "text"]
        assert line == {
            "type": "text",
            "text": "Wizard unlocked the core.",
            "parts": [{"id": WIZARD, "name": "Wizard", "kind": "player"}, " unlocked the core."],
        }
        assert player.heard() == []  # non-admins receive no notification
        assert wizard.put("/api/admin/settings", {"core_locked": False}).status_code == 200  # no-op toggle
        assert wizard.put("/api/admin/settings", {"core_locked": True}).status_code == 200
        assert admin.heard() == ["Wizard locked the core."]
    me = {"id": WIZARD, "name": "Wizard"}
    changes = wizard.get("/api/admin/settings").json()["core_changes"]
    assert changes == [
        {"locked": True, "by": me, "at": changes[0]["at"]},
        {"locked": False, "by": me, "at": changes[1]["at"]},
    ]
    assert changes[0]["at"] > changes[1]["at"]
    assert alice.get("/api/admin/settings").json()["core_changes"] == changes  # admins can read core_changes
    with Store(site.path) as other:  # persisted in SQLite
        assert [c["locked"] for c in other.load().meta["core_changes"]] == [True, False]
    for _ in range(12):
        for locked in (False, True):
            assert wizard.put("/api/admin/settings", {"core_locked": locked}).status_code == 200
    changes = wizard.get("/api/admin/settings").json()["core_changes"]
    assert len(changes) == 20 and changes[0]["locked"] is True and changes[-1]["locked"] is False


def admin_events(browser) -> list[dict]:
    """Drain all pending WebSocket events from ``browser`` until idle."""
    found = []
    while True:
        try:
            found.append(browser.event(0.3))
        except TimeoutError:
            return found


def test_whoever_runs_the_world_locks_and_unlocks_its_core_with_the_command_line(tmp_path, capsys):
    path = tmp_path / "world.sqlite"
    assert cli.main(["init", "--db", str(path), "--wizard", "Merlin", "--password", PASSWORD]) == 0
    capsys.readouterr()
    assert cli.main(["core", "--db", str(path)]) == 0
    assert capsys.readouterr().out == f"The core of {path} is locked.\n"
    assert cli.main(["core", "--db", str(path), "--unlock"]) == 0
    assert capsys.readouterr().out == (
        f"Unlocked the core of {path}. Wizards can change it. "
        f"Lock it again with: python -m moot core --db {path} --lock\n"
    )
    with Store(path) as store:
        db = store.load()
        assert not db.core_is_locked
        db.set_value(sys_ref(db, "thing"), "description", "Mine.")  # core is now writable
        store.apply(db.drain_changes())
    assert cli.main(["core", "--db", str(path), "--lock"]) == 0
    assert capsys.readouterr().out == (
        f"Locked the core of {path}. Nobody can change it. "
        f"Unlock it with: python -m moot core --db {path} --unlock\n"
    )
    with Store(path) as store:
        db = store.load()
        assert db.core_is_locked and db.get_value(sys_ref(db, "thing"), "description") == "Mine."
        with pytest.raises(CoreLocked):
            db.set_value(sys_ref(db, "thing"), "description", "Again.")
        assert "core_changes" not in db.meta  # CLI toggles do not append a player entry
    with pytest.raises(SystemExit):  # --lock and --unlock are mutually exclusive
        cli.main(["core", "--db", str(path), "--lock", "--unlock"])
    assert "not allowed with argument --lock" in capsys.readouterr().err
    # Legacy worlds lacking core metadata explain how to initialize it.
    with Store(path) as store:
        db = store.load()
        del db.meta["core"]
        store.save_db(db)
    assert cli.main(["core", "--db", str(path), "--unlock"]) == 1
    assert capsys.readouterr().err == (
        "python -m moot core: this world has no record of its core. Upgrade it with python -m moot upgrade\n"
    )


def test_the_lock_survives_a_store_reload(tmp_path):
    db = DB()
    build_world(db)
    thing = sys_ref(db, "thing")
    with Store(tmp_path / "world.sqlite") as store:
        store.save_db(db)
        assert store.load().core_locked(thing)
        db.drain_changes()
        db.set_core_locked(False)
        store.apply(db.drain_changes())
        assert not store.load().core_locked(thing)
        db.set_core_locked(True)
        store.apply(db.drain_changes())
        loaded = store.load()
    assert loaded.core_locked(thing) and loaded.meta["core"] == db.meta["core"]
    with pytest.raises(CoreLocked):
        loaded.set_value(thing, "description", "Mine.")


# -- core upgrades and package installs bypass the lock -------------------------------------------


def test_install_and_upgrade_write_past_the_lock_and_keep_it(world):
    db, alice, lamp = world
    thing = sys_ref(db, "thing")
    with db.writing_core():  # simulate an incomplete core needing upgrade
        db.remove_prop(SYS, "root")
        db.remove_verb(ROOT, "tell")
    report = upgrade(db)
    assert db.get_value(SYS, "root") == objref(ROOT) and "tell" in db.objects[ROOT]["verbs"]
    assert {(s["object"], s["name"]) for s in report.added} == {(SYS, "root"), (ROOT, "tell")}
    assert db.core_is_locked and db.core_locked(thing)
    with pytest.raises(CoreLocked):
        db.set_value(thing, "description", "Mine.")
    # Upgrading preserves an unlocked core state.
    db.set_core_locked(False)
    upgrade(db)
    assert not db.core_is_locked and db.is_core(thing)
    db.set_core_locked(True)
    # Installing a bundled package writes its sys references past the lock without locking package objects.
    record = copy.deepcopy(db.meta["core"])
    package = {
        "objects": [
            {
                "ref": "p:1",
                "sys": "thing",
                "name": "generic thing",
                "parent": {"sys": "root"},
                "fertile": True,
                "props": [{"name": "weight", "value": 1, "perms": "rc"}],
                "verbs": [],
            },
            {
                "ref": "p:2",
                "sys": "lamp",
                "name": "generic lamp",
                "parent": {"sys": "thing"},
                "fertile": True,
                "props": [],
                "verbs": [],
            },
        ]
    }
    install(db, package)
    made = sys_ref(db, "lamp")
    assert db.get_value(thing, "weight") == 1 and db.meta["core"] == record
    assert not db.core_locked(made)
    db.set_value(made, "description", "A lamp to make lamps from.")


# -- operations unaffected by the core lock -------------------------------------------------------


def test_the_first_room_and_nowhere_stay_open_and_children_of_the_core_are_made_freely(game):
    db, start, nowhere = game.db, game.sys("start_room"), game.sys("nowhere")
    # Players can still dig from the start room (updating its exits).
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert len(db.get_value(start, "exits")) == 1
    # Wizards can still edit start_room and nowhere.
    editing.write_prop(db, WIZARD, start, "description", "A hall.")
    editing.write_prop(db, WIZARD, nowhere, "description", "Grey.")
    # Players can create and edit instances of core prototypes.
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    assert db.obj(lamp)["parent"] == game.sys("thing")
    assert game.do("Alice", f"@describe #{lamp} as Dented.") == ("done", None)
    assert db.get_value(lamp, "description") == "Dented."
    assert game.do("Alice", "drop lamp") == ("done", None)
    assert game.where(lamp) == start


def test_the_locks_refusal_is_a_permission_error_whoever_asks():
    # CoreLocked subclasses PermissionDenied so verbs catch PermissionError and HTTP returns 403.
    assert issubclass(CoreLocked, PermissionDenied) and CoreLocked("x").exc_type == "PermissionError"
