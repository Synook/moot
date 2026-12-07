"""Tests for the DB change log and SQLite persistence store."""

import re
import sqlite3

import pytest
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD, add_verb

from moot.runtime import Runtime, objref
from moot.world import DB, Server, Store
from moot.world.db import Change
from moot.world.errors import InUse, InvalidObject, PropertyNotFound, RecursiveMove, VerbNotFound
from moot.world.store import FORMER_NAMES, OLDEST_SCHEMA, SCHEMA_VERSION, StoreError

POKE = "def poke():\n    pass\n"
POKE2 = "def poke():\n    return 2\n"


# -- change log ---------------------------------------------------------------


def test_the_change_log_records_each_kind_of_mutation(db):
    db.drain_changes()
    thing = db.create(ROOT, owner=ALICE)
    db.set_parent(thing, ROOM)
    db.set_owner(thing, BOB)
    db.set_wizard(thing, True)
    db.set_fertile(thing, True)
    db.add_prop(thing, "colour", "red", owner=BOB, perms="rw")
    db.set_value(thing, "colour", "blue")
    db.set_value(thing, "description", "a thing")  # inherited prop: local value keeps definition's owner
    db.remove_prop(thing, "colour")
    db.add_verb(thing, "poke", POKE, owner=BOB, author=BOB)
    added = db.objects[thing]["verbs"]["poke"]
    db.set_verb_code(thing, "poke", POKE2, author=WIZARD)
    changed = db.objects[thing]["verbs"]["poke"]
    db.set_verb(thing, "poke", commands=["poke <this>"], perms="rx", author=BOB)
    edited = db.objects[thing]["verbs"]["poke"]
    db.remove_verb(thing, "poke")

    assert db.drain_changes() == [
        Change("create", thing, None, {"parent": ROOT, "owner": ALICE, "wizard": False, "fertile": False}),
        Change("set_parent", thing, None, ROOM),
        Change("set_owner", thing, None, BOB),
        Change("set_wizard", thing, None, True),
        Change("set_fertile", thing, None, True),
        Change("add_prop", thing, "colour", {"value": "red", "owner": BOB, "perms": "rw"}),
        Change("set_value", thing, "colour", {"value": "blue", "owner": BOB, "perms": "rw"}),
        Change("set_value", thing, "description", {"value": "a thing", "owner": WIZARD, "perms": "r"}),
        Change("remove_prop", thing, "colour"),
        Change("add_verb", thing, "poke", added, BOB),
        Change("set_verb_code", thing, "poke", changed, WIZARD),
        Change("set_verb", thing, "poke", edited, BOB),
        Change("remove_verb", thing, "poke"),
    ]
    assert (added["code"], changed["code"], changed["owner"]) == (POKE, POKE2, BOB)
    assert edited == {"code": POKE2, "owner": BOB, "perms": "rx", "commands": ["poke <this>"]}
    assert db.drain_changes() == []


def test_the_version_counts_every_change_logged(db):
    before = db.version
    db.set_value(CLOCK, "description", "ticking")
    db.add_verb(CLOCK, "poke", POKE, owner=ALICE)
    assert db.version == before + 2
    db.drain_changes()
    assert db.version == before + 2  # draining the log does not reset db.version
    with pytest.raises(VerbNotFound):
        db.set_verb(ROCK, "poke", code=POKE2)
    assert db.version == before + 2


def test_a_mutation_that_fails_changes_and_logs_nothing(db):
    db.drain_changes()
    with pytest.raises(RecursiveMove):
        db.set_parent(ROOT, CLOCK)  # cycle: CLOCK is a child of ROOT
    with pytest.raises(RecursiveMove):
        db.set_parent(CLOCK, CLOCK)
    with pytest.raises(InvalidObject):
        db.set_parent(CLOCK, 99)
    with pytest.raises(InvalidObject):
        db.set_owner(99, ALICE)
    with pytest.raises(PropertyNotFound):
        db.remove_prop(CLOCK, "description")  # cannot remove an inherited property
    with pytest.raises(VerbNotFound):
        db.set_verb_code(ROCK, "describe", POKE)  # cannot edit an inherited verb directly
    with pytest.raises(VerbNotFound):
        db.remove_verb(ROCK, "describe")
    with pytest.raises(ValueError):
        db.add_prop(ROCK, "id", 1, owner=WIZARD)
    with pytest.raises(ValueError):
        db.add_verb(ROCK, "l*ook", POKE, owner=WIZARD)
    for perms in ("w", "xx", "rwx", 5):
        with pytest.raises(ValueError, match="letters of 'rx'"):
            db.add_verb(ROCK, "poke", POKE, owner=WIZARD, perms=perms)
    db.add_verb(ROCK, "poke", POKE, owner=WIZARD, commands=["poke <this>"])
    db.drain_changes()
    for bad in [{"perms": "d"}, {"commands": "poke"}, {"commands": ["<this> poke"]}, {"code": 5}]:
        with pytest.raises(ValueError):
            db.set_verb(ROCK, "poke", **{"code": POKE2, **bad})
    assert db.find_verb(ROCK, "poke")[1] == {
        "code": POKE,
        "owner": WIZARD,
        "perms": "x",
        "commands": ["poke <this>"],
    }
    assert db.drain_changes() == []
    assert (db.objects[ROOT]["parent"], db.objects[CLOCK]["parent"]) == (None, ROOT)
    assert db.get_value(CLOCK, "description") == "You see nothing special."


def test_set_verb_code_keeps_the_rest_of_the_verb_record(db):
    db.add_verb(CLOCK, "poke", POKE, owner=ALICE, perms="", commands=["poke <this>"])
    db.set_verb_code(CLOCK, "poke", POKE2)
    assert db.find_verb(CLOCK, "poke") == (
        CLOCK,
        {"code": POKE2, "owner": ALICE, "perms": "", "commands": ["poke <this>"]},
    )


