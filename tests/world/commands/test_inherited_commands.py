"""Tests for inherited verb commands (``commands=None``), API toggles, and shadowed-pattern warnings."""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import objref
from moot.world import editing
from moot.world.commands import commands_of, explain, inherits, shadowed
from moot.world.db import INHERIT
from moot.world.errors import InvalidValue

SYS, ROOT, WIZARD = 0, 1, 2

RUB = "def rub():\n    player.tell('You rub ' + this.name + '.')\n"
PASS_RUB = "def rub():\n    return inherited()\n"


@pytest.fixture
def game(runtime):
    return new_game(runtime)


def lamps(game) -> tuple[int, int, int]:
    """Create Alice's generic lamp and two child lamps overriding ``rub`` (one inheriting, one copying)."""
    db, alice = game.db, game.players["Alice"]
    proto = db.create(game.sys("thing"), owner=alice)
    db.set_value(proto, "name", "a generic lamp")
    db.add_verb(proto, "rub", RUB, owner=alice, perms="rx", commands=["rub <this>"])
    made = []
    for name, commands in (("a brass lamp", INHERIT), ("a tin lamp", ["rub <this>"])):
        lamp = db.create(proto, owner=alice)
        db.set_value(lamp, "name", name)
        db.add_verb(lamp, "rub", PASS_RUB, owner=alice, perms="rx", commands=commands)
        start = game.sys("start_room")
        db.set_value(lamp, "location", objref(start))
        db.set_value(start, "contents", [*db.get_value(start, "contents"), objref(lamp)])
        made.append(lamp)
    return proto, made[0], made[1]


def test_a_change_to_the_commands_reaches_an_override_that_inherits_them_and_not_one_with_its_own(game):
    db = game.db
    proto, brass, tin = lamps(game)
    assert inherits(db.objects[brass]["verbs"]["rub"]) and not inherits(db.objects[tin]["verbs"]["rub"])
    assert commands_of(db, brass, "rub") == (["rub <this>"], proto)
    assert commands_of(db, tin, "rub") == (["rub <this>"], tin)
    for line in ("rub brass lamp", "rub tin lamp"):
        assert game.do("Bob", line) == ("done", None), line
    db.set_verb(proto, "rub", commands=["rub <this>", "polish <this>"])
    assert game.do("Bob", "polish brass lamp") == ("done", None)
    assert game.do("Bob", "polish tin lamp") == ("failed", "I don't understand that.")
    assert game.heard()["Bob"][-2:] == ["You rub a brass lamp.", "I don't understand that."]
    # Inheritance traverses multiple levels of ``commands=None`` overrides.
    small = db.create(brass, owner=game.players["Alice"])
    db.add_verb(small, "rub", PASS_RUB, owner=game.players["Alice"], commands=INHERIT)
    assert commands_of(db, small, "rub") == (["rub <this>", "polish <this>"], proto)
    # Reparenting away from the ancestor defining the verb leaves zero inherited commands.
    db.set_parent(small, game.sys("thing"))
    assert commands_of(db, small, "rub") == ((), None)


def test_at_commands_says_a_pattern_is_inherited_and_one_it_cannot_take(game):
    db = game.db
    proto, brass, tin = lamps(game)
    lines = game.do("Bob", "@commands rub brass lamp")[1]
    assert f"    #{brass}.rub inherits the pattern from #{proto}.rub." in lines
    # Inherited patterns whose slots do not match the override's signature are skipped and explained.
    db.set_verb(proto, "rub", commands=["rub <this>", "rub <this> with <cloth>"])
    lines = game.do("Bob", "@commands rub brass lamp with rag")[1]
    assert (
        f"  no match: #{brass}.rub 'rub <this> with <cloth>' defined on a brass lamp (#{brass}): "
        f"#{brass}.rub cannot "
        f"take this pattern, which it inherits from #{proto}.rub: the verb has no parameter cloth"
    ) in lines


def test_the_editor_warns_of_an_inherited_pattern_a_slot_of_the_verb_cannot_take(game):
    db, server = game.db, game.server
    proto, brass, tin = lamps(game)
    db.set_verb(proto, "rub", commands=["rub <this>", "rub <this> with <cloth>"])
    [said] = server.check_verb(brass, "rub", PASS_RUB)
    assert (said["code"], said["severity"]) == ("command-slot", "error")
    assert said["message"] == (
        f"The command 'rub <this> with <cloth>' of #{proto}.rub cannot run here: the verb has no parameter "
        "cloth."
    )
    # Draft type-checking with inherits=True validates against the ancestor's commands.
    assert server.check_verb(tin, "rub", PASS_RUB, inherits=True) == [{**said}]


