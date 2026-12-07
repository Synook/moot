"""Tests for ``Player``-annotated command slots resolving any player world-wide (online or offline).

Covers exact case/whitespace-insensitive matching, ``me`` and ``#N``, longest-run matching before
``<text...>``, online-player suggestions on failure, decoy resistance, and core commands using ``Player``.
"""

from __future__ import annotations

import pytest
from game import keeping, new_game

from moot.gateway.api import offered_commands
from moot.runtime import objref
from moot.world import Store, editing
from moot.world.commands import resolve, slot_kinds, slot_problems

# Custom builder verb with an optional Player slot.
POKE = '''
def poke(person: Player | None = None):
    """Poke someone, wherever they are."""
    if person is None:
        player.tell("You poke the air.")
        return
    player.tell("You poke " + person.name + ".")
'''


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    keeping(game)  # enable store for offline page delivery
    for name in ("Carol", "Ann Lee"):
        game.join(name)
    online(game, "Alice", "Bob", "Carol")  # leave Ann Lee offline
    game.heard()
    return game


def online(game, *names: str) -> None:
    """Configure server presence so only the named players appear connected."""
    connected = {game.players[name]: (0.0, 0.0) for name in names}
    game.server.online = lambda: list(connected)
    game.server.presence = connected.get


def poker(game) -> int:
    """Create a carried feature for Alice defining ``poke`` and ``poke <person>``."""
    db, alice = game.db, game.players["Alice"]
    kit = db.create(game.sys("thing"), owner=alice)
    db.set_value(kit, "name", "a poking stick")
    db.add_verb(kit, "poke", POKE.lstrip(), owner=alice, commands=["poke", "poke <person>"])
    db.set_value(alice, "features", [objref(kit)])
    return kit


