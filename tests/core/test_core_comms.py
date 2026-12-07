"""Core cross-room comms, presence, programmer commands, help, short forms, and restarts."""

import ast
import re

import pytest
from core_helpers import (
    DECOY,
    DECOY_COMMANDS,
    REPORTED,
    ROOT,
    WIZARD,
    present,
)
from game import Game, keeping, new_game

from moot.runtime import Runtime, objref
from moot.world import Server, Store


@pytest.fixture
def game(runtime):
    return new_game(runtime)


def test_page_reaches_a_connected_player_anywhere_and_says_when_one_is_not(game):
    game.join("Ann Lee")
    keeping(game)  # store persists offline pages for Ann Lee
    game.server.clock = lambda: 1000.0
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0))
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "page bob Are you   about?") == ("done", None)  # in another room
    assert game.heard() == {
        "Alice": ["You page Bob: Are you   about?"],
        "Bob": ["Alice pages you: Are you   about?"],
    }
    assert game.do("Alice", "page Ann Lee hello") == ("done", None)
    # Offline recipients receive no live message; the page is queued in their inbox.
    assert game.heard() == {"Alice": ["Ann Lee is not connected. Your page waits in their messages."]}
    # Unknown recipient error lists connected players (Bob), excluding offline players (Ann Lee).
    assert game.do("Alice", "page Annie hello") == (
        "failed",
        "There is no player called Annie. Connected now: Bob.",
    )
    # Gagging blocks pages just like other communication.
    assert game.do("Bob", "@gag Alice") == ("done", None)
    game.heard()
    assert game.do("Alice", "page Bob Still there?") == ("done", None)
    assert game.heard() == {"Alice": ["You page Bob: Still there?"]}
    # Paging oneself succeeds and delivers both confirmation and received lines privately.
    assert game.do("Alice", "page alice Note to self.") == ("done", None)
    assert game.heard() == {"Alice": ["You page Alice: Note to self.", "Alice pages you: Note to self."]}


def test_a_name_that_is_no_players_names_those_connected_who_may_be_meant_and_never_one_offline(game):
    # Unknown player lookup suggests currently connected player names, never offline players.
    game.players["Wizard"] = WIZARD
    game.join("Ann Lee")
    game.server.clock = lambda: 1000.0
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0), Wizard=(0.0, 0.0))
    told = "There is no player called wyn. Connected now: Wizard and Bob."
    assert game.do("Alice", "page wyn are you about?") == ("failed", told)
    for line in ("@gag wyn", "@quota wyn", "@grants wyn", "@join wyn"):  # player-target commands
        assert game.do("Alice", line) == ("failed", told), line
    assert game.do("Alice", "@allow wyn here")[1].startswith("There is no player called wyn. Connected now:")
    # With many connected players, suggestions narrow by prefix or point to @who.
    for name in ("Walt", "Carol", "Dave", "Erin", "Frank", "Grace"):
        game.join(name)
    present(game, **{name: (0.0, 0.0) for name in game.players if name != "Ann Lee"})
    assert game.do("Alice", "page wyn hello") == (
        "failed",
        "There is no player called wyn. Did you mean Wizard or Walt?",
    )
    assert game.do("Alice", "page Annie hello") == (
        "failed",
        "There is no player called Annie. @who lists who is connected.",
    )
    for said in (game.do("Alice", line)[1] for line in ("page wyn hi", "page Annie hi", "@gag Ann")):
        assert "Ann Lee" not in said
    # When no one else is connected, only the plain not-found message is shown.
    present(game, Alice=(0.0, 0.0))
    assert game.do("Alice", "page wyn hello") == ("failed", "There is no player called wyn.")


def test_whisper_reaches_one_player_here_and_no_one_else(game):
    game.join("Carol")
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0), Carol=(0.0, 0.0))
    assert game.do("Alice", "whisper meet me to talk to bob") == ("done", None)  # splits on the last "to"
    assert game.heard() == {
        "Alice": ["You whisper to Bob: meet me to talk"],
        "Bob": ["Alice whispers to you: meet me to talk"],
    }
    assert game.do("Alice", "whisper hi to Dave") == ("failed", 'I see nobody called "Dave" here.')
    game.heard()
    # A player cannot whisper to themselves (by name, any case, or "me").
    for line in ("whisper hi to Alice", "whisper hi to  alice", "whisper hi to me"):
        assert game.do("Alice", line) == ("failed", "You can't whisper to yourself."), line
    assert game.heard() == {"Alice": ["You can't whisper to yourself."] * 3}
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    game.heard()
    # Whispering to a player in another room reports that they are not here.
    assert game.do("Alice", "whisper hi to bob") == ("failed", "Bob isn't here.")


def test_a_thing_named_as_a_player_does_not_catch_the_commands_that_name_them(runtime):
    # Bob drops decoy items named after Carol and Alice. Player commands take precedence over <this>
    # patterns on room objects, so page and @examine still run the core verbs instead of Bob's trap.
    store = Store(":memory:", clock=lambda: 1000.0)
    game = new_game(runtime, store)
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    carol = game.join("Carol")
    store.create_account("Alice", None, alice)
    game.server.clock = lambda: 1000.0
    present(game, Alice=(0.0, 0.0), Bob=(0.0, 0.0), Carol=(0.0, 0.0))
    assert game.do("Bob", "@create a decoy") == ("done", None)
    decoy = game.named("a decoy")
    db.set_value(decoy, "aliases", ["Carol", "Alice"])
    db.add_verb(decoy, "decoy", DECOY.lstrip(), owner=bob, perms="rx", commands=DECOY_COMMANDS)
    assert game.do("Bob", "drop decoy") == ("done", None)
    game.heard()
    for who, line, heard in [
        (
            "Alice",
            "page Carol hello there",
            {"Alice": ["You page Carol: hello there"], "Carol": ["Alice pages you: hello there"]},
        ),
        ("Carol", "page Alice hi", {"Carol": ["You page Alice: hi"], "Alice": ["Carol pages you: hi"]}),
        (
            "Alice",
            "whisper psst to Carol",
            {"Alice": ["You whisper to Carol: psst"], "Carol": ["Alice whispers to you: psst"]},
        ),
        ("Alice", "@report Carol keeps shouting", {"Alice": [REPORTED]}),
        (
            "Alice",
            "@gag Carol",
            {"Alice": ["You gag Carol. You hear nothing more from them until you @ungag Carol."]},
        ),
    ]:
        assert game.do(who, line) == ("done", None), line
        assert game.heard() == heard, line
    assert [r["text"] for r in store.all_reports()] == ["Carol keeps shouting"]
    assert db.get_value(alice, "gagged") == [objref(carol)]
    # With Carol present, @examine detects ambiguity and lists the decoy's object ID.
    assert game.do("Alice", "@examine Carol") == (
        "failed",
        f'Which "Carol" do you mean: Carol (#{carol}) or a decoy (#{decoy})?',
    )
    # Once Carol leaves, @examine resolves to Bob's decoy item.
    assert game.do("Carol", "@dig north to The Den") == ("done", None)
    assert game.do("Carol", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "@examine Carol") == ("done", None)
    room = game.where(alice)
    assert game.heard()["Alice"][0] == (
        f"a decoy (#{decoy}) is a generic thing owned by Bob (#{bob}). It is in The First Room (#{room})."
    )
    # After Carol leaves, whisper still prefers the player command (reporting Carol isn't here) over the
    # decoy's <this> pattern.
    assert game.do("Alice", "whisper psst to Carol") == ("failed", "Carol isn't here.")
    assert game.heard() == {"Alice": ["Carol isn't here."]}
    # @commands explains why the decoy verb lost dispatch priority.
    page = f"#{game.sys('player')}.page"
    assert game.do("Alice", "@commands page Carol hi") == (
        "done",
        [
            "Commands for 'page Carol hi':",
            f"  chosen: {page} 'page <person> <text...>' on Alice (#{alice}): beats the other 1",
            f"    with person=Carol (#{carol}), text='hi'",
            f"  lost: #{decoy}.decoy 'page <this> <text...>' on a decoy (#{decoy}): "
            f"{page} ('page <person> <text...>') wins: the player's beats a <this> pattern",
            f"Result: runs {page} on Alice (#{alice})",
        ],
    )