def test_set_verb_changes_what_it_is_given_and_keeps_the_rest(db):
    db.add_verb(CLOCK, "poke", POKE, owner=ALICE, perms="x", commands=["poke <this>"])
    db.set_verb(CLOCK, "poke", code=POKE2)
    db.set_verb(CLOCK, "poke", perms="rx")
    assert db.find_verb(CLOCK, "poke")[1] == {
        "code": POKE2,
        "owner": ALICE,
        "perms": "rx",
        "commands": ["poke <this>"],
    }
    db.set_verb(CLOCK, "poke", commands=[])
    assert db.find_verb(CLOCK, "poke")[1]["commands"] == []


def test_definer_is_the_farthest_ancestor_with_a_record(db):
    assert db.definer(CLOCK, "description") == ROOT
    db.set_value(CLOCK, "description", "ticking")  # local override of root's description
    assert db.definer(CLOCK, "description") == ROOT
    db.add_prop(CLOCK, "chime", "ding", owner=ALICE)
    assert db.definer(CLOCK, "chime") == CLOCK
    with pytest.raises(PropertyNotFound):
        db.definer(ROCK, "chime")


def test_descendants_are_every_generation_below(db):
    child = db.create(CLOCK, owner=ALICE)
    grandchild = db.create(child, owner=BOB)
    assert db.descendants(CLOCK) == [child, grandchild]
    assert db.descendants(grandchild) == []
    assert set(db.descendants(ROOT)) == set(db.objects) - {ROOT}


def test_set_parent_moves_what_an_object_inherits(db):
    db.add_prop(ROOM, "smell", "ozone", owner=WIZARD)
    assert db.get_value(CLOCK, "smell") is None
    db.set_parent(CLOCK, ROOM)
    assert db.get_value(CLOCK, "smell") == "ozone"
    assert CLOCK in db.children(ROOM) and CLOCK not in db.children(ROOT)
    db.set_parent(CLOCK, None)
    assert list(db.ancestors(CLOCK)) == [CLOCK]


def test_remove_prop_lets_the_inherited_value_show_through(db):
    db.set_value(CLOCK, "description", "ticking")
    db.remove_prop(CLOCK, "description")
    assert db.get_value(CLOCK, "description") == "You see nothing special."


# -- SQLite store -------------------------------------------------------------


def world(db: DB) -> dict:
    """Snapshot persisted fields of ``db`` (``next_id`` and objects, defaulting commands to ``[]``)."""
    return {
        "next_id": db.next_id,
        "objects": {
            oid: {**o, "verbs": {name: {"commands": [], **v} for name, v in o["verbs"].items()}}
            for oid, o in db.objects.items()
        },
    }


def mutate_everything(db: DB) -> int:
    """Exercise every DB mutation type on the test world and return the newly created object ID."""
    thing = db.create(ROOT, owner=ALICE)
    db.set_parent(thing, ROOM)
    db.set_owner(thing, BOB)
    db.set_wizard(ALICE, True)
    db.set_fertile(CLOCK, True)
    db.set_parent(CLOCK, ROOM)
    db.add_prop(thing, "colour", "red", owner=BOB, perms="rw")
    db.add_prop(thing, "doomed", 1, owner=BOB)
    db.set_value(thing, "colour", {"hue": "blue", "shades": [1, 2.5, None, True], "ref": objref(ROCK)})
    db.set_value(CLOCK, "description", "ticking, in ünïcode")
    db.remove_prop(thing, "doomed")
    db.remove_prop(ROCK, "description")
    db.add_verb(thing, "poke", POKE, owner=BOB, author=BOB)
    db.add_verb(thing, "doomed", POKE, owner=BOB)
    db.set_verb_code(thing, "poke", POKE2, author=WIZARD)
    db.remove_verb(thing, "doomed")
    db.remove_verb(ROCK, "relabel")
    return thing


@pytest.fixture
def path(tmp_path):
    return tmp_path / "world.sqlite"


@pytest.fixture
def store(path):
    with Store(path) as store:
        yield store


def test_a_saved_world_loads_back_whole(db):
    db.tasks.append({"player": ALICE, "resume_at": 1.0, "spent": 0.0, "frames": []})
    with Store(":memory:") as store:
        store.save_db(db)
        loaded = store.load()
    assert world(loaded) == world(db)
    assert loaded.next_id == db.next_id == 7
    assert loaded.objects[WIZARD]["wizard"] is True and loaded.objects[ROOT]["parent"] is None
    assert isinstance(db.tasks[0]["id"], str)  # save_db assigns a string ID to the task
    assert loaded.tasks == db.tasks
    assert loaded.name(ROCK) == "a grey rock"
    assert loaded.find_verb(ROOM, "describe")[0] == ROOT
    assert loaded.drain_changes() == []


def test_save_db_clears_the_log_and_replaces_what_the_store_held(store, db):
    store.save_db(db)
    assert db.drain_changes() == []
    other = DB()
    other.add_prop(other.create(None, owner=None), "name", "the void", owner=0)
    store.save_db(other)
    assert world(store.load()) == world(other)


def test_apply_writes_every_kind_of_change_and_load_matches_the_live_db(store, db):
    store.save_db(db)
    thing = mutate_everything(db)
    store.apply(db.drain_changes())
    loaded = store.load()
    assert world(loaded) == world(db)
    assert loaded.next_id == thing + 1
    assert loaded.get_value(thing, "colour")["ref"] == objref(ROCK)
    assert "description" not in loaded.objects[ROCK]["props"]
    assert "relabel" not in loaded.objects[ROCK]["verbs"]


def test_a_world_built_from_nothing_is_all_in_its_log(store):
    db = DB()
    root = db.create(None, owner=None)
    wizard = db.create(root, owner=None, wizard=True)
    db.set_owner(root, wizard)
    db.add_prop(root, "name", "root", owner=wizard)
    db.add_verb(root, "poke", POKE, owner=wizard)
    store.apply(db.drain_changes())
    assert world(store.load()) == world(db)
    assert store.load().next_id == 2