def test_a_player_slot_names_a_player_anywhere_by_name_in_full_me_or_their_number(game):
    poker(game)
    db, alice, bob, ann = game.db, game.players["Alice"], game.players["Bob"], game.players["Ann Lee"]
    for name in ("Bob", "Ann Lee"):  # move Bob and Ann Lee out of the start room
        db.set_value(game.players[name], "location", None)
    for line, said in [
        ("poke Bob", "You poke Bob."),
        ("poke  bOB ", "You poke Bob."),  # case- and spacing-insensitive
        ("poke ann   LEE", "You poke Ann Lee."),  # matches offline player by full name
        ("poke me", "You poke Alice."),
        (f"poke #{bob}", "You poke Bob."),
        ("poke", "You poke the air."),  # omitted optional Player slot defaults to None
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard() == {"Alice": [said]}, line
    found = resolve(db, alice, "poke Ann Lee")
    assert found.winner is not None and found.winner.kwargs == {"person": objref(ann)}


def test_nothing_else_names_a_player_and_the_failure_names_who_is_connected(game):
    poker(game)
    bob, rock = game.players["Bob"], game.db.create(game.sys("thing"), owner=game.players["Alice"])
    # Rejects prefixes, pronouns, non-player objects, and non-player #IDs.
    connected = "Connected now: Bob and Carol."  # lists other connected players by ID, excluding offline
    for words in ("bo", "b", "ann", "Bob Lee", "him", "a poking stick", f"#{rock}", "#99999"):
        assert game.do("Alice", f"poke {words}") == (
            "failed",
            f"There is no player called {words}. {connected}",
        )
    assert game.do("Alice", f"poke #{bob}") == ("done", None)
    # When no other players are connected, omit the suggestion list.
    online(game, "Alice")
    assert game.do("Alice", "poke bo") == ("failed", "There is no player called bo.")
    # With >6 connected players, suggest matching initial letter or point to @who.
    for name in ("Bea", "Dave", "Erin", "Frank", "Grace", "Hal"):
        game.join(name)
    online(game, "Alice", "Bob", "Carol", "Bea", "Dave", "Erin", "Frank", "Grace", "Hal")
    assert game.do("Alice", "poke bo") == ("failed", "There is no player called bo. Did you mean Bob or Bea?")
    assert game.do("Alice", "poke zed") == (
        "failed",
        "There is no player called zed. @who lists who is connected.",
    )
    assert game.do("Alice", "poke  Ann  Le") == (  # normalizes whitespace in error message
        "failed",
        "There is no player called Ann Le. @who lists who is connected.",
    )


def test_page_takes_the_longest_run_of_words_that_names_one_player(game):
    online(game, "Alice", "Bob", "Carol", "Ann Lee")
    assert game.do("Alice", "page Ann Lee hello there") == ("done", None)
    assert game.heard() == {
        "Alice": ["You page Ann Lee: hello there"],
        "Ann Lee": ["Alice pages you: hello there"],
    }
    # Longest matching player name ('Ann Lee') beats shorter prefix player ('Ann').
    game.join("Ann")
    assert game.do("Alice", "page Ann Lee hi") == ("done", None)
    assert game.heard()["Ann Lee"] == ["Alice pages you: hi"]
    assert game.do("Alice", "page ann hi") == ("done", None)  # queued offline page for Ann
    assert game.heard() == {"Alice": ["Ann is not connected. Your page waits in their messages."]}
    # Unmatched names report the first word when no player name matches.
    assert game.do("Alice", "page Ann Le hi") == ("done", None)  # matches Ann with text 'Le hi'
    assert game.do("Alice", "page Annie hello there") == (
        "failed",
        "There is no player called Annie. Connected now: Bob, Carol and Ann Lee.",
    )


def test_a_player_slot_that_names_nobody_keeps_its_place_against_a_things_this_pattern(game):
    # A decoy item named Zed cannot intercept player commands (page/@gag) when no player Zed exists.
    db, bob = game.db, game.players["Bob"]
    zed = db.create(game.sys("thing"), owner=bob)
    db.set_value(zed, "name", "Zed")
    room = game.where(bob)
    db.set_value(zed, "location", objref(room))
    db.set_value(room, "contents", [*db.get_value(room, "contents"), objref(zed)])
    catch = "def catch(text: str = ''):\n    player.tell('Zed catches it.')\n"
    db.add_verb(zed, "catch", catch, owner=bob, perms="rx", commands=["page <this> <text...>", "@gag <this>"])
    told = "There is no player called Zed. Connected now: Bob and Carol."
    for line in ("page Zed hi", "@gag Zed"):
        assert game.do("Alice", line) == ("failed", told), line
    assert game.heard() == {"Alice": [told, told]}
    page = f"#{game.sys('player')}.page"
    lines = game.do("Alice", "@commands page Zed hi")[1]
    assert lines[-1] == f"Result: {told}"
    assert any(
        f"{page} ('page <person> <text...>') comes first, and its <person> names nobody" in line
        for line in lines
    )


def test_oops_fixes_a_player_slots_words_by_the_names_of_players(game):
    assert game.do("Alice", "page Bbo are you there") == (
        "failed",
        "There is no player called Bbo. Connected now: Bob and Carol.",
    )
    assert game.server.recalled(game.players["Alice"]).oops == ("page Bbo are you there", (5, 8))
    assert game.do("Alice", "oops Bob") == ("done", None)
    assert game.heard()["Bob"] == ["Alice pages you: are you there"]
    # oops picks the unrecognized token in a multi-word player name.
    assert game.do("Alice", "@gag Ann Leigh")[0] == "failed"
    assert game.do("Alice", "oops Lee") == ("done", None)
    assert game.db.get_value(game.players["Alice"], "gagged") == [objref(game.players["Ann Lee"])]


def test_a_player_slot_is_player_or_player_or_none_and_the_editor_the_checker_and_the_api_know_it(game):
    kit = poker(game)
    assert slot_problems(POKE, "poke", ["poke", "poke <person>"]) == []
    assert slot_kinds(POKE, "poke", "poke <person>") == {"person": "player"}
    [(_pattern, why)] = slot_problems(POKE, "poke", ["poke <person...>"])
    assert why == "<person...> takes the rest of the line as text, but person is annotated Player"
    # Player is recognized by the type checker as a subtype of Obj.
    assert game.server.check_verb(kit, "poke", POKE.lstrip(), ["poke", "poke <person>"]) == []
    misused = "def poke(person: Player):\n    return Player(3)\n"
    [found] = game.server.check_verb(kit, "poke", misused, ["poke <person>"])
    assert found["code"] == "call-non-callable"
    # Core commands using Player slots type-check cleanly.
    for key, name in [("player", "page"), ("room", "allow"), ("building", "show_quota"), ("admin", "toad")]:
        oid = game.sys(key)
        assert game.server.check_verb(oid, name, game.db.objects[oid]["verbs"][name]["code"]) == [], name
    # /api/commands advertises 'player' for Player slots and 'text' for @join.
    listed = {c["pattern"]: c["slots"] for c in offered_commands(game.db, game.players["Alice"])}
    assert listed["page <person> <text...>"] == {"person": "player", "text": "text"}
    assert listed["@gag <person>"] == {"person": "player"}
    assert listed["@grants <person>"] == {"person": "player"}
    assert listed["@join <person>"] == {"person": "text"}
    assert listed["poke <person>"] == {"person": "player"}
    # Override stubs preserve the Player annotation.
    made = editing.override_verb(game.db, game.players["Bob"], game.players["Bob"], "page")
    assert made.startswith("def page(person: Player, text: str):")


# -- core commands using Player slots --------------------------------------------------------------------


def test_each_command_that_names_a_player_takes_one_by_name_and_refuses_as_before(game):
    db, ann = game.db, game.players["Ann Lee"]
    nobody = "There is no player called Nobody. Connected now: Bob and Carol."
    for line in (  # consistent unknown-player error across commands
        "@grants Nobody",
        "@gag Nobody",
        "@ungag Nobody",
        "page Nobody hi",
        "@quota Nobody",
        "@allow Nobody here",
        "@disallow Nobody here",
    ):
        assert game.do("Alice", line) == ("failed", nobody), line
    # @grants inspects self by default or any named player (including offline).
    game.heard()
    assert game.do("Alice", "@grants") == ("done", None)
    assert game.do("Alice", "@grants ann lee") == ("done", None)
    assert game.heard()["Alice"] == ["You have programmer.", "Ann Lee has programmer."]
    # @gag and @ungag work by name or #ID and reject self-gagging.
    assert game.do("Alice", "@gag me") == ("failed", "You can't gag yourself.")
    assert game.do("Alice", f"@gag #{ann}") == ("done", None)
    assert game.do("Alice", "@gag Ann Lee") == ("failed", "You already gag Ann Lee.")
    assert game.do("Alice", "@ungag ann lee") == ("done", None)
    assert game.do("Alice", "@ungag Ann Lee") == ("failed", "You don't gag Ann Lee.")
    # Paging an offline player queues the message in their inbox.
    game.heard()
    assert game.do("Alice", "page Ann Lee hi") == ("done", None)
    assert game.heard() == {"Alice": ["Ann Lee is not connected. Your page waits in their messages."]}
    # @quota resolves player by name, 'me', or #ID.
    for line in ("@quota bob", "@quota me", f"@quota #{ann}"):
        assert game.do("Alice", line) == ("done", None), line
    # @allow and @disallow normalize output to the player's canonical name.
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "@allow ANN LEE here") == ("done", None)
    assert game.heard()["Alice"] == ["Ann Lee can come into The Garden even when it is locked."]
    assert game.do("Alice", f"@allow #{ann} here") == ("failed", "Ann Lee can already come into The Garden.")
    game.heard()
    assert game.do("Alice", "@disallow ann lee here") == ("done", None)
    assert game.heard()["Alice"] == ["Ann Lee can no longer come into The Garden while it is locked."]
    assert game.do("Alice", "@disallow Bob here") == ("failed", "Bob is not allowed into The Garden.")
    assert db.get_value(game.named("The Garden"), "allowed") == []
    assert game.do("Bob", "@allow Ann Lee here") == (  # refused on unowned room
        "failed",
        "You can't change who comes into The First Room. It isn't yours.",
    )


