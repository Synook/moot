"""End-to-end command dispatch through Server.run_command, nesting, and lists."""

import time

import pytest
from command_helpers import (
    build_command_world,
    counted_bell,
    featuring,
    kwargs,
    outcome,
    people,
    put,
    thing,
    verb,
)
from conftest import ALICE, BOB, CLOCK, ROCK, ROOM, ROOT, WIZARD

from moot.runtime import objref
from moot.world.commands import (
    FEATURE,
    FEATURES,
    MAX_LIST,
    NO_MATCH,
    NOT_A_CHOICE,
    TOO_MANY,
    Question,
    explain,
    in_reach,
    nameable,
    pronouns_after,
    reach,
    read_answer,
    report,
    resolve,
)
from moot.world.server import NOTHING_TO_REPEAT


@pytest.fixture
def world(db):
    return build_command_world(db)


def test_run_command_look(server, world):
    assert server.run_command(ALICE, "look") == ("done", None)
    assert server.drain() == [
        (ALICE, "The Lab. A workbench, a chalkboard, and the smell of ozone."),
        (ALICE, "You see Wizard here."),
        (ALICE, "You see a grey rock here."),
        (ALICE, "You see a brass clock here."),
        (ALICE, "You see Bob here."),
    ]
    assert server.run_command(ALICE, "  L ")[0] == "done"


def test_run_command_look_at_rock(server, world):
    assert server.run_command(ALICE, "look at rock") == ("done", None)
    assert server.drain() == [(ALICE, "a grey rock. Smooth and unremarkable.")]
    assert server.run_command(ALICE, "look me") == ("done", None)
    assert server.drain() == [(ALICE, "Alice. You see nothing special.")]


def test_run_command_give_rock_to_bob(server, world):
    expected = ("done", [objref(ALICE), objref(ROCK), objref(BOB), "rock to Bob", "give"])
    assert server.run_command(ALICE, "give rock to Bob") == expected
    assert server.run_command(ALICE, "hand bob grey rock") == (
        "done",
        [objref(ALICE), objref(ROCK), objref(BOB), "bob grey rock", "give"],
    )
    # Bob inherits the same verb from the shared parent and runs it with this=BOB.
    assert server.run_command(BOB, "give clock to alice") == (
        "done",
        [objref(BOB), objref(CLOCK), objref(ALICE), "clock to alice", "give"],
    )
    assert server.drain() == []


def test_say_and_the_quote_prefix_reach_the_same_verb(server, world):
    assert server.run_command(ALICE, "say hello") == ("done", ["hello", "hello", "say"])
    assert server.run_command(ALICE, '"hello') == ("done", ["hello", "hello", "say"])
    assert server.run_command(ALICE, "say  hi   there ") == ("done", ["hi   there", "hi   there", "say"])
    assert server.drain() == [
        (ALICE, 'You say, "hello"'),
        (ALICE, 'You say, "hello"'),
        (ALICE, 'You say, "hi   there"'),
    ]


def test_an_unknown_command_is_told_to_the_player(server, world):
    assert server.run_command(ALICE, "dance") == ("failed", "I don't understand that.")
    assert server.run_command(ALICE, "give zebra to Bob") == ("failed", 'I see no "zebra" here.')
    assert server.drain() == [(ALICE, "I don't understand that."), (ALICE, 'I see no "zebra" here.')]


def test_a_near_miss_says_what_to_try_with_the_patterns_of_its_command_word(server, world):
    # Recognized command word with mismatched arguments returns a near-miss Try hint.
    try_give = "I don't understand that. Try: give <thing> to <person>"
    assert server.run_command(ALICE, "give rock") == ("failed", try_give)
    assert server.drain() == [(ALICE, try_give)]
    assert outcome(world, "give") == try_give
    # Near-miss hints deduplicate patterns and substitute <this> with the object's name.
    verb(world, ROCK, "def roll(how: str):\n    pass\n", ["roll <this> <how>"])
    verb(world, CLOCK, "def roll():\n    pass\n", ["roll <this> over"])
    verb(world, ROOM, "def stamp():\n    pass\n", ["stamp", "stamp <this> twice"])
    assert outcome(world, "roll") == (
        "I don't understand that. Try: roll a grey rock <how> or roll a brass clock over"
    )
    assert outcome(world, "stamp loudly") == "I don't understand that. Try: stamp or stamp here twice"
    # Unresolved slots report the missing object (not a near miss); unknown words report not understood.
    assert outcome(world, "give zebra to Bob") == 'I see no "zebra" here.'
    assert outcome(world, "dance") == "I don't understand that."


def test_a_near_miss_that_huh_cannot_make_sense_of_says_what_to_try_after_huh(server, world):
    verb(world, ROOT, "def huh(line):\n    fail('Say again?')\n", [])
    assert resolve(world, ALICE, "give rock").hint == "Try: give <thing> to <person>"
    assert server.run_command(ALICE, "give rock") == ("failed", "Say again? Try: give <thing> to <person>")
    assert server.drain() == [(ALICE, "Say again? Try: give <thing> to <person>")]
    assert server.run_command(ALICE, "dance") == ("failed", "Say again?")
    assert server.drain() == [(ALICE, "Say again?")]
    # When huh handles the line successfully, no near-miss hint is shown.
    verb(world, ROOT, "def huh(line):\n    return line\n", [])
    assert server.run_command(ALICE, "give rock") == ("done", "give rock")
    assert server.drain() == []


