"""Tests for named and pronoun possessives (``Bob's hat``, ``his hat``) across slots, ``match_things()``,
and ``which()``."""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import objref
from moot.world.commands import in_reach, match_among, nameable, possessors, resolve

# Counting read verb to confirm another player's carried item never runs <this> commands for Alice.
READ = """
def read():
    this.reads = this.reads + 1
    player.tell('You read ' + this.name + '.')
"""


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.join("James")
    game.server.presence = lambda oid: (0.0, 0.0)
    for who, line in [
        ("Bob", "@create a red hat"),
        ("Bob", "@create a blue hat"),
        ("James", "@create a green hat"),
        ("Alice", "@create a grey hat"),
    ]:
        assert game.do(who, line) == ("done", None), line
    game.heard()
    return game


def hats(game) -> tuple[int, int, int, int]:
    return tuple(game.named(f"a {colour} hat") for colour in ("red", "blue", "green", "grey"))


def test_a_possessive_names_what_a_person_here_carries_and_the_command_applies_its_own_rule(game):
    red, blue, green, grey = hats(game)
    assert game.do("Alice", "look Bob's red hat") == ("done", None)
    assert game.heard()["Alice"] == ["a red hat", "You see nothing special."]  # name and description only
    assert game.do("Alice", "@examine Bob's red hat") == ("done", None)
    assert game.heard()["Alice"][0].startswith(f"a red hat (#{red}) is a generic thing owned by Bob")
    # Names ending in 's' accept both trailing apostrophe and "'s".
    for line in ("look James' hat", "look James's hat", "look the James' green hat"):
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard()["Alice"][0] == "a green hat", line
    # Another player's carried item is not in_reach() and does not bind 'it'.
    assert not in_reach(game.db, game.players["Alice"], red)
    assert game.do("Alice", "look it") == ("failed", 'I see no "it" here.')


def test_an_ordinal_and_a_question_name_among_what_the_person_carries(game):
    red, blue, green, grey = hats(game)
    question = f'Which "Bob\'s hat" do you mean: a red hat (#{red}) or a blue hat (#{blue})?'
    assert game.do("Alice", "look Bob's hat") == ("failed", question)  # only Bob's hats are candidates
    assert game.do("Alice", "2") == ("done", None)
    assert game.heard()["Alice"][-2] == "a blue hat"
    assert game.do("Alice", "look Bob's second hat") == ("done", None)
    assert game.heard()["Alice"][0] == "a blue hat"
    kind, lines = game.do("Alice", "@commands look Bob's second hat")
    bob = game.players["Bob"]
    said = f"\"Bob's second hat\" names the second of the things Bob (#{bob}) carries that 'hat' names"
    assert f"    {said}: a blue hat (#{blue})." in lines
    kind, lines = game.do("Alice", "@commands look Bob's red hat")
    said = f"\"Bob's red hat\" names what 'red hat' names among what Bob (#{bob}) carries"
    assert f"    {said}: a red hat (#{red})." in lines
    # An item literally named "Bob's hat" in the room takes precedence over possessive lookup.
    lookalike = game.db.create(game.sys("thing"), owner=game.players["Alice"])
    game.db.set_value(lookalike, "name", "Bob's hat")
    game.db.set_value(lookalike, "location", objref(game.players["Alice"]))
    alice_held = game.db.get_value(game.players["Alice"], "contents")
    game.db.set_value(game.players["Alice"], "contents", [*alice_held, objref(lookalike)])
    found = resolve(game.db, game.players["Alice"], "look Bob's hat")
    assert found.winner.kwargs == {"thing": objref(lookalike)}


def test_only_a_person_has_possessives_so_what_a_thing_holds_is_named_only_where_it_shows_it(game):
    for line in (
        "@create container called a tin box",
        "@create a coin",
        "open box",
        "put coin in box",
        "close box",
        "drop box",
    ):
        assert game.do("Alice", line) == ("done", None), line
    game.heard()
    for line in ("look box's coin", "look tin box's coin", "take box's coin"):
        assert game.do("Alice", line) == ("failed", f'I see no "{line.split(" ", 1)[1]}" here.'), line
    assert game.do("Alice", "open box") == ("done", None)
    assert game.do("Alice", "look box's coin") == ("failed", 'I see no "box\'s coin" here.')
    assert game.do("Alice", "look coin in box") == ("done", None)  # nested container syntax works


