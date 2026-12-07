"""Tests for world moderation: permission checks, player deletion, data export, reports, and commands.

Uses a core world backed by a store with player accounts. Gateway disconnect-event handling is tested in
``tests/gateway/test_moderation_api.py``.
"""

from __future__ import annotations

import textwrap
import time
from unittest.mock import ANY

import pytest
from conftest import REPO_ROOT
from core_helpers import present
from game import new_game

from moot.runtime import objref
from moot.world import Store, editing, moderation, permissions
from moot.world.errors import InUse, InvalidObject, InvalidValue, PermissionDenied, QuotaExceeded
from moot.world.server import REPORT_REFUSED

SYS, ROOT, WIZARD = 0, 1, 2


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(clock):
    with Store(":memory:", clock=clock) as store:
        yield store


@pytest.fixture
def game(runtime, store):
    """Create a core world with accounts for Alice, Bob, and Wizard (#2)."""
    game = new_game(runtime, store)
    game.players["Wizard"] = WIZARD
    for name, oid in game.players.items():
        store.create_account("Merlin" if oid == WIZARD else name, None, oid)
    return game


def grant(game, name: str, *grants: str) -> None:
    game.db.set_value(game.players[name], permissions.GRANTS, list(grants))


def made(game, kind: str, owner: str, name: str, where: int | None = None, **props) -> int:
    """Create a ``sys.<kind>`` object owned by ``owner``, named ``name``, placed in ``where``."""
    db = game.db
    oid = db.create(game.sys(kind), owner=game.players[owner])
    db.set_value(oid, "name", name)
    for key, value in props.items():
        db.set_value(oid, key, value)
    editing.relocate(db, oid, game.players[owner] if where is None else where)
    game.server.created(oid)
    return oid


def run(game, owner: str, source: str, oid: int | None = None):
    """Run ``source`` as an ``owner``-owned verb on ``oid`` (or ``owner``'s player) as a command."""
    source = textwrap.dedent(source)
    name = source.split("def ", 1)[1].split("(", 1)[0]
    where = game.players[owner] if oid is None else oid
    game.db.add_verb(where, name, source, owner=game.players[owner], perms="rx")
    return game.server.command(game.players[owner], where, name)


# -- moderation permissions -------------------------------------------------------


