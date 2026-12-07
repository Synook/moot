"""Tests for ``oops <words>`` typo correction on parser failures and failing ``huh`` fallbacks."""

from __future__ import annotations

import pytest
from game import new_game

from moot.runtime import objref
from moot.world.commands import NO_MATCH, resolve
from moot.world.server import NO_WORD_TO_FIX, NOTHING_TO_FIX, OOPS_WHAT


@pytest.fixture
def game(runtime):
    game = new_game(runtime)
    game.server.presence = lambda oid: (0.0, 0.0)
    for line in ("@create a brass lamp", "@create a red ball", "drop lamp", "drop ball"):
        assert game.do("Alice", line) == ("done", None), line
    game.heard()
    return game


def fixed(game, line: str) -> str | None:
    """Return the token in ``line`` that ``oops`` would replace for Alice, or ``None`` if unfixable."""
    res = resolve(game.db, game.players["Alice"], line)
    return None if res.fix is None else line[slice(*res.fix)]


def test_oops_puts_a_word_in_place_of_a_command_word_no_command_has(game):
    assert game.do("Alice", "lok lamp") == ("failed", NO_MATCH)
    game.heard()
    assert game.do("Alice", "oops look") == ("done", None)
    assert game.heard()["Alice"][0] == "a brass lamp"
    # oops preserves original spacing and supports multi-word replacements.
    assert game.do("Alice", "  lok   the lamp") == ("failed", NO_MATCH)
    assert game.do("Alice", "oops look at") == ("done", None)
    assert game.server.recalled(game.players["Alice"]).last == ("  look at   the lamp", {})


def test_oops_puts_a_word_in_place_of_the_word_a_slot_failed_on(game):
    assert game.do("Alice", "take lmap") == ("failed", 'I see no "lmap" here.')
    assert game.do("Alice", "oops lamp") == ("done", None)
    assert game.db.get_value(game.named("a brass lamp"), "location") == objref(game.players["Alice"])
    # Identifies the first unrecognized word (ignoring slot keywords/articles), or the final word as fallback.
    for line, word in [
        ("look the red lmap", "lmap"),  # article and valid prefix 'red' are skipped
        ("look the second lmap", "lmap"),
        ("look red lamp", "lamp"),  # all words match something, so fall back to last
        ("look bal on tabel", "tabel"),  # 'bal' matches ball, so 'tabel' is chosen
        ("look blal on tabel", "blal"),
        ("look lmap on table", "lmap"),
        ("take ball,lmap", "lmap"),  # comma separates tokens
        ("take ball and lmap", "lmap"),
        ("look Bob's lmap", "lmap"),  # skips valid possessive prefix
        ("look #999", "#999"),
    ]:
        assert fixed(game, line) == word, line
    # Near misses, disambiguation prompts, ties, and valid commands are not recorded for oops.
    for line in ("@dig north", "look", "look ball"):
        assert fixed(game, line) is None, line


def test_again_after_oops_repeats_the_fixed_line(game):
    assert game.do("Alice", "look lmap") == ("failed", 'I see no "lmap" here.')
    assert game.do("Alice", "oops lamp") == ("done", None)
    game.heard()
    assert game.do("Alice", "again") == ("done", None)
    assert game.heard()["Alice"][0] == "a brass lamp"
    assert game.server.recalled(game.players["Alice"]).last == ("look lamp", {})
    # Chained oops calls can fix multiple typos in sequence.
    assert game.do("Alice", "lok lmap") == ("failed", NO_MATCH)
    assert game.do("Alice", "oops look") == ("failed", 'I see no "lmap" here.')
    assert game.do("Alice", "oops lamp") == ("done", None)


def test_oops_with_nothing_to_fix_or_no_words_says_so(game):
    assert game.do("Alice", "oops lamp") == ("failed", NOTHING_TO_FIX)
    assert game.heard() == {"Alice": [NOTHING_TO_FIX]}
    assert game.do("Alice", "take lmap")[0] == "failed"
    assert game.do("Alice", "oops") == ("failed", OOPS_WHAT)
    assert game.do("Alice", "oops   ") == ("failed", OOPS_WHAT)
    assert game.do("Alice", "oops lamp") == ("done", None)  # saved line remains fixable
    assert game.do("Alice", "oops ball") == ("failed", NOTHING_TO_FIX)  # cleared once corrected command ran


def test_oops_after_a_line_that_ran_or_a_verbs_own_failure_has_nothing_to_fix(game):
    for line in (
        "look",  # succeeded
        "take Bob",  # verb ran and refused
        ";1",  # eval ran
    ):
        game.do("Alice", line)
        assert game.do("Alice", "oops look") == ("failed", NOTHING_TO_FIX), line
    # When huh succeeds (such as traversing an exit), the previous oops target is cleared.
    assert game.do("Alice", "@dig north to The Den") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    assert game.do("Alice", "oops look") == ("failed", NOTHING_TO_FIX)


def test_another_players_line_never_feeds_oops(game):
    assert game.do("Bob", "lok lamp") == ("failed", NO_MATCH)
    assert game.do("Alice", "oops look") == ("failed", NOTHING_TO_FIX)
    assert game.do("Bob", "oops look") == ("done", None)


