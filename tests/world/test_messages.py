"""Tests for player-facing parser and core command messages.

Covers blocked directions, article stripping in error quotes, bare ``look at``, targeting absent or
offline players in ``say``/``whisper``/``give``, curly-quote speech, ``whisper to <person> <text...>``,
concise ``help`` output, and miscellaneous edge cases.
"""

from __future__ import annotations

import pytest
from game import Game, new_game

from moot.runtime import objref
from moot.world.commands import quoted
from moot.world.db import INHERIT

SYS = 0


@pytest.fixture
def game(runtime) -> Game:
    game = new_game(runtime)
    game.join("Ann Lee")
    game.server.presence = lambda oid: (0.0, 0.0)  # treat all players as online by default
    game.heard()
    return game


def offline(game: Game, *names: str) -> None:
    """Mark the named players as offline and all others as online."""
    gone = {game.players[name] for name in names}
    game.server.presence = lambda oid: None if oid in gone else (0.0, 0.0)


def away(game: Game, name: str) -> None:
    """Move ``name`` out of their current room so they are absent."""
    db, who = game.db, game.players[name]
    room = game.where(who)
    db.set_value(room, "contents", [c for c in db.get_value(room, "contents") if c != objref(who)])
    db.set_value(who, "location", None)


def done(game: Game, who: str, *lines: str) -> None:
    for line in lines:
        assert game.do(who, line) == ("done", None), line
    game.heard()


# -- 1. direction with no exit ------------------------------------------------------------------------------

# Maze room whose huh verb handles custom directions and delegates all other input.
MAZE_HUH = """
def huh(line):
    if line.strip().lower() in ('north', 'n'):
        player.tell('The shelves twist, and you are back where you started.')
        return
    inherited(line)
"""


def test_a_direction_with_no_exit_is_one_you_cant_go_and_oops_fixes_a_typo_of_it(game):
    cant = "You can't go that way."
    for line in ("n", "north", "NE", "u", "  down "):
        assert game.do("Alice", line) == ("failed", cant), line
    assert game.do("Alice", "go north") == ("failed", cant)  # matches explicit 'go <dir>' message
    # Non-direction typos still fail normally, and oops corrects them to the direction.
    assert game.do("Alice", "nroth") == ("failed", "I don't understand that.")
    assert game.do("Alice", "oops north") == ("failed", cant)
    assert game.do("Alice", "north wind") == ("failed", "I don't understand that.")
    assert game.do("Alice", "in") == ("failed", "I don't understand that.")  # not a core direction abbrev
    assert set(game.heard()) == {"Alice"}  # only Alice receives the error
    # When an exit exists in that direction, typing the direction traverses it.
    done(game, "Alice", "@dig north to The Garden")
    assert game.do("Alice", "n") == ("done", None)
    assert game.heard()["Alice"][0] == "You go north."
    # Recognized directions come from sys.abbreviations, which wizards can extend.
    db = game.db
    with db.writing_core():
        db.set_value(SYS, "abbreviations", {**db.get_value(SYS, "abbreviations"), "fore": [], "aft": ["ab"]})
    for line in ("fore", "ab"):
        assert game.do("Alice", line) == ("failed", cant), line


def test_a_rooms_own_huh_still_takes_a_direction_first(game):
    alice = game.players["Alice"]
    done(game, "Alice", "@dig down to The Stacks", "down")
    stacks = game.where(alice)
    game.builder_verb(stacks, MAZE_HUH, "Alice")
    assert game.do("Alice", "n") == ("done", None)
    assert game.heard()["Alice"] == ["The shelves twist, and you are back where you started."]
    # Commands delegated by custom huh still hit core direction and unknown-command handling.
    assert game.do("Alice", "s") == ("failed", "You can't go that way.")
    assert game.do("Alice", "xyzzy") == ("failed", "I don't understand that.")
    assert game.do("Alice", "up") == ("done", None)
    assert game.where(alice) == game.sys("start_room")


