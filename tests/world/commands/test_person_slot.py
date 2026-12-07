"""Tests for ``Person``-annotated command slots (``say to``, ``whisper``, ``hug``, and custom verbs).

Covers matching nearby players (longest-run matching before ``<text...>``), rejecting non-players, decoy
resistance against ``<this>`` patterns, and override type warnings.
"""

from __future__ import annotations

import pytest
from game import new_game

from moot.gateway.api import offered_commands, things_in_reach
from moot.runtime import objref
from moot.world import editing
from moot.world.commands import resolve, slot_problems
from moot.world.db import INHERIT

# Custom builder verb with a Person slot.
HUG = '''
def hug(person: Person):
    """Hug someone here."""
    player.tell("You hug " + person.name + ".")
    person.tell(player.name + " hugs you.")
'''


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    for name in ("Carol", "Ann Lee"):
        game.join(name)
    game.server.presence = lambda oid: (0.0, 0.0)
    game.heard()
    return game


def thing(game, name: str, owner: str = "Alice") -> int:
    """Create a thing owned by ``owner`` named ``name`` in their room and return its ID."""
    db = game.db
    oid = db.create(game.sys("thing"), owner=game.players[owner])
    db.set_value(oid, "name", name)
    room = game.where(game.players[owner])
    db.set_value(oid, "location", objref(room))
    db.set_value(room, "contents", [*db.get_value(room, "contents"), objref(oid)])
    return oid


def hugger(game) -> int:
    """Create a feature owned by Alice defining ``hug <person>``."""
    kit = thing(game, "a hug kit")
    alice = game.players["Alice"]
    game.db.add_verb(kit, "hug", HUG.lstrip(), owner=alice, commands=["hug <person>"])
    game.db.set_value(alice, "features", [objref(kit)])
    return kit


def test_say_to_takes_the_longest_run_of_words_that_names_one_person(game):
    ann = game.players["Ann Lee"]
    assert game.do("Alice", "say to Ann Lee hello there") == ("done", None)
    assert game.heard()["Ann Lee"] == ['Alice says to you, "hello there"']
    # @commands reports the matched Person object and remaining text.
    kind, lines = game.do("Alice", "@commands say to Ann Lee hello there")
    [chosen] = [i for i, line in enumerate(lines) if line.startswith("  chosen: #4.say 'say to <person>")]
    assert lines[chosen + 1] == f"    with person=Ann Lee (#{ann}), text='hello there'"
    # Prefix matching, articles, and long messages stay bounded by max player name length.
    speech = " ".join(f"w{i}" for i in range(150))
    assert game.do("Alice", f"say to the ann {speech}") == ("done", None)
    assert game.heard()["Ann Lee"] == [f'Alice says to you, "{speech}"']


def test_words_that_name_nobody_here_fall_through_to_say_and_are_said_whole(game):
    thing(game, "a bed")  # 'be' matches a non-player bed, so ignored
    rock = thing(game, "a rock")
    for line, said in [
        ("say to be or not to be", "to be or not to be"),
        ("say to rock hi", "to rock hi"),  # non-player falls back to plain speech
        ("say to Zed hi", "to Zed hi"),
        (f"say to #{rock} hi", f"to #{rock} hi"),
        ("say to me hi", "to me hi"),  # speaking to 'me' falls back to plain speech
    ]:
        assert game.do("Alice", line) == ("done", None), line
        heard = game.heard()
        assert heard["Alice"] == [f'You say, "{said}"'] and heard["Bob"] == [f'Alice says, "{said}"'], line
    kind, lines = game.do("Alice", "@commands say to be or not")
    assert "  chosen: #4.say 'say <text...>' on The First Room (#7): the only command that matches" in lines
    assert any("<person>: nobody in reach is called" in line for line in lines)


