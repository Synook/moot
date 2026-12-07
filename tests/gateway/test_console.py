"""Tests for console features: ``;`` evaluation, ``ask()``/``confirm()`` prompts, gating, grace, and presence.

Covers server-side eval and prompt behavior first, then end-to-end WebSocket flows including prompt
re-delivery, MOTD, ``@quit``, reconnect grace, multi-tab takeover, and player status updates.
"""

from __future__ import annotations

import re
import textwrap
import time
from unittest.mock import ANY

import anyio
import pytest
from console_helpers import SYS, WIZARD, Game, prompt_of
from starlette.websockets import WebSocketDisconnect
from website import PASSWORD, WAIT, Browser, close, closing, is_card

from moot.gateway.app import ELSEWHERE, LEAVING, REPLACED
from moot.gateway.consent import GATE
from moot.runtime import Runtime
from moot.world import Server, Store
from moot.world import service as service_module
from moot.world.server import ASK_TIMEOUT, NOT_PROGRAMMER


@pytest.fixture
def game(runtime):
    return Game(runtime)


# -- ; code evaluation -----------------------------------------------------------------------------


def test_a_programmer_evaluates_an_expression_and_statements_as_themself(game):
    room = game.sys("start_room")
    for line, said in [
        (";1 + 1", "=> 2"),
        (";x = 5; x * 2", "=> 10"),
        (";me", f"=> #{game.alice}"),
        (";[player, here, this]", f"=> [#{game.alice}, #{room}, #{game.alice}]"),
        (";here.name", "=> 'The First Room'"),
        (";;y = 3", "=> None"),  # statement-only mode via ;;
        (";return [me, {'a': here}]", f"=> [#{game.alice}, {{'a': #{room}}}]"),  # formats return value
        (";verb + ' ' + argstr", "=> \"eval verb + ' ' + argstr\""),
        (";caller_perms()", f"=> #{game.alice}"),
        (";", "=> None"),
        ("; # a comment", "=> None"),
    ]:
        assert game.do("Alice", line).kind == "done", line
        assert game.heard() == {"Alice": [said]}, line
    assert game.do("Alice", ";for i in range(2): player.tell('line ' + str(i))") == ("done", None)
    assert game.heard() == {"Alice": ["line 0", "line 1", "=> None"]}
    # Console eval runs with the player's own permissions, not wizard permissions.
    assert game.do("Alice", ";sys.start_room.name = 'Mine'").kind == "error"
    [event] = game.events()["Alice"]
    assert event["type"] == "error" and event["text"].endswith(
        f"PermissionError: #{room}.name is not writable by #{game.alice}"
    )
    assert game.db.get_value(room, "name") == "The First Room"
    # Wizards can mutate world objects, and overlong repr output is truncated.
    assert game.do("Wizard", ";'x' * 5000").kind == "done"
    [said] = game.heard()["Wizard"]
    assert said.startswith("=> 'xxx") and said.endswith(" [cut]") and len(said) == 3 + 4096 + 6


def test_a_tuple_ending_the_code_is_shown_whole_and_a_statement_ending_it_shows_none(game):
    # Parenthesize the final expression so bare tuples pass as one argument to repr().
    room = game.sys("start_room")
    for line, said in [
        (";1, 2", "=> (1, 2)"),
        (";me, here", f"=> (#{game.alice}, #{room})"),
        (";me.name, here.name", "=> ('Alice', 'The First Room')"),  # works when AST rewriter transforms it
        (";x = 3", "=> None"),
        (";x = 3\nx, x * 2", "=> (3, 6)"),
        (";2 + 3", "=> 5"),
        (";(1, 2)", "=> (1, 2)"),
    ]:
        assert game.do("Alice", line).kind == "done", line
        assert game.heard() == {"Alice": [said]}, line


def test_only_a_programmer_may_evaluate_code(game):
    assert game.do("Bob", ";1 + 1") == ("failed", NOT_PROGRAMMER)
    assert game.events() == {"Bob": [{"type": "error", "text": "Only a programmer can evaluate code."}]}
    game.db.set_value(game.bob, "grants", ["programmer"])
    assert game.do("Bob", ";1 + 1").kind == "done"


def test_an_error_in_evaluated_code_is_reported_as_a_verbs_with_its_lines_numbered_from_one(game):
    assert game.do("Alice", ";x = 1\n1 / 0").kind == "error"
    [event] = game.events()["Alice"]
    # Console eval errors omit object/verb/line editor link metadata.
    assert set(event) == {"type", "text"} and event["type"] == "error"
    assert 'File "<eval>", line 2, in eval' in event["text"]
    assert event["text"].endswith("ZeroDivisionError: division by zero")
    # Syntax errors are reported immediately before execution.
    assert game.do("Alice", ";x = = 1").kind == "error"
    assert game.events() == {
        "Alice": [
            {
                "type": "error",
                "text": '  File "<eval>", line 1\n    x = = 1\n        ^\nSyntaxError: invalid syntax',
            }
        ]
    }
    # Errors raised inside a called verb retain that verb's editor link metadata.
    game.db.add_verb(game.alice, "oops", "def oops():\n    return [][1]\n", owner=game.alice)
    assert game.do("Alice", ";me.oops()").kind == "error"
    [event] = game.events()["Alice"]
    assert (event["object"], event["verb"], event["line"]) == (game.alice, "oops", 2)
    assert 'File "<eval>", line 1, in eval' in event["text"]
    # inherited() is invalid inside console eval.
    assert game.do("Alice", ";inherited()").kind == "error"
    assert game.heard()["Alice"][0].endswith(
        "AttributeError: code evaluated at the console overrides nothing: it has nothing to inherit"
    )