def test_apply_writes_a_batch_whole_or_not_at_all(store, db):
    store.save_db(db)
    db.set_value(ROCK, "description", "chipped")
    db.add_prop(ROCK, "weight", {1, 2}, owner=WIZARD)  # non-JSON-serializable value
    with pytest.raises(TypeError):
        store.apply(db.drain_changes())
    assert store.load().get_value(ROCK, "description") == "Smooth and unremarkable."


def test_apply_refuses_changes_to_objects_the_store_lacks(store, db):
    db.drain_changes()  # store has not been initialized with save_db yet
    db.set_owner(ROCK, ALICE)
    with pytest.raises(StoreError, match="#4 is not in the store"):
        store.apply(db.drain_changes())
    db.set_value(ROCK, "description", "chipped")
    with pytest.raises(sqlite3.IntegrityError):
        store.apply(db.drain_changes())
    with pytest.raises(StoreError, match="no such change"):
        store.apply([Change("teleport", ROCK)])


def test_a_recycled_object_leaves_the_store_with_its_properties_and_verbs(store, db):
    db.add_verb(ROCK, "poke", POKE, owner=WIZARD, author=WIZARD)
    store.save_db(db)
    db.set_value(ROCK, "description", "chipped")  # modified and deleted in the same batch
    db.set_value(ROOM, "contents", [c for c in db.get_value(ROOM, "contents") if c != objref(ROCK)])
    db.recycle(ROCK)
    changes = db.drain_changes()
    assert changes[-1] == Change("recycle", ROCK)
    store.apply(changes)
    loaded = store.load()
    assert world(loaded) == world(db) and not loaded.valid(ROCK)
    for table in ("properties", "verbs"):
        assert store._db.execute(f"SELECT COUNT(*) FROM {table} WHERE obj = ?", (ROCK,)).fetchone() == (0,)
    assert [h["code"] for h in store.verb_history(ROCK, "poke")] == [POKE]  # history survives verb deletion
    with pytest.raises(InvalidObject):
        db.recycle(ROCK)
    # Objects with children cannot be recycled.
    kid = db.create(CLOCK, owner=ALICE)
    with pytest.raises(InUse, match=f"#{CLOCK} is the parent of 1 object"):
        db.recycle(CLOCK)
    db.recycle(kid)
    assert db.valid(CLOCK) and not db.valid(kid) and db.next_id == kid + 1


# -- verb history -------------------------------------------------------------


def test_a_verb_saved_twice_has_two_versions_in_its_history(store, db):
    clock = [100.0]
    store.clock = lambda: clock[0]
    store.save_db(db)
    db.add_verb(CLOCK, "poke", POKE, owner=ALICE, author=ALICE)
    store.apply(db.drain_changes())
    clock[0] = 200.0
    db.set_verb_code(CLOCK, "poke", POKE2, author=WIZARD)
    store.apply(db.drain_changes())
    assert store.verb_history(CLOCK, "poke") == [
        {"version": 1, "code": POKE, "author": ALICE, "saved_at": 100.0},
        {"version": 2, "code": POKE2, "author": WIZARD, "saved_at": 200.0},
    ]
    # Versions increment per verb, and history survives verb deletion.
    db.add_verb(ROCK, "poke", POKE, owner=WIZARD)
    db.remove_verb(CLOCK, "poke")
    db.add_verb(CLOCK, "poke", POKE, owner=ALICE)  # two edits in one batch produce two versions
    db.set_verb_code(CLOCK, "poke", POKE2)
    store.apply(db.drain_changes())
    assert [h["version"] for h in store.verb_history(ROCK, "poke")] == [1]
    assert [(h["version"], h["author"]) for h in store.verb_history(CLOCK, "poke")] == [
        (1, ALICE),
        (2, WIZARD),
        (3, None),
        (4, None),
    ]


def test_set_verb_adds_a_version_only_when_the_source_changes(store, db):
    clock = [100.0]
    store.clock = lambda: clock[0]
    store.save_db(db)
    db.add_verb(CLOCK, "poke", POKE, owner=ALICE, author=ALICE)
    db.set_verb(CLOCK, "poke", commands=["poke <this>"], author=ALICE)  # source code unchanged
    db.set_verb(CLOCK, "poke", code=POKE, perms="rx", author=WIZARD)
    store.apply(db.drain_changes())
    assert [h["version"] for h in store.verb_history(CLOCK, "poke")] == [1]
    clock[0] = 200.0
    db.set_verb(CLOCK, "poke", code=POKE2, author=WIZARD)
    store.apply(db.drain_changes())
    assert store.verb_history(CLOCK, "poke") == [
        {"version": 1, "code": POKE, "author": ALICE, "saved_at": 100.0},
        {"version": 2, "code": POKE2, "author": WIZARD, "saved_at": 200.0},
    ]
    assert store.load().find_verb(CLOCK, "poke")[1] == db.find_verb(CLOCK, "poke")[1]
    assert store.verb_version(CLOCK, "poke", 2) == store.verb_history(CLOCK, "poke")[1]
    assert store.verb_version(CLOCK, "poke", 3) is None
    assert store.verb_version(ROCK, "poke", 1) is None


def test_save_db_records_a_version_only_for_new_code(store, db):
    store.save_db(db)  # initial save_db records version 1 for every verb
    [first] = store.verb_history(ROOM, "look")
    assert (first["version"], first["code"], first["author"]) == (
        1,
        db.find_verb(ROOM, "look")[1]["code"],
        None,
    )
    db.set_verb_code(ROOM, "look", POKE)
    store.save_db(db)
    store.save_db(db)
    assert [h["version"] for h in store.verb_history(ROOM, "look")] == [1, 2]
    assert [h["version"] for h in store.verb_history(ROOT, "tell")] == [1]