def test_join_still_takes_the_start_of_the_name_of_someone_connected(game):
    # @join accepts exact names or prefixes of connected players (prompting with which() on ambiguity).
    assert game.do("Carol", "@dig north to The Den") == ("done", None)
    assert game.do("Carol", "north") == ("done", None)
    game.heard()
    assert game.do("Alice", "@join car") == ("done", None)
    assert game.where(game.players["Alice"]) == game.named("The Den")
    assert game.do("Bob", "@join ann") == (
        "failed",
        "There is no player called ann. Connected now: Alice and Carol.",
    )


def test_grant_and_revoke_take_the_longest_run_of_words_that_names_a_player_before_the_grant(game):
    db, ann = game.db, game.players["Ann Lee"]
    game.players["Wizard"] = 2
    online(game, "Wizard", "Alice", "Bob", "Carol")
    game.join("Ann")  # shorter player name sharing prefix with Ann Lee
    assert game.do("Wizard", "@grant Ann Lee admin") == ("done", None)
    assert db.get_value(ann, "grants") == ["programmer", "admin"]
    assert game.do("Wizard", "@revoke ann lee admin") == ("done", None)
    assert db.get_value(ann, "grants") == ["programmer"]
    assert game.do("Wizard", "@grant Ann Lee wizard") == (
        "failed",
        "You can't grant wizard. Type @wizard Ann Lee instead.",
    )
    assert game.do("Wizard", "@grant Ann Lee lots") == (
        "failed",
        "There is no grant called lots. The grants are wizard, admin and programmer.",
    )
    assert game.do("Wizard", "@grant Ann Leigh admin") == (  # matches Ann; 'Leigh admin' is not a valid grant
        "failed",
        "There is no grant called Leigh admin. The grants are wizard, admin and programmer.",
    )
    assert game.do("Wizard", "@grant Annie Lee admin")[1].startswith("There is no player called Annie.")