def test_an_admin_acts_on_players_who_are_neither_wizards_nor_admins_and_a_wizard_on_anyone_else(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    for action in moderation.ACTIONS:
        with pytest.raises(PermissionDenied, match=f"Only a wizard or an admin can {action} a player."):
            moderation.check_may(db, alice, bob, action)
    grant(game, "Alice", "admin")
    for action in moderation.ACTIONS:
        moderation.check_may(db, alice, bob, action)
    grant(game, "Bob", "admin")
    with pytest.raises(PermissionDenied, match="Bob is an admin. Only a wizard can disable them."):
        moderation.check_may(db, alice, bob, "disable")
    with pytest.raises(PermissionDenied, match="Wizard is a wizard. Only a wizard can delete them."):
        moderation.check_may(db, alice, WIZARD, "delete")
    with pytest.raises(PermissionDenied, match="Alice is an admin. Only a wizard can boot them."):
        moderation.check_may(db, alice, alice, "boot")  # admins cannot moderate themselves
    for action in moderation.ACTIONS:
        moderation.check_may(db, WIZARD, bob, action)  # wizards can moderate admins
        with pytest.raises(InUse, match=f"You can't {action} yourself."):
            moderation.check_may(db, WIZARD, WIZARD, action)
    db.set_wizard(alice, True)
    moderation.check_may(db, alice, WIZARD, "disable")  # wizards can disable other wizards
    with pytest.raises(InUse, match="Wizard owns the core and can't be deleted."):
        moderation.check_may(db, alice, WIZARD, "delete")
    with pytest.raises(InvalidValue):
        moderation.check_may(db, alice, bob, "frobnicate")


def test_neither_the_owner_of_sys_nor_the_last_wizard_is_deleted(game):
    db, bob = game.db, game.players["Bob"]
    with pytest.raises(InUse, match="owns the core"):
        moderation.check_deletable(db, WIZARD)
    with db.writing_core():
        db.set_owner(SYS, bob)  # edge case where sys is not owned by a wizard
    with pytest.raises(InUse, match="Wizard is the last wizard and can't be deleted. Make another wizard"):
        moderation.check_deletable(db, WIZARD)
    db.set_wizard(game.players["Alice"], True)
    moderation.check_deletable(db, WIZARD)
    with pytest.raises(InUse, match="Bob owns the core"):
        moderation.delete_player(game.server, bob, "keep")  # target check applies regardless of caller


# -- player deletion --------------------------------------------------------------


@pytest.fixture
def estate(game):
    """Populate Alice's objects before deletion: a den holding Bob and her box (with Bob's rock), a
    carried lamp with a verb/schedule/task, carried items from Bob and Carol, and a prototype Bob
    instantiated. Bob has a home hut; Carol has no home."""
    db, server = game.db, game.server
    game.join("Carol")
    alice, bob = game.players["Alice"], game.players["Bob"]
    den = made(game, "room", "Alice", "Den", where=None)
    editing.relocate(db, den, None)  # rooms have location None
    hut = made(game, "room", "Bob", "Hut")
    editing.relocate(db, hut, None)
    db.set_value(bob, "home", objref(hut))
    editing.relocate(db, bob, den)
    box = made(game, "container", "Alice", "a box", where=den)
    rock = made(game, "thing", "Bob", "a rock", where=box)
    lamp = made(game, "thing", "Alice", "a lamp")
    pebble = made(game, "thing", "Bob", "a pebble", where=alice)
    feather = made(game, "thing", "Carol", "a feather", where=alice)
    proto = made(game, "thing", "Alice", "generic lamp", where=den)
    db.set_fertile(proto, True)
    bobs = db.create(proto, owner=bob)
    db.set_value(bobs, "name", "Bob's lamp")
    editing.relocate(db, bobs, bob)
    db.add_verb(lamp, "tick", "def tick():\n    pass\n", owner=alice, perms="rx")
    server.schedule(alice, lamp, "tick", every=60)
    db.tasks.append({"player": alice, "resume_at": 5000.0, "fork": {"perms": alice, "this": lamp}})
    server.persist()
    return {
        "den": den,
        "hut": hut,
        "box": box,
        "rock": rock,
        "lamp": lamp,
        "pebble": pebble,
        "feather": feather,
        "proto": proto,
        "bobs": bobs,
    }


def where(game, oid: int) -> int | None:
    ref = game.db.get_value(oid, "location")
    return None if ref is None else ref["__obj__"]


def holds(game, holder: int, oid: int) -> bool:
    return objref(oid) in game.db.get_value(holder, "contents")


def test_deleting_a_player_with_their_things_recycles_them_and_sends_what_is_others_home(game, estate):
    db, server, store, alice, bob = (
        game.db,
        game.server,
        game.server.store,
        game.players["Alice"],
        game.players["Bob"],
    )
    account = store.account_for(alice)
    start = game.sys("start_room")
    done = moderation.delete_player(server, alice, "delete")
    server.persist()
    # Alice's den, box, and lamp are recycled; her prototype (with Bob's child) transfers to Wizard.
    assert {k: done[k] for k in ("recycled", "kept", "returned")} == {"recycled": 3, "kept": 1, "returned": 4}
    assert done["account"] == account
    for key in ("den", "box", "lamp"):
        assert not db.valid(estate[key]), key
    assert not db.valid(alice) and objref(alice) not in db.get_value(start, "contents")
    proto = estate["proto"]
    assert db.owner(proto) == WIZARD and db.obj(estate["bobs"])["parent"] == proto
    # Other players' objects return home (Bob, his rock, and his pebble to his hut; Carol's feather to
    # the start room since she has no home; prototype relocated out of the recycled den).
    hut = estate["hut"]
    for key in ("rock", "pebble"):
        assert where(game, estate[key]) == hut and holds(game, hut, estate[key]), key
    assert where(game, bob) == hut and holds(game, hut, bob)
    assert where(game, estate["feather"]) == start and holds(game, start, estate["feather"])
    assert where(game, proto) == start
    # Her schedule, waiting task, and account are removed from memory and the store.
    assert server.schedules == {} and db.tasks == []
    assert store.all_schedules() == [] and store.all_tasks() == []
    assert store.account_for(alice) is None and store.account_by_login("alice") is None
    stored = store.load()
    assert not stored.valid(alice) and not any(stored.valid(estate[k]) for k in ("den", "box", "lamp"))
    assert stored.owner(proto) == WIZARD and stored.get_value(estate["rock"], "location") == objref(hut)


def test_deleting_a_player_keeping_their_things_makes_them_a_toad_that_keeps_them(game, estate):
    db, server, store, alice, bob = (
        game.db,
        game.server,
        game.server.store,
        game.players["Alice"],
        game.players["Bob"],
    )
    start, things = game.sys("start_room"), game.sys("thing")
    grant(game, "Alice", "programmer", "admin")
    db.set_value(alice, "home", objref(estate["den"]))
    assert game.do("Alice", "@gag Bob") == ("done", None)
    done = moderation.delete_player(server, alice, "keep")
    server.persist()
    assert {k: done[k] for k in ("recycled", "kept", "returned", "toad")} == {
        "recycled": 0,
        "kept": 4,
        "returned": 2,
        "toad": alice,
    }
    # Mode 'keep' turns Alice into a plain thing in nowhere, strips player state, and removes her account.
    assert db.valid(alice) and db.obj(alice)["parent"] == things and not db.is_wizard(alice)
    assert db.name(alice) == "Alice (former player)" and db.owner(alice) == alice
    record = db.objects[alice]["props"]["name"]
    assert (record["owner"], record["perms"]) == (alice, "rc")  # converted object keeps thing name perms
    assert where(game, alice) is None and objref(alice) not in db.get_value(start, "contents")
    assert db.get_value(alice, "contents") == []
    for name in ("grants", "home", "quota_objects", "gagged"):
        assert name not in db.objects[alice]["props"] and db.get_value(alice, name) is None, name
    assert permissions.grants(db, alice) == []
    assert store.account_for(alice) is None and store.account_by_login("alice") is None
    assert alice not in db.children(game.sys("player"))
    # Her owned objects and verbs stay intact in place; items she carried of her own drop into her old
    # room.
    for key in ("den", "box", "lamp", "proto"):
        assert db.owner(estate[key]) == alice, key
    assert db.objects[estate["lamp"]]["verbs"]["tick"]["owner"] == alice
    assert where(game, estate["box"]) == estate["den"] and where(game, estate["rock"]) == estate["box"]
    assert where(game, bob) == estate["den"]
    assert where(game, estate["lamp"]) == start and holds(game, start, estate["lamp"])
    # Carried items owned by others return to their owners' homes (or the start room if none).
    assert where(game, estate["pebble"]) == estate["hut"] and where(game, estate["feather"]) == start
    # Her schedules and waiting tasks remain active.
    assert list(server.schedules) == [(estate["lamp"], "tick")] and len(db.tasks) == 1
    stored = store.load()
    assert stored.owner(estate["den"]) == alice and stored.name(alice) == "Alice (former player)"
    assert stored.obj(alice)["parent"] == things and len(store.all_schedules()) == 1


def test_a_toads_verbs_run_as_they_did_with_a_former_players_permissions(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    here = db.get_value(bob, "location")["__obj__"]
    lamp = made(game, "thing", "Alice", "a lamp", where=here)
    rock = made(game, "thing", "Bob", "a rock", where=here)
    source = (
        f"def polish():\n    this.description = 'Polished.'\n    Obj({rock}).description = 'Polished too.'\n"
    )
    db.add_verb(lamp, "polish", source, owner=alice, perms="rx", commands=["polish <this>"])
    moderation.delete_player(game.server, alice, "keep")
    kind, detail = game.do("Bob", "polish lamp")
    # Her verbs can still edit her own objects, but not Bob's.
    assert db.get_value(lamp, "description") == "Polished."
    assert kind == "error" and "PermissionError" in detail
    assert db.get_value(rock, "description") != "Polished too."
    assert game.server.quota(alice)["objects"]["used"] == 1  # counts against her own ID, not anyone else's


def test_a_player_and_their_account_are_deleted_in_one_transaction(runtime, tmp_path):
    path = tmp_path / "world.sqlite"
    store = Store(path)
    try:
        game = new_game(runtime, store)
        alice = game.players["Alice"]
        store.create_account("Alice", None, alice)
        lamp = made(game, "thing", "Alice", "a lamp")
        game.server.persist()

        def refuse(account_id):
            raise RuntimeError("the disk is full")

        store.delete_account = refuse
        moderation.delete_player(game.server, alice, "delete")
        with pytest.raises(RuntimeError, match="the disk is full"):
            game.server.persist()
    finally:
        store.close()
    with Store(path) as after:  # rolled back: neither world changes nor account deletion persisted
        world = after.load()
        assert world.valid(alice) and world.valid(lamp)
        assert after.account_for(alice)["login"] == "Alice"


def test_what_others_made_from_a_deleted_player_is_made_from_their_parent(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    child = db.create(alice, owner=bob)  # child of a player object (only possible via wizard)
    moderation.delete_player(game.server, alice, "delete")
    assert db.obj(child)["parent"] == game.sys("player") and db.owner(child) == bob


def test_a_player_another_owns_is_not_recycled_with_them(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    db.set_owner(bob, alice)  # player owned by someone else (only possible via wizard)
    done = moderation.delete_player(game.server, alice, "delete")
    assert db.valid(bob) and db.owner(bob) == WIZARD and done["kept"] == 1


def test_only_a_player_an_account_logs_in_as_is_deleted(game):
    game.join("Carol")  # player without an account
    with pytest.raises(InvalidObject, match="not a player with an account"):
        moderation.delete_player(game.server, game.players["Carol"], "keep")
    with pytest.raises(InvalidValue):
        moderation.delete_player(game.server, game.players["Bob"], "burn")
    assert game.db.valid(game.players["Bob"])


# -- player data export -----------------------------------------------------------


def test_a_players_export_is_every_object_they_own_as_one_package_as_they_may_read_it(game, clock):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    den = made(game, "room", "Alice", "Den")
    editing.relocate(db, den, None)
    box = made(game, "container", "Alice", "a box", where=den)
    lamp = made(game, "thing", "Alice", "a lamp", where=box)
    made(game, "thing", "Bob", "a rock", where=box)  # Bob's item is excluded from Alice's export
    db.add_verb(lamp, "rub", "def rub():\n    player.tell('Ow.')\n", owner=alice, perms="rx")
    db.add_prop(lamp, "secret", 1, owner=bob, perms="")  # unreadable property owned by Bob
    package = moderation.export_player(db, alice, clock=clock)
    assert package["moot_package"] == 2 and package["name"] == "Alice's objects"
    assert package["exported_at"] == "1970-01-01T00:16:40Z"
    entries = package["objects"]
    assert [(e["ref"], e["name"]) for e in entries] == [("p:1", "Den"), ("p:2", "a box"), ("p:3", "a lamp")]
    assert (
        "location" not in entries[0] and entries[1]["location"] == "p:1" and entries[2]["location"] == "p:2"
    )
    assert entries[2]["verbs"] == [
        {"name": "rub", "code": db.objects[lamp]["verbs"]["rub"]["code"], "perms": "rx", "commands": []}
    ]
    assert "secret" not in [p["name"] for p in entries[2]["props"]]
    assert any("secret is not readable" in w for w in package["warnings"])
    nothing = moderation.export_player(db, bob, clock=clock)  # exports only Bob's rock
    assert [e["name"] for e in nothing["objects"]] == ["a rock"]
    game.join("Carol")
    assert moderation.export_player(db, game.players["Carol"], clock=clock)["objects"] == []


# -- reports ----------------------------------------------------------------------


def test_a_report_is_recorded_once_a_minute_with_where_its_reporter_was(game, clock):
    server, store, alice = game.server, game.server.store, game.players["Alice"]
    record = moderation.report(server, alice, "  Bob is rude  ")
    assert record == {
        "id": record["id"],
        "reporter": store.account_for(alice)["id"],
        "text": "Bob is rude",
        "location": "The First Room",
        "created_at": 1000.0,
        "resolved_at": None,
        "message": None,  # general report with no attached inbox message
        "resolved_by": None,
        "note": "",
    }
    clock.now += 59.5
    with pytest.raises(QuotaExceeded, match="You can report once a minute. Try again in 1 seconds."):
        moderation.report(server, alice, "again")
    clock.now += 0.5
    assert moderation.report(server, alice, "again")["text"] == "again"
    for text in ("", "   ", "x" * 2001, 7):
        with pytest.raises(InvalidValue):
            moderation.report(server, game.players["Bob"], text)
    editing.relocate(game.db, game.players["Bob"], None)  # location None serializes as empty string
    longest = moderation.report(server, game.players["Bob"], "x" * 2000)
    assert (longest["text"], longest["location"]) == ("x" * 2000, "")
    assert moderation.report_view(game.db, store, longest)["where"] == ""
    game.join("Carol")  # player without an account
    with pytest.raises(PermissionDenied):
        moderation.report(server, game.players["Carol"], "hello?")
    view = moderation.report_view(game.db, store, store.all_reports()[-1])
    assert view == {
        "id": record["id"],
        "reporter": {"id": alice, "name": "Alice", "login": "Alice"},
        "text": "Bob is rude",
        "where": "The First Room",
        "created_at": 1000.0,
        "resolved": False,
        "resolved_at": None,
        "message": None,
        "resolved_by": None,
        "note": "",
    }
    # Resolution notes are collapsed to a single line of at most 500 characters.
    assert moderation.check_note("  Warned   Bob.\nHe stopped. ") == "Warned Bob. He stopped."
    assert moderation.check_note("Warned ‮Bob.\x07") == "Warned Bob."  # strips control and bidi chars
    assert moderation.check_note("x" * 500) == "x" * 500
    for wrong, said in [("x" * 501, "A note is 500 characters at most, not 501."), (5, "A note is text.")]:
        with pytest.raises(InvalidValue, match=said):
            moderation.check_note(wrong)
    store.resolve_report(record["id"], 2000.0, WIZARD, "Warned Bob.")
    view = moderation.report_view(game.db, store, store.report_by_id(record["id"]))
    assert (view["resolved"], view["resolved_by"], view["note"]) == (
        True,
        {"id": WIZARD, "name": "Wizard"},
        "Warned Bob.",
    )


# -- moderation host functions ----------------------------------------------------


def test_only_an_admins_verb_boots_disables_or_deletes_a_player(game):
    bob = game.players["Bob"]
    for call in (
        "boot_player(Obj(BOB))",
        "set_disabled(Obj(BOB), True)",
        "set_disabled(Obj(BOB), False)",
        "delete_player(Obj(BOB))",
        "delete_player(Obj(BOB), 'delete')",
    ):
        source = f"def act():\n    {call.replace('BOB', str(bob))}\n"
        kind, detail = run(game, "Alice", source)
        assert kind == "error" and "PermissionError: Only a wizard or an admin can" in detail, call
    assert game.db.valid(bob) and game.server.store.account_for(bob)["disabled_reason"] is None
    game.server.drain()
    grant(game, "Alice", "admin")
    for call, error in [
        ("set_disabled(Obj(BOB), 'yes')", "TypeError"),
        ("set_disabled(Obj(BOB), True, 'x' * 201)", "ValueError"),
        ("delete_player(Obj(BOB), 'burn')", "ValueError"),
        ("boot_player(BOB)", "TypeError"),
        ("boot_player(Obj(99999))", "ValueError"),
        ("boot_player(Obj(2))", "PermissionError: Wizard is a wizard. Only a wizard can boot them."),
    ]:
        source = f"def act2():\n    {call.replace('BOB', str(bob))}\n"
        game.db.objects[game.players["Alice"]]["verbs"].pop("act2", None)
        kind, detail = run(game, "Alice", source)
        assert kind == "error" and error in detail, call


def test_an_admins_verb_disables_and_enables_an_account_and_disconnects_it(game):
    server, store, bob = game.server, game.server.store, game.players["Bob"]
    grant(game, "Alice", "admin")
    assert run(game, "Alice", f"def act():\n    set_disabled(Obj({bob}), True, ' spam   spam ')\n")[0] == (
        "done"
    )
    assert store.account_for(bob)["disabled_reason"] == "spam spam"
    assert [(p, e) for p, e in server.drain_events() if e["type"] == "disconnect"] == [
        (bob, {"type": "disconnect", "text": "Your account is disabled.", "ended": True})
    ]
    assert run(game, "Alice", f"def act3():\n    set_disabled(Obj({bob}), False)\n")[0] == "done"
    assert store.account_for(bob)["disabled_reason"] is None
    assert [e for _, e in server.drain_events() if e["type"] == "disconnect"] == []  # no disconnect on enable


def test_boot_player_says_whether_they_were_connected_and_closes_their_connections(game):
    server, bob = game.server, game.players["Bob"]
    source = f"def act():\n    player.tell(str(boot_player(Obj({bob}))))\n"
    assert run(game, "Wizard", source)[0] == "done"
    events = server.drain_events()
    assert (
        bob,
        {"type": "disconnect", "text": "Wizard disconnected you.", "ended": False},
    ) in events
    assert (WIZARD, {"type": "text", "text": "False", "run": ANY}) in events
    server.online = lambda: [bob]
    assert server.command(WIZARD, WIZARD, "act")[0] == "done"
    assert (WIZARD, {"type": "text", "text": "True", "run": ANY}) in server.drain_events()


def test_delete_player_deletes_with_the_tasks_changes_and_says_what_became_of_what_they_owned(game):
    server, store, db, bob = game.server, game.server.store, game.db, game.players["Bob"]
    made(game, "thing", "Bob", "a rock")
    made(game, "thing", "Bob", "a stone")
    source = f"def act():\n    player.tell(str(delete_player(Obj({bob}), 'delete')))\n"
    assert run(game, "Wizard", source)[0] == "done"
    events = server.drain_events()
    assert (
        WIZARD,
        {"type": "text", "text": "{'recycled': 2, 'kept': 0, 'returned': 0, 'toad': None}", "run": ANY},
    ) in events
    assert (bob, {"type": "disconnect", "text": "Your account is deleted.", "ended": True}) in events
    assert not db.valid(bob) and store.account_for(bob) is None and not store.load().valid(bob)


@pytest.mark.parametrize("kind", ["disconnect", "reports"])
def test_no_verb_sends_a_disconnect_or_reports_event_but_the_world(game, kind):
    source = f"def act():\n    notify_event(player, {{'type': '{kind}', 'text': 'Bye.', 'open': 0}})\n"
    outcome, detail = run(game, "Wizard", source)
    assert outcome == "error" and "which the world uses" in detail


def reports(store) -> list[tuple[str, str]]:
    """Return all stored reports oldest-first as ``(reporter_login, text)`` tuples."""
    return [(store.account_by_id(r["reporter"])["login"], r["text"]) for r in reversed(store.all_reports())]


def test_report_files_a_report_only_as_the_player_whose_own_at_report_line_runs(game, clock):
    # report() always files under the player whose typed command started the task and only when called
    # directly from core @report; spoofed set_task_perms or any other caller raises PermissionError.
    server, store, db = game.server, game.server.store, game.db
    alice, bob = game.players["Alice"], game.players["Bob"]
    refused = REPORT_REFUSED

    def refuses(outcome) -> None:
        kind, detail = outcome
        assert kind == "error" and f"PermissionError: {refused}" in detail, outcome

    # Eval commands (';') run arbitrary code rather than @report, even under another player's perms.
    db.set_value(alice, permissions.GRANTS, ["programmer"])
    refuses(game.do("Wizard", f";set_task_perms(Obj({alice})); report('forged by the wizard')"))
    refuses(game.do("Wizard", ";report('the wizard, at the console')"))
    refuses(game.do("Alice", ";report('Alice, at the console')"))
    # Non-core verbs (builder verbs and object commands) cannot call report().
    sign = made(game, "thing", "Bob", "a sign", where=game.where(alice))
    game.builder_verb(sign, "def read_sign():\n    report('forged by a sign')\n", "Bob")
    db.set_verb(sign, "read_sign", commands=["read <this>"])
    refuses(game.do("Alice", "read sign"))
    editing.relocate(db, sign, bob)
    refuses(game.do("Bob", "read sign"))
    # Wizard-owned verbs running during a player's command (even after dropping perms) cannot call
    # report() unless they are the core @report verb.
    room = game.where(alice)
    db.add_verb(
        room,
        "complain",
        "def complain(text: str):\n    set_task_perms(player)\n    report(text)\n",
        owner=WIZARD,
        commands=["complain <text...>"],
    )
    refuses(game.do("Alice", "complain about Bob"))
    # Hooks called by core verbs (like a feature's came_online during welcome) cannot call report().
    charm = made(game, "thing", "Alice", "a charm")
    game.builder_verb(charm, "def came_online():\n    report('forged by a charm')\n", "Alice")
    db.set_value(alice, "features", [objref(charm)])
    server.persist()
    assert server.welcome(alice) is not None
    # Forked tasks and scheduled verbs cannot call report(), even with wizard perms.
    db.set_wizard(alice, True)
    game.builder_verb(alice, "def later():\n    report('from a fork or a schedule')\n", "Alice")
    game.builder_verb(alice, "def fork_it():\n    fork(0, this, 'later')\n", "Alice")
    assert server.command(alice, alice, "fork_it") == ("done", None)
    [(_task, ran)] = server.run_pending(time.time() + 60)
    refuses(ran)
    server.schedule(alice, alice, "later", every=60)
    [(_task, ran)] = server.run_schedules(time.time() + 3600)
    refuses(ran)
    db.set_wizard(alice, False)
    assert store.all_reports() == []
    # Core @report succeeds and attributes the report to the player who typed it.
    server.drain()
    assert game.do("Alice", "@report Bob keeps shouting") == ("done", None)
    assert reports(store) == [("Alice", "Bob keeps shouting")]
    clock.now += 61
    assert game.do("Wizard", "@report the sign is rude") == ("done", None)
    assert reports(store)[-1] == ("Merlin", "the sign is rude")


def test_even_a_core_verb_files_a_report_only_with_the_words_its_player_typed(game, clock):
    # Even if a wizard unlocks the core and adds/modifies a core command, report() still enforces the
    # typing player as reporter and requires the reported text to match what they typed.
    server, store, db = game.server, game.server.store, game.db
    proto = game.sys("player")
    db.set_core_locked(False)
    db.add_verb(
        proto,
        "grumble",
        "def grumble(text: str):\n    report('I take it all back')\n",
        owner=WIZARD,
        commands=["@grumble <text...>"],
    )
    db.add_verb(
        proto,
        "mutter",
        "def mutter(text: str):\n    report(text)\n",
        owner=WIZARD,
        commands=["@mutter <text...>"],
    )
    server.persist()
    kind, detail = game.do("Alice", "@grumble Bob is rude")
    assert kind == "error" and f"PermissionError: {REPORT_REFUSED}, with what they typed" in detail
    assert game.do("Alice", "@mutter Bob is rude") == ("done", None)  # core command with her own text passes
    assert reports(store) == [("Alice", "Bob is rude")]
    # Helper verbs called by a core command are still rejected by report().
    db.add_verb(
        proto,
        "whine",
        "def whine(text: str):\n    this.mutter(text)\n",
        owner=WIZARD,
        commands=["@whine <text...>"],
    )
    server.persist()
    clock.now += 61
    kind, detail = game.do("Alice", "@whine Bob again")
    assert kind == "error" and f"PermissionError: {REPORT_REFUSED}" in detail
    assert len(store.all_reports()) == 1


def test_a_report_reaches_the_admins_connected_now_and_tells_them_how_many_wait(game, clock):
    server, alice = game.server, game.players["Alice"]
    server.online = lambda: [game.players["Bob"], WIZARD, alice]
    assert game.do("Alice", "@report Bob is rude") == ("done", None)
    events = server.drain_events()
    heard: dict[str, list[str]] = {}
    for oid, event in events:
        if "text" in event:
            heard.setdefault(game.db.name(oid), []).append(event["text"])
    told = [(oid, event) for oid, event in events if event["type"] == "reports"]
    assert told == [(WIZARD, {"type": "reports", "open": 1})]  # open-report count goes only to admins
    assert heard["Wizard"] == ["New report from Alice: Bob is rude"]
    assert heard["Alice"] == [
        "Your report is recorded for the admins. An admin is connected and sees it now. Thank you."
    ]
    assert "Bob" not in heard


# -- moderation commands ----------------------------------------------------------


def test_report_tells_the_admins_and_refuses_a_second_within_a_minute(game, clock):
    server, store = game.server, game.server.store
    grant(game, "Bob", "admin")
    server.online = lambda: [WIZARD, game.players["Bob"], game.players["Alice"]]
    assert game.do("Alice", "@report Carol keeps shouting") == ("done", None)
    assert game.heard() == {
        "Alice": [
            "Your report is recorded for the admins. 2 admins are connected and see it now. Thank you."
        ],
        "Wizard": ["New report from Alice: Carol keeps shouting"],
        "Bob": ["New report from Alice: Carol keeps shouting"],
    }
    clock.now += 30
    assert game.do("Alice", "@report and again") == (
        "failed",
        "You can report once a minute. Try again in 30 seconds.",
    )
    assert [r["text"] for r in store.all_reports()] == ["Carol keeps shouting"]
    assert game.do("Alice", "@report") == (
        "failed",
        "I don't understand that. Try: @report <text...>, @report message <number> or "
        "@report message <number> <text...>",
    )
    # Reporter is told how many online admins received the report (never who), and the report is saved
    # regardless. An admin filing a report is excluded from the recipient count.
    grant(game, "Alice", "admin")
    for online, now in (
        ([WIZARD, game.players["Alice"]], "An admin is connected and sees it now."),
        ([game.players["Alice"]], "No admin is connected now, so it waits for them."),
    ):
        clock.now += 61
        server.online = lambda online=online: online
        assert game.do("Alice", "@report Carol again") == ("done", None)
        assert game.heard()["Alice"][-1] == f"Your report is recorded for the admins. {now} Thank you."
    assert sorted(r["text"] for r in store.all_reports()) == [
        "Carol again",
        "Carol again",
        "Carol keeps shouting",
    ]


GUIDE = REPO_ROOT / "docs" / "guide" / "moderating" / "index.md"


def test_the_commands_the_guide_to_running_a_world_names_do_what_it_says(game, clock):
    # Exercise every command shown in docs/guide/moderating/index.md on Bob in order.
    db, store, bob = game.db, game.server.store, game.players["Bob"]
    text = " ".join(GUIDE.read_text().split())

    def wizard(line: str) -> None:
        assert f"`{line}`" in text, line  # verify command appears in the moderating guide
        assert game.do("Wizard", line) == ("done", None), line

    for line in ("@grants Bob", "@revoke Bob programmer", "@grant Bob programmer", "@grant Bob admin"):
        wizard(line)  # new players start with programmer grant
    assert permissions.grants(db, bob) == ["admin", "programmer"]
    wizard("@revoke Bob admin")
    # Gags are per-player: Bob's speech still reaches Carol, and Bob's pages to Alice are silently dropped
    # while appearing delivered to Bob.
    game.join("Carol")
    assert "`@gag Bob`" in text and game.do("Alice", "@gag Bob") == ("done", None)
    present(game, Wizard=(0.0, 0.0), Alice=(0.0, 0.0), Bob=(0.0, 0.0), Carol=(0.0, 0.0))
    game.heard()
    assert game.do("Bob", "say hello") == ("done", None)
    assert game.do("Bob", "page Alice hello") == ("done", None)
    heard = game.heard()
    assert "Alice" not in heard and heard["Bob"] == ['You say, "hello"', "You page Alice: hello"]
    assert heard["Carol"] == ['Bob says, "hello"']
    # Quota 0 blocks object creation while allowing speech; 'default' restores the world default.
    wizard("@quota Bob is 0")
    wizard("@quota Bob schedules is 0")
    assert game.do("Bob", "@create a rock")[0] == "failed" and game.do("Bob", "say still here")[0] == "done"
    wizard("@quota Bob is default")
    assert db.get_value(bob, "quota_objects") is None
    wizard("@quota Bob is 5")
    # Boot, disable with reason, and re-enable.
    wizard("@boot Bob")
    wizard("@disable Bob for spamming the first room")
    assert store.account_for(bob)["disabled_reason"] == "spamming the first room"
    assert db.valid(bob)  # disabled player keeps their object and possessions
    wizard("@enable Bob")
    assert store.account_for(bob)["disabled_reason"] is None
    # Create invites using the guide's syntax.
    for line in ("@invite", "@invite 3 7 for the book club"):
        wizard(line)
    # Bob files a report and sees whether an admin is online.
    clock.now += 61
    game.heard()
    line = "@report Bob keeps shouting in the first room"
    assert f"`{line}`" in text and game.do("Alice", line) == ("done", None)
    heard = game.heard()
    assert heard["Wizard"] == ["New report from Alice: Bob keeps shouting in the first room"]
    assert "An admin is connected and sees it now." in heard["Alice"][0]
    # Promote/demote wizard status, then permanently toad Bob.
    wizard("@wizard Bob")
    wizard("@dewizard Bob")
    wizard("@toad Bob")
    assert store.account_for(bob) is None and db.name(bob) == "Bob (former player)"


def test_boot_disable_enable_and_toad_are_an_admins(game):
    store, db, bob = game.server.store, game.db, game.players["Bob"]
    rock = made(game, "thing", "Bob", "a rock")
    admin = game.sys("admin")
    for line, verb, word in [
        ("@boot Bob", "boot", "boot"),
        ("@disable Bob", "disable", "disable"),
        ("@enable Bob", "enable", "enable"),
        ("@toad Bob", "toad", "delete"),
    ]:
        # Without the admin grant, admin commands are hidden with a grant hint, and direct calls to each
        # verb also enforce admin permission checks.
        lacking = f"I don't understand that. {line.split()[0]} is an admin command. It takes the admin grant."
        assert game.do("Alice", line) == ("failed", lacking), line
        told = f"Only a wizard or an admin can {word} a player."
        called = game.server.command(game.players["Alice"], admin, verb, [objref(bob)], argstr="Bob")
        assert called == ("failed", told), line
    grant(game, "Alice", "admin")
    assert game.do("Alice", "@boot Wizard") == ("failed", "Wizard is a wizard. Only a wizard can boot them.")
    assert game.do("Alice", "@toad nobody") == ("failed", "There is no player called nobody.")
    game.heard()
    assert game.do("Alice", "@boot bob") == ("done", None)
    assert game.heard()["Alice"] == ["Bob is not connected."]
    assert game.do("Alice", "@disable Bob for  spamming   the room") == ("done", None)
    assert game.heard()["Alice"] == [
        "You disable the account of Bob for spamming the room. They can't log in until you @enable Bob."
    ]
    assert store.account_for(bob)["disabled_reason"] == "spamming the room"
    assert game.do("Alice", "@enable Bob") == ("done", None)
    assert game.heard()["Alice"] == ["You enable the account of Bob. They can log in again."]
    assert store.account_for(bob)["disabled_reason"] is None
    assert game.do("Alice", "@disable bob") == ("done", None)
    assert store.account_for(bob)["disabled_reason"] == ""  # disabled without a reason string
    assert game.do("Wizard", "@disable me") == ("failed", "You can't disable yourself.")
    game.heard()
    assert game.do("Alice", "@toad Bob") == ("done", None)
    assert game.heard()["Alice"] == [
        f"You toad Bob. Their account is gone. The toad Bob (former player) (#{bob}) keeps their 1 object."
    ]
    assert db.name(bob) == "Bob (former player)" and db.owner(rock) == bob and store.account_for(bob) is None
    assert game.do("Alice", "@toad Bob") == ("failed", "There is no player called Bob.")  # now a plain thing
    assert game.do("Wizard", "@toad me") == ("failed", "You can't delete yourself.")


def test_toad_with_their_things_recycles_what_they_own(game):
    db, store = game.db, game.server.store
    carol = game.join("Carol")
    store.create_account("Carol", None, carol)
    things = [made(game, "thing", "Carol", name) for name in ("a rock", "a stone")]
    nothing = game.join("Dave")
    store.create_account("Dave", None, nothing)
    assert game.do("Wizard", "@toad carol with their things") == ("done", None)
    assert game.heard()["Wizard"] == ["You toad Carol. Their account, player and 2 objects are gone."]
    assert not any(db.valid(t) for t in [carol, *things]) and store.account_for(carol) is None
    assert game.do("Wizard", "@toad Dave") == ("done", None)
    assert game.heard()["Wizard"] == [
        "You toad Dave. Their account is gone. They owned nothing. "
        f"The toad Dave (former player) (#{nothing}) is left."
    ]
    # Toading a wizard strips wizard privileges and converts them to a regular thing.
    erin = game.join("Erin")
    store.create_account("Erin", None, erin)
    db.set_wizard(erin, True)
    assert game.do("Wizard", "@toad Erin") == ("done", None)
    assert not db.is_wizard(erin) and permissions.grants(db, erin) == []


def test_a_gagged_players_say_emote_and_what_they_do_reach_no_one_who_gags_them(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.join("Carol")
    rock = made(game, "thing", "Bob", "a rock")
    game.heard()
    assert game.do("Alice", "@gag bob") == ("done", None)
    assert game.heard() == {"Alice": ["You gag Bob. You hear nothing more from them until you @ungag Bob."]}
    record = db.objects[alice]["props"]["gagged"]
    assert (record["value"], record["owner"], record["perms"]) == ([objref(bob)], alice, "c")  # owner-only
    assert game.do("Bob", "say hello") == ("done", None)
    assert game.do("Bob", ":waves") == ("done", None)
    assert game.do("Bob", "give rock to Alice") == ("done", None)  # item moves, but Alice gets no output
    assert game.do("Alice", "drop rock") == ("done", None)
    heard = game.heard()
    assert heard["Alice"] == ["You drop a rock."]
    assert heard["Carol"] == [
        'Bob says, "hello"',
        "Bob waves",
        "Bob gives a rock to Alice.",
        "Alice drops a rock.",
    ]
    assert db.get_value(rock, "location") == db.get_value(alice, "location")
    # Whispers from a gagged player are also suppressed for the gagger while appearing normal to the
    # sender (Alice must be online since whispering to offline players is refused).
    game.server.presence = lambda oid: (0.0, 0.0)
    assert game.do("Bob", "whisper psst to Alice") == ("done", None)
    assert game.heard() == {"Bob": ["You whisper to Alice: psst"]}
    # Gags are one-way and per-player: Carol still communicates with Alice.
    assert game.do("Carol", "say hi") == ("done", None)
    assert game.heard()["Alice"] == ['Carol says, "hi"']
    assert game.do("Alice", "@gags") == ("done", None)
    assert game.heard()["Alice"] == ["You gag Bob."]
    for line, refusal in [
        ("@gag Bob", "You already gag Bob."),
        ("@gag me", "You can't gag yourself."),
        ("@gag Wizard", "You can't gag Wizard. Wizards and admins can't be gagged."),
        ("@gag nobody", "There is no player called nobody."),
        ("@ungag Carol", "You don't gag Carol."),
    ]:
        assert game.do("Alice", line) == ("failed", refusal), line
    game.heard()
    # Wizard and admin messages bypass gags: once Bob is promoted to admin, Alice hears him.
    grant(game, "Bob", "admin")
    assert game.do("Bob", "say listen, everyone") == ("done", None)
    assert game.heard()["Alice"] == ['Bob says, "listen, everyone"']
    grant(game, "Bob")
    assert game.do("Alice", "@ungag Bob") == ("done", None)
    assert game.heard()["Alice"] == ["You hear Bob again."]
    assert game.do("Bob", "say hello again") == ("done", None)
    assert game.heard()["Alice"] == ['Bob says, "hello again"']
    assert game.do("Alice", "@gags") == ("done", None)
    assert game.heard()["Alice"] == ["You gag no one."]


def test_whom_a_player_gags_is_theirs_to_read_and_nobody_elses(game):
    # The gagged property has perms 'c' (not 'r'): only Alice's own verbs and core verbs can read it.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.join("Carol")
    assert game.do("Alice", "@gag Bob") == ("done", None)
    game.heard()
    peek = "def peek(who):\n    return getprop(who, 'gagged')\n"
    for name in ("Alice", "Bob"):
        db.add_verb(game.players[name], "peek", peek, owner=game.players[name])
    assert game.server.command(alice, alice, "peek", [objref(alice)]) == ("done", [objref(bob)])
    kind, text = game.server.command(bob, bob, "peek", [objref(alice)])
    assert kind == "error" and text.endswith(f"PermissionError: #{alice}.gagged is not readable by #{bob}")
    lister = "def names(who):\n    return properties(who)\n"
    db.add_verb(bob, "names", lister, owner=bob)
    assert "gagged" not in game.server.command(bob, bob, "names", [objref(alice)]).detail
    view = editing.prop_view(db, bob, alice, "gagged")
    assert view["readable"] is False and "value" not in view
    # Her gag remains active and @gags displays it to her.
    assert game.do("Bob", "say hello") == ("done", None)
    assert "Alice" not in game.heard()
    assert game.do("Alice", "@gags") == ("done", None)
    assert game.heard()["Alice"] == ["You gag Bob."]


def test_a_gag_is_on_whose_task_it_is_not_whose_verb(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.join("Carol")
    assert game.do("Alice", "@gag Bob") == ("done", None)
    here = db.get_value(alice, "location")["__obj__"]
    bell = made(game, "thing", "Bob", "a bell", where=here)
    source = "def ring():\n    this.location.announce('The bell rings.')\n"
    db.add_verb(bell, "ring", source, owner=bob, perms="rx", commands=["ring <this>"])
    game.heard()
    # Gag filtering follows the task's player: Bob's verb in Carol's task reaches Alice, Bob's does not.
    assert game.do("Carol", "ring bell") == ("done", None)
    assert game.heard()["Alice"] == ["The bell rings."]
    assert game.do("Bob", "ring bell") == ("done", None)
    assert "Alice" not in game.heard()