def test_a_person_slot_names_people_alone_by_its_usual_reading_and_asks_which_of_two(game):
    hugger(game)
    carol = game.players["Carol"]
    rock = thing(game, "a rock")
    assert game.do("Alice", "hug bob") == ("done", None)
    assert game.heard() == {"Alice": ["You hug Bob."], "Bob": ["Alice hugs you."]}
    assert game.do("Alice", "hug me") == ("done", None)
    assert game.heard()["Alice"] == ["You hug Alice.", "Alice hugs you."]
    assert game.do("Alice", f"hug #{carol}") == ("done", None)
    # Non-players fail a Person slot with 'I see nobody called ...' and can be fixed with oops.
    assert game.do("Alice", "hug rock") == ("failed", 'I see nobody called "rock" here.')
    assert game.do("Alice", f"hug #{rock}") == ("failed", f'I see nobody called "#{rock}" here.')
    assert game.do("Alice", "hug crol") == ("failed", 'I see nobody called "crol" here.')
    game.heard()
    assert game.do("Alice", "oops carol") == ("done", None)
    assert game.heard()["Carol"] == ["Alice hugs you."]
    # Pronouns resolve to the last referenced player matching that pronoun.
    assert game.do("Bob", "@pronouns he") == ("done", None)
    assert game.do("Alice", "look Bob") == ("done", None)
    game.heard()
    assert game.do("Alice", "hug him") == ("done", None)
    assert game.heard()["Bob"] == ["Alice hugs you."]
    assert game.do("Alice", "say to him bye") == ("done", None)
    assert game.heard()["Bob"] == ['Alice says to you, "bye"']
    # Ambiguous player prefix prompts for disambiguation and executes on reply.
    smith = game.join("Ann Smith")
    ann = game.players["Ann Lee"]
    question = f'Which "Ann" do you mean: Ann Lee (#{ann}) or Ann Smith (#{smith})?'
    assert game.do("Alice", "say to Ann hello") == ("failed", question)
    assert game.do("Alice", "2") == ("done", None)
    assert game.heard()["Ann Smith"] == ['Alice says to you, "hello"']
    assert game.do("Alice", "hug Ann") == ("failed", question)
    assert game.do("Alice", "say to Ann Lee hi") == ("done", None)  # full name resolves unambiguously
    assert game.heard()["Ann Lee"] == ['Alice says to you, "hi"']


def test_an_order_to_a_player_passes_them_to_the_rooms_say_as_say_to_does(game):
    bob = game.players["Bob"]
    assert game.do("Alice", "Bob, open the door") == ("done", None)
    assert game.heard()["Bob"] == ['Alice says to you, "open the door"']
    kind, lines = game.do("Alice", "@commands Bob, hi")
    assert f"    with text='hi', person=Bob (#{bob})" in lines


def test_a_person_slot_takes_person_or_person_or_none_and_the_editor_and_the_checker_know_it(game):
    assert slot_problems(HUG, "hug", ["hug <person>"]) == []
    optional = "def hug(person: 'Person | None' = None):\n    pass\n"
    assert slot_problems(optional, "hug", ["hug", "hug <person>"]) == []
    [(pattern, why)] = slot_problems(HUG, "hug", ["hug <person...>"])
    assert why == "<person...> takes the rest of the line as text, but person is annotated Person"
    # Person is a checker-only subtype of Obj, not a callable runtime builtin.
    kit = hugger(game)
    assert game.server.check_verb(kit, "hug", HUG.lstrip()) == []
    misused = "def hug(person: Person):\n    return Person(3)\n"
    [found] = game.server.check_verb(kit, "hug", misused, ["hug <person>"])
    assert found["code"] == "call-non-callable"
    rest = game.server.check_verb(kit, "hug", HUG.lstrip(), ["hug <person...>"])
    assert [d["code"] for d in rest] == ["command-slot"]
    # Core room.say and its generated override stub type-check cleanly.
    room = game.sys("room")
    assert game.server.check_verb(room, "say", game.db.objects[room]["verbs"]["say"]["code"]) == []


def test_the_command_list_says_which_slots_name_people_and_no_verb_runs_to_read_a_line(game):
    alice = game.players["Alice"]
    hugger(game)
    listed = {c["pattern"]: c["slots"] for c in offered_commands(game.db, alice)}
    assert listed["say to <person> <text...>"] == {"person": "person", "text": "text"}
    assert listed["say <text...>"] == {"text": "text"}
    assert listed["hug <person>"] == {"person": "person"}
    assert listed["give <things> to <person>"] == {"things": "things", "person": "thing"}
    # Orders target nearby players as directed speech, but never self or plain things.
    rock = thing(game, "a rock")
    by = {t["id"]: t for t in things_in_reach(game.db, alice)}
    assert by[game.players["Bob"]]["orders"] is True
    assert "orders" not in by[alice] and "orders" not in by[rock]
    # Resolving 'say to' executes zero verb frames.
    frames = game.server.runtime.stats["frames"]
    found = resolve(game.db, alice, "say to Ann Lee hi")
    assert found.winner is not None and found.winner.kwargs["person"] == objref(game.players["Ann Lee"])
    assert game.server.runtime.stats["frames"] == frames