def test_an_error_in_evaluated_code_shows_only_its_own_frames_and_says_how_to_add_a_property(game):
    # Tracebacks for setprop() on a missing property strip internal prelude frames and show how to add it.
    assert game.do("Alice", "@create a kit") == ("done", None)
    game.heard()
    kit = game.db.get_value(game.alice, "contents")[-1]["__obj__"]
    assert game.do("Alice", f";setprop(Obj({kit}), 'agility', 10)").kind == "error"
    [event] = game.events()["Alice"]
    lines = event["text"].split("\n")
    assert lines[:3] == [
        "Traceback (most recent call last):",
        '  File "<eval>", line 1, in eval',
        f"    setprop(Obj({kit}), 'agility', 10)",  # shows original user code, not internal wrapper
    ]
    assert lines[-1] == (
        f"AttributeError: #{kit} has no property 'agility'. Add it with @property #{kit}.agility, "
        "or with Add property in the objects pane."
    )
    assert len(lines) == 4  # omits caret underlines when rewritten code differs from typed source
    for internal in ("<prelude>", "__entry__", "_wrap", "_setprop", "_unwrap", "in <module>"):
        assert internal not in event["text"], internal
    # Attribute writes show the same hint; attribute reads report only the missing property.
    assert game.do("Alice", f";Obj({kit}).agility = 10").kind == "error"
    assert game.heard()["Alice"][-1].split("\n")[-1] == lines[-1]
    assert game.do("Alice", f";Obj({kit}).agility").kind == "error"
    assert game.heard()["Alice"][-1].split("\n")[-1] == f"AttributeError: #{kit} has no property 'agility'"


def test_a_traceback_of_evaluated_code_quotes_each_line_as_it_was_typed(game):
    # Tracebacks display the user's original source lines and line numbers rather than rewritten AST code.
    room = game.sys("start_room")
    for line, number, quoted, missing in [
        (";here.word", 1, "here.word", room),
        (";x = 1\nhere.word + x", 2, "here.word + x", room),
        (";n = 0\nfor t in [here]:\n    n = n + t.word", 3, "n = n + t.word", room),
    ]:
        assert game.do("Alice", line).kind == "error", line
        [event] = game.events()["Alice"]
        assert event["text"].split("\n") == [
            "Traceback (most recent call last):",
            f'  File "<eval>", line {number}, in eval',
            f"    {quoted}",
            f"AttributeError: #{missing} has no property 'word'",
        ], line
    # Unrewritten lines preserve Monty's caret underlines.
    assert game.do("Alice", ";x = [1]\ny = x[5]").kind == "error"
    [event] = game.events()["Alice"]
    assert event["text"].split("\n")[1:4] == [
        '  File "<eval>", line 2, in eval',
        "    y = x[5]",
        "        ~~~~",
    ]


def test_evaluated_code_has_the_builtins_fed_on_demand_and_its_errors_are_numbered_as_typed(game):
    # Errors inside injected prelude helpers (fill, english_list, match_things) point to the caller line.
    for line, said in [
        (";english_list(['a', 'b', 'c'], 'or')", "=> 'a, b or c'"),
        (";fill('{Name} waves.', {}, me)", "=> 'Alice waves.'"),
        (";[t == me for t in match_things('ali', [here, me])]", "=> [True]"),
    ]:
        assert game.do("Alice", line).kind == "done", line
        assert game.heard() == {"Alice": [said]}, line
    assert game.do("Alice", ";x = 1\nenglish_list(x)").kind == "error"
    [event] = game.events()["Alice"]
    assert event["text"].split("\n") == [
        "Traceback (most recent call last):",
        '  File "<eval>", line 2, in eval',
        "    english_list(x)",
        "TypeError: 'int' object is not iterable",
    ]


def test_code_that_does_not_parse_with_an_object_number_in_it_says_to_write_obj(game):
    # Syntax errors caused by writing #N object refs in Python code include a hint to use Obj(N).
    assert game.do("Alice", ";[look(#23) for x in []]").kind == "error"
    [event] = game.events()["Alice"]
    assert event["text"].split("\n")[-1] == (
        "SyntaxError: '(' was never closed. #23 starts a comment in code, so write Obj(23) instead."
    )
    # Unrelated syntax errors and #N inside string literals do not trigger the Obj(N) hint.
    assert game.do("Alice", ";x = = '#23'").kind == "error"
    assert game.events()["Alice"][0]["text"].split("\n")[-1] == "SyntaxError: invalid syntax"
    # Valid Python comments after code remain normal comments.
    assert game.do("Alice", ";1 + 1  # 2").kind == "done"
    assert game.heard() == {"Alice": ["=> 2"]}


def test_a_line_that_is_one_comment_starting_with_an_objects_number_says_so_and_to_write_obj(game):
    # A ; line starting with #N would parse as a comment no-op; warn and suggest Obj(N) instead.
    for line, number in [(";#115.wander()", 115), (";  #12", 12), (";;#7 is the lamp", 7), (";#0", 0)]:
        told = f"#{number} starts a comment in Python, so the line did nothing. Write Obj({number}) instead."
        assert game.do("Alice", line) == ("failed", told), line
        assert game.events() == {"Alice": [{"type": "error", "text": told}]}, line
    # Non-#N comments still behave as normal comments.
    for line, said in [
        (";# a note", "=> None"),
        (";#", "=> None"),
        (";# 115", "=> None"),
        (";#x115", "=> None"),
        (";#115\n#116", "=> None"),
        (";1  #115", "=> 1"),
    ]:
        assert game.do("Alice", line).kind == "done", line
        assert game.heard() == {"Alice": [said]}, line