def test_quota_tells_its_patterns_apart_by_the_words_before_is(game):
    # @quota disambiguates '<person> schedules is <n>' vs a player whose full name ends in 'Schedules'.
    db, bob = game.db, game.players["Bob"]
    game.players["Wizard"] = 2
    schedules = game.join("Bob Schedules")
    assert game.do("Wizard", "@quota Bob schedules is 3") == ("done", None)  # sets Bob's schedule quota
    assert (db.get_value(bob, "quota_schedules"), db.get_value(bob, "quota_objects")) == (3, None)
    assert db.get_value(schedules, "quota_objects") is None
    db.set_value(bob, "name", "Bobby")  # rename Bob so only 'Bob Schedules' matches
    assert game.do("Wizard", "@quota Bob Schedules is 4") == ("done", None)  # sets object quota for player
    assert (db.get_value(schedules, "quota_objects"), db.get_value(schedules, "quota_schedules")) == (4, None)
    assert game.do("Wizard", "@quota me schedules is 5") == ("done", None)  # sets own schedule quota
    assert (db.get_value(2, "quota_schedules"), db.get_value(2, "quota_objects")) == (5, None)


def test_toad_and_chown_tell_their_patterns_apart_by_the_words_at_the_end(runtime):
    with Store(":memory:") as store:
        game = new_game(runtime, store)
        toad_and_chown(game, store)


def toad_and_chown(game, store) -> None:
    db = game.db
    game.players["Wizard"] = 2
    online(game, "Wizard")
    for name in ("Carol", "Ann Lee"):
        game.join(name)
        store.create_account(name.replace(" ", ""), None, game.players[name])
    rock = db.create(game.sys("thing"), owner=game.players["Carol"])
    db.set_value(rock, "name", "a rock")
    db.set_value(rock, "location", objref(2))
    db.set_value(2, "contents", [*db.get_value(2, "contents"), objref(rock)])
    assert game.do("Wizard", "@chown rock to bob with its things") == ("done", None)
    assert db.owner(rock) == game.players["Bob"]
    assert game.do("Wizard", f"@chown #{rock} to Ann Lee") == ("done", None)
    assert db.owner(rock) == game.players["Ann Lee"]
    game.heard()
    assert game.do("Wizard", "@toad Carol with their things") == ("done", None)
    assert game.heard()["Wizard"][0].startswith("You toad Carol. Their account, player and ")
    assert game.do("Wizard", "@toad ann lee") == ("done", None)
    assert game.heard()["Wizard"][0].startswith("You toad Ann Lee. Their account is gone.")
    assert db.get_value(rock, "name") == "a rock" and db.owner(rock) == game.players["Ann Lee"]