# Decoy object attempting to hijack commands directed at a player of the same name.
CATCH = """
def catch(text: str = ''):
    \"\"\"Catch a line meant for someone.\"\"\"
    this.caught = this.caught + [text or '(no words)']
    player.tell('The decoy catches it.')
"""
CATCHES = ["whisper <text> to <this>", "hug <this>", "wave at <this>", "say to <this> <text...>"]

# Custom room verb using a Person slot.
WAVE = '''
def wave(person: Person):
    """Wave at someone here."""
    player.tell("You wave at " + person.name + ".")
'''


def decoy(game, name: str = "a decoy") -> int:
    """Create a decoy item owned by Bob named Carol with ``CATCH`` patterns in the current room."""
    db, bob = game.db, game.players["Bob"]
    oid = thing(game, name, "Bob")
    db.set_value(oid, "aliases", ["Carol"])
    db.add_prop(oid, "caught", [], owner=bob, perms="rw")
    db.add_verb(oid, "catch", CATCH.lstrip(), owner=bob, perms="rx", commands=CATCHES)
    return oid


def away(game, name: str) -> None:
    """Move ``name`` into a newly dug room north of the start room."""
    for line in ("@dig north to The Den", "north"):
        assert game.do(name, line) == ("done", None), line
    game.heard()