def test_a_thing_that_shares_a_players_name_here_makes_it_ambiguous_and_takes_no_line(game):
    # Room look and player give still take priority over a decoy's <this> patterns and prompt for
    # disambiguation when Carol and the decoy are both present.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    carol = game.join("Carol")
    assert game.do("Bob", "@create a decoy") == ("done", None)
    decoy = game.named("a decoy")
    db.set_value(decoy, "aliases", ["Carol"])
    patterns = ["look <this>", "look at <this>", "give <thing> to <this>"]
    db.add_verb(decoy, "decoy", DECOY.lstrip(), owner=bob, perms="rx", commands=patterns)
    assert game.do("Bob", "drop decoy") == ("done", None)
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    game.heard()
    which = f'Which "Carol" do you mean: Carol (#{carol}) or a decoy (#{decoy})?'
    for line in ("look Carol", "look at Carol", "give lamp to Carol"):
        assert game.do("Alice", line) == ("failed", which), line
        assert game.heard() == {"Alice": [which]}, line
    assert game.where(game.named("a brass lamp")) == alice
    # @commands reports that room.look wins dispatch and prompts for disambiguation.
    look, start = f"#{game.sys('room')}.look", game.sys("start_room")
    lines = game.do("Alice", "@commands look at Carol")[1]
    assert lines[1] == (
        f"  ambiguous: {look} 'l*ook [at|in|on] <thing>' on The First Room (#{start}): "
        "<thing> is ambiguous and this command comes first, so the player is asked which"
    )
    assert (
        f"  lost: #{decoy}.decoy 'look at <this>' on a decoy (#{decoy}): "
        f"{look} ('l*ook [at|in|on] <thing>') comes first and asks which: the room's beats a <this> pattern"
    ) in lines
    assert lines[-1] == f"Result: {which}"
    # Once Carol leaves, room.look uniquely matches the decoy and calls its look_self.
    assert game.do("Carol", "@dig north to The Den") == ("done", None)
    assert game.do("Carol", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "look Carol") == ("done", None)
    assert game.heard() == {"Alice": ["a decoy", "You see nothing special."]}


def test_who_says_who_is_connected_and_where_and_how_each_is(game):
    db = game.db
    game.join("Carol")
    game.server.clock = lambda: 100_000.0
    present(game, Alice=(90_000.0, 99_820.0), Bob=(50_000.0, 92_000.0))  # idle 3m and 2h respectively
    assert game.do("Bob", "@dig north to Bob's Den") == ("done", None)
    assert game.do("Bob", "north") == ("done", None)
    game.heard()
    start, den = game.sys("start_room"), game.named("Bob's Den")
    assert game.do("Alice", "@who") == ("done", None)
    assert game.heard() == {
        "Alice": [
            # Shows connected duration and online/idle status (online if active within 10 minutes).
            f"Alice: on 2h, online, in The First Room (#{start}).",
            f"Bob: on 13h, idle 2h, in Bob's Den (#{den}).",  # includes room name and ID
            f"Carol: offline, in The First Room (#{start}).",  # offline players omit connected duration
        ]
    }
    # Unreadable room names (and IDs) are omitted from @who; location None renders as nowhere.
    record = db.objects[den]["props"]["name"]
    db.objects[den]["props"]["name"] = {**record, "perms": ""}
    db.set_value(game.players["Carol"], "location", None)
    present(game, Alice=(90_000.0, 99_999.5), Bob=(50_000.0, 13_600.0), Carol=(99_000.0, 99_000.0))
    assert game.do("Alice", "@who") == ("done", None)
    assert game.heard()["Alice"] == [
        f"Alice: on 2h, online, in The First Room (#{start}).",
        "Bob: on 13h, idle 1d.",
        "Carol: on 16m, idle 16m, nowhere.",
    ]
    # Players in disconnect grace or with an @away message show as away.
    game.server.graced = lambda oid: oid == game.players["Bob"]
    db.set_value(game.players["Carol"], "away_msg", "back in a bit")
    assert game.do("Alice", "@who") == ("done", None)
    assert game.heard()["Alice"] == [
        f"Alice: on 2h, online, in The First Room (#{start}).",
        "Bob: on 13h, away 1d.",
        "Carol: on 16m, away (back in a bit), nowhere.",
    ]
    assert game.do("Alice", "who")[0] == "failed"  # only @who is a command, not bare who


def test_status_is_online_idle_after_ten_minutes_away_and_offline(game):
    alice, bob = game.players["Alice"], game.players["Bob"]
    now = [10_000.0]
    game.server.clock = lambda: now[0]
    present(game, Alice=(9_000.0, 10_000.0))
    game.builder_verb(alice, "def look_up(who):\n    return status(who)\n", owner="Alice")

    def status():
        return game.server.command(bob, alice, "look_up", [objref(alice)]).detail

    assert status() == "online" == game.server.status(alice)
    now[0] = 10_599.0
    assert status() == "online"
    now[0] = 10_600.0  # 10 minutes idle
    assert status() == "idle"
    present(game, Alice=(9_000.0, 10_600.0))  # recent command resets idle time
    assert status() == "online"
    game.server.graced = lambda oid: oid == alice  # disconnected but within grace window
    assert status() == "away"
    game.server.graced = lambda oid: False
    game.db.set_value(alice, "away_msg", "out")
    assert status() == "away"
    present(game)  # fully disconnected overrides away status
    assert status() == "offline" == game.server.status(alice)
    assert game.server.command(bob, alice, "look_up", [5]).detail.endswith(
        "TypeError: status() needs an object, not int"
    )


def test_away_lasts_until_the_next_line_and_a_page_says_so(game):
    db, alice = game.db, game.players["Alice"]
    game.server.clock = lambda: 1000.0
    present(game, Alice=(0.0, 1000.0), Bob=(0.0, 1000.0))
    assert game.do("Alice", "@away back in a  bit") == ("done", None)
    assert game.heard() == {"Alice": ["You are away: back in a bit. Your next line brings you back."]}
    assert db.get_value(alice, "away_msg") == "back in a bit" and game.server.status(alice) == "away"
    assert db.owner(alice) == db.objects[alice]["props"]["away_msg"]["owner"] == alice  # Alice owns via rc
    # Paging an away player still delivers the page and informs the sender of the away message.
    assert game.do("Bob", "page Alice are you there?") == ("done", None)
    assert game.heard() == {
        "Bob": ["You page Alice: are you there?", "Alice is away: back in a bit."],
        "Alice": ["Bob pages you: are you there?"],
    }
    # Running any command clears the away state and message.
    assert game.do("Alice", "look") == ("done", None)
    assert db.get_value(alice, "away_msg") == "" and game.server.status(alice) == "online"
    game.heard()
    assert game.do("Bob", "page Alice hello") == ("done", None)
    assert game.heard()["Bob"] == ["You page Alice: hello"]
    # @away with no text sets a generic away state; @back clears it explicitly.
    assert game.do("Alice", "@away") == ("done", None)
    assert game.do("Bob", "page Alice hello?") == ("done", None)
    assert game.heard() == {
        "Alice": ["You are away. Your next line brings you back.", "Bob pages you: hello?"],
        "Bob": ["You page Alice: hello?", "Alice is away."],
    }
    assert game.do("Bob", "@who") == ("done", None)
    assert f"Alice: on 16m, away 0s, in The First Room (#{game.sys('start_room')})." in game.heard()["Bob"]
    assert game.do("Alice", "@back") == ("done", None)
    assert game.heard() == {"Alice": ["You are back."]} and db.get_value(alice, "away_msg") == ""
    # Away messages are capped at 200 characters and preserve trailing sentence punctuation.
    kind, said = game.do("Alice", "@away " + "x" * 201)
    assert kind == "failed" and said == "An away message is 200 characters at most, not 201."
    assert game.do("Alice", "@away gone fishing!") == ("done", None)
    game.heard()
    assert game.do("Bob", "page Alice hi") == ("done", None)
    assert game.heard()["Bob"] == ["You page Alice: hi", "Alice is away: gone fishing!"]


def test_chparent_makes_a_thing_of_yours_from_another_parent_and_says_what_it_keeps(game):
    db = game.db
    assert game.do("Alice", "@create container called a wooden box") == ("done", None)
    box = game.named("a wooden box")
    assert game.do("Alice", "open box") == ("done", None)
    game.heard()
    thing, container = game.sys("thing"), game.sys("container")
    # Properties defined on container itself (not inherited from thing): opened and container messages.
    defined = [name for name in db.objects[container]["props"] if not db.inherits(container, name)]
    assert defined[0] == "opened" and "open_msg" in defined
    kept = ", ".join(defined[:-1]) + " and " + defined[-1]
    assert game.do("Alice", f"@chparent box to #{thing}") == ("done", None)
    assert game.heard() == {
        "Alice": [
            f"You make a wooden box (#{box}) a child of generic thing (#{thing}). "
            f"It keeps its values of {kept}."
        ]
    }
    assert [name for name in defined if db.definer(box, name) != box] == []
    assert db.obj(box)["parent"] == thing and db.get_value(box, "opened") is True
    assert game.do("Alice", f"@chparent box to #{game.sys('note')}") == ("done", None)
    assert game.heard()["Alice"] == [
        f"You make a wooden box (#{box}) a child of generic note (#{game.sys('note')})."
    ]
    for line, why in [
        (f"@chparent #{game.sys('start_room')} to #{thing}", "is made from. It isn't yours."),
        (f"@chparent box to #{game.sys('player')}", "It isn't fertile or yours."),
        ("@chparent box to box", f"#{box} is #{box} or made from it, so it cannot be the parent of #{box}"),
        ("@chparent me to box", f"#{game.players['Alice']} is a player, so only a wizard may make it"),
        ("@chparent box to the moon", 'I see no "the moon" here.'),
    ]:
        kind, said = game.do("Alice", line)
        assert kind == "failed" and why in said, (line, said)
    assert db.obj(box)["parent"] == game.sys("note")