def test_a_property_that_is_not_there_whose_name_is_a_builtins_says_to_call_it(game):
    # Accessing a builtin name as an attribute (e.g. t.owner) appends a hint suggesting owner(t).
    kit = game.thing(game.alice, "a kit", "def stats():\n    pass\n", "stats")
    for code, hint in [
        (f";Obj({kit}).owner", f"owner is a builtin, so write owner(#{kit}) instead."),
        (f";getprop(Obj({kit}), 'parent')", f"parent is a builtin, so write parent(#{kit}) instead."),
        (f";Obj({kit}).has_grant", f"has_grant is a builtin, so write has_grant(#{kit}, ...) instead."),
    ]:
        assert game.do("Alice", code).kind == "error", code
        [event] = game.events()["Alice"]
        name = hint.split()[0]
        assert event["text"].split("\n")[-1] == f"AttributeError: #{kit} has no property '{name}'. {hint}", (
            code
        )
    # Unknown attributes, existing properties, and Python builtins do not get a Moot-builtin hint.
    for name in ("agility", "getattr"):
        assert game.do("Alice", f";Obj({kit}).{name}").kind == "error"
        assert (
            game.events()["Alice"][0]["text"].split("\n")[-1]
            == f"AttributeError: #{kit} has no property '{name}'"
        )
    assert game.do("Alice", f";Obj({kit}).name") == ("done", "'a kit'")


def test_evaluated_code_is_held_to_the_limits_of_any_verb(pool):
    game = Game(Runtime(pool, task_budget_secs=0.3))
    # Infinite host-call loops abort on the task step budget.
    outcome = game.do("Alice", ";while True: valid(me)")
    assert outcome.kind == "error" and outcome.detail.startswith("Task aborted in <eval>:")
    [event] = game.events()["Alice"]
    assert event["type"] == "error" and "TimeoutError: task time budget of 0.3s exceeded" in event["text"]
    # Memory limits abort the task and cannot be caught with except.
    outcome = game.do(
        "Alice", ";try:\n    x = 'x' * (100 * 2 ** 20)\nexcept MemoryError:\n    pass\n'caught'"
    )
    assert outcome.kind == "error" and outcome.detail.startswith("Task aborted in <eval>:")
    assert "MemoryError" in outcome.detail and game.heard()["Alice"][0] == outcome.detail


def test_evaluated_code_that_suspends_tells_its_value_when_it_ends(game):
    assert game.do("Alice", ";suspend(5); 6 * 7") == ("suspended", 5)
    assert game.heard() == {}
    game.now += 5
    [(_task, outcome)] = game.server.run_pending()
    assert outcome == ("done", "42") and game.heard() == {"Alice": ["=> 42"]}


# -- ask() and confirm() --------------------------------------------------------------------------

QUIZ = """
def quiz():
    answer = ask('What is your quest?')
    player.tell('You said ' + repr(answer))
"""


def test_ask_puts_a_question_and_the_next_line_is_its_answer_not_a_command(game):
    sphinx = game.thing(game.alice, "a sphinx", QUIZ, "quiz <this>")
    assert game.do("Alice", "quiz sphinx") == ("suspended", ASK_TIMEOUT)
    event, task = prompt_of(game, "Alice")
    # Prompt event identifies the prompting object and its owner.
    assert event == {
        "type": "prompt",
        "text": "What is your quest?",
        "task": task,
        "from": {"id": sphinx, "name": "a sphinx"},
        "owner": {"id": game.alice, "name": "Alice"},
    }
    record = game.server.prompt_for(game.alice)
    asked = {"player": game.alice, "text": "What is your quest?", "from": sphinx, "owner": game.alice}
    assert record["id"] == task and record["prompt"] == asked
    assert game.server.prompt_event(game.alice) == event
    # While prompted, the next input line (even a command word) is delivered as the answer.
    assert game.do("Alice", "look") == ("done", None)
    assert game.events() == {
        "Alice": [
            {"type": "prompt_end", "task": task, "reason": "answered"},
            {"type": "text", "text": "You said 'look'", "run": ANY},
        ]
    }
    assert game.server.prompt_for(game.alice) is None and game.db.tasks == []
    # Subsequent input resumes normal command parsing.
    assert game.do("Alice", "look") == ("done", None)
    assert any(t.startswith("The First Room\n") for t in game.heard()["Alice"])


def test_abort_cancels_a_question_and_ten_minutes_end_it_and_ask_returns_none(game):
    game.thing(game.alice, "a sphinx", QUIZ, "quiz <this>")
    game.do("Alice", "quiz sphinx")
    _event, task = prompt_of(game, "Alice")
    assert game.do("Alice", "  @ABORT ") == ("done", None)
    assert game.events() == {
        "Alice": [
            {"type": "prompt_end", "task": task, "reason": "aborted"},
            {"type": "text", "text": "You said None", "run": ANY},
        ]
    }
    game.do("Alice", "quiz sphinx")
    _event, task = prompt_of(game, "Alice")
    game.now += ASK_TIMEOUT - 1
    assert game.server.run_pending() == []
    game.now += 1
    [(_task, outcome)] = game.server.run_pending()
    assert outcome == ("done", None)
    assert game.events() == {
        "Alice": [
            {"type": "prompt_end", "task": task, "reason": "timeout"},
            {"type": "text", "text": "You said None", "run": ANY},
        ]
    }
    assert game.do("Alice", "@abort").kind == "failed"  # no pending prompt, so @abort fails