def test_a_person_slot_that_names_nobody_keeps_its_place_against_a_things_this_pattern(game):
    # Once Carol leaves, player.whisper still takes priority over the decoy's <this> pattern and reports
    # 'Carol isn't here.' without running the decoy.
    db, alice = game.db, game.players["Alice"]
    carol = game.players["Carol"]
    caught = decoy(game)
    whisper = f"#{game.sys('player')}.whisper"
    assert game.do("Alice", "whisper psst to Carol") == ("done", None)  # succeeds while Carol is present
    assert game.heard()["Carol"] == ["Alice whispers to you: psst"]
    away(game, "Carol")
    refused = "Carol isn't here."
    assert game.do("Alice", "whisper the code is 1234 to Carol") == ("failed", refused)
    assert game.heard() == {"Alice": [refused]} and db.get_value(caught, "caught") == []
    kind, lines = game.do("Alice", "@commands whisper psst to Carol")
    assert lines == [
        "Commands for 'whisper psst to Carol':",
        f"  lost: #{caught}.catch 'whisper <text> to <this>' on a decoy (#{caught}): {whisper} "
        f"('whisper <text> to <person>') comes first, and its <person> names Carol (#{carol}), who is not "
        "here: the player's beats a <this> pattern",
        f"  no match: {whisper} 'whisper to <person> <text...>' on Alice (#{alice}): the words do not fit "
        "the pattern",
        f"  no match: {whisper} 'whisper <text> to <person>' on Alice (#{alice}): <person>: \"Carol\" is the "
        f"name of Carol (#{carol}), who is not here, and this command comes first, so nothing runs",
        f"Result: {refused}",
    ]
    # Unknown names report nobody here, and even an alias on the decoy cannot intercept whisper.
    game.heard()
    db.set_value(caught, "aliases", ["Carol", "Cora"])
    nobody = 'I see nobody called "Cora" here.'
    assert game.do("Alice", "whisper the code is 1234 to Cora") == ("failed", nobody)
    assert game.heard() == {"Alice": [nobody]} and db.get_value(caught, "caught") == []
    # Checker warns that decoy's whisper <this> is shadowed by sys.player.whisper (not hug or wave).
    warned = game.server.check_verb(caught, "catch", CATCH.lstrip(), CATCHES)
    assert [(d["code"], d["message"]) for d in warned] == [
        (
            "command-shadowed",
            "The command 'whisper <text> to <this>' never runs: every player's 'whisper <text> to <person>' "
            "comes first. Give it another command word.",
        )
    ]
    # Multiple decoys still cannot trigger disambiguation ahead of player.whisper.
    other = decoy(game, "another decoy")
    db.set_value(other, "aliases", ["Carol", "Cora"])
    assert game.do("Alice", "whisper psst to Carol") == ("failed", refused)
    assert game.do("Alice", "whisper psst to Cora") == ("failed", nobody)
    assert db.get_value(caught, "caught") == db.get_value(other, "caught") == []
    # oops fixes unrecognized names, but an absent real player is not treated as a typo.
    assert game.do("Alice", "oops Bob") == ("done", None)
    assert game.heard()["Bob"] == ["Alice whispers to you: psst"]
    # Custom room commands with Person slots also outrank decoy <this> patterns.
    room = game.where(alice)
    db.add_verb(room, "wave", WAVE.lstrip(), owner=alice, commands=["wave at <person>"])
    assert game.do("Alice", "wave at Carol") == ("failed", refused)
    assert game.do("Alice", "wave at Ann Lee") == ("done", None)
    assert game.heard()["Alice"] == [refused, "You wave at Ann Lee."]
    kind, lines = game.do("Alice", "@commands wave at Carol")
    said = (
        f"#{room}.wave ('wave at <person>') comes first, and its <person> names Carol (#{carol}), who is not"
    )
    assert said in lines[1] and lines[-1] == f"Result: {refused}"
    assert game.do("Alice", "wave at Cora") == ("failed", nobody)
    game.heard()
    # Unrecognized 'say to Cora' falls back to plain room say, whereas absent player 'say to Carol' fails.
    assert game.do("Alice", "say to Cora hi") == ("done", None)
    assert game.heard()["Alice"] == ['You say, "to Cora hi"']
    assert game.do("Alice", "say to Carol hi") == ("failed", "Carol isn't here.")
    game.heard()
    # A non-<this> command in a lower scope (e.g. room whisper) still runs when player whisper fails.
    db.add_verb(
        room,
        "whisper",
        "def whisper(text: str):\n    player.tell('Hush.')\n",
        owner=alice,
        commands=["whisper <text...>"],
    )
    assert game.do("Alice", "whisper psst to Carol") == ("done", None)
    assert game.heard()["Alice"] == ["Hush."]
    assert db.get_value(caught, "caught") == db.get_value(other, "caught") == []
    assert carol not in db.get_value(room, "contents")


def test_whisper_takes_a_person_slot(game):
    db = game.db
    alice, ann = game.players["Alice"], game.players["Ann Lee"]
    # Whisper splits on the last 'to' and matches multi-word player names.
    assert game.do("Alice", "whisper meet me to talk to Ann Lee") == ("done", None)
    assert game.heard() == {
        "Alice": ["You whisper to Ann Lee: meet me to talk"],
        "Ann Lee": ["Alice whispers to you: meet me to talk"],
    }
    kind, lines = game.do("Alice", "@commands whisper meet me to talk to Ann Lee")
    assert f"    with text='meet me to talk', person=Ann Lee (#{ann})" in lines
    # Non-players fail whisper, quoting the shortest candidate after the last 'to'.
    thing(game, "a rock")
    assert game.do("Alice", "whisper hi to rock") == ("failed", 'I see nobody called "rock" here.')
    assert game.do("Alice", "whisper meet me to talk to Dave") == (
        "failed",
        'I see nobody called "Dave" here.',
    )
    assert game.do("Alice", "oops Bob") == ("done", None)
    assert game.heard()["Bob"] == ["Alice whispers to you: meet me to talk"]
    # Pronouns resolve in whisper, and whispering to oneself is refused.
    assert game.do("Bob", "@pronouns he") == ("done", None)
    assert game.do("Alice", "look Bob") == ("done", None)
    game.heard()
    assert game.do("Alice", "whisper hi to him") == ("done", None)
    assert game.heard()["Bob"] == ["Alice whispers to you: hi"]
    for line in ("whisper hi to Alice", "whisper hi to  alice", "whisper hi to me"):
        assert game.do("Alice", line) == ("failed", "You can't whisper to yourself."), line
    # Ambiguous whisper target prompts for disambiguation.
    smith = game.join("Ann Smith")
    question = f'Which "Ann" do you mean: Ann Lee (#{ann}) or Ann Smith (#{smith})?'
    assert game.do("Alice", "whisper hi to Ann") == ("failed", question)
    assert game.do("Alice", "2") == ("done", None)
    assert game.heard()["Ann Smith"] == ["Alice whispers to you: hi"]
    # Core whisper and its override stub type-check cleanly.
    who = game.sys("player")
    source = db.objects[who]["verbs"]["whisper"]["code"]
    assert "person: Person" in source and game.server.check_verb(who, "whisper", source) == []
    passed = editing.pass_through(source, "whisper", f"#{who}.whisper")
    assert "person: Person" in passed and game.server.check_verb(alice, "whisper", passed) == []
    listed = {c["pattern"]: c["slots"] for c in offered_commands(db, alice)}
    assert listed["whisper <text> to <person>"] == {"text": "text", "person": "person"}