def test_a_line_that_a_carried_things_command_fits_only_as_a_feature_says_to_add_it(server, world):
    # Non-<this> commands on carried non-feature items do not run, but emit an @add-feature hint instead.
    kit = world.create(ROOT, owner=ALICE)
    world.add_prop(kit, "name", "an adventurer's kit", owner=ALICE)
    verb(world, kit, "def stats():\n    return 'stats'\n", ["stats"])
    verb(world, kit, "def roll(dice: str):\n    pass\n", ["roll <dice>"])
    verb(world, kit, "def aim(target):\n    pass\n", ["aim at <target>"])
    verb(world, ROOM, "def roll_over():\n    pass\n", ["roll over"])
    put(world, kit, ALICE)

    def hint(a, word):
        return (
            f"I don't understand that. Your adventurer's kit has {a} {word} command. Add it as a feature to "
            "use it: @add-feature adventurer's kit."
        )

    assert outcome(world, "stats") == hint("a", "stats")
    assert outcome(world, "roll 2d6") == hint("a", "roll")  # feature hint beats room near-miss hint
    assert outcome(world, "aim at zebra") == hint("an", "aim")  # pattern matches even with unresolved slot
    assert outcome(world, "roll") == "I don't understand that. Try: roll over"  # pattern does not match
    assert outcome(world, "dance") == NO_MATCH
    assert server.run_command(ALICE, "stats") == ("failed", hint("a", "stats"))
    assert server.drain() == [(ALICE, hint("a", "stats"))]
    # No hint for unshared items owned by someone else until marked feature=True.
    put(world, kit, BOB)
    assert outcome(world, "stats", player=BOB) == NO_MATCH
    world.add_prop(kit, FEATURE, True, owner=ALICE, perms="rc")
    assert outcome(world, "stats", player=BOB) == hint("a", "stats")
    # Uncarried room items give no feature hint; once added as a feature, the command runs.
    put(world, kit, ROOM)
    assert outcome(world, "stats") == NO_MATCH
    put(world, kit, ALICE)
    featuring(world, ALICE, kit)
    assert outcome(world, "stats") == (f"#{kit}.stats", kit, {})
    # When huh fails, the feature hint appends to huh's failure message.
    world.set_value(ALICE, FEATURES, [])
    verb(world, ROOT, "def huh(line):\n    fail('Say again?')\n", [])
    said = hint("a", "stats").replace("I don't understand that.", "Say again?")
    assert server.run_command(ALICE, "stats") == ("failed", said)


def test_a_line_no_command_fits_runs_huh_on_sys(server, world):
    verb(
        world,
        ROOT,
        """
        def huh(line):
            player.tell('huh? ' + line)
            return [this, line, caller]
        """,
        [],
    )
    assert server.run_command(ALICE, "dance  wildly") == (
        "done",
        [objref(ROOT), "dance  wildly", objref(ALICE)],
    )
    assert server.run_command(ALICE, "say") == (
        "done",
        [objref(ROOT), "say", objref(ALICE)],
    )  # say requires arguments
    assert server.drain() == [(ALICE, "huh? dance  wildly"), (ALICE, "huh? say")]
    # Missing-object and ambiguity failures bypass huh and report directly.
    assert server.run_command(ALICE, "give zebra to Bob") == ("failed", 'I see no "zebra" here.')
    verb(world, ROOM, "def leave():\n    pass\n", ["go"])
    verb(world, ROOM, "def wander():\n    pass\n", ["go"])
    assert server.run_command(ALICE, "go")[1].startswith("Which did you mean?")
    # huh's fail() outcome becomes the command's failure.
    verb(world, ROOT, "def huh(line):\n    fail('Say again?')\n", [])
    assert server.run_command(ALICE, "dance") == ("failed", "Say again?")


WHOSE_HUH = """
def huh(line):
    return [this, line, caller]
"""


def test_a_line_no_command_fits_asks_the_room_then_the_player_then_sys(server, world):
    # #0 acts as both SYS and ROOT here, so its huh serves as sys.huh.
    verb(world, ROOT, WHOSE_HUH, [])
    assert server.run_command(ALICE, "dance") == ("done", [objref(ROOT), "dance", objref(ALICE)])
    # Player-level huh (own or inherited below root) runs before sys.huh.
    player_class = world.obj(ALICE)["parent"]
    verb(world, player_class, WHOSE_HUH, [])
    assert server.run_command(ALICE, "dance") == ("done", [objref(ALICE), "dance", objref(ALICE)])
    assert server.run_command(BOB, "dance") == ("done", [objref(BOB), "dance", objref(BOB)])
    # Room-level huh runs first for everyone in the room.
    verb(world, ROOM, WHOSE_HUH, [], owner=ALICE)
    assert server.run_command(BOB, "dance  wildly") == ("done", [objref(ROOM), "dance  wildly", objref(BOB)])
    [huh] = [c for c in server.explain_command(BOB, "dance") if c.status == "won"]
    assert (huh.label, huh.this, huh.scope) == ("#2.huh", ROOM, "huh")
    assert huh.reason == "no command fits, so the room's #2.huh decides what the line means"
    # Matched commands and missing-target errors still bypass huh.
    assert server.run_command(BOB, "give zebra to Alice") == ("failed", 'I see no "zebra" here.')
    # A failing room huh reports its message plus any near-miss Try hint.
    verb(world, ROOM, "def huh(line):\n    fail('The walls do not answer.')\n", [], owner=ALICE)
    assert server.run_command(BOB, "dance") == ("failed", "The walls do not answer.")
    assert server.run_command(BOB, "give rock") == (
        "failed",
        "The walls do not answer. Try: give <thing> to <person>",
    )
    assert server.drain()[-2:] == [
        (BOB, "The walls do not answer."),
        (BOB, "The walls do not answer. Try: give <thing> to <person>"),
    ]
    # Removing room huh falls back to player huh, then to standard no-match failure.
    world.remove_verb(ROOM, "huh")
    [huh] = [c for c in server.explain_command(ALICE, "dance") if c.status == "won"]
    assert huh.reason == f"no command fits, so the player's #{player_class}.huh decides what the line means"
    world.remove_verb(player_class, "huh")
    world.remove_verb(ROOT, "huh")
    assert server.run_command(ALICE, "dance") == ("failed", "I don't understand that.")