# -- 2. article stripping in parser quotes ------------------------------------------------------------------


# Room whose look verb accepts arbitrary words and delegates misses to core look.
LOOK_WORDS = """
def look(thing: Obj | str = ''):
    return inherited(thing)
"""


def test_the_parsers_quote_leaves_out_a_first_article_as_it_looked_for_the_words(game):
    done(game, "Alice", "@create a brass key", "@create an iron key")
    for line, words in [
        ("look at the drawer", "drawer"),
        ("take a drawer", "drawer"),
        ("take the second drawer", "second drawer"),
        ("take my drawer", "my drawer"),  # possessive 'my' is preserved
        ("take drawer", "drawer"),
    ]:
        assert game.do("Alice", line) == ("failed", f'I see no "{words}" here.'), line
    # Standalone articles stay intact; only a single leading article before other words is stripped.
    assert [quoted(words) for words in ("the", "the  old drawer", "my the drawer", "An 124")] == [
        "the",
        "old drawer",
        "my the drawer",
        "124",
    ]
    which = 'Which "{}" do you mean: a brass key (#{}) or an iron key (#{})?'
    keys = game.named("a brass key"), game.named("an iron key")
    assert game.do("Alice", "look at the key") == ("failed", which.format("key", *keys))
    assert game.do("Alice", "drop my key") == ("failed", which.format("my key", *keys))
    assert game.do("Alice", "whisper hi to the Zed") == ("failed", 'I see nobody called "Zed" here.')
    # Core verbs that quote unmatched words (@examine, delegated room look) strip leading articles too.
    assert game.do("Alice", "@examine the zebra") == ("failed", 'I see no "zebra" here.')
    alice = game.players["Alice"]
    room = game.where(alice)
    game.db.add_verb(room, "look", LOOK_WORDS.lstrip(), owner=game.db.owner(room), commands=INHERIT)
    assert game.do("Alice", "look at the zebra") == ("failed", 'I see no "zebra" here.')
    game.db.remove_verb(room, "look")
    # Matching still uses raw input first, so an object literally named 'An 124' matches 'an 124'.
    done(game, "Alice", "@create An 124", "drop An 124")
    assert game.do("Alice", "look an 124") == ("done", None)
    assert game.heard()["Alice"][0] == "An 124"
    assert game.do("Alice", "look the 124")[0] == "done"  # also matches after stripping leading article


RING = """
def ring(words: str):
    bell = which(words, this.contents)
    player.tell('You ring ' + name_of(bell) + '.')
"""


def test_which_asks_with_the_words_as_the_parser_quotes_them(game):
    alice = game.players["Alice"]
    done(game, "Alice", "@create a brass bell", "@create a silver bell")
    game.db.add_verb(alice, "ring", RING.lstrip(), owner=alice, commands=["ring <words...>"])
    assert game.do("Alice", "ring the bell").kind == "suspended"
    [asked] = game.heard()["Alice"]
    bells = game.named("a brass bell"), game.named("a silver bell")
    assert asked == 'Which "bell" do you mean: a brass bell (#{}) or a silver bell (#{})?'.format(*bells)
    assert game.do("Alice", "2") == ("done", None)
    assert game.heard()["Alice"] == ["You ring a silver bell."]


# -- 3. bare 'look at' --------------------------------------------------------------------------------------


def test_look_at_alone_is_a_line_with_no_thing_and_a_thing_called_at_still_takes_it(game):
    near = "I don't understand that. Try: l*ook or l*ook [at|in|on] <thing>"
    for line in ("look at", "look in", "l on", "LOOK AT"):
        assert game.do("Alice", line) == ("failed", near), line
    # Like bare 'take', bare 'look at' gives a hint that oops does not treat as a typo.
    assert game.do("Alice", "take") == ("failed", "I don't understand that. Try: take <things>")
    # An object literally named 'at' still matches 'look at' before the near-miss hint.
    done(game, "Alice", "@create at")
    for line in ("look at", "look at at"):
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard()["Alice"][0] == "at", line
    assert game.do("Alice", "look at me") == ("done", None)