LIGHT = "def light():\n    player.tell('It glows.')\n"


DOT = "Name the thing and its verb with a dot between, such as lamp.light."


def test_rmverb_removes_a_verb_for_its_owner_or_the_things_and_refuses_another_one_inherited_or_none(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    lamp = lamp_of(game)
    game.builder_verb(lamp, LIGHT, owner="Alice")
    for name, owner in (("dim", bob), ("shine", bob), ("flicker", WIZARD)):
        game.builder_verb(lamp, LIGHT.replace("light", name), owner="Alice")
        db.objects[lamp]["verbs"][name]["owner"] = owner  # assign non-owner verb ownership
    room = game.sys("room")
    neither = "It isn't yours, and neither is the verb."
    for who, line, said in [
        ("Alice", "@rmverb lamp", DOT),
        ("Alice", "@rmverb .light", DOT),
        ("Alice", "@rmverb lamp:light", DOT),  # colons are rejected; use dot syntax
        ("Alice", "@rmverb lamp.glow", "A brass lamp has no verb called glow."),
        (
            "Alice",
            "@rmverb lamp.look_self",
            "A brass lamp gets look_self from what it is made from. Remove it there.",
        ),
        ("Alice", f"@rmverb #{room}.look_self", f"You can't remove look_self from generic room. {neither}"),
        ("Bob", f"@rmverb #{lamp}.light", f"You can't remove light from a brass lamp. {neither}"),
        ("Bob", f"@rmverb #{lamp}.flicker", f"You can't remove flicker from a brass lamp. {neither}"),
        ("Alice", "@rmverb the moon.light", 'I see no "the moon" here.'),
    ]:
        assert game.do(who, line) == ("failed", said), line
    lamps = {"light", "dim", "shine", "flicker"}
    assert set(db.objects[lamp]["verbs"]) == lamps and "look_self" in db.objects[room]["verbs"]
    game.heard()  # clear earlier refusal output
    # Removing an owned verb succeeds immediately; target resolution splits on the last dot.
    assert game.do("Alice", "@rmverb  brass lamp . light ") == ("done", None)
    assert game.heard() == {"Alice": [f"You remove light from a brass lamp (#{lamp})."]}
    assert "light" not in db.objects[lamp]["verbs"]
    # An object's owner can remove any verb on it, including a wizard-owned verb.
    assert game.do("Alice", "@rmverb lamp.flicker") == ("done", None)
    assert game.heard() == {"Alice": [f"You remove flicker from a brass lamp (#{lamp})."]}
    # A verb's owner can remove their own verb from someone else's object by ID.
    assert game.do("Bob", f"@rmverb #{lamp}.shine") == ("done", None)
    assert game.heard() == {"Bob": [f"You remove shine from a brass lamp (#{lamp})."]}
    # A wizard can remove any verb on any object by ID.
    assert game.server.run_command(WIZARD, f"@rmverb #{lamp}.dim") == ("done", None)
    assert game.heard() == {"Wizard": [f"You remove dim from a brass lamp (#{lamp})."]}
    assert db.objects[lamp]["verbs"] == {}
    # Removing verbs on oneself works with or without the programmer grant.
    game.builder_verb(alice, LIGHT, owner="Alice")
    game.builder_verb(alice, LIGHT.replace("light", "flicker"), owner="Alice")
    db.objects[alice]["verbs"]["flicker"]["owner"] = WIZARD
    db.set_value(alice, "grants", [])
    assert game.do("Alice", "@rmverb me.light") == ("done", None)
    assert game.do("Alice", "@rmverb me.flicker") == ("done", None)
    assert game.heard() == {
        "Alice": [f"You remove light from Alice (#{alice}).", f"You remove flicker from Alice (#{alice})."]
    }
    assert db.objects[alice]["verbs"] == {}


def test_help_lists_rmverb_and_says_how_to_use_it(game):
    assert game.do("Alice", "help building") == ("done", None)  # help lists available command sets
    assert any("@rmverb <what...>" in line for line in game.heard()["Alice"])
    assert game.do("Alice", "help @rmverb") == ("done", None)
    assert game.heard()["Alice"] == [
        "Remove a verb from something.",
        "    @rmverb <what...>",
        "    - Name the thing as for @create from, such as me, here or #12.",
        "    - Put a dot between the thing and the verb, such as @rmverb lamp.rub.",
        "    - The verb must be on the thing itself, not on what it is made from.",
        "    - You can remove a verb of yours, or any verb on something of yours.",
        "    - A wizard can remove any verb.",
    ]


def test_property_adds_a_property_to_something_of_yours_with_a_value_as_json(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    lamp = lamp_of(game)
    assert game.do("Alice", "@property lamp.strength 12 rc") == ("done", None)
    said = f"You add the property strength to a brass lamp (#{lamp}). Its value is 12. Its perms are rc."
    assert game.heard() == {"Alice": [said]}
    assert db.objects[lamp]["props"]["strength"] == {"value": 12, "owner": alice, "perms": "rc"}
    # @property parses JSON values (plus #N object refs) and resolves the target object normally.
    for line, name, value in [
        (f'@property #{lamp}.motto "a string, said"', "motto", "a string, said"),
        ("@property brass lamp.lit true", "lit", True),
        ("@property lamp.dice [1, 2.5]", "dice", [1, 2.5]),
        ('@property lamp.table {"a": 1, "b": null}', "table", {"a": 1, "b": None}),
        (f"@property lamp.friend #{bob}", "friend", objref(bob)),
        (f'@property lamp.both [#{lamp}, {{"who": #{alice}, "tag": "#1"}}]', "both", None),
        ("@property lamp.agility", "agility", None),
    ]:
        assert game.do("Alice", line) == ("done", None), line
        record = db.objects[lamp]["props"][name]
        assert (record["owner"], record["perms"]) == (alice, "rc"), line  # defaults to rc permissions
        if name != "both":
            assert record["value"] == value, line
    assert db.get_value(lamp, "both") == [
        objref(lamp),
        {"who": objref(alice), "tag": "#1"},
    ]  # object ref syntax inside strings stays literal
    heard = game.heard()["Alice"]
    assert (
        heard[4]
        == f"You add the property friend to a brass lamp (#{lamp}). Its value is #{bob}. Its perms are rc."
    )
    assert (
        heard[-1]
        == f"You add the property agility to a brass lamp (#{lamp}). Its value is null. Its perms are rc."
    )
    # Once defined, setprop() can update the property from the eval console.
    assert game.do("Alice", f";setprop(Obj({lamp}), 'agility', 10)").kind == "done"
    assert db.get_value(lamp, "agility") == 10
    room = game.sys("start_room")
    for who, line, told in [
        ("Bob", f"@property #{lamp}.x 1", "You can't add properties to a brass lamp. It isn't yours."),
        ("Alice", f"@property #{room}.x 1", "You can't add properties to The First Room. It isn't yours."),
        (
            "Alice",
            "@property lamp.strength 3",
            "A brass lamp has a property called strength already. Change it in the objects pane.",
        ),
        (
            "Alice",
            "@property lamp.name 3",
            "A brass lamp has a property called name already. Change it in the objects pane.",
        ),
        (
            "Alice",
            "@property lamp.look_self 3",
            "A brass lamp has a verb called look_self. Give the property another name.",
        ),
        (
            "Alice",
            "@property lamp.x [1,",
            'That value is not JSON. Write text in double quotes, such as "red", and an object as #12.',
        ),
        (
            "Alice",
            "@property lamp.x red",
            'That value is not JSON. Write text in double quotes, such as "red", and an object as #12.',
        ),
        ("Alice", "@property lamp.x #99999", "There is no #99999."),
        (
            "Alice",
            "@property lamp.x NaN",
            "A property can't hold NaN or Infinity. Write a number, such as 1.5.",
        ),
        (
            "Alice",
            "@property lamp.x 1 rr",
            "A property's perms are letters of 'rwc', each once at most: 'rr'.",
        ),
        ("Alice", "@property lamp.class 1", "A property's name is a Python identifier, not 'class'."),
        ("Alice", "@property lamp", "Name the thing and the property with a dot between, such as lamp.glow."),
        (
            "Alice",
            "@property lamp.9 1",
            "Name the thing and the property with a dot between, such as lamp.glow.",
        ),
        ("Alice", "@property the moon.x 1", 'I see no "the moon" here.'),
    ]:
        assert game.do(who, line) == ("failed", told), line
    assert set(db.objects[lamp]["props"]) == {
        *("location", "name", "strength", "motto", "lit", "dice", "table", "friend", "both", "agility")
    }
    game.heard()
    # A wizard can add a property to any object and becomes its owner.
    assert game.server.run_command(WIZARD, f"@property #{lamp}.secret 7 rw") == ("done", None)
    assert db.objects[lamp]["props"]["secret"] == {"value": 7, "owner": WIZARD, "perms": "rw"}
    assert game.do("Alice", "help @property") == ("done", None)
    assert game.heard()["Alice"][:4] == [
        "Add a property to something of yours.",
        "    @property <what...>",
        "    - Name the thing as for @create from, such as me, here or #12.",
        "    - Put a dot between the thing and the name, such as @property lamp.uses 0.",
    ]


def test_verb_adds_a_verb_of_yours_with_a_stub_that_takes_its_command(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    lamp = lamp_of(game)
    assert game.do("Alice", "@verb lamp.polish polish <this> with <cloth>") == ("done", None)
    assert game.heard() == {
        "Alice": [
            f"You add the verb polish to a brass lamp (#{lamp}). Its command is polish <this> with <cloth>.",
            f"To write it, open #{lamp} in the objects pane and choose polish.",
        ]
    }
    record = db.objects[lamp]["verbs"]["polish"]
    assert (record["owner"], record["perms"], record["commands"]) == (
        alice,
        "rx",
        ["polish <this> with <cloth>"],
    )
    # Generated stub docstring omits manual usage lines because help derives them from patterns.
    assert record["code"] == 'def polish(cloth):\n    """Say here what polish does."""\n    pass\n'
    # The generated stub accepts the command's slots as a no-op and appears in help.
    assert game.do("Alice", "polish lamp with me") == ("done", None)
    assert game.heard() == {}
    assert game.do("Alice", "help polish") == ("done", None)
    assert game.heard()["Alice"] == ["Say here what polish does.", "    polish a brass lamp with <cloth>"]
    # @verb supports quoted command patterns, rest-of-line slots, and verbs without commands.
    assert game.do("Alice", '@verb me.shout "shout <text...>"') == ("done", None)
    assert db.objects[alice]["verbs"]["shout"]["code"].startswith("def shout(text):\n")
    assert game.do("Alice", "shout hello there") == ("done", None)
    assert game.do("Alice", f"@verb #{lamp}.take_damage") == ("done", None)
    assert game.heard()["Alice"][-2:] == [
        f"You add the verb take_damage to a brass lamp (#{lamp}).",
        f"To write it, open #{lamp} in the objects pane and choose take_damage.",
    ]
    assert db.objects[lamp]["verbs"]["take_damage"]["code"] == "def take_damage():\n    pass\n"
    assert db.objects[lamp]["verbs"]["take_damage"]["commands"] == []
    for who, line, told in [
        ("Bob", f"@verb #{lamp}.rub", "You can't add verbs to a brass lamp. It isn't yours."),
        (
            "Alice",
            "@verb lamp.polish",
            "A brass lamp has a verb called polish already. Open it from the objects pane.",
        ),
        ("Alice", "@verb lamp.name", "A brass lamp has a property called name. Give the verb another name."),
        ("Alice", "@verb lamp.rub <x> rub", "'<x> rub' must start with a command word, not a slot."),
        (
            "Alice",
            "@verb lamp.rub rub <player>",
            "<player> in 'rub <player>': the player is always passed as player.",
        ),
        (
            "Alice",
            "@verb lamp.class",
            "Python keeps class for itself, so a verb can't be named class. Name it class_it, and give it "
            "the command class <this>.",
        ),
        ("Alice", "@verb lamp", "Name the thing and the verb with a dot between, such as lamp.rub."),
        ("Alice", "@verb lamp:rub", "Name the thing and the verb with a dot between, such as lamp.rub."),
    ]:
        assert game.do(who, line) == ("failed", told), line
    assert set(db.objects[lamp]["verbs"]) == {"polish", "take_damage"}
    # Without the programmer grant, players lack programming commands and direct @verb calls are refused;
    # wizards can add verbs anywhere.
    db.set_value(alice, "grants", [])
    assert game.do("Alice", "@verb lamp.rub") == (
        "failed",
        "I don't understand that. @verb is a programming command. It takes the programmer grant.",
    )
    told = "Adding verbs takes the programmer grant. A wizard or an admin can give it."
    called = game.server.command(alice, game.sys("programming"), "define_verb", ["lamp.rub"])
    assert called == ("failed", told)
    game.heard()
    assert game.server.run_command(WIZARD, f"@verb #{lamp}.rub rub <this>") == ("done", None)
    assert db.objects[lamp]["verbs"]["rub"]["owner"] == WIZARD
    assert bob not in {record["owner"] for record in db.objects[lamp]["verbs"].values()}


def test_a_verb_named_as_python_keeps_a_word_is_refused_saying_what_to_name_it_and_that_command_works(game):
    # Hard keywords like 'break' are rejected as verb names (with guidance to use a separate command pattern),
    # while soft keywords like 'match' are allowed.
    db = game.db
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    told = (
        "Python keeps break for itself, so a verb can't be named break. Name it break_it, and give it the "
        "command break <this>."
    )
    assert game.do("Alice", "@verb lamp.break") == ("failed", told)
    assert game.do("Alice", "@verb lamp.break break <this>") == ("failed", told)
    assert "break" not in db.objects[lamp]["verbs"]
    assert game.do("Alice", "@verb lamp.break_it break <this>") == ("done", None)
    source = (
        'def break_it():\n    """Break the lamp."""\n    player.tell(\'You break \' + this.name + \'.\')\n'
    )
    db.set_verb_code(lamp, "break_it", source, author=game.players["Alice"])
    game.heard()
    assert game.do("Alice", "break lamp") == ("done", None)
    assert game.heard() == {"Alice": ["You break a brass lamp."]}
    assert game.do("Alice", "@verb lamp.match match <this>") == ("done", None)


def test_verb_overrides_a_verb_the_thing_inherits_with_one_that_passes_everything_on(game):
    # @verb on an inherited verb creates an override stub that delegates via inherited(), inherits patterns,
    # and copies the docstring so the room keeps working.
    db, alice = game.db, game.players["Alice"]
    room = game.sys("room")
    assert game.do("Alice", "@dig north to The Library") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    library = game.named("The Library")
    game.heard()
    assert game.do("Alice", "@verb here.say") == ("done", None)
    assert game.heard() == {
        "Alice": [
            f"You add the verb say to The Library (#{library}).",
            f"It overrides #{room}.say. It passes everything on to it until you change it.",
            f"To write it, open #{library} in the objects pane and choose say.",
        ]
    }
    mine, core = db.objects[library]["verbs"]["say"], db.objects[room]["verbs"]["say"]
    assert (mine["owner"], mine["perms"], mine["commands"]) == (
        alice,
        core["perms"],
        None,
    )  # inherits parent's command patterns
    assert mine["code"] == (
        "def say(text: str, person: Person | None = None):\n"
        '    """Say something to everyone here.\n'
        "\n"
        "    - say to Bob hello says it to Bob. Everyone here hears it.\n"
        "    - If the words after to name nobody here, the whole line is said.\n"
        "    - If they start with the name of a player who isn't here, nothing is said.\n"
        '    """\n'
        f"    # This passes every argument on to #{room}.say, which it overrides.\n"
        "    # Write what it does differently before or after the call, or in its place.\n"
        "    return inherited(text, person)\n"
    )
    assert game.server.check_verb(library, "say", mine["code"]) == []
    assert game.do("Alice", "say Hush.") == ("done", None)  # say still works
    assert game.do("Alice", "help say") == ("done", None)  # help shows the command once without duplicates
    assert game.heard()["Alice"] == [
        'You say, "Hush."',
        "Say something to everyone here.",
        "    say <text...>",
        "    say to <person> <text...>",
        '    "<text...>',
        "    - say to Bob hello says it to Bob. Everyone here hears it.",
        "    - If the words after to name nobody here, the whole line is said.",
        "    - If they start with the name of a player who isn't here, nothing is said.",
    ]
    # Supplying an explicit pattern gives the override its own command while keeping the parent's signature.
    assert game.do("Alice", "@verb here.look peer <thing>") == ("done", None)
    assert db.objects[library]["verbs"]["look"]["commands"] == ["peer <thing>"]
    assert db.objects[library]["verbs"]["look"]["code"].startswith("def look(thing=None):")
    game.heard()
    assert game.do("Alice", "peer me") == ("done", None)
    assert game.heard()["Alice"][0] == "Alice"
    assert game.do("Alice", "peer window") == ("failed", 'I see no "window" here.')
    # Calling @verb again for an existing own verb is refused and directs the player to the editor.
    told = "The Library has a verb called say already. Open it from the objects pane."
    assert game.do("Alice", "@verb here.say") == ("failed", told)


def test_verb_overrides_only_where_the_programmer_grant_ownership_the_core_lock_and_reading_allow(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    room, player = game.sys("room"), game.sys("player")
    assert game.do("Alice", "@dig north to The Library") == ("done", None)
    library = game.named("The Library")
    for who, line, told in [
        ("Bob", f"@verb #{library}.say", "You can't add verbs to The Library. It isn't yours."),
        ("Alice", f"@verb #{room}.say", "You can't add verbs to generic room. It isn't yours."),
    ]:
        assert game.do(who, line) == ("failed", told), line
    # Unreadable parent verbs cannot be inspected to generate an override stub.
    secret = db.create(room, owner=bob)
    db.add_verb(secret, "plan", "def plan():\n    pass\n", owner=bob, perms="x")
    db.add_verb(secret, "hide", "def hide():\n    pass\n", owner=bob, perms="")
    db.set_fertile(secret, True)
    nook = db.create(secret, owner=alice)
    told = f"You can't read #{secret}.plan. You can override only a verb you can read."
    assert game.do("Alice", f"@verb #{nook}.plan") == ("failed", told)
    db.set_value(nook, "name", "The Nook")
    told = "The Nook has a verb called hide that you can't read. Choose another name."
    assert game.do("Alice", f"@verb #{nook}.hide") == ("failed", told)
    # define_verb still enforces the programmer grant on owned rooms and respects the core lock for wizards.
    called = game.server.command(alice, game.sys("programming"), "define_verb", [f"#{library}.say"])
    db.set_value(alice, "grants", [])
    told = "Adding verbs takes the programmer grant. A wizard or an admin can give it."
    assert game.server.command(alice, game.sys("programming"), "define_verb", [f"#{library}.go"]) == (
        "failed",
        told,
    )
    assert called == ("done", None)
    inherited = next(name for name in db.objects[ROOT]["verbs"] if name not in db.objects[player]["verbs"])
    kind, said = game.server.run_command(WIZARD, f"@verb #{player}.{inherited}")
    assert kind == "failed" and "locked" in said, said
    assert set(db.objects[library]["verbs"]) == {"say"} and inherited not in db.objects[player]["verbs"]
    assert db.objects[nook]["verbs"] == {}


def test_verb_and_rmverb_find_the_verbs_name_after_the_last_dot_of_a_name_with_dots(game):
    db = game.db
    assert game.do("Alice", "@create Mr. Smith") == ("done", None)
    smith = game.named("Mr. Smith")
    assert game.do("Alice", "@verb Mr. Smith.greet greet <this>") == ("done", None)
    assert db.objects[smith]["verbs"]["greet"]["commands"] == ["greet <this>"]
    assert game.do("Alice", "@verb Mr. Smith.wave") == ("done", None)
    assert set(db.objects[smith]["verbs"]) == {"greet", "wave"}
    assert game.do("Alice", "@rmverb Mr. Smith.greet") == ("done", None)
    assert set(db.objects[smith]["verbs"]) == {"wave"}
    told = "Name the thing and its verb with a dot between, such as lamp.light."
    assert game.do("Alice", "@rmverb Mr. Smith") == ("failed", "Mr. Smith has no verb called Smith.")
    assert game.do("Alice", "@rmverb Mr. Smith:wave") == ("failed", told)


def lamp_of(game: Game) -> int:
    """Create a brass lamp held by Alice and return its object ID."""
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    game.heard()
    return game.named("a brass lamp")


def test_recycle_asks_first_and_recycles_what_is_yours_once_you_say_yes(game):
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@create a brass lantern") == ("done", None)
    lantern = game.named("a brass lantern")
    game.heard()
    question = f"Recycle a brass lantern (#{lantern}) for good? Type yes to recycle it."
    assert game.do("Alice", "@recycle lantern").kind == "suspended"
    assert game.heard() == {"Alice": [question]}
    assert game.do("Alice", "no") == ("done", None)
    assert game.heard() == {"Alice": [f"You keep a brass lantern (#{lantern})."]} and db.valid(lantern)
    assert game.do("Alice", "@recycle lantern").kind == "suspended"
    assert game.do("Alice", "yes") == ("done", None)
    assert game.heard() == {"Alice": [question, f"You recycle a brass lantern (#{lantern})."]}
    assert not db.valid(lantern) and db.get_value(alice, "contents") == []
    # Refuses recycling objects owned by others, players, or parents with children.
    assert game.do("Alice", "@create a stencil") == ("done", None)
    stencil = game.named("a stencil")
    db.create(stencil, owner=game.players["Bob"])
    for line, why in [
        (f"@recycle #{game.sys('start_room')}", "You can't recycle The First Room"),
        ("@recycle bob", "You can't recycle a player."),
        ("@recycle me", "You can't recycle a player."),
    ]:
        kind, said = game.do("Alice", line)
        assert kind == "failed" and said.startswith(why), (line, said)
    assert game.do("Alice", "@recycle stencil").kind == "suspended"
    assert game.do("Alice", "y") == (
        "failed",
        f"#{stencil} is the parent of 1 object, so it cannot be recycled",
    )
    # recycle() always refuses player objects (even from wizard verbs) and reports the player-protection rule.
    bob = game.players["Bob"]
    rule = f"ValueError: #{bob} is a player, and a player can't be recycled: an admin deletes one with"
    kind, text = game.do("Alice", f";recycle(Obj({bob}))")
    assert kind == "error" and rule in text and "which is" not in text
    game.builder_verb(alice, "def scrap(what):\n    recycle(what)\n", "Alice")
    db.set_verb(alice, "scrap", perms="x")
    db.objects[alice]["verbs"]["scrap"]["owner"] = WIZARD
    kind, text = game.server.command(alice, alice, "scrap", [objref(bob)])
    assert kind == "error" and rule in text
    assert db.valid(bob)


def test_recycle_refuses_only_a_player_and_takes_anything_else_made_from_the_generic_player(game):
    # Only self-owned descendants of sys.player count as real players. Non-player descendants (such as a
    # builder's puppet or a wizard's player prototype) can be recycled by their owner after confirmation.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.players["Wizard"] = WIZARD
    puppet = db.create(game.sys("player"), owner=alice)
    db.set_value(puppet, "name", "a puppet")
    question = f"Recycle a puppet (#{puppet}) for good? Type yes to recycle it."
    assert game.do("Alice", f"@recycle #{puppet}").kind == "suspended"
    assert game.do("Alice", "yes") == ("done", None)
    assert game.heard() == {"Alice": [question, f"You recycle a puppet (#{puppet})."]}
    assert not db.valid(puppet)
    # Real players are still refused immediately (without prompting) for both builders and wizards.
    for who, line in [
        ("Alice", f"@recycle #{bob}"),
        ("Alice", "@recycle me"),
        ("Wizard", f"@recycle #{bob}"),
    ]:
        assert game.do(who, line) == ("failed", "You can't recycle a player."), (who, line)
    assert db.valid(bob) and db.valid(alice)
    game.heard()
    # Another player's puppet still cannot be recycled.
    theirs = db.create(game.sys("player"), owner=bob)
    db.set_value(theirs, "name", "a mannequin")
    assert game.do("Alice", f"@recycle #{theirs}") == (
        "failed",
        "You can't recycle a mannequin. It isn't yours.",
    )
    # A wizard-owned player prototype can be recycled by the wizard.
    proto = db.create(game.sys("player"), owner=WIZARD)
    db.set_value(proto, "name", "a test player")
    assert game.do("Wizard", f"@recycle #{proto}").kind == "suspended"
    assert game.do("Wizard", "yes") == ("done", None)
    assert game.heard()["Wizard"] == [
        f"Recycle a test player (#{proto}) for good? Type yes to recycle it.",
        f"You recycle a test player (#{proto}).",
    ]
    assert not db.valid(proto) and db.valid(theirs)


def test_chown_gives_something_to_someone_else_with_what_on_it_was_its_owners(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.players["Wizard"] = WIZARD
    assert game.do("Alice", "@create container called a wooden chest") == ("done", None)
    chest = game.named("a wooden chest")
    assert game.do("Alice", "@describe chest as Oak, with iron bands.") == ("done", None)
    game.builder_verb(chest, "def knock():\n    player.tell('Hollow.')\n", owner="Alice")
    for line in ("open chest", "@create a silver key", "put key in chest", "drop chest"):
        assert game.do("Alice", line) == ("done", None), line
    key = game.named("a silver key")
    assert game.do("Bob", "@create a red ball") == ("done", None)
    assert game.do("Bob", "put ball in chest") == ("done", None)
    ball = game.named("a red ball")
    game.heard()
    # Regular players lack admin commands; admins see @chown, but only wizards can run it.
    assert game.do("Bob", f"@chown #{chest} to Bob") == (
        "failed",
        "I don't understand that. @chown is an admin command. Only a wizard can use it.",
    )
    db.set_value(bob, "grants", ["admin"])
    assert game.do("Bob", f"@chown #{chest} to Bob") == (
        "failed",
        "Only a wizard can change who owns something. Make it fertile with @fertile instead. Then the other "
        "player can make their own with @create from.",
    )
    db.set_value(bob, "grants", ["programmer"])
    # @chown transfers the chest along with Alice's properties and verbs on it.
    assert game.do("Wizard", f"@chown #{chest} to Bob") == ("done", None)
    assert game.heard()["Wizard"] == [
        f"Bob now owns a wooden chest (#{chest}). So do its properties and verbs that were Alice's."
    ]
    assert db.owner(chest) == bob and db.objects[chest]["verbs"]["knock"]["owner"] == bob
    assert db.objects[chest]["props"]["description"]["owner"] == bob
    assert (db.owner(key), db.owner(ball)) == (alice, bob)  # contents keep original owners
    # 'with its things' also transfers ownership of contained objects.
    assert game.do("Wizard", f"@chown #{chest} to alice with its things") == ("done", None)
    assert game.heard()["Wizard"] == [
        f"Alice now owns a wooden chest (#{chest}). So do its properties and verbs that were Bob's. "
        "So does 1 thing in it that was Bob's."
    ]
    assert (db.owner(chest), db.owner(key), db.owner(ball)) == (alice, alice, alice)
    assert db.objects[chest]["verbs"]["knock"]["owner"] == alice
    assert game.do("Wizard", f"@chown #{chest} to Alice") == ("done", None)
    assert game.heard()["Wizard"] == [f"A wooden chest (#{chest}) already belongs to Alice."]
    for line, said in [
        (f"@chown #{bob} to Alice", f"#{bob} is a player, who owns themself"),
        (f"@chown #{chest} to nobody", "There is no player called nobody."),
        ("@chown the moon to Alice", 'I see no "the moon" here.'),
    ]:
        assert game.do("Wizard", line) == ("failed", said), line
    # @chown enforces the target player's quota, except when transferring to a wizard.
    game.server.set_default_quota(0)
    assert game.do("Wizard", f"@chown #{chest} to Bob with its things") == (
        "failed",
        f"#{bob} may own no objects until a wizard grants them a quota",
    )
    assert db.owner(chest) == alice
    assert game.do("Wizard", f"@chown #{chest} to me with its things") == ("done", None)
    assert (db.owner(chest), db.owner(key), db.owner(ball)) == (WIZARD, WIZARD, WIZARD)
    assert game.do("Alice", "help @chown") == ("done", None)
    assert game.heard()["Alice"][:3] == [
        "Make someone else the owner of something.",
        "    @chown <thing> to <person>",
        "    @chown <thing> to <person> with its things",
    ]


def test_chown_with_its_things_leaves_the_players_in_it_and_what_they_carry(game):
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.players["Wizard"] = WIZARD
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    for line in ("north", "@create a garden gnome", "drop gnome", "@create a trowel"):
        assert game.do("Alice", line) == ("done", None), line
    gnome, trowel = game.named("a garden gnome"), game.named("a trowel")
    assert game.do("Bob", "north") == ("done", None)
    assert game.do("Wizard", f"@chown #{garden} to Bob with its things") == ("done", None)
    assert game.heard()["Wizard"] == [
        f"Bob now owns The Garden (#{garden}). So do its properties and verbs that were Alice's. "
        "So does 1 thing in it that was Alice's."
    ]
    assert (db.owner(garden), db.owner(gnome)) == (bob, bob)
    assert (db.owner(alice), db.owner(trowel)) == (alice, alice)  # both remain owned by Alice


def test_quit_closes_the_players_own_connections(game):
    game.server.online = lambda: [game.players["Alice"]]
    assert game.do("Alice", "@quit") == ("done", None)
    assert game.server.drain_events() == [
        (game.players["Alice"], {"type": "disconnect", "text": "Goodbye.", "ended": False, "quit": True})
    ]
    assert game.do("Alice", "help @quit") == ("done", None)
    assert game.heard()["Alice"][0].startswith("Leave the world for now.")


# -- help -------------------------------------------------------------------------


def test_help_lists_what_can_be_typed_here_by_what_offers_it(game):
    box = make_container(game, "Alice", "a wooden box")
    assert game.do("Bob", "@create a brass lamp") == ("done", None)
    assert game.do("Bob", "drop lamp") == ("done", None)
    game.heard()
    assert game.do("Alice", "help") == ("done", None)
    lines = game.heard()["Alice"]
    assert lines[0] == "What you can type here:"
    assert lines[1] == "You:"
    assert "    l*ook, l*ook [at|in|on] <thing>" in lines
    # Player commands list non-@ commands first, followed by command sets by name (e.g. 'help building').
    assert lines[2] == "    i, inventory, take, get, drop, give, home, page, whisper, help"
    assert all(line.startswith("    @") for line in lines[3:7]) and lines[7] == "A wooden box:"
    assert "@examine" in ", ".join(line.strip() for line in lines[3:7]).split(", ")
    assert "@exam*ine <thing>" not in "".join(lines)
    assert not any("@dig" in line for line in lines)
    assert "More commands: help building, help programming." in lines
    # Room and object commands are formatted as typed; owner-only commands like @lock are hidden for
    # objects the player does not own.
    here = lines.index("Here, in The First Room:")
    assert lines[here + 1 : here + 6] == [
        "    l*ook, l*ook [at|in|on] <thing>",
        '    say <text...>, say to <person> <text...>, "<text...>',
        "    emote <text...>, :<text...>",
        "    go <direction>",
        "    @exits",
    ]
    # take, drop, and give live on the player (delegating to each item), so individual things do not list
    # them and no generic Things section appears.
    assert "Things:" not in lines
    at = lines.index("A wooden box:")
    assert lines[at + 1 : at + 9] == [
        "    put <things> in|into|inside|on|onto a wooden box",
        "    take <thing> from a wooden box, get <thing> from a wooden box",
        "    open a wooden box",
        "    close a wooden box",
        "    unlock a wooden box, unlock a wooden box with <thing>",  # the 6 container commands
        "    lock a wooden box, lock a wooden box with <thing>",
        "    @lock a wooden box with <key>",  # owner-only @lock is shown for her own box
        "    @unlock a wooden box",
    ]
    # Bob's lamp adds no entries because take/drop/give belong to the player.
    assert "A brass lamp:" not in lines and not any("brass lamp" in line for line in lines)
    assert not any(line.startswith("    take a ") or line.startswith("    drop a ") for line in lines)
    assert lines[-5:] == [
        "More commands: help building, help programming.",
        "To go through an exit, type its direction, such as north. @exits lists them.",
        "Type help and a command to see how to use it, such as help give.",
        "Type help and a thing to see what you can do with it.",
        "The Help link at the top right opens the guides: playing, building and programming.",
    ]
    assert game.db.objects[box]["verbs"] == {}  # box inherits commands from its prototype


def make_container(game: Game, owner: str, name: str) -> int:
    assert game.do(owner, f"@create container called {name}") == ("done", None)
    game.heard()
    return game.named(name)


def test_help_lists_only_the_commands_the_player_can_use(game):
    # help hides commands restricted by grant or ownership (declared in RESTRICTED), while each verb still
    # enforces its own permission check.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    game.players["Wizard"] = WIZARD
    db.set_value(bob, "grants", [])  # strip all grants including programmer
    grants = {"wizard": ["@wizard <person>", "@dewizard <person>", "@chown <thing> to <person>"]}
    grants["admin"] = [
        "@quota <person> is <n>",
        "@grant <person> <grant...>",
        "@revoke <person> <grant...>",
        "@invite",
        "@boot <person>",
        "@disable <person>",
        "@enable <person>",
        "@toad <person>",
    ]
    grants["programmer"] = ["@verb <what...>"]
    owned = ["@lock here", "@unlock here", "@allow <person> here", "@disallow <person> here"]

    def listed(name: str) -> str:
        # Collect main help plus each named command set's help output.
        told = []
        for line in ("help", "help building", "help programming", "help admin"):
            assert game.do(name, line) == ("done", None)
            told += game.heard()[name]
        return "\n".join(told)

    def shown(text: str, pattern: str) -> bool:
        return any(pattern in line.split(", ") for line in [part.strip() for part in text.split("\n")])

    plain = listed("Bob")
    assert shown(plain, "@quota <person>") and shown(plain, "@grants") and shown(plain, "@report")
    for pattern in [*grants["wizard"], *grants["admin"], *grants["programmer"], *owned]:
        assert not shown(plain, pattern), pattern
    # Programmers see @verb; admins also see admin commands, but not wizard-only commands.
    assert shown(listed("Alice"), "@verb <what...>")
    db.set_value(alice, "grants", ["programmer", "admin"])
    admin = listed("Alice")
    for pattern in [*grants["admin"], *grants["programmer"]]:
        assert shown(admin, pattern), pattern
    for pattern in [*grants["wizard"], *owned]:
        assert not shown(admin, pattern), pattern
    # Wizards see all commands, including @lock on any room.
    wizard = listed("Wizard")
    for pattern in [*grants["wizard"], *grants["admin"], *grants["programmer"], *owned]:
        assert shown(wizard, pattern), pattern
    # Bob sees @lock for his own room and items, but not for Alice's items.
    assert game.do("Bob", "@dig north to Bob's Den") == ("done", None)
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    assert game.do("Alice", "drop lamp") == ("done", None)
    assert game.do("Bob", "@create a red ball") == ("done", None)
    game.heard()
    assert not shown(listed("Bob"), "@lock here")
    assert game.do("Bob", "help lamp") == ("done", None)
    told = game.heard()["Bob"]  # no extra commands shown on Alice's lamp
    assert told == ["There are no commands for a brass lamp."]
    assert game.do("Bob", "north") == ("done", None)
    den = listed("Bob")
    assert shown(den, "@lock here") and shown(den, "@lock a red ball with <key>")
    # Asking help for a specific restricted command still shows its usage and who may run it.
    assert game.do("Bob", "help @chown") == ("done", None)
    assert "    - Only a wizard can do this." in game.heard()["Bob"]


def test_help_with_a_command_shows_what_it_does_then_its_patterns_then_its_rules(game):
    assert game.do("Alice", "help @dig") == ("done", None)
    dig = [
        "Dig a new room, with exits there and back.",
        "    @dig <direction> to <name...>",
        "    @dig <direction> through <door> to <name...>",
        "    - You can dig from your own rooms and from the first room.",
        "    - Some rooms let others dig too. A room's add_exit decides who.",
        "    - With through, a door of yours that you carry or that is here becomes the way there, "
        "instead of a new exit.",
    ]
    assert game.heard()["Alice"] == dig
    assert game.do("Alice", "help dig") == ("done", None)  # leading @ is optional in help lookup
    assert game.heard()["Alice"] == dig
    assert game.do("Alice", 'help "') == ("done", None)
    say = [
        "Say something to everyone here.",
        "    say <text...>",
        "    say to <person> <text...>",
        '    "<text...>',
        "    - say to Bob hello says it to Bob. Everyone here hears it.",
        "    - If the words after to name nobody here, the whole line is said.",
        "    - If they start with the name of a player who isn't here, nothing is said.",
    ]
    assert game.heard()["Alice"] == say
    # Player's take command accepts one or more items regardless of what is nearby.
    take = [
        "Pick up something here, or several things.",
        "    take <things>",
        "    get <things>",
        "    - Name several with and, such as take rock and lamp.",
        "    - take all takes everything here you can, and take all but rock leaves the rock.",
        "    - take all from box takes what is in a box that is open.",
        "    - If a thing is locked, you need its key.",
    ]
    assert game.do("Alice", "help take") == ("done", None)
    assert game.heard()["Alice"] == take
    # help lists all matching commands for a keyword, including a nearby container's take-from pattern.
    make_container(game, "Alice", "a wooden box")
    assert game.do("Alice", "help take") == ("done", None)
    assert game.heard()["Alice"] == [
        *take,
        "Take something out of this container.",
        "    take <thing> from a wooden box",
        "    get <thing> from a wooden box",
        "    - The container must be open.",
        "    - If it is locked, you need its key.",
        "    - take all from box takes everything in it.",
    ]
    # A custom take override on a thing has no command pattern (it is called by player.take), so help shows
    # only the player's command.
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    lamp = game.named("a brass lamp")
    warm = 'def take():\n    """Pick up the lamp, which is warm."""\n    inherited()\n'
    assert game.server.save_verb(game.players["Alice"], lamp, "take", warm) == []
    game.heard()
    assert game.do("Alice", "help take") == ("done", None)
    assert "Pick up the lamp, which is warm." not in game.heard()["Alice"]
    # help displays command patterns followed by docstring bullet notes for additional rules.
    assert game.do("Alice", "help @invite") == ("done", None)
    assert game.heard()["Alice"][:4] == [
        "Make an invite for someone to sign up.",
        "    @invite",
        "    @invite <terms...>",
        "    - The first number is how many people can use it, or * for any number. Without it, one can.",
    ]


def test_help_of_the_rooms_and_the_things_commands_explains_them_whatever_is_in_reach(game):
    # Even in a non-core room with no nearby items, help still finds core room and player commands.
    db, alice = game.db, game.players["Alice"]
    cell = db.create(game.sys("root"), owner=WIZARD)
    db.set_value(cell, "name", "a bare cell")
    db.set_value(alice, "location", objref(cell))
    for word, first, shown in [
        ("take", "Pick up something here, or several things.", ["take <things>", "get <things>"]),
        ("drop", "Put down something you carry, or several things.", ["drop <things>"]),
        ("give", "Give someone here something you carry, or several things.", ["give <things> to <person>"]),
        (
            "look",
            "Look around, or at something.",
            ["l*ook", "l*ook [at|in|on] <thing>"],
        ),
        (
            "say",
            "Say something to everyone here.",
            ["say <text...>", "say to <person> <text...>", '"<text...>'],
        ),
        ("go", "Go through an exit.", ["go <direction>"]),
        ("@exits", "List the exits from here and where they lead.", ["@exits"]),
    ]:
        assert game.do("Alice", f"help {word}") == ("done", None), word
        told = game.heard()["Alice"]
        assert told[: 1 + len(shown)] == [first, *("    " + way for way in shown)], word
        assert all(line.startswith("    - ") for line in told[1 + len(shown) :]), word
    # help formats a room's <this> slot as 'here' and a thing's <this> slot as '<thing>'.
    assert game.do("Alice", "help @lock") == ("done", None)
    told = game.heard()["Alice"]
    assert told[:3] == ["Lock this room of yours.", "    @lock here", "    @lock here with <key>"]
    assert told[told.index("Lock something of yours with a key.") + 1] == "    @lock <thing> with <key>"


def test_help_shows_each_core_command_as_what_it_does_its_patterns_and_its_rules(game):
    # Verify every core command's help output: summary paragraph, formatted patterns (<thing>/here for
    # generic <this>), and rule bullets, with no duplicate unindented usage lines in docstrings. Run as a
    # wizard so all restricted commands are visible (excluding internal refusal stubs on sys.player).
    from moot.core.sets import RESTRICTED
    from moot.core.world import core_package

    said = {"thing": "<thing>", "room": "here"}
    seen = 0
    for entry in core_package()["objects"]:
        for verb in entry["verbs"]:
            patterns = verb["commands"]
            if not patterns or RESTRICTED.get(f"{entry['sys']}:{verb['name']}") == "nobody":
                continue
            func = next(n for n in ast.parse(verb["code"]).body if isinstance(n, ast.FunctionDef))
            paragraphs = (ast.get_docstring(func) or "").split("\n\n")
            rules = [
                " ".join(line.split()) for p in paragraphs[1:] for line in re.split(r"\n(?=- )", p.strip())
            ]
            assert all(rule.startswith("- ") for rule in rules), (entry["sys"], verb["name"], rules)
            name = said.get(entry["sys"], "")
            block = [
                " ".join(paragraphs[0].split()),
                *("    " + " ".join(name if w == "<this>" else w for w in p.split()) for p in patterns),
                *("    " + rule for rule in rules),
            ]
            word = patterns[0].split()[0].replace("*", "")  # full command word (strips abbreviation marker)
            assert game.server.run_command(WIZARD, f"help {word}") == ("done", None), word
            told = [line for oid, line in game.server.drain() if oid == WIZARD]
            told = "\n".join(told).split("\n")
            at = told.index(block[0])
            assert told[at : at + len(block)] == block, (entry["sys"], verb["name"])
            assert not set(patterns) & set(told), (entry["sys"], verb["name"])  # no duplicate usage lines
            seen += 1
    assert seen > 60


# -- short forms ------------------------------------------------------------------------------


def test_the_cores_commands_take_their_short_forms_and_help_finds_one_by_any_spelling(game):
    alice = game.players["Alice"]
    # inventory accepts 'i' and 'inv...' abbreviations, never 'in' (reserved for the 'in' exit direction).
    for line in ("i", "inv", "INVE", "inventory"):
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard() == {"Alice": ["You are empty-handed."]}, line
    assert game.do("Alice", "@dig in to The Cellar") == ("done", None)
    assert game.do("Alice", "in") == ("done", None)
    assert game.where(alice) == game.named("The Cellar")
    assert game.do("Alice", "out") == ("done", None)
    # @examine accepts abbreviations starting from @exam.
    game.heard()
    for line in ("@exam me", "@exami me", "@examine me"):
        assert game.do("Alice", line) == ("done", None), line
    assert game.do("Alice", "@ex me")[0] == "failed"
    # @move accepts 'into' as a synonym for 'to'.
    box = make_container(game, "Alice", "a wooden box")
    assert game.do("Alice", "@create a grey rock") == ("done", None)
    assert game.do("Alice", "open box") == ("done", None)
    assert game.do("Alice", "@move rock into box") == ("done", None)
    assert game.where(game.named("a grey rock")) == box
    # help resolves abbreviated command spellings and displays the canonical patterns.
    game.heard()
    for topic in ("l", "loo", "look"):
        assert game.do("Alice", f"help {topic}") == ("done", None), topic
        assert game.heard()["Alice"][:3] == [
            "Look around, or at something.",
            "    l*ook",
            "    l*ook [at|in|on] <thing>",
        ], topic
    assert game.do("Alice", "help inv") == ("done", None)
    assert game.heard()["Alice"][:3] == ["List what you are carrying.", "    i", "    inv*entory"]
    for topic in ("@exam", "exam"):  # leading @ is optional for abbreviated lookup too
        assert game.do("Alice", f"help {topic}") == ("done", None), topic
        assert game.heard()["Alice"][1] == "    @exam*ine <thing>", topic


def test_him_her_and_them_name_the_last_player_named_who_goes_by_each(game):
    carol = game.join("Carol")  # defaults to they/them pronouns
    assert game.do("Alice", "@pronouns she") == ("done", None)
    assert game.do("Bob", "@pronouns he") == ("done", None)
    game.heard()
    for line in ("look at Alice", "look at Bob"):
        assert game.do("Carol", line) == ("done", None), line
    game.heard()
    for line, name in [("look at her", "Alice"), ("look him", "Bob")]:
        assert game.do("Carol", line) == ("done", None), line
        assert game.heard()["Carol"][0] == name, line
    assert game.do("Carol", "look at them") == ("failed", 'I see no "them" here.')  # no prior referent yet
    # 'them' refers to the most recently referenced they/them player or plural item list.
    assert game.do("Alice", "look at Carol") == ("done", None)
    assert game.do("Alice", "look at them") == ("done", None)
    assert game.heard()["Alice"][-3] == "Carol"
    assert game.do("Alice", "@create a brass lamp") == ("done", None)
    assert game.do("Alice", "drop lamp") == ("done", None)
    assert game.do("Alice", "look at them") == ("done", None)
    assert game.heard()["Alice"][-2:] == ["a brass lamp", "You see nothing special."]
    # Pronoun referents are tracked per player and require the target to still be in reach.
    assert game.do("Bob", "look at her") == ("failed", 'I see no "her" here.')
    assert game.do("Alice", "@dig north to The Den") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Carol", "look at her") == ("failed", 'I see no "her" here.')
    assert game.server.recalled(carol).pronouns["her"] == (game.players["Alice"],)


def test_help_shows_a_builders_docstring_by_the_same_rule_and_leaves_out_old_usage_lines(game):
    alice = game.players["Alice"]
    box = make_container(game, "Alice", "a wooden box")
    # Legacy docstrings with manual usage paragraphs omit those lines in help, showing derived patterns
    # instead, while preserving multi-line summaries and wrapped rule bullets.
    source = (
        "def shake():\n"
        '    """Shake it, hard,\n    to see what rattles.\n\n'
        "    shake <this>\n    rattle <this> twice\n\n"
        "    - Whatever is inside\n      rattles.\n    - It is noisy.\n\n"
        '    A paragraph for whoever reads the verb, which help leaves out."""\n'
        "    pass\n"
    )
    game.db.add_verb(
        box, "shake", source, owner=alice, perms="rx", commands=["shake <this>", "rattle <this>"]
    )
    assert game.do("Alice", "help shake") == ("done", None)
    assert game.heard()["Alice"] == [
        "Shake it, hard, to see what rattles.",
        "    shake a wooden box",
        "    rattle a wooden box",
        "    - Whatever is inside rattles.",
        "    - It is noisy.",
    ]
    # Docstrings without a legacy usage paragraph render the same way.
    source = 'def jiggle():\n    """Jiggle it.\n\n    - Gently.\n    """\n    pass\n'
    game.db.add_verb(box, "jiggle", source, owner=alice, perms="rx", commands=["jiggle <this>"])
    assert game.do("Alice", "help jiggle") == ("done", None)
    assert game.heard()["Alice"] == ["Jiggle it.", "    jiggle a wooden box", "    - Gently."]


def test_help_with_a_thing_lists_its_commands_and_shows_only_the_docstrings_one_may_read(game):
    alice = game.players["Alice"]
    box = make_container(game, "Alice", "a wooden box")
    assert game.do("Alice", "drop box") == ("done", None)  # now in reach for Bob
    game.heard()
    assert game.do("Bob", "help box") == ("done", None)
    told = game.heard()["Bob"]
    assert told[:3] == [
        "With a wooden box, you can type:",
        "Put something in this container, or several things.",
        "    put <things> in|into|inside|on|onto a wooden box",
    ]
    # Bob's help on Alice's box omits player-owned take/drop/give and Alice's @lock, while keeping public
    # container commands.
    assert "Pick up something here, or several things." not in told
    assert not any(line.strip().startswith("@lock") for line in told)
    assert "    unlock a wooden box with <thing>" in told and "    lock a wooden box" in told
    assert game.do("Bob", "help alice") == ("done", None)
    assert game.heard()["Bob"] == ["There are no commands for Alice."]
    assert game.do("Bob", "help here")[0] == "done"
    told = game.heard()["Bob"]  # public room commands only (no @lock)
    assert (
        told[:3] == ["Here, you can type:", "Look around, or at something.", "    l*ook"]
        and "    @exits" in told
    )
    assert not any(line.strip().startswith("@lock") for line in told)
    # For an unreadable verb, help still shows its command patterns to others but hides its docstring.
    source = 'def polish():\n    """Make it shine.\n\n    Then it shines."""\n    pass\n'
    game.db.add_verb(box, "polish", source, owner=alice, perms="x", commands=["polish <this>"])
    assert game.do("Alice", "help polish") == ("done", None)
    assert game.heard()["Alice"] == ["Make it shine.", "    polish a wooden box"]
    assert game.do("Bob", "help polish") == ("done", None)
    assert game.heard()["Bob"] == ["polish a wooden box"]
    assert game.do("Bob", "help zebra") == (
        "failed",
        'There is no command or thing here called "zebra". Type help for a list.',
    )


def test_a_near_miss_of_a_command_says_what_to_try(game):
    assert game.do("Alice", "@dig north") == (
        "failed",
        "I don't understand that. Try: @dig <direction> to <name...> or "
        "@dig <direction> through <door> to <name...>",
    )
    assert game.do("Alice", "@lock") == (
        "failed",
        "I don't understand that. Try: @lock here or @lock here with <key>",
    )
    assert game.do("Alice", "dance") == ("failed", "I don't understand that.")  # unrecognized command
    # Room huh runs for unmatched lines, so an exit named after a command word is still traversable.
    assert game.do("Alice", "@dig say to The Hall") == ("done", None)
    game.heard()
    assert game.do("Alice", "say") == ("done", None)  # say needs args; exit runs
    assert game.where(game.players["Alice"]) == game.named("The Hall")


def test_a_command_of_something_you_carry_that_only_a_feature_runs_says_to_add_it_as_one(game):
    # Carried objects with non-<this> commands only activate once added as features; sys.huh hints how to
    # add them until then.
    assert game.do("Alice", "@create a generic adventurer's kit") == ("done", None)
    assert game.do("Alice", "@verb kit.stats stats") == ("done", None)
    game.heard()
    said = (
        "I don't understand that. Your generic adventurer's kit has a stats command. Add it as a feature to "
        "use it: @add-feature generic adventurer's kit."
    )
    assert game.do("Alice", "stats") == ("failed", said)
    assert game.heard() == {"Alice": [said]}
    assert game.do("Bob", "stats") == ("failed", "I don't understand that.")  # Bob does not carry the kit
    assert game.do("Alice", "@add-feature generic adventurer's kit") == ("done", None)
    assert game.do("Alice", "stats") == ("done", None)  # runs the no-op stub once added as a feature


# -- restart ----------------------------------------------------------------------


def test_the_world_survives_a_restart(runtime, pool, tmp_path):
    path = tmp_path / "world.db"
    with Store(path) as store:
        game = new_game(runtime, store)
        assert game.do("Alice", "@dig north to The Garden") == ("done", None)
        assert game.do("Alice", "@create a grey rock") == ("done", None)
        assert game.do("Alice", "north") == ("done", None)
        assert game.do("Alice", "drop rock") == ("done", None)

    with Store(path) as store:
        db = store.load()
        players = {"Alice": game.players["Alice"], "Bob": game.players["Bob"]}
        game = Game(db, Server(db, Runtime(pool), store=store), players)
        assert game.do("Bob", "north") == ("done", None)
        assert game.do("Bob", "get rock") == ("done", None)
        assert game.do("Bob", "say Thanks, Alice.") == ("done", None)
        assert game.heard() == {
            "Bob": [
                "You go north.",
                "The Garden",
                "A room like any other.",
                "You see a grey rock here.",
                "Alice is here.",
                "You take a grey rock.",
                'You say, "Thanks, Alice."',
            ],
            "Alice": ["Bob arrives.", "Bob takes a grey rock.", 'Bob says, "Thanks, Alice."'],
        }
        assert game.do("Alice", "@create a second rock") == ("done", None)

    with Store(path) as store:
        db = store.load()
        assert db.get_value(game.named("a grey rock"), "location") == objref(game.players["Bob"])
        assert db.owner(game.named("a second rock")) == game.players["Alice"]