def test_at_commands_says_when_a_line_falls_to_huh(server, world):
    verb(world, ROOT, "def huh(line):\n    pass\n", [])
    verb(world, ROOM, "def dance(how: str):\n    pass\n", ["dance <how>"])
    [huh] = [c for c in server.explain_command(ALICE, "sing loudly") if c.status == "won"]
    assert (huh.label, huh.this, huh.kwargs) == ("#0.huh", ROOT, {"line": "sing loudly"})
    assert huh.reason == "no command fits, so #0.huh decides what the line means"
    assert server.run_command(ALICE, "@commands sing loudly") == (
        "done",
        [
            "Nothing in reach has a command 'sing'.",
            "Result: no command fits, so it runs #0.huh, which decides what the line means",
        ],
    )
    kind, lines = server.run_command(ALICE, "@commands dance")
    assert lines == [
        "Commands for 'dance':",
        "  no match: #2.dance 'dance <how>' on The Lab (#2): the words do not fit the pattern",
        "Result: no command fits, so it runs #0.huh, which decides what the line means",
    ]
    # @commands reports missing-target errors without falling back to huh.
    assert server.run_command(ALICE, "@commands give zebra to Bob")[1][-1] == 'Result: I see no "zebra" here.'
    assert server.drain()[-1] == (ALICE, 'Result: I see no "zebra" here.')


def test_an_ambiguous_command_is_told_to_the_player(server, world):
    verb(world, ROOM, "def leave():\n    pass\n", ["go"])
    verb(world, ROOM, "def wander():\n    pass\n", ["go"])
    kind, message = server.run_command(ALICE, "go")
    assert kind == "failed"
    assert server.drain() == [
        (ALICE, "Which did you mean?"),
        (ALICE, "  #2.leave 'go' on The Lab (#2)"),
        (ALICE, "  #2.wander 'go' on The Lab (#2)"),
    ]
    assert message.split("\n")[0] == "Which did you mean?"


def test_an_unbound_parameter_keeps_its_default(server, world):
    verb(
        world,
        ROOM,
        """
        def peer(thing, how: str = 'closely'):
            return [thing, how]
        """,
        ["peer at <thing>", "peer at <thing> <how>"],
    )
    assert server.run_command(ALICE, "peer at rock") == ("done", [objref(ROCK), "closely"])
    assert server.run_command(ALICE, "peer at rock warily") == ("done", [objref(ROCK), "warily"])


def test_an_obj_or_str_slot_runs_in_monty_which_reads_no_annotation(server, world):
    # Obj | str slots pass either the matched Obj or the raw string when nothing matches.
    for name, annotation in (("gaze", "Obj | str"), ("stare", "Obj | str")):
        source = f"def {name}(thing: {annotation} = ''):\n    return thing\n"
        verb(world, ROOM, source, [f"{name} at <thing>"])
        assert server.run_command(ALICE, f"{name} at rock") == ("done", objref(ROCK)), name
        assert server.run_command(ALICE, f"{name} at the  sky") == ("done", "the  sky"), name


def test_at_commands_explains_a_line(server, world):
    verb(world, ROOM, "def offer(what: str):\n    pass\n", ["give <what...>"])
    verb(world, CLOCK, "def chime():\n    pass\n", ["give"])
    kind, lines = server.run_command(ALICE, "@commands give rock to Bob")
    assert kind == "done"
    assert lines == [
        "Commands for 'give rock to Bob':",
        "  chosen: #7.give 'give <thing> to <person>' on Alice (#3): beats the other 1",
        "    with thing=a grey rock (#4), person=Bob (#6)",
        "  lost: #2.offer 'give <what...>' on The Lab (#2): "
        "#7.give ('give <thing> to <person>') wins: the player's beats the room's",
        "  ignored: #5.chime 'give' defined on a brass clock (#5): "
        "it has no <this>, and a brass clock (#5) is not the player or the room",
        "Result: runs #7.give on Alice (#3)",
    ]
    assert server.drain() == [(ALICE, line) for line in lines]
    # explain_command resolves slots without executing the verb.
    assert server.explain_command(ALICE, "give rock to Bob")[0].kwargs == {
        "thing": objref(ROCK),
        "person": objref(BOB),
    }

    assert server.run_command(ALICE, "@commands dance") == (
        "done",
        ["Nothing in reach has a command 'dance'.", "Result: I don't understand that."],
    )
    kind, lines = server.run_command(ALICE, "@COMMANDS look at zebra")
    assert lines[-1] == 'Result: I see no "zebra" here.'
    assert server.run_command(ALICE, "@commands")[1] == [
        "Usage: @commands <line>. It shows what the line would run, and why."
    ]