def test_a_question_waits_across_a_restart_as_a_suspended_task_does(runtime, tmp_path):
    store = Store(tmp_path / "world.sqlite")
    game = Game(runtime, store)
    sphinx = game.thing(game.alice, "a sphinx", QUIZ, "quiz <this>")
    game.server.persist()
    game.do("Alice", "quiz sphinx")
    _event, task = prompt_of(game, "Alice")
    [stored] = store.all_tasks()
    asked = {"player": game.alice, "text": "What is your quest?", "from": sphinx, "owner": game.alice}
    assert stored["id"] == task and stored["prompt"] == asked
    # Suspended ask() prompts survive a server restart from SQLite.
    again = Game(runtime, store, db=store.load())
    again.server = Server.load(store, runtime, clock=lambda: again.now)
    again.db = again.server.db
    assert again.server.prompt_event(again.alice) == {
        "type": "prompt",
        "text": "What is your quest?",
        "task": task,
        "from": {"id": sphinx, "name": "a sphinx"},
        "owner": {"id": again.alice, "name": "Alice"},
    }
    assert again.do("Alice", "To seek the grail").kind == "done"
    assert again.heard() == {"Alice": ["You said 'To seek the grail'"]}
    assert store.all_tasks() == []
    store.close()


def test_a_second_question_for_someone_asked_already_is_refused(game):
    game.thing(game.alice, "a sphinx", QUIZ, "quiz <this>")
    # A wizard verb can prompt another player, but refuses if that player already has a pending prompt.
    pester = "def pester():\n    ask('And another?', who=Obj(" + str(game.alice) + "))\n"
    game.thing(game.bob, "a gadfly", pester, "pester <this>", verb_owner=WIZARD)
    game.do("Alice", "quiz sphinx")
    game.events()
    assert game.do("Bob", "pester gadfly") == ("failed", "Alice is being asked something already.")
    assert game.events() == {"Bob": [{"type": "error", "text": "Alice is being asked something already."}]}
    game.do("Alice", "Arthur")
    # Once Alice answers the first prompt, Bob's command can prompt her and Alice's input answers it.
    assert game.do("Bob", "pester gadfly").kind == "suspended"
    assert [e["text"] for e in game.events()["Alice"] if e["type"] == "prompt"] == ["And another?"]
    assert game.do("Bob", "look").kind == "done"  # Bob is not prompted, so his input runs normally
    assert game.do("Alice", "No more").kind == "done" and game.server.prompt_for(game.alice) is None


def test_a_question_says_who_asks_so_that_no_verb_can_pose_as_the_world(game):
    def asker(name: str) -> tuple[dict, dict]:
        event, _task = prompt_of(game, name)
        game.do(name, "@abort")
        game.events()
        return event["from"], event["owner"]

    # Prompt attribution uses the target object and its owner even when a wizard verb asks.
    pester = "def pester():\n    ask('And another?', who=Obj(" + str(game.alice) + "))\n"
    gadfly = game.thing(game.bob, "a gadfly", pester, "pester <this>", verb_owner=WIZARD)
    game.do("Bob", "pester gadfly")
    assert asker("Alice") == ({"id": gadfly, "name": "a gadfly"}, {"id": game.bob, "name": "Bob"})
    # Core commands like @recycle attribute prompts to their command-set object.
    game.do("Alice", "@create a brass lantern")
    game.do("Alice", "@recycle lantern")
    building = game.db.get_value(SYS, "building")["__obj__"]
    assert asker("Alice") == ({"id": building, "name": "building commands"}, {"id": WIZARD, "name": "Wizard"})
    # Verbs on SYS attribute prompts to SYS.
    with game.db.writing_core():
        game.db.add_verb(SYS, "poll", "def poll():\n    ask('Tea?')\n", owner=WIZARD, perms="rx")
    assert game.server.command(game.alice, SYS, "poll").kind == "suspended"
    world = {"id": SYS, "name": "The System Object"}
    assert asker("Alice") == (world, {"id": WIZARD, "name": "Wizard"})
    # Re-sent prompts reflect current object names, falling back to #ID if recycled.
    game.do("Bob", "pester gadfly")
    game.db.set_value(gadfly, "name", "a horsefly")
    assert game.server.prompt_event(game.alice)["from"] == {"id": gadfly, "name": "a horsefly"}
    game.db.recycle(gadfly)
    assert game.server.prompt_event(game.alice)["from"] == {"id": gadfly, "name": f"#{gadfly}"}


def test_only_the_tasks_player_is_asked_but_by_a_wizards_verb(game):
    nosy = "def nosy():\n    return ask('Your password?', who=Obj(" + str(game.bob) + "))\n"
    game.thing(game.alice, "a phishing rod", nosy, "nosy <this>")
    assert game.do("Alice", "nosy rod").kind == "error"
    assert game.heard()["Alice"][0].endswith(
        f"PermissionError: #{game.alice} may not ask #{game.bob} anything: a verb asks only the player it "
        "runs for, unless it is a wizard's"
    )
    # Event handlers cannot call ask() because deliveries cannot suspend.
    handler = "def on_look(event):\n    ask('Like what you see?')\n"
    game.db.add_verb(game.sys("start_room"), "on_look", handler, owner=game.alice)
    game.do("Alice", "look")
    assert any(
        "ask() cannot wait for an answer while an event is handled" in t for t in game.heard()["Alice"]
    )
    assert game.db.tasks == []


def test_confirm_is_yes_y_or_true_and_a_killed_question_ends(game):
    source = "def sure():\n    player.tell('Sure: ' + str(confirm('Sure?')))\n"
    game.thing(game.alice, "a button", source, "press <this>")
    for answer, sure in [("yes", True), (" Y ", True), ("TRUE", True), ("no", False), ("yes please", False)]:
        game.do("Alice", "press button")
        game.do("Alice", answer)
        assert game.heard()["Alice"][-1] == f"Sure: {sure}", answer
    # Killing a prompted task clears the prompt so normal commands resume.
    game.do("Alice", "press button")
    _event, task = prompt_of(game, "Alice")
    assert game.do("Alice", f";kill_task('{task}')").kind == "done"  # treated as prompt answer, not eval
    assert game.heard()["Alice"][-1] == "Sure: False"
    game.do("Alice", "press button")
    _event, task = prompt_of(game, "Alice")
    game.server.kill_task(game.alice, task)
    assert game.events() == {"Alice": [{"type": "prompt_end", "task": task, "reason": "killed"}]}
    assert game.do("Alice", ";1").kind == "done" and game.heard() == {"Alice": ["=> 1"]}
    # Prompt text is also recorded in the player's output log.
    game.do("Alice", "press button")
    assert game.server.drain() == [(game.alice, "Sure?")]