# -- tasks --------------------------------------------------------------------


def test_task_rows_are_kept_by_id_and_found_when_due(store):
    late = {"player": ALICE, "resume_at": 20.0, "spent": 0.0, "frames": []}
    soon = {"player": BOB, "resume_at": 10.0, "spent": 0.5, "frames": []}
    late_id = store.save_task(late)
    soon_id = store.save_task(soon, kind="scheduled")
    assert late["id"] == late_id != soon_id == soon["id"]
    assert store.all_tasks() == [soon, late]
    assert store.all_tasks(kind="suspended") == [late]
    assert store.due_tasks(9.0) == []
    assert store.due_tasks(10.0) == [soon]
    assert store.due_tasks(30.0, kind="suspended") == [late]

    late["resume_at"] = 5.0  # re-suspending replaces the task's existing row
    assert store.save_task(late) == late_id
    assert store.all_tasks() == [late, soon]
    store.delete_task(late_id)
    assert store.all_tasks() == [soon]
    with pytest.raises(ValueError):
        store.save_task({"player": ALICE, "resume_at": 1.0, "frames": []}, kind="sleeping")


# -- schedules ----------------------------------------------------------------


def schedule(obj, verb, owner, next_run, every=None, cron=None, enabled=True):
    return {
        "obj": obj,
        "verb": verb,
        "owner": owner,
        "interval_secs": every,
        "cron": cron,
        "next_run": next_run,
        "enabled": enabled,
        "failures": 0,
    }


def test_schedule_rows_are_kept_by_id_found_when_due_and_listed_by_owner(store, path):
    tick = schedule(CLOCK, "tick", ALICE, 20.0, every=10.0)
    chime = schedule(CLOCK, "chime", ALICE, 10.0, cron="0 * * * *")
    sweep = schedule(ROOM, "sweep", WIZARD, 5.0, every=60.0, enabled=False)
    ids = [store.save_schedule(s) for s in (tick, chime, sweep)]
    assert ids == [tick["id"], chime["id"], sweep["id"]] and len(set(ids)) == 3
    assert store.all_schedules() == [tick, chime, sweep]
    assert store.schedules_for(ALICE) == [tick, chime]
    assert store.schedules_for(BOB) == []
    assert store.due_schedules(9.0) == []  # disabled schedules are excluded even when due
    assert store.due_schedules(20.0) == [chime, tick]  # ordered by next_run ascending

    tick.update(next_run=30.0, failures=2)  # updating replaces the schedule's existing row
    assert store.save_schedule(tick) == ids[0]
    assert store.due_schedules(25.0) == [chime]
    store.delete_schedule(chime["id"])
    with Store(path) as fresh:
        assert fresh.all_schedules() == [tick, sweep]
        assert fresh.all_schedules()[0]["failures"] == 2


# -- accounts, passkeys, reports, and schema migrations -----------------------


SCHEMA = {
    "meta": ["key", "value"],
    "objects": ["id", "parent", "owner", "wizard", "fertile"],
    "properties": ["obj", "name", "value", "owner", "perms"],
    "verbs": ["obj", "name", "code", "owner", "perms", "commands"],
    "verb_history": ["obj", "name", "version", "code", "author", "saved_at"],
    "tasks": ["id", "player", "resume_at", "kind", "data"],
    "schedules": ["id", "obj", "verb", "owner", "interval_secs", "cron", "next_run", "enabled", "failures"],
    "accounts": [
        "id",
        "obj",
        "login",
        "password_hash",
        "created_at",
        "last_seen",
        "accepted_at",
        "accepted_terms_hash",
        "disabled_reason",
        "webauthn_user",
    ],
    "invites": ["id", "code_hash", "code", "created_by", "created_at", "expires_at", "uses_left", "note"],
    "invite_uses": ["invite", "account", "used_at"],
    "identities": ["id", "issuer", "subject", "account", "username", "created_at"],
    "reports": [
        "id",
        "reporter",
        "text",
        "location",
        "created_at",
        "resolved_at",
        "message",
        "resolved_by",
        "note",
    ],
    "passkeys": [
        "id",
        "account",
        "credential_id",
        "public_key",
        "sign_count",
        "transports",
        "name",
        "created_at",
        "last_used",
    ],
    "messages": [
        "id",
        "sender",
        "recipient",
        "sent_at",
        "text",
        "read_at",
        "sender_number",
        "recipient_number",
    ],
    "inboxes": ["player", "last_number"],
    "message_sends": ["sender", "sent_at"],
    "former_names": ["player", "name", "until"],
}