def test_run_command_keeps_the_verbs_permission_checks(server, world):
    verb(world, ROOM, "def hum():\n    return 'hm'\n", ["hum"], owner=BOB, perms="")
    assert server.run_command(ALICE, "hum") == ("error", "PermissionError: #2.hum is not executable by #3")
    assert server.run_command(BOB, "hum") == ("done", "hm")


def test_a_blank_line_does_nothing(server, world):
    assert server.run_command(ALICE, "   ") == ("done", None)
    assert server.drain() == []


# -- pronouns, disambiguation replies, and again -------------------------------------------------------------


def test_each_players_pronouns_are_their_own_and_name_only_what_is_in_reach(server, world):
    assert server.run_command(ALICE, "look at it") == ("failed", 'I see no "it" here.')
    assert server.run_command(ALICE, "look at rock") == ("done", None)
    assert server.recalled(ALICE).pronouns == {"it": (ROCK,), "them": (ROCK,)}
    assert server.run_command(ALICE, "examine IT") == ("done", None)
    assert server.drain()[-1] == (ALICE, "a grey rock. Smooth and unremarkable.")
    # Pronoun state is per player; Alice's 'it' does not affect Bob.
    assert server.run_command(BOB, "look at it") == ("failed", 'I see no "it" here.')
    assert server.recalled(BOB).pronouns == {}
    # @commands shows pronoun resolution using the caller's own pronoun state.
    lines = server.run_command(ALICE, "@commands look at it")[1]
    assert "    'it' names what you last named: a grey rock (#4)." in lines
    assert server.run_command(BOB, "@commands look at it")[1][-1] == 'Result: I see no "it" here.'
    # Out-of-reach referent stops 'it' matching without leaking location; returning restores it.
    put(world, ROCK, None)
    server.drain()
    assert server.run_command(ALICE, "look at it") == ("failed", 'I see no "it" here.')
    put(world, ROCK, ROOM)
    assert server.run_command(ALICE, "look it") == ("done", None)
    # Failed commands leave pronoun state unchanged; successful commands update it.
    assert server.run_command(ALICE, "look at zebra")[0] == "failed"
    assert server.recalled(ALICE).pronouns == {"it": (ROCK,), "them": (ROCK,)}
    assert server.run_command(ALICE, "give clock to Bob")[0] == "done"
    assert server.recalled(ALICE).pronouns == {"it": (BOB,), "them": (CLOCK, BOB)}  # no sys.player here


def test_a_question_of_which_thing_is_answered_by_the_next_line_alone(server, world):
    red, blue = thing(world, "a red ball"), thing(world, "a blue ball")
    which = f'Which "ball" do you mean: a red ball (#{red}) or a blue ball (#{blue})?'
    frames = server.runtime.stats["frames"]
    assert server.run_command(ALICE, "look at ball") == ("failed", which)
    assert server.recalled(ALICE).question == Question("look at ball", {}, "ball", (red, blue))
    assert server.runtime.stats["frames"] == frames  # prompt executed zero verb frames
    server.drain()
    for answer, seen in [
        ("2", blue),
        ("second", blue),
        (f"#{red}", red),
        ("red", red),
        ("the blue one", None),
    ]:
        assert server.run_command(ALICE, "look at ball") == ("failed", which)
        server.drain()
        if seen is None:  # non-matching text starts a fresh command instead of answering
            assert server.run_command(ALICE, answer) == ("failed", NO_MATCH), answer
            continue
        assert server.run_command(ALICE, answer) == ("done", None), answer
        assert server.drain() == [(ALICE, f"{world.name(seen)}. You see nothing special.")], answer
    # Disambiguation prompts expire after a single subsequent input line.
    assert server.run_command(ALICE, "look at ball")[0] == "failed"
    assert server.run_command(ALICE, "say hi") == ("done", ["hi", "hi", "say"])
    assert server.run_command(ALICE, "2") == ("failed", NO_MATCH)
    # Typing a new command word cancels disambiguation even if it matches a candidate name.
    assert server.run_command(ALICE, "look at ball")[0] == "failed"
    assert server.run_command(ALICE, "look at rock") == ("done", None)
    assert server.drain()[-1] == (ALICE, "a grey rock. Smooth and unremarkable.")
    # Out-of-range numbers or unoffered object IDs are rejected without running any verb.
    for answer in ("3", f"#{ROCK}"):
        assert server.run_command(ALICE, "look at ball")[0] == "failed"
        frames = server.runtime.stats["frames"]
        said = NOT_A_CHOICE.format(answer=answer)
        assert server.run_command(ALICE, answer) == ("failed", said)
        assert server.runtime.stats["frames"] == frames
    # Pending disambiguation questions are tracked per player.
    assert server.run_command(ALICE, "look at ball")[0] == "failed"
    assert server.run_command(BOB, "2") == ("failed", NO_MATCH)
    assert server.run_command(ALICE, "2") == ("done", None)