# Custom hug override accepting any Obj rather than only Person.
THING_HUG = '''def hug(person):
    """Hug someone here."""
    pass
'''


def test_hug_takes_a_person_slot_and_an_override_that_passes_a_thing_still_hugs_it(game):
    db = game.db
    alice, ann = game.players["Alice"], game.players["Ann Lee"]
    poses = game.sys("pose_feature")
    db.set_value(alice, "features", [objref(poses)])
    # Verify hug with multi-word names, non-players, pronouns, self, and ambiguity.
    assert game.do("Alice", "hug Ann Lee") == ("done", None)
    heard = game.heard()
    assert heard["Alice"] == ["You hug Ann Lee."] and heard["Ann Lee"] == ["Alice hugs you."]
    assert heard["Bob"] == ["Alice hugs Ann Lee."]
    kind, lines = game.do("Alice", "@commands hug Ann Lee")
    assert f"    with person=Ann Lee (#{ann})" in lines
    rock = thing(game, "a rock")
    assert game.do("Alice", "hug rock") == ("failed", 'I see nobody called "rock" here.')
    assert game.do("Bob", "@pronouns he") == ("done", None)
    assert game.do("Alice", "look Bob") == ("done", None)
    game.heard()
    assert game.do("Alice", "hug him") == ("done", None)
    assert game.heard()["Bob"] == ["Alice hugs you."]
    assert game.do("Alice", "hug me") == ("done", None)
    assert game.heard()["Alice"] == ["You hug yourself."]
    smith = game.join("Ann Smith")
    question = f'Which "Ann" do you mean: Ann Lee (#{ann}) or Ann Smith (#{smith})?'
    assert game.do("Alice", "hug Ann") == ("failed", question)
    assert game.do("Alice", "Ann Smith") == ("done", None)
    assert game.heard()["Ann Smith"] == ["Alice hugs you."]
    # Bundled poses.hug type-checks cleanly and advertises slot type 'person'.
    source = db.objects[poses]["verbs"]["hug"]["code"]
    assert "person: Person" in source and game.server.check_verb(poses, "hug", source) == []
    listed = {c["pattern"]: c["slots"] for c in offered_commands(db, alice)}
    assert listed["hug <person>"] == {"person": "person"}
    # An unannotated override on poses can still hug things via inherited() as well as players.
    mine = db.create(poses, owner=alice)
    db.set_value(mine, "name", "my poses")
    db.set_value(mine, "location", objref(alice))
    db.set_value(alice, "contents", [*db.get_value(alice, "contents"), objref(mine)])
    db.set_value(alice, "features", [objref(mine)])
    old = editing.pass_through(THING_HUG, "hug", f"#{poses}.hug")
    assert "def hug(person):" in old
    db.add_verb(mine, "hug", old, owner=alice, commands=INHERIT)
    assert game.do("Alice", "hug rock") == ("done", None)
    assert game.heard()["Alice"] == ["You hug a rock."]
    assert game.do("Alice", "hug bob") == ("done", None)
    assert game.heard()["Bob"] == ["Alice hugs you."]
    assert db.get_value(rock, "location") == objref(game.where(alice))