# -- end to end --------------------------------------------------------------------------------------


# -- input gate: blocking player commands before dispatch ------------------------------------------


def test_a_gate_refuses_every_line_but_quit_abort_and_help_until_it_lifts(game):
    game.thing(game.alice, "a sphinx", QUIZ, "quiz <this>")
    gated = {game.alice}
    game.server.gate = lambda oid: dict(GATE) if oid in gated else None
    refused = ("failed", GATE["text"])
    for line in ("look", "say hello", "quiz sphinx", "; 1 + 1", ";;me", "@commands look", "", "  LOOK  "):
        assert game.do("Alice", line) == refused, line
        assert game.events() == {"Alice": [GATE]}, line
    assert game.do("Bob", "look") == ("done", None)  # Bob is not gated
    assert any(t.startswith("The First Room\n") for t in game.heard()["Bob"])
    # help, @abort, and @quit bypass the gate so gated players are never trapped.
    assert game.do("Alice", "help") == ("done", None)
    assert game.heard()["Alice"][0].startswith("What you can type here")
    assert game.do("Alice", "HELP @quit") == ("done", None)
    assert "Leave the world for now" in game.heard()["Alice"][0]  # usage and description in one block
    assert game.do("Alice", "@abort")[0] == "failed"  # no pending prompt to abort
    assert GATE not in game.events()["Alice"]
    game.server.online = lambda: [game.alice]
    assert game.do("Alice", "@quit") == ("done", None)
    assert game.events()["Alice"] == [
        {"type": "disconnect", "text": "Goodbye.", "ended": False, "quit": True}
    ]
    # Regular answers are blocked while gated, but @abort still cancels a pending prompt.
    gated.clear()
    assert game.do("Alice", "quiz sphinx") == ("suspended", ASK_TIMEOUT)
    _, task = prompt_of(game, "Alice")
    gated.add(game.alice)
    assert game.do("Alice", "Arthur") == refused
    assert game.events() == {"Alice": [GATE]} and game.server.prompt_for(game.alice) is not None
    assert game.do("Alice", "@abort") == ("done", None)
    assert game.events()["Alice"] == [
        {"type": "prompt_end", "task": task, "reason": "aborted"},
        {"type": "text", "text": "You said None", "run": ANY},
    ]
    # Once ungated, normal commands and ; eval work again.
    gated.clear()
    assert game.do("Alice", "; 1 + 1") == ("done", "2")
    assert game.heard() == {"Alice": ["=> 2"]}


def quiz_thing(site, alice) -> int:
    oid = site.thing(alice.player, "a sphinx")
    source = textwrap.dedent(QUIZ)
    site.world(
        lambda server: server.db.add_verb(oid, "quiz", source, owner=alice.player, commands=["quiz <this>"])
    )
    return oid


def test_a_question_over_the_websocket_and_its_answer(site, alice):
    sphinx = quiz_thing(site, alice)
    with alice.connected() as console:
        console.type("quiz sphinx")
        event = console.event()
        assert event == {
            "type": "prompt",
            "text": "What is your quest?",
            "task": event["task"],
            "from": {"id": sphinx, "name": "a sphinx"},
            "owner": {"id": alice.player, "name": "Alice"},
        }
        console.type("@quit")  # sent as answer to prompt, not @quit
        assert console.event() == {"type": "prompt_end", "task": event["task"], "reason": "answered"}
        assert console.event() == {"type": "text", "text": "You said '@quit'", "run": ANY}


def test_a_window_that_takes_the_player_while_a_question_waits_is_asked_it_again(site, alice):
    quiz_thing(site, alice)
    again = Browser(site, "alice", sign_up=False)  # second browser session for Alice
    with alice.connected() as first:
        first.type("quiz sphinx")
        asked = first.event()
        with again.connected(welcome=False) as second:
            assert second.event() == asked  # re-sent right after greeting, before room
            assert closing(first) == ([{"type": "system", "text": ELSEWHERE}], REPLACED)
            room = []
            while not room or not is_card(room[-1]):
                room.append(second.event())
            second.type("Arthur")  # answers the pending prompt from the new session
            assert second.event() == {"type": "prompt_end", "task": asked["task"], "reason": "answered"}
            assert second.event() == {"type": "text", "text": "You said 'Arthur'", "run": ANY}


def test_the_message_of_the_day_is_told_on_each_connection_before_the_room(site, alice, wizard):
    assert wizard.get("/api/admin/settings").json()["motd"] == ""
    motd = "# Welcome\n\nThe **maze** is open."
    reply = wizard.put("/api/admin/settings", {"motd": motd})
    assert reply.status_code == 200 and reply.json()["motd"] == motd
    with alice.client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["text"].startswith("Connected as Alice")
        assert ws.receive_json() == {"type": "system", "kind": "motd", "text": motd}
        events = []
        while not events or not is_card(events[-1]):
            events.append(ws.receive_json())
        assert all(e.get("kind") != "motd" for e in events)
        close(ws, LEAVING, site.app.state.gateway)  # page unload sends LEAVING close code
    for bad, why in [
        ("x" * 4001, "The message of the day is 4000 characters at most, not 4001."),
        (5, "The message of the day is text, or '' for none."),
    ]:
        reply = wizard.put("/api/admin/settings", {"motd": bad})
        assert (reply.status_code, reply.json()) == (400, {"error": why})
    assert wizard.put("/api/admin/settings", {"motd": "   "}).json()["motd"] == ""  # whitespace clears MOTD
    with alice.connected() as console:
        assert all(e.get("kind") != "motd" for e in console.welcome)
    assert alice.put("/api/admin/settings", {"motd": "Mine now"}).status_code == 403