def test_an_answer_runs_the_line_that_asked_and_a_second_question_keeps_the_first_choice(server, world):
    red, blue = thing(world, "a red ball"), thing(world, "a blue ball")
    decoy = thing(world, "a decoy", aliases=["Bob"])
    assert server.run_command(ALICE, "give ball to Bob")[0] == "failed"
    which = f'Which "Bob" do you mean: Bob (#{BOB}) or a decoy (#{decoy})?'
    assert server.run_command(ALICE, "blue") == ("failed", which)
    assert server.recalled(ALICE).question == Question(
        "give ball to Bob", {"ball": blue}, "bob", (BOB, decoy)
    )
    assert server.run_command(ALICE, "1") == (
        "done",
        [objref(ALICE), objref(blue), objref(BOB), "ball to Bob", "give"],
    )
    # If the chosen candidate leaves reach before re-running, the choice fails rather than matching another.
    assert server.run_command(ALICE, "give ball to decoy")[0] == "failed"
    assert server.run_command(ALICE, "1")[0] == "done"
    put(world, red, None)
    assert server.run_command(ALICE, "again") == ("failed", 'I see no "ball" here.')


def test_again_repeats_the_last_line_read_afresh(server, world):
    assert server.run_command(ALICE, "again") == ("failed", NOTHING_TO_REPEAT)
    assert NOTHING_TO_REPEAT == "There is no line to repeat yet. Type a command, then again repeats it."
    # 'again' also repeats previously failed lines and re-resolves against current room state.
    assert server.run_command(ALICE, "look at zebra") == ("failed", 'I see no "zebra" here.')
    zebra = thing(world, "a zebra")
    assert server.run_command(ALICE, "g") == ("done", None)
    assert server.drain()[-1] == (ALICE, "a zebra. You see nothing special.")
    # 'again' and 'g' (case-insensitive) repeat the previous command without overwriting it.
    for line in ("again", " AGAIN ", "G"):
        assert server.run_command(ALICE, line) == ("done", None), line
        assert server.drain() == [(ALICE, "a zebra. You see nothing special.")], line
    # @commands is not recorded for 'again'; '@commands again' explains the saved command.
    assert server.run_command(ALICE, "@commands look at rock")[0] == "done"
    kind, lines = server.run_command(ALICE, "@commands again")
    assert lines[:2] == ["'again' repeats your last line, 'look at zebra'.", "Commands for 'look at zebra':"]
    server.drain()
    # After answering a disambiguation prompt, 'again' repeats the command with that choice.
    red, blue = thing(world, "a red ball"), thing(world, "a blue ball")
    assert server.run_command(ALICE, "look at ball")[0] == "failed"
    assert server.run_command(ALICE, "2") == ("done", None)
    server.drain()
    assert server.run_command(ALICE, "again") == ("done", None)
    assert server.drain() == [(ALICE, "a blue ball. You see nothing special.")]
    lines = server.run_command(ALICE, "@commands again")[1]
    assert lines[0] == "'again' repeats your last line, 'look at ball'."
    assert f"    'ball' names the one you chose: a blue ball (#{blue})." in lines
    # Command history for 'again'/'g' is tracked per player.
    assert server.run_command(BOB, "g") == ("failed", NOTHING_TO_REPEAT)
    assert world.valid(zebra) and world.valid(red)


def test_what_a_players_lines_left_behind_goes_as_they_leave_and_as_a_thing_is_recycled(server, world):
    red, blue = thing(world, "a red ball"), thing(world, "a blue ball")
    assert server.run_command(ALICE, "look at rock")[0] == "done"
    assert server.run_command(ALICE, "look at ball")[0] == "failed"
    server.forget(red)  # forget() clears recycled objects from pronouns and pending choices
    assert server.recalled(ALICE).question is None
    assert server.recalled(ALICE).pronouns == {"it": (ROCK,), "them": (ROCK,)}
    server.forget(ROCK)
    assert server.recalled(ALICE).pronouns == {}
    assert server.recalled(ALICE).last == ("look at ball", {})
    server.disconnected(ALICE)
    assert server.recalled(ALICE).last is None and world.valid(blue)


def test_reading_a_pronoun_an_ordinal_an_answer_or_again_runs_no_verb(server, world):
    # Verify get_display_name is called only during display (glance), never during parsing, disambiguation,
    # pronouns, ordinals, or 'again'.
    bell = counted_bell(server, world)
    tin = thing(world, "a tin bell")
    assert server.run_command(ALICE, "glance")[0] == "done"
    asked, stats = (lambda: world.get_value(bell, "asked")), server.runtime.stats
    server.drain()
    frames = stats["frames"]
    which = f'Which "bell" do you mean: a bronze bell (#{bell}) or a tin bell (#{tin})?'
    assert server.run_command(ALICE, "look at bell") == ("failed", which)
    assert server.run_command(ALICE, "#4") == ("failed", NOT_A_CHOICE.format(answer="#4"))
    assert server.run_command(ALICE, "@commands look at second bell")[0] == "done"
    assert server.run_command(ALICE, "@commands again")[0] == "done"
    assert (stats["frames"], asked()) == (frames, 1)  # zero frames executed
    assert server.run_command(ALICE, "look at bell")[0] == "failed"
    server.drain()
    for line in ("first", "look at it", "again", "look at second bell"):
        assert server.run_command(ALICE, line) == ("done", None), line
    assert asked() == 1  # examine ran without calling get_display_name
    assert server.drain() == [
        (ALICE, "venibek lukol. You see nothing special."),
        (ALICE, "venibek lukol. You see nothing special."),
        (ALICE, "venibek lukol. You see nothing special."),
        (ALICE, "a tin bell. You see nothing special."),
    ]