def test_inheriting_gives_no_command_scope_that_writing_the_same_patterns_would_not(game):
    # Inheriting commands resolves identically to copying them across held, room, and feature scopes.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    proto = db.create(game.sys("thing"), owner=alice, fertile=True)
    db.set_value(proto, "name", "a generic gizmo")
    zap = "def zap():\n    pass\n"
    patterns = ["zap", "zap <this>", "@boot <this>", "look <this>"]
    db.add_verb(proto, "zap", zap, owner=alice, perms="rx", commands=patterns)
    twins = []
    for commands in (INHERIT, list(patterns)):
        gizmo = db.create(proto, owner=bob)
        db.set_value(gizmo, "name", "a gizmo")
        db.add_verb(gizmo, "zap", zap, owner=bob, perms="rx", commands=commands)
        twins.append(gizmo)

    def resolved(gizmo: int, line: str, featured: bool) -> list[tuple]:
        db.set_value(bob, "contents", [objref(gizmo)])
        db.set_value(gizmo, "location", objref(bob))
        db.set_value(bob, "features", [objref(gizmo)] if featured else [])
        return [
            (c.pattern, c.scope, c.status, c.reason.replace(f"#{gizmo}", "#G"))
            for c in explain(db, bob, line)
        ]

    for line in ("zap", "zap gizmo", "@boot gizmo", "look gizmo", "@boot Alice"):
        for featured in (False, True):
            assert resolved(twins[0], line, featured) == resolved(twins[1], line, featured), (line, featured)
    # Inherited patterns still respect scope precedence and never shadow player, set, or room commands.
    [*_, last] = resolved(twins[0], "look gizmo", False)
    assert last[2] in ("lost", "ignored", "no match") and explain(db, bob, "look gizmo")[0].scope == "room"


def test_an_override_inherits_by_default_and_the_api_toggles_it_both_ways(site, alice):
    den = site.room(alice.player, "The Den")
    room = site.sys("room")
    path = f"/api/objects/{den}/verbs/say"
    assert alice.post(f"{path}/override", {}).json() == {"saved": True, "diagnostics": []}
    view = alice.get(path).json()
    core = alice.get(f"/api/objects/{room}/verbs/say").json()
    generic = {"id": room, "name": "generic room"}
    assert (view["commands"], view["inherits"], view["commands_from"]) == (core["commands"], True, generic)
    assert view["inheritable"] == {"commands": core["commands"], "from": generic}
    assert (core["inherits"], core["commands_from"], core["inheritable"]) == (False, None, None)
    listed = {v["name"]: v for v in alice.get(f"/api/objects/{den}").json()["verbs"]}
    assert (listed["say"]["inherits"], listed["say"]["commands_from"]) == (True, generic)
    # API toggles cleanly between inherited commands and explicit local commands.
    source = view["source"]
    assert (
        alice.put(path, {"source": source, "commands": [*core["commands"], "mutter <text...>"]}).status_code
        == 200
    )
    view = alice.get(path).json()
    assert (view["commands"][-1], view["inherits"], view["commands_from"]) == (
        "mutter <text...>",
        False,
        None,
    )
    assert alice.put(path, {"source": source}).status_code == 200  # omitting both keeps current mode
    assert alice.get(path).json()["inherits"] is False
    assert alice.put(path, {"source": source, "inherits": True}).status_code == 200
    view = alice.get(path).json()
    assert (view["commands"], view["inherits"], view["commands_from"]) == (core["commands"], True, generic)
    # Passing both inherits=True and commands, or inheriting on a non-override verb, returns 400.
    both = alice.put(path, {"source": source, "inherits": True, "commands": []})
    assert (both.status_code, both.json()["error"]) == (
        400,
        "Give a verb its own 'commands', or have it inherit them, not both.",
    )
    hum = alice.put(f"/api/objects/{den}/verbs/hum", {"source": "def hum():\n    pass\n", "inherits": True})
    assert (hum.status_code, hum.json()["error"]) == (
        400,
        f"#{den}.hum overrides no verb, so it has no commands to inherit",
    )
    # POST /api/check with inherits=True checks the draft against ancestor commands.
    check = {"object": den, "verb": "say", "source": "def say():\n    pass\n", "inherits": True}
    [said] = alice.post("/api/check", check).json()["diagnostics"]
    assert (
        said["message"]
        == f"The command 'say <text...>' of #{room}.say cannot run here: the verb has no parameter text."
    )