def test_commands_says_what_oops_would_run_and_changes_nothing(game):
    assert game.do("Alice", "@commands oops look") == ("done", [NOTHING_TO_FIX])
    assert game.do("Alice", "lok lamp") == ("failed", NO_MATCH)
    kind, lines = game.do("Alice", "@commands oops look")
    assert lines[0] == "'oops' fixes your last line, 'lok lamp', as 'look lamp'."
    assert lines[-1].startswith("Result: runs") and lines[-1].endswith(".look on The First Room (#7)")
    assert game.do("Alice", "@commands oops") == ("done", [OOPS_WHAT])
    assert game.do("Alice", "oops look") == ("done", None)  # still fixable after empty oops


def test_oops_is_no_answer_to_a_question_but_a_line_of_its_own(game):
    assert game.do("Alice", "@create a blue ball") == ("done", None)
    assert game.do("Alice", "drop blue ball") == ("done", None)
    assert game.do("Alice", "look ball")[1].startswith('Which "ball" do you mean')
    assert game.do("Alice", "oops second") == ("failed", NOTHING_TO_FIX)


# -- oops after failing huh fallbacks ----------------------------------------------------------------------

# Custom room huh handling known directions and failing on unknown words.
MAZE_HUH = '''def huh(line):
    """Take a passage of the maze, and refuse any other line."""
    if line.strip().lower() == "twisty":
        player.tell("You take the twisty passage.")
        return
    fail("The walls swallow your words.")
'''


def maze(game) -> int:
    """Create Alice's Maze room with ``MAZE_HUH`` and move Alice into it."""
    db, alice = game.db, game.players["Alice"]
    assert game.do("Alice", "@dig north to The Maze") == ("done", None)
    assert game.do("Alice", "north") == ("done", None)
    room = game.named("The Maze")
    db.add_verb(room, "huh", MAZE_HUH, owner=alice, perms="rx")
    game.heard()
    return room


def test_oops_fixes_a_line_that_a_builders_huh_refused_in_its_own_words(game):
    maze(game)
    assert game.do("Alice", "lok here") == ("failed", "The walls swallow your words.")
    assert game.server.recalled(game.players["Alice"]).oops == ("lok here", (0, 3))
    said = "'oops' fixes your last line, 'lok here', as 'look here'."
    assert game.do("Alice", "@commands oops look")[1][0] == said
    game.heard()
    assert game.do("Alice", "oops look") == ("done", None)  # replaces first word with 'look'
    assert game.heard()["Alice"][0] == "The Maze"
    # Preserves leading spacing when fixing a line rejected by custom huh.
    assert game.do("Alice", "  twsity") == ("failed", "The walls swallow your words.")
    game.heard()
    assert game.do("Alice", "oops twisty") == ("done", None)
    assert game.heard() == {"Alice": ["You take the twisty passage."]}


def test_a_huh_that_does_what_the_line_asks_leaves_nothing_to_fix(game):
    maze(game)
    assert game.do("Alice", "lok here")[0] == "failed"
    assert game.do("Alice", "twisty") == (
        "done",
        None,
    )  # successful huh clears pending oops state
    assert game.server.recalled(game.players["Alice"]).oops is None
    assert game.do("Alice", "oops look") == ("failed", NOTHING_TO_FIX)
    # Crashing huh verbs (errors, not fail()) do not register for oops.
    db, room = game.db, game.named("The Maze")
    db.set_verb_code(room, "huh", "def huh(line):\n    return 1 / 0\n", author=game.players["Alice"])
    assert game.do("Alice", "lok here")[0] == "error"
    assert game.do("Alice", "oops look") == ("failed", NOTHING_TO_FIX)


def test_the_cores_huh_on_a_sys_message_line_leaves_its_first_word_to_fix(game):
    # Lines failing in sys.huh are recorded for oops.
    assert game.do("Alice", "@take_msg Bob is Hi.")[0] == "failed"
    assert game.server.recalled(game.players["Alice"]).oops == ("@take_msg Bob is Hi.", (0, 9))


def test_a_near_miss_that_huh_failed_on_has_no_word_to_fix_and_oops_says_so(game):
    # Near misses on valid command words are not recorded for oops because the wrong token is ambiguous.
    kind, said = game.do("Alice", "@dig north")
    assert kind == "failed" and said.startswith("I don't understand that. Try: @dig")
    assert game.server.recalled(game.players["Alice"]).oops == ("@dig north", None)
    game.heard()
    for line in ("oops look", "oops"):
        assert game.do("Alice", line) == ("failed", NO_WORD_TO_FIX), line
    assert game.heard() == {"Alice": [NO_WORD_TO_FIX, NO_WORD_TO_FIX]}
    assert game.do("Alice", "@commands oops look") == ("done", [NO_WORD_TO_FIX])
    # Same near-miss rule applies even when a custom room huh returns its own refusal.
    maze(game)
    assert game.do("Alice", "@dig north")[1].startswith("The walls swallow your words. Try: @dig")
    assert game.do("Alice", "oops look") == ("failed", NO_WORD_TO_FIX)