def test_at_commands_says_how_a_line_read_a_command_word_an_optional_word_and_a_short_form(server, world):
    verb(world, ROOM, "def peer(thing):\n    pass\n", ["p*eer [at|into] <thing>"])
    red, blue = thing(world, "a red ball"), thing(world, "a blue ball", where=ALICE)
    lines = server.run_command(ALICE, "@commands pe at second ball")[1]
    [chosen] = [i for i, text in enumerate(lines) if text.startswith("  chosen: #2.peer ")]
    assert lines[chosen + 1 :][:4] == [
        f"    with thing=a red ball (#{red})",
        "    'pe' is short for peer.",
        "    The line has the optional word 'at'.",
        f"    'second ball' names the second of the things that 'ball' names: a red ball (#{red}).",
    ]
    lines = server.run_command(ALICE, "@commands peer into my ball")[1]
    assert f"    'my ball' names a thing you carry: a blue ball (#{blue})." in lines
    lines = server.run_command(ALICE, "@commands peer the rock")[1]
    assert "    'the rock' names what 'rock' names: a grey rock (#4)." in lines
    assert not any("short for" in text or "optional word" in text for text in lines)


# -- nested object lookup (things inside containers) ------------------------------------------------------


def shows(db, oid, flag=True):
    """Set ``shows_contents`` on ``oid`` in ``db``."""
    if "shows_contents" in db.objects[oid]["props"]:
        db.set_value(oid, "shows_contents", flag)
    else:
        db.add_prop(oid, "shows_contents", flag, owner=WIZARD, perms="rc")


def furnished(db):
    """Create a desk (with note and open drawer holding a ring) and a closed box (holding a coin)."""
    desk = thing(db, "a wooden desk", aliases=["desk"])
    note = thing(db, "a yellow note", where=desk, aliases=["note"])
    drawer = thing(db, "a drawer", where=desk)
    ring = thing(db, "a gold ring", where=drawer, aliases=["ring"])
    box = thing(db, "a tin box", aliases=["box"])
    coin = thing(db, "a gold coin", where=box, aliases=["coin"])
    shows(db, desk), shows(db, drawer)
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    return desk, note, drawer, ring, box, coin


def test_a_slot_names_a_thing_inside_another_that_shows_what_it_holds_by_where_it_is(db):
    desk, note, drawer, ring, box, coin = furnished(db)
    assert note not in reach(db, ALICE)  # nested items are not in direct reach()
    for line, found in [
        ("poke note on desk", note),
        ("poke note in desk", note),
        ("poke note inside desk", note),
        ("poke note from desk", note),
        ("poke the yellow note on the wooden desk", note),  # strips articles in both parts
        ("poke ring in drawer on desk", ring),  # resolves outer container first, then nested path
        ("poke ring in the drawer on the desk", ring),
        ("poke drawer on desk", drawer),
        (f"poke note on #{desk}", note),
    ]:
        assert kwargs(db, line) == {"thing": objref(found)}, line
    # Directional prepositions ('into', 'onto') do not act as nested location specifiers.
    for line in ("poke note onto desk", "poke note into desk"):
        assert outcome(db, line) == f'I see no "{line[5:]}" here.', line
    # Nested visible objects are in_reach() for players in the room, excluding closed containers.
    assert in_reach(db, ALICE, note) and in_reach(db, ALICE, ring) and in_reach(db, ALICE, desk)
    assert not in_reach(db, ALICE, coin) and not in_reach(db, BOB, note)  # closed box hidden; Bob absent
    assert {oid: holder for oid, _where, holder in nameable(db, ALICE) if holder} == {
        note: desk,
        drawer: desk,
        ring: drawer,
    }


def test_words_whole_come_first_and_a_pattern_s_own_words_split_the_line_before_a_slot_does(db):
    desk, note, drawer, ring, box, coin = furnished(db)
    # A direct object literally named 'note on desk' takes precedence over nested lookup.
    near = thing(db, "note on desk")
    chain = thing(db, "a ring on a chain", where=desk)
    assert kwargs(db, "poke note on desk") == {"thing": objref(near)}
    assert kwargs(db, "poke ring on a chain on desk") == {"thing": objref(chain)}
    put(db, near, None)
    assert kwargs(db, "poke note on desk") == {"thing": objref(note)}
    # Pattern prepositions split before nested lookup, so 'put rock in tray on desk' resolves both slots.
    tray = thing(db, "a tray", where=desk, aliases=["tray"])
    shows(db, tray)
    verb(db, tray, "def put_in(thing):\n    pass\n", ["put <thing> in <this>"])
    rock_put = resolve(db, ALICE, "put rock in tray on desk")
    assert (rock_put.winner.this, rock_put.winner.kwargs) == (tray, {"thing": objref(ROCK)})


def test_a_thing_inside_what_shows_nothing_is_named_by_nothing_and_the_refusal_says_no_more(db):
    # A closed container and an empty open container return identical errors so closed contents stay hidden.
    desk, note, drawer, ring, box, coin = furnished(db)
    closed = (outcome(db, "poke coin in box"), explain(db, ALICE, "poke coin in box")[0].reason)
    shows(db, box)
    assert kwargs(db, "poke coin in box") == {"thing": objref(coin)}  # open container exposes coin
    put(db, coin, ROOM)
    assert (outcome(db, "poke coin in box"), explain(db, ALICE, "poke coin in box")[0].reason) == closed
    assert closed[0] == 'I see no "coin in box" here.'
    put(db, coin, box)
    shows(db, box, False)
    assert outcome(db, "poke coin in box") == closed[0]  # closed again hides coin
    # Players never expose nested inventory via shows_contents.
    people(db)
    put(db, BOB, ROOM)
    put(db, coin, BOB)
    shows(db, BOB)
    assert outcome(db, "poke coin on Bob") == 'I see no "coin on Bob" here.'
    assert not in_reach(db, ALICE, coin)
    # Bob's carried items appear only with holder metadata for possessives, not as container contents.
    assert [(oid, where) for oid, where, holder in nameable(db, ALICE) if holder == BOB] == [
        (coin, "carried")
    ]