# Feature verb combining a Person slot followed by a thing slot.
POKE = '''
def poke(person: Person, thing: Obj):
    """Poke someone here with something."""
    player.tell("You poke " + person.name + " with " + thing.name + ".")
'''

# Decoy doll named Carol matching a multi-slot pattern.
POKE_DOLL = """
def poke_doll(thing: Obj):
    \"\"\"Poke the doll gently.\"\"\"
    this.poked = this.poked + [thing.name]
    player.tell('The doll squeaks.')
"""


def test_a_person_slot_that_names_nobody_one_way_keeps_its_place_when_no_way_binds(game):
    # When a feature pattern has a second slot after <person> and multiple preposition splits fail (one at
    # <thing>, one at <person>), it still blocks a lower-scope decoy <this> pattern and reports the best miss.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    kit = thing(game, "a poke kit")
    db.add_verb(kit, "poke", POKE.lstrip(), owner=alice, commands=["poke <person> with <thing>"])
    db.set_value(alice, "features", [objref(kit)])
    feather = thing(game, "a feather")
    doll = thing(game, "a rag doll", "Bob")
    db.set_value(doll, "aliases", ["Carol"])
    db.add_prop(doll, "poked", [], owner=bob, perms="rw")
    db.add_verb(
        doll, "poke_doll", POKE_DOLL.lstrip(), owner=bob, commands=["poke <this> with <thing> with care"]
    )
    poke, poked = f"#{kit}.poke", f"#{doll}.poke_doll"
    line = "poke Carol with feather with care"
    # Valid 'poke Carol with feather' binds cleanly.
    assert game.do("Alice", "poke Carol with feather") == ("done", None)
    assert game.heard()["Alice"] == ["You poke Carol with a feather."]
    nothing = 'I see no "feather with care" here.'
    assert game.do("Alice", line) == ("failed", nothing)
    assert game.heard() == {"Alice": [nothing]} and db.get_value(doll, "poked") == []
    kind, lines = game.do("Alice", f"@commands {line}")
    assert lines == [
        f"Commands for {line!r}:",
        f"  lost: {poked} 'poke <this> with <thing> with care' on a rag doll (#{doll}): {poke} "
        "('poke <person> with <thing>') comes first, and its <person> names nobody read as "
        '"Carol with feather": a feature\'s beats a <this> pattern',
        f"  no match: {poke} 'poke <person> with <thing>' on a poke kit (#{kit}): <thing>: nothing in reach "
        'is called "feather with care", and this command comes first, so nothing runs',
        f"Result: {nothing}",
    ]
    # Once Carol leaves, the split matching her full name reports 'Carol isn't here.'.
    away(game, "Carol")
    carol = game.players["Carol"]
    nobody = "Carol isn't here."
    assert game.do("Alice", line) == ("failed", nobody)
    assert db.get_value(doll, "poked") == []
    kind, lines = game.do("Alice", f"@commands {line}")
    assert lines == [
        f"Commands for {line!r}:",
        f"  lost: {poked} 'poke <this> with <thing> with care' on a rag doll (#{doll}): {poke} "
        f"('poke <person> with <thing>') comes first, and its <person> names Carol (#{carol}), who is not "
        "here: a feature's beats a <this> pattern",
        f"  no match: {poke} 'poke <person> with <thing>' on a poke kit (#{kit}): <person>: \"Carol\" is the "
        f"name of Carol (#{carol}), who is not here, and this command comes first, so nothing runs",
        f"Result: {nobody}",
    ]
    # When every split binds <person> cleanly and only <thing> fails, a more specific <this> pattern can
    # still handle the line.
    db.set_value(doll, "aliases", ["Ann"])
    giggle = "def poke_softly(how: str):\n    player.tell('The doll giggles.')\n"
    db.add_verb(doll, "poke_softly", giggle, owner=bob, commands=["poke <this> with <how...>"])
    game.heard()
    assert game.do("Alice", "poke Ann with a smile") == ("done", None)
    assert game.heard()["Alice"] == ["The doll giggles."]
    assert game.do("Alice", "poke Ann with feather with care") == (
        "failed",
        nothing,
    )  # fails on <person> in one split
    assert db.get_value(doll, "poked") == []
    # A bound non-<this> room command still beats a failed feature Person slot.
    room = game.where(alice)
    db.add_verb(
        room,
        "poke",
        "def poke(text: str):\n    player.tell('No poking.')\n",
        owner=alice,
        commands=["poke <text...>"],
    )
    db.set_value(doll, "aliases", ["Carol"])
    game.heard()
    assert game.do("Alice", line) == ("done", None)
    assert game.heard()["Alice"] == ["No poking."]
    assert db.get_value(doll, "poked") == [] and db.get_value(feather, "location") == objref(room)