def test_quit_closes_the_players_connection_as_a_logout_does(site, alice, bob):
    with alice.connected() as console, bob.connected() as other:
        console.type("@quit")
        events, code = closing(console)
        assert events[-1] == {"type": "system", "text": "Goodbye."} and code == 4000
        for _ in range(100):  # wait for disconnect to reach the world
            if alice.player not in site.service.online():
                break
            time.sleep(0.05)
        other.type("@who")
        who = other.heard()[-1].split("\n")  # @who output arrives as one block
        assert f"Alice: offline, in The First Room (#{site.sys('start_room')})." in who
    assert alice.get("/api/me").status_code == 200  # HTTP session remains valid after @quit


# -- disconnect grace period and session resumption ---------------------------------------------


def until_gone(site, player) -> None:
    """Poll until the world marks ``player`` as disconnected."""
    deadline = time.monotonic() + WAIT
    while player in site.service.online():
        assert time.monotonic() < deadline, "still connected"
        time.sleep(0.02)


def test_a_lost_connection_leaves_its_player_in_who_and_resumes_with_what_was_said(site, alice, bob):
    with bob.connected() as other:
        with alice.connected(leave=False):
            pass  # abrupt disconnect (e.g. mobile app switch)
        other.type("@who")
        heard = other.heard()
        # Room saw came_online but no disconnect yet because Alice is in her grace period.
        assert heard[0] == "Alice has connected." and "Alice has disconnected." not in heard
        [said] = [line for line in heard[-1].split("\n") if line.startswith("Alice:")]  # @who output
        assert re.match(r"Alice: on \d+s, away ", said) and said.endswith(
            f"s, in The First Room (#{site.sys('start_room')})."
        )
        other.type("page Alice Are you there?")
        other.type("say Never mind.")
        assert other.heard() == ["You page Alice: Are you there?", 'You say, "Never mind."']
        with alice.socket() as console:
            # Resumed socket receives 'resumed' followed by buffered events in order (no fresh welcome).
            assert console.event() == {"type": "resumed", "missed": 2, "dropped": 0}
            assert [console.event()["text"] for _ in range(2)] == [
                "Bob pages you: Are you there?",
                'Bob says, "Never mind."',
            ]
            other.type("say Welcome back.")
            assert console.heard() == [
                'Bob says, "Welcome back."'
            ]  # live messages continue without re-welcoming
        # Closing with LEAVING disconnects immediately without grace and triggers went_offline.
        until_gone(site, alice.player)
        other.type("@who")
        heard = other.heard()
        assert heard[:2] == ['You say, "Welcome back."', "Alice has disconnected."]  # no duplicate connect
        assert f"Alice: offline, in The First Room (#{site.sys('start_room')})." in heard[-1].split("\n")


def test_a_pages_first_connection_resuming_a_grace_is_greeted_and_shown_the_room(site, alice, bob):
    # Simulates reloading a backgrounded page with fresh=1 during grace.
    with bob.connected() as other:
        with alice.connected(leave=False):
            pass
        other.type("page Alice hello")
        assert other.heard() == ["Alice has connected.", "You page Alice: hello"]
        with alice.socket(path="/ws?fresh=1") as console:
            assert console.event() == {"type": "system", "text": f"Connected as Alice (#{alice.player})."}
            assert console.event() == {"type": "resumed", "missed": 1, "dropped": 0}
            page = {
                "type": "text",
                "text": "Bob pages you: hello",
                "run": ANY,
                "via": [{"id": bob.player, "name": "Bob"}],
                "parts": [
                    {"id": bob.player, "name": "Bob", "kind": "player"},
                    " pages you: hello",
                ],  # structured Text parts
            }
            assert console.event() == page
            room = []
            while not room or not is_card(room[-1]):
                room.append(console.event())
            assert located(site, room[0])  # location event followed by room card
            assert len(room) == 2 and room[1]["text"].startswith("The First Room\n")
            assert console.heard() == []  # no fresh welcome since she stayed in grace


def test_a_waiting_question_is_asked_again_of_the_connection_that_resumes(site, alice):
    quiz_thing(site, alice)
    with alice.connected(leave=False) as first:
        first.type("quiz sphinx")
        asked = first.event()
    with alice.socket() as console:
        assert console.event() == {"type": "resumed", "missed": 0, "dropped": 0}
        assert console.event() == asked
        console.type("Arthur")
        assert console.event() == {"type": "prompt_end", "task": asked["task"], "reason": "answered"}
        assert console.event() == {"type": "text", "text": "You said 'Arthur'", "run": ANY}


def test_a_grace_that_let_some_go_says_how_many_and_shows_the_room_again(site, alice, bob, monkeypatch):
    monkeypatch.setattr(service_module, "GRACE_EVENTS", 2)
    with bob.connected() as other:
        with alice.connected(leave=False):
            pass
        for word in ["one", "two", "three"]:
            other.type(f"page Alice {word}")
        assert len(other.heard()) == 4  # connect line plus three pages
        with alice.socket() as console:
            assert console.event() == {"type": "resumed", "missed": 2, "dropped": 1}
            kept = [console.event()["text"] for _ in range(2)]
            assert kept == ["Bob pages you: two", "Bob pages you: three"]  # oldest message dropped by buffer
            # After dropped buffered events, server sends fresh location and room card.
            room = []
            while not room or not is_card(room[-1]):
                room.append(console.event())
            assert located(site, room[0]) and len(room) == 2
            card = room[1]
            assert card["parts"][0] == {
                "id": site.sys("start_room"),
                "name": "The First Room",
                "kind": "room",
            }
            bob_part = {"id": bob.player, "name": "Bob", "kind": "player", "status": "online"}
            assert bob_part in card["parts"]
            assert console.heard() == []