def test_verb_info_says_whether_a_verb_inherits_its_commands(game):
    db, alice = game.db, game.players["Alice"]
    proto, brass, tin = lamps(game)
    info = "def info(what):\n    return verb_info(what, 'rub')\n"
    db.add_verb(alice, "info", info, owner=alice)
    said = game.server.command(alice, alice, "info", [objref(brass)]).detail
    assert (said["inherits"], said["commands_from"]) == (True, objref(proto))
    said = game.server.command(alice, alice, "info", [objref(tin)]).detail
    assert (said["inherits"], said["commands_from"]) == (False, None)


def test_a_package_carries_a_verb_that_inherits_its_commands(game):
    from moot.world import packages

    db, alice = game.db, game.players["Alice"]
    proto, brass, tin = lamps(game)
    package = packages.export(db, proto, actor=alice)
    by_name = {e["name"]: e for e in package["objects"]}
    assert by_name["a brass lamp"]["verbs"][0]["commands"] is None
    assert by_name["a tin lamp"]["verbs"][0]["commands"] == ["rub <this>"]
    made = packages.import_package(db, package, owner=alice, where=alice, actor=alice)
    copy = made["mapping"][by_name["a brass lamp"]["ref"]]
    assert inherits(db.objects[copy]["verbs"]["rub"])


# -- shadowed-pattern diagnostics -------------------------------------------------------------------------


def test_the_editor_warns_of_a_this_pattern_that_a_command_every_player_has_takes_first(game):
    db, server, alice = game.db, game.server, game.players["Alice"]
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    take = "def take():\n    inherited()\n"
    pick = "def pick(person=None):\n    pass\n"
    words = "def give(words: str):\n    pass\n"
    hook = "Override {} instead, which it calls."
    for verb, source, pattern, said in [
        ("take", take, "take <this>", "every player's 'take <things>' comes first. It calls this verb "
         "anyway, so the pattern can go."),
        ("pick", pick, "get <this>", "every player's 'get <things>' comes first. " + hook.format("take")),
        ("pick", pick, "drop <this>", "every player's 'drop <things>' comes first. " + hook.format("drop")),
        ("pick", pick, "give <this> to <person>", "every player's 'give <things> to <person>' comes first. "
         + hook.format("give")),
        ("pick", pick, "@exam <this>", "every player's '@exam*ine <thing>' comes first. Give it another "
         "command word."),
        ("pick", pick, "@describe <this> as <person>", None),  # different slot type may still run
    ]:  # fmt: skip
        found = shadowed(db, lamp, verb, source, [pattern])
        assert found == ([(pattern, said)] if said else []), pattern
    # Patterns not completely shadowed by a player/set command produce no warning.
    for pattern, source in [
        ("t*ake <this>", pick),
        ("drop <this> in <person>", pick),
        ("give <this> to <words>", words.replace("give(", "pick(")),
        ("rub <this>", pick),
    ]:
        assert shadowed(db, lamp, "pick", source, [pattern]) == [], pattern
    # Shadowed-pattern diagnostics are warnings; saving the verb still succeeds.
    diagnostics = server.save_verb(alice, lamp, "pick", pick, ["get <this>"])
    [warned] = [d for d in diagnostics if d["code"] == "command-shadowed"]
    assert warned["severity"] == "warning"
    assert warned["message"] == (
        "The command 'get <this>' never runs: every player's 'get <things>' comes first. Override take "
        "instead, which it calls."
    )
    assert db.objects[lamp]["verbs"]["pick"]["commands"] == ["get <this>"]


def test_save_verb_refuses_inheriting_for_a_verb_that_overrides_none(game):
    db, alice = game.db, game.players["Alice"]
    with pytest.raises(InvalidValue, match="overrides no verb"):
        editing.save_verb(db, alice, alice, "hum", "def hum():\n    pass\n", INHERIT)