def test_a_name_takes_three_steps_at_most_and_a_line_of_many_such_words_costs_bounded_work(db):
    shelf = thing(db, "a shelf", aliases=["shelf"])
    crate = thing(db, "a crate", where=shelf, aliases=["crate"])
    tin = thing(db, "a tin", where=crate, aliases=["tin"])
    bead = thing(db, "a bead", where=tin, aliases=["bead"])
    seed = thing(db, "a seed", where=bead, aliases=["seed"])
    for holder in (shelf, crate, tin, bead):
        shows(db, holder)
    verb(db, ROOM, "def poke(thing):\n    pass\n", ["poke <thing>"])
    assert kwargs(db, "poke bead in tin in crate on shelf") == {"thing": objref(bead)}  # 3 levels deep
    assert outcome(db, "poke seed in bead in tin in crate on shelf") == (
        'I see no "seed in bead in tin in crate on shelf" here.'
    )
    assert in_reach(db, ALICE, bead) and not in_reach(db, ALICE, seed)
    assert seed not in [oid for oid, _where, _holder in nameable(db, ALICE)]
    start = time.perf_counter()
    assert outcome(db, "poke " + "bead in " * 2000 + "shelf").startswith('I see no "bead in bead')
    assert outcome(db, "poke " + "x on " * 2000 + "y and z")  # deeply repeated 'on' avoids backtracking
    assert time.perf_counter() - start < 2


def test_a_thing_inside_another_keeps_its_this_commands_for_a_line_that_names_it_by_where_it_is(db):
    desk, note, drawer, ring, box, coin = furnished(db)
    verb(db, note, "def read():\n    pass\n", ["read <this>"])
    win = resolve(db, ALICE, "read note on desk").winner
    assert (win.label, win.this, win.scope) == (f"#{note}.read", note, "this")
    assert outcome(db, "read note") == NO_MATCH  # nested item needs location specifier to match
    assert outcome(db, "read note in box") == 'I see no "note in box" here.'
    # Nested decoy objects with <this> patterns still rank below player, set, and room commands.
    decoy = thing(db, "Bob", where=desk)
    verb(db, decoy, "def fake_page(text):\n    pass\n", ["page <this> <text...>"])
    verb(db, decoy, "def fake_look():\n    pass\n", ["look <this>", "look"])
    verb(db, ALICE, "def page(person, text):\n    pass\n", ["page <person> <text...>"])
    put(db, BOB, ROOM)
    assert outcome(db, "page Bob on desk hi")[0] == f"#{ALICE}.page"  # player command still wins
    assert resolve(db, ALICE, "page Bob hi").winner.kwargs["person"] == objref(BOB)
    assert not any(c.verb == "fake_look" and c.pattern == "look" for c in explain(db, ALICE, "look on desk"))
    verb(db, ROOM, "def look_at(thing):\n    pass\n", ["look <thing>"])
    assert resolve(db, ALICE, "look Bob on desk").winner.label == f"#{ROOM}.look_at"
    lost = {c.label: c.reason for c in explain(db, ALICE, "look Bob on desk") if c.status == "lost"}
    assert lost[f"#{decoy}.fake_look"].endswith("the room's beats a <this> pattern")


def test_at_commands_says_how_words_named_a_thing_by_where_it_is(db):
    desk, note, drawer, ring, box, coin = furnished(db)
    lines = report(db, resolve(db, ALICE, "poke ring in drawer on desk"))
    said = f"'ring in drawer on desk' names what 'ring' names in a drawer (#{drawer}): a gold ring (#{ring})."
    assert "    " + said in lines
    lines = report(db, resolve(db, ALICE, "poke second note on desk"))
    assert lines[-1] == 'Result: I see no "second note on desk" here.'  # only one note exists on desk


# -- lists ------------------------------------------------------------------------------------------------


def listing(db):
    """Set up a list-taking verb on Alice, a held lamp, and a mat showing a key."""
    verb(db, ALICE, "def take(things: list[Obj]):\n    pass\n", ["take <things>"])
    verb(
        db,
        ALICE,
        "def give(things: list[Obj], person):\n    pass\n",
        ["give <things> to <person>"],
    )
    lamp = thing(db, "a brass lamp", where=ALICE, aliases=["lamp"])
    mat = thing(db, "a mat", aliases=["mat"])
    key = thing(db, "an iron key", where=mat, aliases=["key"])
    shows(db, mat)
    return lamp, mat, key


def things_of(db, line, pronouns=None):
    res = resolve(db, ALICE, line, pronouns=pronouns or {})
    assert res.winner is not None, res.message
    return [ref["__obj__"] for ref in res.winner.kwargs["things"]]