def test_the_file_has_the_schema_in_wal_mode(store, path):
    conn = sqlite3.connect(path)
    try:
        tables = [name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        assert {t: [c[1] for c in conn.execute(f"PRAGMA table_info({t})")] for t in tables} == SCHEMA
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert dict(conn.execute("SELECT key, value FROM meta")) == {
            "schema_version": SCHEMA_VERSION,
            "next_id": 0,
        }
    finally:
        conn.close()


def test_a_file_backed_store_survives_close_and_reopen(path, db):
    with Store(path) as store:
        store.save_db(db)
        thing = mutate_everything(db)
        store.apply(db.drain_changes())
        record = {"player": ALICE, "resume_at": 5.0, "spent": 0.0, "frames": []}
        store.save_task(record)
    with Store(path) as store:
        loaded = store.load()
        assert world(loaded) == world(db)
        assert loaded.tasks == [record]
        assert [h["code"] for h in store.verb_history(thing, "poke")] == [POKE, POKE2]
        loaded.create(None, owner=None)
        store.apply(loaded.drain_changes())
    with Store(path) as store:
        assert store.load().next_id == thing + 2


def test_a_passkey_is_kept_found_by_its_credential_used_and_deleted_with_its_account(path):
    with Store(path, clock=lambda: 100.0) as store:
        alice = store.create_account("Alice", None, 7)["id"]
        bob = store.create_account("Bob", None, 8)["id"]
        handle = store.webauthn_user(alice)
        assert len(handle) == 32 and store.webauthn_user(alice) == handle  # stable across calls
        assert store.webauthn_user(bob) != handle and store.webauthn_user(99) is None
        assert "webauthn_user" not in store.account_by_id(alice)  # not exposed in account_by_id()
        made = store.create_passkey(
            alice, b"\x00cred", b"\x01key", sign_count=3, transports=["hybrid", "internal"], name="Phone"
        )
        assert made == {
            "id": made["id"],
            "account": alice,
            "credential_id": b"\x00cred",
            "public_key": b"\x01key",
            "sign_count": 3,
            "transports": ["hybrid", "internal"],
            "name": "Phone",
            "created_at": 100.0,
            "last_used": None,
        }
        # Credential IDs are globally unique across accounts.
        assert store.create_passkey(bob, b"\x00cred", b"k", sign_count=0, transports=[], name="x") is None
        other = store.create_passkey(alice, b"other", b"k", sign_count=0, transports=[], name="Key")
        assert store.passkey(b"\x00cred") == made and store.passkey(b"nothing") is None
        assert [p["name"] for p in store.passkeys_for(alice)] == ["Phone", "Key"]
        assert store.count_passkeys(alice) == 2 and store.passkeys_for(bob) == []
        # Concurrent or replayed uses with a stale sign_count fail.
        assert store.use_passkey(made["id"], 4, 3, 150.0)
        assert not store.use_passkey(made["id"], 4, 3, 160.0)
        assert (store.passkey(b"\x00cred")["sign_count"], store.passkey(b"\x00cred")["last_used"]) == (
            4,
            150.0,
        )
        assert not store.delete_passkey(other["id"], bob)  # only owning account can delete its passkey
        assert store.delete_passkey(other["id"], alice) and not store.delete_passkey(other["id"], alice)
        store.create_passkey(bob, b"bobs", b"k", sign_count=0, transports=[], name="Bob's")
        store.delete_account(alice)  # cascades to passkeys
    with Store(path) as store:
        assert store.passkey(b"\x00cred") is None and store.passkeys_for(alice) == []
        assert [p["name"] for p in store.passkeys_for(bob)] == ["Bob's"]


def test_an_account_signed_up_with_a_passkey_is_given_the_handle_the_passkey_was_made_with(path):
    with Store(path) as store:
        alice = store.create_account("Alice", None, 7)["id"]
        bob = store.create_account("Bob", None, 8)["id"]
        handle = bytes(range(32))
        assert store.set_webauthn_user(alice, handle) and store.webauthn_user(alice) == handle
        assert not store.set_webauthn_user(alice, bytes(32))  # existing webauthn_user is not overwritten
        made = store.webauthn_user(bob)
        assert not store.set_webauthn_user(bob, handle) and store.webauthn_user(bob) == made
        assert not store.set_webauthn_user(99, handle)  # nonexistent account returns False
        for wrong in (b"short", "a" * 32, bytes(33)):
            with pytest.raises(ValueError):
                store.set_webauthn_user(alice, wrong)
    with Store(path) as store:
        assert store.webauthn_user(alice) == handle


def test_an_account_records_what_it_accepted_and_whether_it_is_disabled(path):
    with Store(path, clock=lambda: 100.0) as store:
        made = store.create_account("Alice", None, 7, accepted_at=99.0, terms_hash="h1")
        assert (made["accepted_at"], made["accepted_terms_hash"], made["disabled_reason"]) == (
            99.0,
            "h1",
            None,
        )
        assert store.create_account("Bob", None, 8)["accepted_at"] is None
        assert store.accept(made["id"], 150.0, None)
        assert store.account_for(7)["accepted_terms_hash"] is None
        assert store.set_disabled(made["id"], "")  # disabled with empty reason string
        assert store.account_for(7)["disabled_reason"] == ""
        assert store.set_disabled(made["id"], None)
        assert store.account_for(7)["disabled_reason"] is None
        assert not store.accept(99, 1.0, None) and not store.set_disabled(99, "x")


def test_reports_are_kept_newest_first_resolved_and_deleted(path):
    with Store(path) as store:
        first = store.create_report(1, "Bob is rude", "The First Room", 100.0)
        assert first == {
            "id": first["id"],
            "reporter": 1,
            "text": "Bob is rude",
            "location": "The First Room",
            "created_at": 100.0,
            "resolved_at": None,
            "message": None,
            "resolved_by": None,
            "note": "",
        }
        second = store.create_report(2, "spam", "", 120.0)
        store.create_report(1, "again", "My Den", 130.0)
        assert [r["text"] for r in store.all_reports()] == ["again", "spam", "Bob is rude"]
        assert store.last_report_at(1) == 130.0 and store.last_report_at(3) is None
        assert store.open_reports() == 3
        assert store.resolve_report(first["id"], 140.0, 7, "Warned Bob.")
        assert store.resolve_report(first["id"], 150.0, 8, "Booted Bob.")
        resolved = store.report_by_id(first["id"])  # first resolution wins (admin and note preserved)
        assert (resolved["resolved_at"], resolved["resolved_by"], resolved["note"]) == (
            140.0,
            7,
            "Warned Bob.",
        )
        assert store.open_reports() == 2
        assert not store.resolve_report(99, 1.0)
        assert store.delete_report(second["id"]) and not store.delete_report(second["id"])
        store.create_account("Alice", None, 7)
        store.delete_account(1)  # reports survive account deletion
    with Store(path) as store:
        assert [r["text"] for r in store.all_reports()] == ["again", "Bob is rude"]
        # Message reports store an embedded message snapshot that survives inbox deletion.
        copy = {"sender": 9, "name": "Vex", "sent_at": 90.0, "text": "you'll regret it\nsoon"}
        made = store.create_report(1, "", "", 160.0, copy)
        assert store.report_by_id(made["id"])["message"] == copy and made["text"] == ""


def schema_version(path, version: int) -> list[str]:
    """Set SQLite ``user_version`` to ``version`` on ``path`` and return its SQL dump."""
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (version,))
    dump = list(conn.iterdump())
    conn.close()
    return dump