def test_a_person_not_here_has_no_possessive(game):
    for line in ("@dig east to The Shed", "east"):
        assert game.do("Bob", line) == ("done", None), line
    assert game.do("Alice", "look Bob's red hat") == ("failed", 'I see no "Bob\'s red hat" here.')
    assert game.do("Alice", "look Zed's hat") == ("failed", 'I see no "Zed\'s hat" here.')


def test_a_carried_things_own_this_commands_still_need_reach(game):
    # Possessives never dispatch <this> commands on items carried by another player.
    db = game.db
    bob, alice = game.players["Bob"], game.players["Alice"]
    note = db.create(game.sys("thing"), owner=bob)
    db.set_value(note, "name", "a note")
    db.add_prop(note, "reads", 0, owner=bob, perms="rw")
    db.add_verb(note, "read", READ.lstrip("\n"), owner=bob, perms="rx", commands=["read <this>"])
    db.set_value(note, "location", objref(bob))
    db.set_value(bob, "contents", [*db.get_value(bob, "contents"), objref(note)])
    assert game.do("Alice", "read Bob's note")[0] == "failed"
    assert game.do("Bob", "read note") == ("done", None)
    assert db.get_value(note, "reads") == 1  # only Bob's own read ran
    # Even with Alice's own readable note in reach, 'read Bob's note' does not dispatch to it.
    mine = db.create(note, owner=alice)
    db.set_value(mine, "name", "a note")
    db.set_value(mine, "reads", 0)
    db.set_value(mine, "location", objref(alice))
    db.set_value(alice, "contents", [*db.get_value(alice, "contents"), objref(mine)])
    assert game.do("Alice", "read Bob's note") == ("failed", 'I see no "Bob\'s note" here.')
    assert db.get_value(note, "reads") == 1 and db.get_value(mine, "reads") == 0


def test_take_drop_and_give_refuse_what_someone_else_carries_by_who_has_it(game):
    red, blue, green, grey = hats(game)
    for line in ("take Bob's red hat", "drop Bob's red hat", "give Bob's red hat to James", f"take #{red}"):
        assert game.do("Alice", line) == ("failed", "Bob has a red hat."), line
    assert game.db.get_value(red, "location") == objref(game.players["Bob"])
    # Possessives for an absent player fail cleanly as not found.
    for line in ("@dig east to The Shed", "east"):
        assert game.do("Bob", line) == ("done", None), line
    assert game.do("Alice", f"take #{red}") == ("failed", f'I see no "#{red}" here.')


def test_match_things_and_which_read_a_possessive_among_the_things_they_are_given(game):
    red, blue, green, grey = hats(game)
    db, alice = game.db, game.players["Alice"]
    every = [red, blue, green, grey]
    assert match_among(db, alice, "Bob's hat", every) == [red, blue]
    assert match_among(db, alice, "Bob's second hat", every) == [blue]
    assert match_among(db, alice, "Bob's hat", [blue, grey]) == [blue]  # restricted to given candidates
    assert match_among(db, alice, "James' hat", every) == [green]
    assert match_among(db, alice, "Bob's hat", [grey]) == []
    # which() supports possessives for both unique matches and ambiguity prompts.
    pick = (
        "def pick(words: str):\n"
        "    found = which(words, [Obj(n) for n in this.hats])\n"
        "    player.tell('Picked ' + ('nothing' if found is None else name_of(found)) + '.')\n"
    )
    board = db.create(game.sys("thing"), owner=alice)
    db.set_value(board, "name", "a board")
    db.add_prop(board, "hats", every, owner=alice, perms="r")
    db.add_verb(board, "pick", pick, owner=alice, perms="rx", commands=["pick <words> on <this>"])
    db.set_value(board, "location", objref(alice))
    db.set_value(alice, "contents", [*db.get_value(alice, "contents"), objref(board)])
    assert game.do("Alice", "pick James' hat on board") == ("done", None)
    assert game.heard()["Alice"] == ["Picked a green hat."]
    kind, _ = game.do("Alice", "pick Bob's hat on board")
    assert kind == "suspended"
    assert game.do("Alice", "red") == ("done", None)
    assert game.heard()["Alice"][-1] == "Picked a red hat."