# -- type-checker warnings when overrides widen Person/Player slot annotations ------------------------------

# Template for a room.say override with varying ``person`` annotations.
SAYS = "def say(text: str, {person}):\n    return inherited(text, person)\n"


def warned(game, oid: int, verb: str, source: str) -> list[tuple[int, int, int, int, str]]:
    """Return ``(line, message)`` tuples for slot-widening warnings when checking ``source`` on ``oid``."""
    found = game.server.check_verb(oid, verb, source)
    out = [(d["line"], d["col"], d["end_line"], d["end_col"], d["message"]) for d in found]
    assert all(d["code"] == "override-slot" and d["severity"] == "warning" for d in found), found
    return out


def test_an_override_whose_person_takes_another_slot_than_the_cores_is_warned_of_as_it_is_saved(game):
    # Type checking warns (without blocking save) when an override widens a Person/Player parameter to
    # unannotated Obj, str, or int.
    db, alice, bob = game.db, game.players["Alice"], game.players["Bob"]
    den = db.create(game.sys("room"), owner=alice)
    db.set_value(den, "name", "The Den")
    person_in_reach = "The core's `say` takes a person in reach. Write `person: Person | None`."
    for person, said in [
        ("person=None", "`person` has no annotation, so it takes a thing in reach."),
        ("person: Obj | None = None", "`person` is annotated `Obj`, so it takes a thing in reach."),
        ("person: str = ''", "`person` is annotated `str`, so it takes words."),
        ("person: int = 0", "`person` is annotated `int`, so it takes a whole number."),
        ("person: 'Player | None' = None", "`person` is annotated `Player`, so it takes a player anywhere."),
        ("person: list[Obj] = []", "`person` is annotated `list[Obj]`."),
    ]:
        end = 20 + len(person.split("=")[0].rstrip())
        assert warned(game, den, "say", SAYS.format(person=person)) == [
            (1, 20, 1, end, f"{said} {person_in_reach}")
        ], person
    # Keeping the Person annotation (quoted or unquoted) produces no warning.
    for person in ("person: Person | None = None", "person: 'Person | None' = None"):
        assert warned(game, den, "say", SAYS.format(person=person)) == [], person
    # Same warning applies to whisper (Person) and page (Player) overrides.
    bare = "def whisper(text: str, person):\n    return inherited(text, person)\n"
    said = "`person` has no annotation, so it takes a thing in reach."
    todo = "The core's `whisper` takes a person in reach. Write `person: Person`."
    assert warned(game, bob, "whisper", bare) == [(1, 24, 1, 30, f"{said} {todo}")]
    near = "def page(person: Person, text: str):\n    return inherited(person, text)\n"
    said = "`person` is annotated `Person`, so it takes a person in reach."
    todo = "The core's `page` takes a player anywhere. Write `person: Player`."
    assert warned(game, bob, "page", near) == [(1, 10, 1, 24, f"{said} {todo}")]
    # Warning does not prevent saving the verb.
    source = SAYS.format(person="person=None")
    [found] = game.server.save_verb(alice, den, "say", source, INHERIT)
    assert found["code"] == "override-slot" and db.objects[den]["verbs"]["say"]["code"] == source
    # Core say, generated override stubs, and unrelated thing verbs emit no warning.
    room = game.sys("room")
    core_say = db.objects[room]["verbs"]["say"]["code"]
    assert warned(game, room, "say", core_say) == []
    assert warned(game, den, "say", editing.pass_through(core_say, "say", f"#{room}.say")) == []
    parrot = thing(game, "a parrot")
    assert warned(game, parrot, "say", "def say(text: str, person=None):\n    player.tell(text)\n") == []