def test_quit_logout_and_a_boot_leave_at_once_and_end_a_grace(site, alice, bob, wizard):
    with bob.connected() as other:
        # Logging out closes the WebSocket immediately with no grace period.
        with alice.socket() as console:
            assert console.event()["text"] == f"Connected as Alice (#{alice.player})."
            assert alice.post("/api/logout", {}).status_code == 200
            assert closing(console)[1] == 4000
        until_gone(site, alice.player)

        # Logout, admin boot API, and @boot all immediately end an active grace period with no open socket.
        def boot_by_command():
            with wizard.connected() as console:
                console.type("@boot Alice")
                assert "You disconnect Alice." in console.heard()

        assert alice.post("/api/login", {"login": "alice", "password": PASSWORD}).status_code == 200
        for leave in [
            lambda: alice.post("/api/logout", {}),
            lambda: wizard.post(f"/api/admin/players/{alice.player}/boot", {}),
            boot_by_command,
        ]:
            with alice.connected(leave=False):
                pass
            assert alice.player in site.service.online()
            leave()
            until_gone(site, alice.player)
            if alice.get("/api/me").status_code == 401:
                assert alice.post("/api/login", {"login": "alice", "password": PASSWORD}).status_code == 200
        other.type("@who")
        who = other.heard()[-1].split("\n")  # @who output arrives as one block
        assert f"Alice: offline, in The First Room (#{site.sys('start_room')})." in who


def test_the_grace_ends_by_itself_and_the_pages_socket_back_after_it_is_greeted_afresh(site, alice, bob):
    site.service.presence_grace = 0.3  # short grace window for test speed
    with bob.connected() as other:
        with alice.connected(leave=False):
            pass
        other.type("page Alice still there?")
        assert other.heard() == [
            "Alice has connected.",
            "You page Alice: still there?",
        ]  # still considered online during grace
        until_gone(site, alice.player)  # wait for grace expiry tick
        other.type("page Alice still there?")
        # After grace expires, offline pages go to the inbox.
        assert other.heard() == [
            "Alice has disconnected.",
            "Alice is not connected. Your page waits in their messages.",
        ]
        # Reconnecting after grace expiry starts a fresh session (with welcome) and drops old grace buffer.
        with alice.socket() as console:
            assert console.event()["text"] == f"Connected as Alice (#{alice.player})."
            where, *told = until_room(console)
            texts = [e.get("text", "") for e in told]
            assert located(site, where) and texts[0].startswith("Welcome, Alice.")
            assert not any("still there?" in text for text in texts)
            assert other.heard() == ["Alice has connected."]


# -- single active connection and page takeover -------------------------------------------------


def until_room(browser: Browser) -> list[dict]:
    """Read WebSocket events from ``browser`` up to and including the next room card."""
    events = []
    while not events or not is_card(events[-1]):
        events.append(browser.event())
    return events


def located(site, event: dict) -> bool:
    """Return whether ``event`` is a location event for the start room."""
    return (
        event["type"] == "location"
        and event["id"] == site.sys("start_room")
        and event["name"] == "The First Room"
    )


def test_a_new_page_takes_the_player_closes_the_one_open_as_replaced_and_tells_the_room_nothing(
    site, alice, bob, wizard
):
    assert wizard.put("/api/admin/settings", {"motd": "Hello, all."}).status_code == 200
    again = Browser(site, "alice", sign_up=False)  # second browser tab or device
    with bob.connected() as other:
        with alice.connected() as first:
            first.type("say before")
            assert first.heard() == ['You say, "before"']
            assert other.heard() == ["Alice has connected.", 'Alice says, "before"']
            with again.connected() as second:
                # Takeover receives MOTD, location, and room card, but skips full welcome.
                motd, where, *room = second.welcome
                assert motd == {"type": "system", "kind": "motd", "text": "Hello, all."}
                assert located(site, where)
                assert len(room) == 1 and room[0]["text"].startswith("The First Room\n")  # room card
                assert not any(e.get("text", "").startswith("Welcome") for e in room)
                assert closing(first) == ([{"type": "system", "text": ELSEWHERE}], REPLACED)
                site.world(lambda server: None)  # sync with world after first socket closes
                assert alice.player in site.service.online() and not site.service.graced(alice.player)
                other.type("say hi")
                assert second.heard() == ['Bob says, "hi"']
                # Takeover triggers no disconnect or reconnect announcements in the room.
                assert other.heard() == ['You say, "hi"']
            until_gone(site, alice.player)  # second tab closed cleanly
        assert other.heard() == ["Alice has disconnected."]


def test_a_new_page_resumes_a_grace_and_the_page_it_took_from_is_refused_unless_it_takes_the_player_back(
    site, alice, bob
):
    again = Browser(site, "alice", sign_up=False)
    with bob.connected() as other:
        with alice.connected(leave=False):
            pass  # dropped abruptly; enters grace
        other.type("page Alice are you there?")
        assert other.heard() == ["Alice has connected.", "You page Alice: are you there?"]
        with again.connected(welcome=False) as second:
            # New tab takes over the grace session, receiving missed events and the room card.
            assert second.event() == {"type": "resumed", "missed": 1, "dropped": 0}
            assert second.event()["text"] == "Bob pages you: are you there?"
            where, card = until_room(second)  # location event then room card
            assert located(site, where) and card["text"].startswith("The First Room\n")
            # Original tab retrying without takeover=1 is refused because the new tab owns the player.
            with alice.socket() as back:
                assert closing(back) == ([{"type": "system", "text": ELSEWHERE}], REPLACED)
            other.type("say still here")
            assert second.heard() == ['Bob says, "still here"']
            # Reconnecting with takeover=1 reclaims the session and replaces the second tab without 'resumed'.
            with alice.socket(path=f"/ws?page={alice.page}&takeover=1") as taken:
                assert taken.event() == {"type": "system", "text": f"Connected as Alice (#{alice.player})."}
                where, card = until_room(taken)
                assert located(site, where) and card["text"].startswith("The First Room\n")
                assert closing(second) == ([{"type": "system", "text": ELSEWHERE}], REPLACED)
                other.type("say welcome back")
                assert taken.heard() == ['Bob says, "welcome back"']
                # Room receives no disconnect/connect churn during takeovers.
                assert other.heard() == ['You say, "still here"', 'You say, "welcome back"']
        until_gone(site, alice.player)
        assert other.heard() == ["Alice has disconnected."]