def test_a_store_with_another_schema_version_is_refused_and_left_as_it_is(path, db):
    assert (SCHEMA_VERSION, OLDEST_SCHEMA) == (9, 9)
    with Store(path) as store:
        store.save_db(db)
    schema_version(path, SCHEMA_VERSION + 1)
    with pytest.raises(
        StoreError, match=f"^{path} has schema version {SCHEMA_VERSION + 1}, not {SCHEMA_VERSION}$"
    ):
        Store(path)
    for older in (1, SCHEMA_VERSION - 1):
        before = schema_version(path, older)
        said = (
            f"{path} uses schema version {older}, before version {OLDEST_SCHEMA}. "
            "This version of Moot can't open it."
        )
        with pytest.raises(StoreError, match=f"^{re.escape(said)}$"):
            Store(path)
        conn = sqlite3.connect(path)
        assert list(conn.iterdump()) == before
        conn.close()
    schema_version(path, SCHEMA_VERSION)
    with Store(path) as store:
        assert store.load().to_json() == db.to_json()


def test_store_applies_pending_schema_migrations_in_a_single_transaction(path, db, monkeypatch):
    from moot.world.store import store as store_module

    with Store(path) as store:
        store.save_db(db)
        store.create_account("Alice", "x", ALICE)

    next_version = SCHEMA_VERSION + 1
    monkeypatch.setattr(store_module, "SCHEMA_VERSION", next_version)
    monkeypatch.setattr(
        store_module,
        "_MIGRATIONS",
        {SCHEMA_VERSION: ("CREATE TABLE extra_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",)},
    )

    # Opening with migrate=False keeps the existing schema until bring_up_to_date() is called.
    with Store(path, migrate=False) as store:
        assert store.schema_version() == SCHEMA_VERSION
        assert store.load().to_json() == db.to_json()
        store.bring_up_to_date()
        assert store.schema_version() == next_version

    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone() == (
            next_version,
        )
        tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "extra_meta" in tables
    finally:
        conn.close()


def test_a_players_former_names_are_kept_newest_first_twenty_at_most_and_go_with_them(path, db):
    with Store(path) as store:
        store.save_db(db)
        for n in range(25):
            store.add_former_name(ALICE, f"Alice {n}", 100.0 + n)
        store.add_former_name(BOB, "Robert", 50.0)
        kept = store.former_names(ALICE)[ALICE]
        assert len(kept) == FORMER_NAMES == 20
        assert kept[0] == {"name": "Alice 24", "until": 124.0} and kept[-1]["name"] == "Alice 5"
        assert store.former_names() == {ALICE: kept, BOB: [{"name": "Robert", "until": 50.0}]}
        store.drop_former_names(ALICE)
        assert store.former_names(ALICE) == {}
        db.set_value(BOB, "location", None)
        db.recycle(BOB)  # recycling an object deletes its former names too
        store.apply(db.drain_changes())
        assert store.former_names() == {}


def test_an_inbox_keeps_each_message_by_a_number_of_its_own_that_it_never_gives_again(path):
    # Messages are stored independently in sender and recipient inboxes with per-owner numbering;
    # higher-level rules live in moot.world.messages (tested in test_inbox.py).
    with Store(path) as store:
        first = store.add_message(ALICE, BOB, "hi", 10.0)
        assert first == {
            "id": first["id"],
            "sender": ALICE,
            "recipient": BOB,
            "sent_at": 10.0,
            "text": "hi",
            "read_at": None,
            "number": 1,
        }
        back = store.add_message(BOB, ALICE, "hello", 20.0)
        assert (back["number"], store.message(ALICE, 2)["text"], store.message(BOB, 1)["text"]) == (
            2,
            "hello",
            "hi",
        )
        assert (store.unread(ALICE), store.unread(BOB), store.inbox_size(ALICE)) == (1, 1, 2)
        assert store.oldest_read(ALICE) == 1 and store.oldest_read(BOB) == 2  # own sent messages are read
        assert [m["text"] for m in store.conversation(BOB, ALICE)] == ["hi", "hello"]
        assert store.mark_read(BOB, ALICE, 30.0) == 1 and store.unread(BOB) == 0
        assert store.take_out(BOB, [1, 2]) == 2 and store.inbox(BOB) == []
        assert [m["text"] for m in store.conversation(ALICE, BOB)] == ["hi", "hello"]  # Alice's copy intact
        assert store.add_message(BOB, ALICE, "again", 40.0)["number"] == 3  # message numbers never reuse
        quiet = store.add_message(ALICE, BOB, "unheard", 50.0, delivered=False)
        assert quiet["number"] == 4 and store.inbox(BOB)[0]["latest"]["text"] == "again"
        assert store.sends_since(ALICE, 0.0) == [10.0, 50.0] and store.sends_since(ALICE, 10.0) == [50.0]
        assert store.sends_since(ALICE, 0.0) == [50.0]  # older send timestamps pruned
        # Dropping a player's inbox leaves copies in other players' inboxes intact.
        store.drop_inbox(ALICE)
        assert store.inbox(ALICE) == [] and store.unread(ALICE) == 0
        assert [m["text"] for m in store.conversation(BOB, ALICE)] == ["again"]
        assert store.add_message(ALICE, BOB, "anew", 60.0)["number"] == 1  # fresh inbox restarts at 1


# -- invites ------------------------------------------------------------------