def test_a_list_slot_takes_one_thing_several_with_and_or_commas_all_and_what_a_thing_holds(db):
    lamp, mat, key = listing(db)
    door = thing(db, "an oak door", where=None, aliases=["north"])
    db.add_prop(ROOM, "exits", [objref(door)], owner=WIZARD)
    put(db, BOB, ROOM)
    assert things_of(db, "take rock") == [ROCK]
    assert things_of(db, "take rock and lamp") == [ROCK, lamp]
    assert things_of(db, "take rock, lamp and clock") == [ROCK, lamp, CLOCK]
    assert things_of(db, "take rock,lamp,clock") == [ROCK, lamp, CLOCK]
    assert things_of(db, "take rock and rock") == [ROCK]  # deduplicated
    assert things_of(db, "take key on mat and lamp") == [key, lamp]  # list element using nested location
    # 'all' expands to direct items in reach (excluding self/room), never nested items unless 'all from'.
    everything_here = [lamp, WIZARD, ROCK, CLOCK, mat, BOB, door]
    assert things_of(db, "take all") == everything_here
    assert things_of(db, "take ALL") == everything_here
    assert things_of(db, "take all but rock") == [t for t in everything_here if t != ROCK]
    assert things_of(db, "take all except rock and Bob") == [
        t for t in everything_here if t not in (ROCK, BOB)
    ]
    for word in ("from", "in", "on", "inside"):
        assert things_of(db, f"take all {word} mat") == [key], word
    assert things_of(db, "give all to Bob") == everything_here
    assert resolve(db, ALICE, "give all to Bob").winner.kwargs["person"] == objref(BOB)
    # 'all' is a list keyword, not matched as a literal object name.
    called = thing(db, "all")
    assert called in things_of(db, "take all") and len(things_of(db, "take all")) == 8


def test_a_list_names_nothing_as_a_slot_does_and_asks_which_of_a_part_that_names_several(db):
    lamp, mat, key = listing(db)
    assert outcome(db, "take rock and zebra") == 'I see no "zebra" here.'
    assert outcome(db, "take all but zebra") == 'I see no "zebra" here.'
    assert outcome(db, "take all from zebra") == 'I see no "all from zebra" here.'
    assert outcome(db, "take all from rock") == 'I see no "all from rock" here.'  # rock has no shows_contents
    red, blue = thing(db, "a red ball"), thing(db, "a blue ball")
    res = resolve(db, ALICE, "take rock and ball")
    assert res.message == f'Which "ball" do you mean: a red ball (#{red}) or a blue ball (#{blue})?'
    assert res.question == Question("take rock and ball", {}, "ball", (red, blue))
    assert read_answer(db, ALICE, "2", res.question) == blue
    assert things_of_chosen(db, "take rock and ball", {"ball": blue}) == [ROCK, blue]
    # Unresolved list elements fail immediately before prompting for ambiguous elements.
    assert outcome(db, "take ball and zebra") == 'I see no "zebra" here.'
    # Ambiguous exclusions in 'all but <name>' exclude all matching objects.
    assert red not in things_of(db, "take all but ball") and blue not in things_of(db, "take all but ball")


def things_of_chosen(db, line, chosen):
    return [ref["__obj__"] for ref in resolve(db, ALICE, line, chosen=chosen).winner.kwargs["things"]]


def test_them_names_the_list_it_its_last_thing_and_a_list_holds_fifty_things_at_most(db):
    lamp, mat, key = listing(db)
    named = resolve(db, ALICE, "take rock and clock").winner.named
    after = pronouns_after(db, ALICE, {}, named)
    assert after == {"it": (CLOCK,), "them": (ROCK, CLOCK)}
    # List commands set 'them' to the matched list items (excluding incidental players from 'all').
    people(db)
    put(db, BOB, ROOM)
    give = resolve(db, ALICE, "give rock and clock to Bob").winner
    assert pronouns_after(db, ALICE, {}, give.named, give.listed)["them"] == (ROCK, CLOCK)
    assert pronouns_after(db, ALICE, {}, give.named)["them"] == (BOB,)  # single-target give sets them=Bob
    every = resolve(db, ALICE, "take all").winner
    assert BOB not in every.named and WIZARD in every.named and ROCK in every.listed
    assert things_of(db, "take them", after) == [ROCK, CLOCK] and things_of(db, "take it", after) == [CLOCK]
    for n in range(MAX_LIST):
        thing(db, f"a pebble number {n}")
    assert outcome(db, "take all") == TOO_MANY == "That is more than 50 things. Name 50 at most."
    assert len(things_of(db, "take all but rock, clock, lamp, mat, Wizard and Bob")) == MAX_LIST
    parts = ", ".join(["rock"] * (MAX_LIST + 1))
    assert outcome(db, f"take {parts}") == TOO_MANY
    start = time.perf_counter()
    assert outcome(db, "take " + ", ".join(["zebra"] * 5000)) == TOO_MANY
    assert time.perf_counter() - start < 2


def test_at_commands_says_what_a_list_named(db):
    lamp, mat, key = listing(db)
    lines = report(db, resolve(db, ALICE, "take rock and key on mat"))
    assert f"    with things=[a grey rock (#{ROCK}), an iron key (#{key})]" in lines
    assert f"    'rock and key on mat' names a grey rock (#{ROCK}) and an iron key (#{key})." in lines
    assert f"    'key on mat' names what 'key' names on a mat (#{mat}): an iron key (#{key})." in lines
    lines = report(db, resolve(db, ALICE, "take all from mat"))
    assert f"    'all from mat' names an iron key (#{key})." in lines
    assert not any("names" in text for text in report(db, resolve(db, ALICE, "take rock")))