def test_a_late_close_on_purpose_of_a_replaced_connection_does_not_make_the_player_leave(
    site, alice, bob, monkeypatch
):
    # On page reload, a delayed LEAVING close from the old socket must not drop the new socket.
    gateway = site.app.state.gateway
    greeting, on_world = gateway._greeting, gateway.on_world
    old = alice.client.websocket_connect(f"/ws?page={alice.page}&fresh=1")

    def tagged(player, key, page, take):
        fn = greeting(player, key, page, take)
        fn.late = page == "new-page"
        return fn

    async def late(fn):
        result = await on_world(fn)
        if getattr(fn, "late", False):  # deliver delayed old close after new page attaches
            await anyio.to_thread.run_sync(lambda: close(old, LEAVING, gateway))
        return result

    with bob.connected() as other:
        with old:
            assert old.receive_json()["text"] == f"Connected as Alice (#{alice.player})."
            while not is_card(old.receive_json()):  # drain initial welcome
                pass
            assert other.heard() == ["Alice has connected."]
            monkeypatch.setattr(gateway, "_greeting", tagged)
            monkeypatch.setattr(gateway, "on_world", late)
            with alice.socket(path="/ws?page=new-page&fresh=1") as new:
                assert new.event()["text"] == f"Connected as Alice (#{alice.player})."
                assert until_room(new)[-1]["text"].startswith("The First Room\n")
                site.world(lambda server: None)
                assert alice.player in site.service.online() and not site.service.graced(alice.player)
                other.type("say hello")
                assert new.heard() == ['Bob says, "hello"']
                assert other.heard() == ['You say, "hello"']  # no disconnect/connect churn


def test_a_pages_socket_back_before_the_world_heard_its_last_go_takes_its_place_with_no_greeting(
    site, alice, bob, wizard
):
    # Same page opening a replacement socket before the stale socket's close arrives (e.g. mobile resume).
    assert wizard.put("/api/admin/settings", {"motd": "Hello, all."}).status_code == 200
    with bob.connected() as other:
        with alice.client.websocket_connect(f"/ws?page={alice.page}&fresh=1") as gone:
            assert gone.receive_json()["text"] == f"Connected as Alice (#{alice.player})."
            assert gone.receive_json() == {"type": "system", "kind": "motd", "text": "Hello, all."}
            while not is_card(gone.receive_json()):  # drain welcome events
                pass
            assert other.heard() == ["Alice has connected."]
            with alice.socket() as console:  # reconnect same page before old socket closes
                assert console.event() == {"type": "resumed", "missed": 0, "dropped": 0}
                # Previous socket closes as replaced without starting a grace period.
                assert gone.receive_json() == {"type": "system", "text": ELSEWHERE}
                with pytest.raises(WebSocketDisconnect) as closed:
                    gone.receive_json()
                assert closed.value.code == REPLACED
                site.world(lambda server: None)  # sync with world thread
                assert not site.service.graced(alice.player) and alice.player in site.service.online()
                other.type("page Alice still there?")
                assert console.heard() == ["Bob pages you: still there?"]  # no MOTD or welcome re-sent
                assert other.heard() == ["You page Alice: still there?"]  # room saw no status churn
        until_gone(site, alice.player)  # clean page close
        assert other.heard() == ["Alice has disconnected."]


# -- presence status across /api/me, admin rows, and room cards -----------------------------------


def looked(browser: Browser) -> dict:
    """Run ``look`` on ``console`` and return the resulting room card event."""
    browser.type("look")
    while not is_card(event := browser.event()):
        pass
    return event


def test_status_is_in_me_the_admins_rows_and_the_rooms_card_as_it_changes(site, alice, bob, wizard):
    # Each room card reflects live player presence statuses at the moment of the look.
    def statuses() -> tuple[str, str]:
        rows = {row["login"]: row["status"] for row in wizard.get("/api/admin/players").json()}
        return alice.get("/api/me").json()["status"], rows["Alice"]

    def seen(other: Browser) -> str:
        players = [p for p in looked(other)["parts"] if isinstance(p, dict) and p["kind"] == "player"]
        return {p["name"]: p["status"] for p in players}["Alice"]

    assert statuses() == ("offline", "offline")
    with bob.connected() as other:
        with alice.connected(leave=False) as console:
            assert statuses() == ("online", "online") and seen(other) == "online"
            console.type("@away lunch")
            assert console.heard() == ["You are away: lunch. Your next line brings you back."]
            assert statuses() == ("away", "away") and seen(other) == "away"
            console.type("look")  # any command clears away status
            console.heard()
            assert statuses() == ("online", "online") and seen(other) == "online"
        assert statuses() == ("away", "away") and seen(other) == "away"  # disconnected into grace shows away
        assert alice.post("/api/logout", {}).status_code == 200
        until_gone(site, alice.player)
        rows = {row["login"]: row["status"] for row in wizard.get("/api/admin/players").json()}
        assert rows["Alice"] == "offline" and seen(other) == "offline"