def test_an_invite_is_found_by_its_hash_used_and_deleted_with_its_uses(path):
    with Store(path) as store:
        alice, bob, carol = (store.create_account(login, "x", n)["id"] for n, login in enumerate("ABC", 7))
        once = store.create_invite(
            "hash-1", "code-1", WIZARD, created_at=10.0, expires_at=None, uses_left=1, note="for Alice"
        )
        assert once == {
            "id": once["id"],
            "code": "code-1",
            "created_by": WIZARD,
            "created_at": 10.0,
            "expires_at": None,
            "uses_left": 1,
            "note": "for Alice",
            "used_by": [],
        }
        assert store.invite_by_hash("hash-1") == once and store.invite_by_hash("code-1") is None
        assert store.use_invite(once["id"], alice, 11.0)
        assert not store.use_invite(once["id"], bob, 12.0)  # already exhausted
        assert store.invite_by_id(once["id"]) == {**once, "uses_left": 0, "used_by": ["A"]}
        group = store.create_invite(
            "hash-2", "code-2", ALICE, created_at=20.0, expires_at=30.0, uses_left=None, note=""
        )
        assert store.use_invite(group["id"], bob, 21.0) and store.use_invite(group["id"], carol, 22.0)
        assert not store.use_invite(group["id"], carol, 30.0)  # expired before max uses reached
        assert store.invite_by_id(group["id"])["uses_left"] is None
        assert [(i["code"], i["used_by"]) for i in store.all_invites()] == [  # newest first
            ("code-2", ["B", "C"]),
            ("code-1", ["A"]),
        ]
        assert store.delete_invite(group["id"]) and not store.delete_invite(group["id"])
        assert not store.use_invite(group["id"], alice, 23.0)
    with Store(path) as store:  # persisted; invite deletion cascades to uses
        assert [i["code"] for i in store.all_invites()] == ["code-1"]
        assert store._db.execute("SELECT COUNT(*) FROM invite_uses").fetchone() == (1,)
        with pytest.raises(sqlite3.IntegrityError):  # code hashes are unique
            store.create_invite("hash-1", "x", WIZARD, created_at=0.0, expires_at=None, uses_left=1, note="")


# -- OIDC identities ----------------------------------------------------------


def test_an_identity_is_one_subject_at_one_issuer_and_goes_with_its_account(path):
    with Store(path, clock=lambda: 50.0) as store:
        alice = store.create_account("Alice", None, 7)
        bob = store.create_account("Bob", "scrypt$bob", 8)
        made = store.create_identity("https://id.example", "a-1", alice["id"], "alice")
        assert made == {
            "id": made["id"],
            "issuer": "https://id.example",
            "subject": "a-1",
            "account": alice["id"],
            "username": "alice",
            "created_at": 50.0,
        }
        assert store.identity("https://id.example", "a-1") == made
        assert store.identity("https://other.example", "a-1") is None  # subject is scoped to issuer
        assert store.identity("https://id.example", "A-1") is None  # subject comparison is case-sensitive
        assert store.create_identity("https://id.example", "a-1", bob["id"], "bob") is None  # already bound
        other = store.create_identity("https://other.example", "a-1", bob["id"], None)
        store.set_identity_username(made["id"], "alice2")
        assert store.identities_for(alice["id"]) == [{**made, "username": "alice2"}]
        assert [i["account"] for i in store.all_identities()] == [alice["id"], bob["id"]]
        assert store.set_password(alice["id"], "scrypt$new", None)  # setting initial password
        assert not store.set_password(alice["id"], "scrypt$newer", None)  # old password is no longer None
        assert store.account_by_id(alice["id"])["password_hash"] == "scrypt$new"
        assert store.delete_identity(other["id"]) and not store.delete_identity(other["id"])
        store.delete_account(alice["id"])  # cascades to linked identities
    with Store(path) as store:
        assert store.identity("https://id.example", "a-1") is None and store.all_identities() == []
        assert [a["login"] for a in store.all_accounts()] == ["Bob"]


# -- world metadata -----------------------------------------------------------


def test_meta_is_logged_and_stored_beside_the_stores_own_keys(path, db):
    db.drain_changes()
    db.set_meta("core_version", 1)
    db.set_meta("motto", {"words": ["ünïcode", None]})
    db.set_meta("core_version", 2)
    assert db.drain_changes() == [
        Change("set_meta", None, "core_version", 1),
        Change("set_meta", None, "motto", {"words": ["ünïcode", None]}),
        Change("set_meta", None, "core_version", 2),
    ]
    for key, value in [("", 1), (5, 1), ("bad", {1, 2})]:
        with pytest.raises((ValueError, TypeError)):
            db.set_meta(key, value)
    assert db.drain_changes() == [] and db.meta == {"core_version": 2, "motto": {"words": ["ünïcode", None]}}
    with Store(path) as store:
        store.save_db(db)
        db.set_meta("core_version", 3)
        store.apply(db.drain_changes())
    conn = sqlite3.connect(path)
    try:
        rows = dict(conn.execute("SELECT key, value FROM meta"))
        assert rows == {
            "schema_version": SCHEMA_VERSION,
            "next_id": db.next_id,
            "core_version": "3",
            "motto": '{"words":["ünïcode",null]}',
        }
    finally:
        conn.close()
    with Store(path) as store:
        loaded = store.load()
        assert loaded.meta == {"core_version": 3, "motto": {"words": ["ünïcode", None]}}
        assert loaded.to_json() == db.to_json()
        store.save_db(DB())  # full save_db replaces DB contents and meta
        assert store.load().meta == {}
        with pytest.raises(StoreError, match="'next_id' is the store's own"):
            store.apply([Change("set_meta", None, "next_id", 99)])
        assert store.load().next_id == 0


# -- server backed by store ---------------------------------------------------


@pytest.fixture
def server(db, runtime, store):
    """Build a ``Server`` backed by a ``Store`` initialized with ``db``."""
    store.save_db(db)
    return Server(db, runtime, store=store)


def lines_for(server, who):
    return [line for p, line in server.drain() if p == who]