def test_a_curly_apostrophe_as_a_phone_types_it_reads_as_a_straight_one(game):
    red, blue, green, grey = hats(game)
    db, alice = game.db, game.players["Alice"]
    for line, said in [
        ("look Bob\u2019s red hat", "a red hat"),
        ("look James\u2019 hat", "a green hat"),
        ("look James\u2019s hat", "a green hat"),
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard()["Alice"][0] == said, line
    assert game.do("Alice", "take Bob\u2019s red hat") == ("failed", "Bob has a red hat.")
    # Curly apostrophes work inside player names (e.g. O'Brien) and across match_things()/which().
    game.join("O'Brien")
    assert game.do("O'Brien", "@create a tweed hat") == ("done", None)
    tweed = game.named("a tweed hat")
    assert match_among(db, alice, "O\u2019Brien\u2019s hat", [red, tweed]) == [tweed]
    assert match_among(db, alice, "Bob\u2019s hat", [red, blue, green]) == [red, blue]
    # oops recognizes curly-apostrophe possessives and fixes the typo after them.
    line = "look Bob\u2019s lmap"
    res = resolve(db, alice, line)
    assert res.message == f'I see no "{line[5:]}" here.' and line[slice(*res.fix)] == "lmap"


# -- pronoun possessives: his hat, her hat, their hat ------------------------------------------------------


def test_his_her_and_their_name_what_the_person_each_pronoun_names_carries(game):
    red, blue, green, grey = hats(game)
    game.join("Carol")
    assert game.do("Carol", "@create a straw hat") == ("done", None)
    straw, carol = game.named("a straw hat"), game.players["Carol"]
    for who, line in [("Bob", "@pronouns he"), ("Carol", "@pronouns she")]:  # James defaults to they/them
        assert game.do(who, line) == ("done", None), line
    # Look at each person first to set their pronoun referent before testing his/her/their.
    for person, line, said in [
        ("Bob", "look his red hat", "a red hat"),
        ("Carol", "look her hat", "a straw hat"),
        ("James", "look their hat", "a green hat"),
    ]:
        assert game.do("Alice", f"look {person}") == ("done", None), person
        game.heard()
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard()["Alice"][0] == said, line
    # Pronoun possessives support ordinals, disambiguation prompts, and command rules.
    assert game.do("Alice", "look his second hat") == ("done", None)
    assert game.heard()["Alice"][0] == "a blue hat"
    question = f'Which "his hat" do you mean: a red hat (#{red}) or a blue hat (#{blue})?'
    assert game.do("Alice", "look his hat") == ("failed", question)
    assert game.do("Alice", "take her hat") == ("failed", "Carol has a straw hat.")
    kind, lines = game.do("Alice", "@commands look her hat")
    said = f"'her hat' names what 'hat' names among what Carol (#{carol}) carries: a straw hat (#{straw})."
    assert f"    {said}" in lines
    # Bare 'her' resolves to Carol, while 'her <unknown>' fails as not found.
    game.heard()
    assert game.do("Alice", "look at her") == ("done", None)
    assert game.heard()["Alice"][0] == "Carol"
    assert game.do("Alice", "look her lamp") == ("failed", 'I see no "her lamp" here.')
    # Once the referenced player leaves the room, pronoun possessives stop matching.
    for line in ("@dig east to The Shed", "east"):
        assert game.do("Bob", line) == ("done", None), line
    assert game.do("Alice", "look his hat") == ("failed", 'I see no "his hat" here.')
    assert game.db.get_value(grey, "location") == objref(game.players["Alice"])  # Alice's own hat not matched


def test_their_names_someone_only_while_them_names_a_person(game):
    red, blue, green, grey = hats(game)
    alice, james = game.players["Alice"], game.players["James"]
    for line in ("@create a rock", "drop rock", "look James", "look their hat"):
        assert game.do("Alice", line) == ("done", None), line
    assert game.heard()["Alice"][-2] == "a green hat"
    # Looking at a thing overwrites 'them', clearing 'their <item>'.
    assert game.do("Alice", "look rock") == ("done", None)
    assert game.do("Alice", "look their hat") == ("failed", 'I see no "their hat" here.')
    # An item literally named 'their hat' matches before pronoun possessive lookup.
    theirs = game.db.create(game.sys("thing"), owner=alice)
    game.db.set_value(theirs, "name", "their hat")
    game.db.set_value(theirs, "location", objref(alice))
    game.db.set_value(alice, "contents", [*game.db.get_value(alice, "contents"), objref(theirs)])
    found = resolve(game.db, alice, "look their hat", pronouns={"them": (james,)})
    assert found.winner.kwargs == {"thing": objref(theirs)}


def test_a_pronoun_possessive_reads_in_match_things_which_and_oops_and_never_in_this(game):
    red, blue, green, grey = hats(game)
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    every = [red, blue, green, grey]
    him = {"him": (bob,)}
    assert match_among(db, alice, "his hat", every, pronouns=him) == [red, blue]
    assert match_among(db, alice, "his blue hat", every, pronouns=him) == [blue]
    assert match_among(db, alice, "his hat", every) == []  # no matches without pronoun context
    assert match_among(db, alice, "his hat", [grey], pronouns=him) == []  # restricted to given candidates
    # which() uses the acting player's pronoun context for pronoun possessives.
    pick = (
        "def pick(words: str):\n"
        "    found = which(words, [Obj(n) for n in this.hats])\n"
        "    player.tell('Picked ' + ('nothing' if found is None else name_of(found)) + '.')\n"
    )
    board = db.create(game.sys("thing"), owner=alice)
    db.set_value(board, "name", "a board")
    db.add_prop(board, "hats", every, owner=alice, perms="r")
    db.add_verb(board, "pick", pick, owner=alice, perms="rx", commands=["pick <words> on <this>"])
    db.set_value(board, "location", objref(alice))
    db.set_value(alice, "contents", [*db.get_value(alice, "contents"), objref(board)])
    assert game.do("Bob", "@pronouns he") == ("done", None)
    assert game.do("Alice", "look Bob") == ("done", None)
    game.heard()
    assert game.do("Alice", "pick his blue hat on board") == ("done", None)
    assert game.heard()["Alice"] == ["Picked a blue hat."]
    # oops skips valid possessive pronoun 'his' and replaces the misspelled item word.
    res = resolve(db, alice, "look his hta", pronouns=him)
    assert res.message == 'I see no "his hta" here.' and "look his hta"[slice(*res.fix)] == "hta"
    assert game.do("Alice", "look his hta") == ("failed", 'I see no "his hta" here.')
    question = f'Which "his hat" do you mean: a red hat (#{red}) or a blue hat (#{blue})?'
    assert game.do("Alice", "oops hat") == ("failed", question)
    # Pronoun possessives never dispatch <this> commands on another player's carried items.
    note = db.create(game.sys("thing"), owner=bob)
    db.set_value(note, "name", "a note")
    db.add_prop(note, "reads", 0, owner=bob, perms="rw")
    db.add_verb(note, "read", READ.lstrip("\n"), owner=bob, perms="rx", commands=["read <this>"])
    db.set_value(note, "location", objref(bob))
    db.set_value(bob, "contents", [*db.get_value(bob, "contents"), objref(note)])
    assert game.do("Alice", "read his note")[0] == "failed"
    assert db.get_value(note, "reads") == 0


def test_the_server_says_whom_his_her_and_their_name_for_the_player_alone_as_a_line_reads_them(game):
    # server.possessives() returns each player's active his/her/their referents currently in the room.
    red, blue, green, grey = hats(game)
    db, server = game.db, game.server
    alice, bob, james = game.players["Alice"], game.players["Bob"], game.players["James"]
    carol = game.join("Carol")
    assert game.do("Carol", "@create a straw hat") == ("done", None)
    for who, line in [("Bob", "@pronouns he"), ("Carol", "@pronouns she")]:  # James defaults to they/them
        assert game.do(who, line) == ("done", None), line
    assert server.possessives(alice) == {}
    for line in ("look Bob", "look Carol", "look James"):
        assert game.do("Alice", line) == ("done", None), line
    assert server.possessives(alice) == {"his": bob, "her": carol, "their": james}
    assert server.possessives(bob) == server.possessives(carol) == {}  # pronoun state is per player
    # Verify every possessive maps to the holder's carried items listed in nameable().
    carried = [(oid, holder) for oid, where, holder in nameable(db, alice) if where == "carried"]
    for word, person in [("his", bob), ("her", carol), ("their", james)]:
        for oid in (oid for oid, holder in carried if holder == person):
            assert game.do("Alice", f"look {db.name(person)}") == ("done", None)
            assert server.possessives(alice)[word] == person
            game.heard()
            assert game.do("Alice", f"look {word} {db.name(oid)}") == ("done", None), (word, oid)
            assert game.heard()["Alice"][0] == db.name(oid), (word, oid)
    # After referencing a hat, 'them' refers to a thing so 'their' is omitted.
    assert server.possessives(alice) == {"his": bob, "her": carol}
    assert game.do("Alice", "look their hat") == ("failed", 'I see no "their hat" here.')
    # Players who leave the room are excluded from server.possessives().
    for line in ("@dig east to The Shed", "east"):
        assert game.do("Bob", line) == ("done", None), line
    assert server.possessives(alice) == {"her": carol}
    assert possessors(db, alice, {"him": (bob,), "her": (carol,), "them": (red, green)}) == {"her": carol}
    assert possessors(db, alice, {"them": (james,)}) == {"their": james}