# -- 4. targeting absent players in person slots ------------------------------------------------------------

LISTEN = """
def on_say(event):
    this.heard = this.heard + [event.text]
"""

# Custom room command using a <person> slot.
WAVE = '''
def wave(person: Person):
    """Wave at someone here."""
    player.tell("You wave at " + person.name + ".")
'''


def test_say_to_a_player_who_has_gone_says_nothing_and_quote_says_it_as_written(game):
    db = game.db
    done(game, "Alice", "@create a parrot", "drop parrot")
    polly = game.named("a parrot")
    db.add_prop(polly, "heard", [], owner=game.players["Alice"], perms="rw")
    game.builder_verb(polly, LISTEN, "Alice")
    away(game, "Ann Lee")
    refused = "Ann Lee isn't here."
    for line in ("say to Ann Lee hello", "say to ann  lee hello"):
        assert game.do("Alice", line) == ("failed", refused), line
    assert game.heard() == {"Alice": [refused] * 2}  # Bob and room hear nothing
    assert db.get_value(polly, "heard") == []
    # Offline players elsewhere still trigger "isn't here"; the parser does not inspect presence.
    offline(game, "Ann Lee")
    assert game.do("Alice", "say to Ann Lee hello") == ("failed", refused)
    game.heard()
    # Leading '"' always speaks verbatim; 'say to <name>' requires a full player name and trailing text,
    # otherwise the whole line is spoken verbatim.
    for line, said in [
        ('"to Ann Lee and Bob', "to Ann Lee and Bob"),
        ("“to Ann Lee hi", "to Ann Lee hi"),
        ("say to Ann hello", "to Ann hello"),
        ("say to be or not to be", "to be or not to be"),
        ("say to me hi", "to me hi"),
        ("say to Ann Lee", "to Ann Lee"),
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard()["Bob"] == [f'Alice says, "{said}"'], line
    assert len(db.get_value(polly, "heard")) == 6
    # Addressing a player present in the room still directs speech to them.
    assert game.do("Alice", "say to Bob hello") == ("done", None)
    assert game.heard()["Bob"] == ['Alice says to you, "hello"']


def test_every_person_slot_says_a_player_who_has_gone_isnt_here(game):
    db, alice = game.db, game.players["Alice"]
    done(game, "Alice", "@create a rock")
    room = game.where(alice)
    db.add_verb(room, "wave", WAVE.lstrip(), owner=alice, commands=["wave at <person>"])
    poses = game.sys("pose_feature")
    db.set_value(alice, "features", [objref(poses)])
    away(game, "Ann Lee")
    for line in (
        "whisper hi to Ann Lee",
        "whisper to Ann Lee hi",
        "give rock to Ann Lee",  # slot accepting either person or thing
        "look at Ann Lee",
        "hug ann lee",  # pose verb person slot
        "wave at Ann Lee",  # custom builder verb person slot
    ):
        assert game.do("Alice", line) == ("failed", "Ann Lee isn't here."), line
    assert game.where(game.named("a rock")) == alice
    assert set(game.heard()) == {"Alice"}
    # Unknown names keep normal errors; object lists, orders, and plain text slots do not treat words as
    # player names.
    for line, said in [
        ("whisper hi to Ann", 'I see nobody called "Ann" here.'),
        ("give rock to Zed", 'I see no "Zed" here.'),
        ("take Ann Lee", 'I see no "Ann Lee" here.'),
        ("Ann Lee, hi", "I don't understand that."),
    ]:
        assert game.do("Alice", line) == ("failed", said), line
    # Once she returns, whisper, give, and wave succeed normally.
    done(game, "Ann Lee", "home")
    for line in ("whisper hi to Ann Lee", "whisper to Ann Lee hi", "give rock to Ann Lee", "wave at Ann Lee"):
        assert game.do("Alice", line) == ("done", None), line
    assert game.where(game.named("a rock")) == game.players["Ann Lee"]


def test_a_thing_named_like_a_player_who_has_gone_takes_a_thing_slot_and_no_person_slot(game):
    # A person slot ignores things, so targeting absent Ann Lee reports she isn't here even if a thing
    # shares her name. Thing-accepting slots (like look) still resolve the local thing first.
    away(game, "Ann Lee")
    db, bob = game.db, game.players["Bob"]
    decoy = db.create(game.sys("thing"), owner=bob)
    db.set_value(decoy, "name", "Ann Lee")
    room = game.where(game.players["Alice"])
    db.set_value(decoy, "location", objref(room))
    db.set_value(room, "contents", [*db.get_value(room, "contents"), objref(decoy)])
    for line in ("say to Ann Lee hi", "whisper hi to Ann Lee", "whisper to Ann Lee hi"):
        assert game.do("Alice", line) == ("failed", "Ann Lee isn't here."), line
    assert db.get_value(decoy, "location") == objref(room)  # decoy object received nothing
    assert game.do("Alice", "look Ann Lee") == ("done", None)
    assert game.heard()["Alice"] == ["Ann Lee isn't here."] * 3 + ["Ann Lee", "You see nothing special."]


def test_a_player_named_like_a_word_who_has_gone_takes_only_their_name(game):
    game.join("Will")
    away(game, "Will")
    game.heard()
    assert game.do("Alice", "say to will you help me") == ("failed", "Will isn't here.")
    for line in ("say to willow trees, then", "say to whoever will listen", '"to will you help me'):
        assert game.do("Alice", line) == ("done", None), line
    assert game.heard()["Bob"] == [
        'Alice says, "to willow trees, then"',
        'Alice says, "to whoever will listen"',
        'Alice says, "to will you help me"',
    ]
    # Once Will returns, 'say to Will' addresses him normally.
    done(game, "Will", "home")
    assert game.do("Alice", "say to will you help me") == ("done", None)
    assert game.heard()["Will"] == ['Alice says to you, "you help me"']


# -- 5. whisper and give to offline players -----------------------------------------------------------------


def test_a_whisper_to_someone_not_connected_is_refused_and_they_hear_nothing(game):
    offline(game, "Bob")
    for line in ("whisper hi to Bob", "whisper to Bob hi"):
        assert game.do("Alice", line) == ("failed", "Bob is not connected."), line
    assert game.heard() == {"Alice": ["Bob is not connected."] * 2}
    # Connected players (including those in disconnect grace) receive whispers normally.
    offline(game)
    assert game.do("Alice", "whisper hi to Bob") == ("done", None)
    assert game.heard() == {"Alice": ["You whisper to Bob: hi"], "Bob": ["Alice whispers to you: hi"]}


def test_a_give_to_someone_not_connected_still_gives_and_says_they_will_find_it(game):
    done(game, "Alice", "@create a rock", "@create a lamp", "@create a cup", "@pronouns she")
    alice, bob = game.players["Alice"], game.players["Bob"]
    done(game, "Bob", "@pronouns she")
    offline(game, "Bob")
    assert game.do("Alice", "give rock to Bob") == ("done", None)
    assert game.heard()["Alice"] == [
        "You give a rock to Bob.",
        "Bob is not connected. She will find it on her return.",
    ]
    assert game.where(game.named("a rock")) == bob
    assert game.do("Alice", "give lamp and cup to Bob") == ("done", None)
    assert game.heard()["Alice"][-1] == "Bob is not connected. She will find them on her return."
    # Giving to an online player produces the standard message without offline notice.
    offline(game)
    done(game, "Bob", "give rock to Alice")
    assert game.do("Bob", "give lamp to Alice") == ("done", None)
    assert game.heard()["Bob"] == ["You give a lamp to Alice."]
    assert game.where(game.named("a lamp")) == alice


# -- 6. curly double quotes ---------------------------------------------------------------------------------


def test_a_phones_curly_quote_says_as_the_straight_one_does(game):
    for line in ("“hello", "”hello", "“ hello", '"hello'):
        assert game.do("Alice", line) == ("done", None), line
        heard = game.heard()
        assert heard["Alice"] == ['You say, "hello"'] and heard["Bob"] == ['Alice says, "hello"'], line
    kind, lines = game.do("Alice", "@commands “hello")
    assert lines[-1].startswith(f"Result: runs #{game.sys('room')}.say")
    # A bare curly quote matches a straight quote; curly single quotes do not trigger say.
    assert game.do("Alice", "“") == game.do("Alice", '"')
    assert game.do("Alice", "‘hello") == ("failed", "I don't understand that.")


# -- 7. whisper to <person> <text...> -----------------------------------------------------------------------


def test_whisper_to_someone_then_the_words_takes_the_longest_name_and_wins_a_tie(game):
    player = game.sys("player")
    for line, who, said in [
        ("whisper to Ann Lee meet me at noon", "Ann Lee", "meet me at noon"),
        ("whisper to bob give the key to Ann Lee", "Bob", "give the key to Ann Lee"),  # both patterns match
        ("whisper meet me to talk to Bob", "Bob", "meet me to talk"),  # name after the final 'to'
        ("whisper to be or not to be to Bob", "Bob", "to be or not to be"),  # 'be' is not a player name
    ]:
        assert game.do("Alice", line) == ("done", None), line
        assert game.heard() == {
            "Alice": [f"You whisper to {who}: {said}"],
            who: [f"Alice whispers to you: {said}"],
        }
    # When multiple patterns match, the first declared pattern wins and @commands reports it.
    kind, lines = game.do("Alice", "@commands whisper to bob give the key to Ann Lee")
    [lost] = [line for line in lines if line.startswith("  lost: ")]
    assert lost.endswith(f"wins: it comes first of the patterns of #{player}.whisper")
    assert "'whisper <text> to <person>'" in lost.split(" wins: ")[0].split(" (")[0]
    assert lines[-1] == f"Result: runs #{player}.whisper on Alice (#{game.players['Alice']})"
    assert game.do("Alice", "whisper to Zed hello") == ("failed", 'I see nobody called "Zed" here.')


# -- 8. concise help output ---------------------------------------------------------------------------------


def test_help_lists_the_players_own_commands_by_word_and_names_the_sets_that_help_building_lists(game):
    done(game, "Alice", "@create a brass lamp")
    assert game.do("Alice", "help") == ("done", None)
    lines = game.heard()["Alice"]
    assert lines[:3] == [
        "What you can type here:",
        "You:",
        "    i, inventory, take, get, drop, give, home, page, whisper, help",
    ]
    assert len(lines) < 30 and not any("@dig" in line or "@verb" in line for line in lines)
    assert "More commands: help building, help programming." in lines
    for topic in ("help building", "help building commands", "help BUILDING"):
        assert game.do("Alice", topic) == ("done", None), topic
        told = game.heard()["Alice"]
        assert (
            told[0] == "Building commands:"
            and "    @dig <direction> to <name...>, @dig <direction> through <door> to <name...>" in told
        )
        assert told[-1] == "Type help and a command to see how to use it, such as help @dig."
    # Players without programmer grant see only building commands; 'help programming' explains grants.
    game.db.set_value(game.players["Bob"], "grants", [])
    assert game.do("Bob", "help") == ("done", None)
    assert "More commands: help building." in game.heard()["Bob"]
    assert game.do("Bob", "help programming") == ("done", None)
    assert game.heard()["Bob"] == ["Programming commands take the programmer grant."]
    # 'help <command>' and 'help <thing>' continue to work as before.
    assert game.do("Alice", "help @dig") == ("done", None)
    assert game.heard()["Alice"][0] == "Dig a new room, with exits there and back."
    assert game.do("Alice", "help lamp") == ("done", None)
    assert game.heard()["Alice"][0] == "With a brass lamp, you can type:"


# -- 9. miscellaneous message fixes -------------------------------------------------------------------------

OBEY = '''
def obey(text: str):
    """Sit when told."""
    this.location.announce('Rex sits.')
'''


def test_help_with_a_thing_says_when_it_takes_orders(game):
    done(game, "Bob", "@create Rex", "drop Rex", "@create a rock", "drop rock")
    rex = game.named("Rex")
    game.builder_verb(rex, OBEY, "Bob")
    assert game.do("Alice", "help Rex") == ("done", None)
    assert game.heard()["Alice"] == ["With Rex, you can type:", "Rex takes orders.", "    Rex, <text...>"]
    assert game.do("Bob", "help Rex") == ("done", None)  # Bob's own object alongside his lock
    told = game.heard()["Bob"]
    assert told[0] == "With Rex, you can type:" and told[-2:] == ["Rex takes orders.", "    Rex, <text...>"]
    # Objects inheriting the default obey verb omit order instructions from help.
    assert game.do("Alice", "help rock") == ("done", None)
    assert game.heard()["Alice"] == ["There are no commands for a rock."]


def test_a_things_number_names_it_for_its_own_command_inside_what_shows_it(game):
    for line in (
        "@create container called a desk",
        "drop desk",
        "open desk",
        "@create container called a drawer",
        "put drawer in desk",
        "open drawer on desk",
        "@create a note",
        "put note in drawer on desk",
    ):
        assert game.do("Alice", line) == ("done", None), line
    note = game.named("a note")
    game.heard()
    assert game.do("Alice", f"@lock #{note} with here") == ("done", None)
    assert game.heard()["Alice"][0].startswith("You lock a note with The First Room")
    # Items inside a closed opaque container are unreachable even by #ID.
    done(game, "Alice", f"@unlock #{note}", "close drawer on desk")
    assert game.do("Alice", f"@lock #{note} with here") == ("failed", f'I see no "#{note}" here.')
    # Items in other rooms or nonexistent objects are also unreachable.
    done(game, "Bob", "@create a pebble")
    pebble = game.named("a pebble")
    assert game.do("Alice", f"@lock #{pebble} with here") == ("failed", f'I see no "#{pebble}" here.')


def test_dig_names_the_exit_back_once_where_no_direction_is_opposite(game):
    assert game.do("Alice", "@dig onward to The Archive") == ("done", None)
    archive = game.named("The Archive")
    assert (
        game.heard()["Alice"][0]
        == f"You dig onward to The Archive (#{archive}). The exit back is called back."
    )
    assert game.do("Alice", "@dig north to The Garden") == ("done", None)
    garden = game.named("The Garden")
    assert game.heard()["Alice"][0] == f"You dig north to The Garden (#{garden}), with an exit back south."


def test_an_unannotated_parameter_used_as_words_or_a_number_says_how_to_annotate_it(game):
    alice = game.players["Alice"]

    def errors(source: str) -> list[str]:
        name = source.split("(")[0][4:]
        return [d["message"] for d in game.server.check_verb(alice, name, source) if d["severity"] == "error"]

    [said] = errors("def take_passage(way):\n    player.tell('You take the ' + way)\n")
    assert said.endswith(". `way` has no annotation, so it is an `Obj`. For words, write `way: str`.")
    assert said.startswith("Operator `+` is not supported")
    [said] = errors("def count(n):\n    return n + 1\n")
    assert said.endswith(". `n` has no annotation, so it is an `Obj`. For a number, write `n: int`.")
    # Annotated parameters pass cleanly; unrelated errors get no annotation hint.
    assert errors("def take_passage(way: str):\n    player.tell('You take the ' + way)\n") == []
    [said] = errors("def label(way):\n    return this.name + 1\n")
    assert "annotation" not in said