def test_a_property_written_by_a_command_is_in_a_fresh_store(server, path):
    assert server.command(ALICE, ROCK, "relabel", ["chipped"]) == ("done", "chipped")
    with Store(path) as fresh:
        assert fresh.load().get_value(ROCK, "description") == "chipped"


def test_whatever_a_task_changes_is_stored_however_it_ends(server, db, path):
    add_verb(
        db,
        CLOCK,
        """
        def make_thing():
            thing = create(parent(this))
            move(thing, player.location)
            return thing
        """,
    )
    add_verb(db, CLOCK, "def scribble():\n    this.name = 'a scribbled clock'\n    return this.nmae\n")
    kind, ref = server.command(ALICE, CLOCK, "make_thing")
    assert kind == "done"
    assert server.command(ALICE, CLOCK, "scribble")[0] == "error"
    assert server.command(ALICE, CLOCK, "missing")[0] == "error"  # missing verb fails immediately
    with Store(path) as fresh:
        loaded = fresh.load()
    assert world(loaded) == world(db)
    assert loaded.get_value(ref["__obj__"], "location") == objref(ROOM)
    assert loaded.get_value(ROOM, "contents")[-1] == ref
    assert loaded.name(CLOCK) == "a scribbled clock"
    assert db.drain_changes() == []


def test_a_server_without_a_store_drops_the_log(db, runtime):
    assert Server(db, runtime).command(ALICE, ROCK, "relabel", ["chipped"]) == ("done", "chipped")
    assert db.drain_changes() == []


def test_a_suspended_task_has_a_row_until_it_finishes(server, store, db):
    add_verb(db, CLOCK, "def nap():\n    suspend(60)\n    return 'awake'\n")
    clock = [1000.0]
    server.clock = lambda: clock[0]
    assert server.command(ALICE, CLOCK, "nap") == ("suspended", 60.0)
    [row] = store.all_tasks()
    assert row == db.tasks[0] and isinstance(row["id"], str)
    assert store.due_tasks(1059.0) == []
    assert store.due_tasks(1060.0) == [row]
    clock[0] = 1060.0
    [(_task, outcome)] = server.run_pending()
    assert outcome == ("done", "awake")
    assert store.all_tasks() == [] == db.tasks


def test_forks_kills_and_schedules_are_stored_with_the_task_that_made_them(server, store, db, path, pool):
    clock = [1000.0]
    server.clock = lambda: clock[0]
    add_verb(db, CLOCK, "def ping():\n    player.tell('ping')\n")
    add_verb(
        db,
        CLOCK,
        """
        def plan():
            kill_task(fork(20, this, 'ping'))
            schedule(this, 'ping', every=60)
            schedule(this, 'ping', every=30)  # replaced at once: still one row
            unschedule(this, 'ping')
            schedule(this, 'ping', every=45)
            return fork(10, this, 'ping')
        """,
    )
    _, kept = server.command(ALICE, CLOCK, "plan")
    assert store.all_tasks(kind="suspended") == []
    [row] = store.all_tasks(kind="scheduled")
    assert row == db.tasks[0] and row["id"] == kept and row["fork"]["verb"] == "ping"
    [s] = store.all_schedules()
    assert s == server.schedules[(CLOCK, "ping")]
    assert (s["owner"], s["interval_secs"], s["next_run"]) == (ALICE, 45.0, 1045.0)

    with Store(path) as fresh:  # reopen store to simulate restart
        loaded = Server.load(fresh, Runtime(pool), clock=lambda: clock[0])
        assert loaded.db.tasks == [row]
        assert loaded.schedules == {(CLOCK, "ping"): s}
        clock[0] = 1010.0
        [(_task, outcome)] = loaded.run_pending()
        assert outcome == ("done", None) and loaded.drain() == [(ALICE, "ping")]
        assert fresh.all_tasks() == [] == loaded.db.tasks
        clock[0] = 1045.0
        [(_task, outcome)] = loaded.run_schedules()
        assert outcome == ("done", None)
        assert fresh.all_schedules()[0]["next_run"] == 1090.0


COUNTDOWN = """
def countdown():
    for n in [3, 2, 1]:
        this.tick(n)
    player.tell('liftoff!')
    return this.ticks
"""

TICK = """
def tick(n):
    this.ticks.append(n)  # stored, with the task, when it suspends
    player.tell('T-minus ' + str(n))
    suspend(0)  # suspends with two frames on the stack: countdown -> tick
"""


def test_a_task_restored_from_its_row_runs_to_the_end(pool, server, store, db, path):
    db.add_prop(CLOCK, "ticks", [], owner=ALICE)
    add_verb(db, CLOCK, COUNTDOWN)
    add_verb(db, CLOCK, TICK)
    assert server.command(ALICE, CLOCK, "countdown") == ("suspended", 0.0)
    assert server.drain() == [(ALICE, "T-minus 3")]
    [task_id] = [row["id"] for row in store.all_tasks()]

    heard, outcomes, ticks = [], [], []
    while True:  # reload fresh store, DB, and server at every suspend hop
        with Store(path) as hop:
            db = hop.load()
            ticks.append(db.get_value(CLOCK, "ticks"))
            if not db.tasks:
                assert hop.all_tasks() == []
                break
            assert [row["id"] for row in hop.all_tasks()] == [task_id]  # single row updated in place
            server = Server(db, Runtime(pool), store=hop)
            for task, outcome in server.run_pending(now=db.tasks[0]["resume_at"]):
                assert task.player == ALICE
                outcomes.append(outcome)
            heard += lines_for(server, ALICE)

    assert heard == ["T-minus 2", "T-minus 1", "liftoff!"]
    assert outcomes == [("suspended", 0.0), ("suspended", 0.0), ("done", [3, 2, 1])]
    assert ticks == [[3], [3, 2], [3, 2, 1], [3, 2, 1]]
