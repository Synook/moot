"""Tests for ``which(text, things)`` interactive disambiguation and ``match_things()`` lookup."""

from __future__ import annotations

from unittest.mock import ANY

import pytest
from console_helpers import Game, prompt_of

from moot.runtime import objref
from moot.world import Server, Store
from moot.world.server import ASK_TIMEOUT, CHOSEN_META, ENTRIES_MOST, LINE_META, WHICH_NOT_A_CHOICE

SYS, ROOT, WIZARD = 0, 1, 2

# Sorter verb that increments a counter before calling which(), verifying execution resumes once.
SORT = """
def sort(words: str):
    this.sorted = this.sorted + 1
    player.tell('Sorting.')
    found = which(words, this.contents)
    player.tell('Picked ' + ('nothing' if found is None else name_of(found)) + '.')
"""


@pytest.fixture
def game(runtime):
    game = Game(runtime)
    game.server.presence = lambda oid: (0.0, 0.0)
    return game


def sorter(game: Game, owner: int, verb_owner: int | None = None) -> tuple[int, list[int]]:
    """Create a sorter in ``owner``'s inventory containing two balls and a rock, with a ``sort`` verb
    owned by ``verb_owner`` (defaulting to ``owner``)."""
    db = game.db
    box = game.thing(owner, "a sorter", SORT, "sort <words> on <this>", verb_owner)
    db.add_prop(box, "sorted", 0, owner=owner, perms="rw")
    balls = []
    for name in ("a red ball", "a blue ball", "a grey rock"):
        oid = db.create(game.sys("thing"), owner=owner)
        db.set_value(oid, "name", name)
        db.set_value(oid, "location", objref(box))
        db.set_value(box, "contents", [*db.get_value(box, "contents"), objref(oid)])
        balls.append(oid)
    return box, balls


def question(red: int, blue: int) -> str:
    return f'Which "ball" do you mean: a red ball (#{red}) or a blue ball (#{blue})?'


def test_which_gives_the_one_thing_named_and_none_for_none(game):
    box, (red, blue, rock) = sorter(game, game.alice)
    assert game.do("Alice", "sort rock on sorter") == ("done", None)
    assert game.do("Alice", "sort zebra on sorter") == ("done", None)
    assert game.heard()["Alice"] == ["Sorting.", "Picked a grey rock.", "Sorting.", "Picked nothing."]
    assert game.db.tasks == []


@pytest.mark.parametrize("answer", ["2", "second", "2nd", "the second", "#{blue}", "blue", "the blue ball"])
def test_of_several_which_asks_and_carries_on_with_the_answer_doing_nothing_twice(game, answer):
    box, (red, blue, rock) = sorter(game, game.alice)
    assert game.do("Alice", "sort ball on sorter") == ("suspended", ASK_TIMEOUT)
    event, task = prompt_of(game, "Alice")
    assert event == {
        "type": "prompt",
        "text": question(red, blue),
        "task": task,
        "from": {"id": box, "name": "a sorter"},
        "owner": {"id": game.alice, "name": "Alice"},
        "choices": [{"id": red, "name": "a red ball"}, {"id": blue, "name": "a blue ball"}],
    }
    record = game.server.prompt_for(game.alice)
    assert record["prompt"]["which"] == {"words": "ball", "things": [red, blue], "known": True}
    assert game.db.get_value(box, "sorted") == 1
    assert game.do("Alice", answer.format(blue=blue)) == ("done", None)
    assert game.events()["Alice"] == [
        {"type": "prompt_end", "task": task, "reason": "answered"},
        {"type": "text", "text": "Picked a blue ball.", "run": ANY},  # 'Sorting.' does not re-run
    ]
    assert game.db.get_value(box, "sorted") == 1 and game.db.tasks == []


def test_a_number_of_no_thing_offered_is_refused_and_the_question_still_waits(game):
    box, (red, blue, rock) = sorter(game, game.alice)
    game.do("Alice", "sort ball on sorter")
    game.events()
    frames = game.server.runtime.stats["frames"]
    for answer, said in ((f"#{rock}", f"#{rock}"), ("3", "3"), ("third", "third")):
        refused = WHICH_NOT_A_CHOICE.format(answer=said)
        assert refused == f'"{said}" is not one of the choices. Choose one of them, or type a command.'
        assert game.do("Alice", answer) == ("failed", refused)
        assert game.events()["Alice"] == [{"type": "error", "text": refused}]
    assert game.server.runtime.stats["frames"] == frames  # prompt answers are parsed without extra frames
    assert game.server.prompt_for(game.alice) is not None
    assert game.do("Alice", "1") == ("done", None)
    assert game.heard()["Alice"] == ["Picked a red ball."]


def test_a_line_that_is_no_answer_ends_the_waiting_verb_quietly_and_runs_as_a_command(game):
    box, (red, blue, rock) = sorter(game, game.alice)
    for line, said in (
        ("look", "The First Room"),  # cancels prompt and runs command
        ("ball", "I don't understand that."),  # still ambiguous; cancels prompt
        ("zebra", "I don't understand that."),  # matches nothing; cancels prompt
    ):
        game.do("Alice", "sort ball on sorter")
        _event, task = prompt_of(game, "Alice")
        game.do("Alice", line)
        events = game.events()["Alice"]
        assert events[0] == {"type": "prompt_end", "task": task, "reason": "answered"}, line
        texts = [line for e in events for line in (e.get("text") or "").split("\n")]  # include card lines
        assert said in texts and not [t for t in texts if t and t.startswith("Picked")], line
        assert game.db.tasks == [] and game.server.prompt_for(game.alice) is None, line
    assert game.db.get_value(box, "sorted") == 3  # each attempt ran up to which() once
    # 'again' also cancels the prompt and repeats the prior command, re-triggering which().
    game.do("Alice", "sort ball on sorter")
    game.events()
    assert game.do("Alice", "again") == ("suspended", ASK_TIMEOUT)
    events = game.events()["Alice"]
    assert events[0]["type"] == "prompt_end" and events[-1]["text"] == question(red, blue)
    assert len(game.db.tasks) == 1 and game.db.get_value(box, "sorted") == 5


def test_abort_and_ten_minutes_end_the_waiting_verb_and_never_return_none(game):
    box, (red, blue, rock) = sorter(game, game.alice)
    game.do("Alice", "sort ball on sorter")
    _event, task = prompt_of(game, "Alice")
    assert game.do("Alice", " @ABORT ") == ("done", None)
    assert game.events() == {"Alice": [{"type": "prompt_end", "task": task, "reason": "aborted"}]}
    assert game.db.tasks == []
    game.do("Alice", "sort ball on sorter")
    _event, task = prompt_of(game, "Alice")
    game.now += ASK_TIMEOUT - 1
    assert game.server.run_pending() == []
    game.now += 1
    [(_task, outcome)] = game.server.run_pending()
    assert outcome == ("failed", "")
    assert game.events() == {"Alice": [{"type": "prompt_end", "task": task, "reason": "timeout"}]}
    assert game.db.tasks == [] and game.db.get_value(box, "sorted") == 2


def test_another_players_line_never_answers_it(game):
    box, (red, blue, rock) = sorter(game, game.alice)
    game.do("Alice", "sort ball on sorter")
    game.events()
    assert game.do("Bob", "2") == ("failed", "I don't understand that.")
    assert game.server.prompt_for(game.alice) is not None and game.server.prompt_for(game.bob) is None
    assert game.do("Alice", "2") == ("done", None)
    assert game.heard()["Alice"][-1] == "Picked a blue ball."


def test_its_answer_is_the_lines_choice_for_the_same_words_and_again(game):
    # Answering caches the disambiguation choice for the task and for 'again'.
    box, (red, blue, rock) = sorter(game, game.alice)
    game.do("Alice", "sort ball on sorter")
    task = game.server.prompt_for(game.alice)
    assert task["frames"][0]["meta"][LINE_META] == "sort ball on sorter"
    assert task["frames"][0]["meta"][CHOSEN_META] == {}
    game.do("Alice", "2")
    assert game.server.recalled(game.alice).last == ("sort ball on sorter", {"ball": blue})
    game.events()
    assert game.do("Alice", "again") == ("done", None)
    assert game.heard()["Alice"] == ["Sorting.", "Picked a blue ball."]


def test_a_question_of_which_waits_across_a_restart(runtime, tmp_path):
    store = Store(tmp_path / "world.sqlite")
    game = Game(runtime, store)
    box, (red, blue, rock) = sorter(game, game.alice)
    game.server.persist()
    game.do("Alice", "sort ball on sorter")
    [stored] = store.all_tasks()
    assert stored["prompt"]["which"] == {"words": "ball", "things": [red, blue], "known": True}
    again = Game(runtime, store, db=store.load())
    again.server = Server.load(store, runtime, clock=lambda: again.now)
    again.db = again.server.db
    assert again.do("Alice", "blue") == ("done", None)
    assert again.heard()["Alice"][-1] == "Picked a blue ball."
    assert store.all_tasks() == []


def test_where_it_cant_wait_several_fail_with_the_question(game):
    box, (red, blue, rock) = sorter(game, game.alice)
    asked = ("failed", question(red, blue))
    # Tasks not initiated by a typed command (direct server.command, fork, schedule) cannot prompt.
    assert game.server.command(game.alice, box, "sort", kwargs={"words": "ball"}) == asked
    # Event handlers (like Bob's say triggering Alice's parrot) cannot prompt.
    parrot = game.thing(game.alice, "a parrot", "def on_say(event):\n    pass\n", "x <this>")
    hear = "def on_say(event):\n    Obj(BOX).sort(words='ball')\n".replace("BOX", str(box))
    game.db.set_verb(parrot, "on_say", code=hear)
    game.do("Alice", "drop parrot")
    game.events()
    game.do("Bob", "say hi")
    told = game.heard()
    assert told["Bob"][-1] == question(red, blue)  # fails with question text instead of suspending
    assert game.db.tasks == []
    # A verb running for someone else (Bob's hook called during Alice's task) cannot prompt.
    hook = "def on_give(thing):\n    which('ball', Obj(BOX).contents)\n".replace("BOX", str(box))
    jar = game.thing(game.bob, "a jar", hook, "y <this>")
    game.db.set_verb(jar, "on_give", perms="rx")
    call = "def poke(jar):\n    jar.on_give(this)\n"
    pole = game.thing(game.alice, "a pole", call, "poke <jar> with <this>")
    game.do("Bob", "drop jar")
    game.events()
    assert game.do("Alice", "poke jar with pole") == asked
    assert game.db.tasks == [] and pole and jar


def test_a_builders_command_asks_the_player_who_typed_it_but_by_name_alone(game):
    # Bob's command verb run directly by Alice can prompt her, but resolves answers using stored names
    # only (without accessing Alice's private shown names or pronouns).
    box, (red, blue, rock) = sorter(game, game.alice, verb_owner=game.bob)
    game.db.set_verb(box, "sort", perms="rx")
    assert game.do("Alice", "sort ball on sorter") == ("suspended", ASK_TIMEOUT)
    record = game.server.prompt_for(game.alice)
    assert record["prompt"]["which"]["known"] is False
    assert game.do("Alice", "2") == ("done", None)
    assert game.heard()["Alice"][-1] == "Picked a blue ball."


def test_a_question_of_which_carries_its_choices_on_its_event_and_again_to_a_connection(runtime, tmp_path):
    # which() prompt events include ordered choice entries for client buttons, and preserve them when
    # re-emitted on reconnect or after restart.
    store = Store(tmp_path / "world.sqlite")
    game = Game(runtime, store)
    box, (red, blue, rock) = sorter(game, game.alice)
    game.server.persist()
    game.do("Alice", "sort ball on sorter")
    event, task = prompt_of(game, "Alice")
    offered = [{"id": red, "name": "a red ball"}, {"id": blue, "name": "a blue ball"}]
    assert event["choices"] == offered
    assert game.server.prompt_event(game.alice) == event
    again = Server.load(store, runtime, clock=lambda: game.now)
    assert again.prompt_event(game.alice) == event


def test_a_questions_choices_are_named_as_its_question_names_them(game):
    # Alice's verb uses her shown display names in prompts and choices; Bob's verb falls back to stored
    # object names.
    db = game.db
    box, (red, blue, rock) = sorter(game, game.alice)
    hook = "def get_display_name():\n    return 'a shiny ball'\n"
    db.add_verb(red, "get_display_name", hook, owner=game.alice)
    db.set_value(box, "shows_contents", True)
    game.do("Alice", "drop sorter")
    game.do("Alice", "look red ball in sorter")  # caches display name 'a shiny ball' for Alice
    game.events()
    game.do("Alice", "sort ball on sorter")
    event, _task = prompt_of(game, "Alice")
    assert event["choices"] == [{"id": red, "name": "a shiny ball"}, {"id": blue, "name": "a blue ball"}]
    assert event["text"] == f'Which "ball" do you mean: a shiny ball (#{red}) or a blue ball (#{blue})?'
    game.do("Alice", "@abort")
    db.set_verb(box, "sort", owner=game.bob, perms="rx")
    game.events()
    game.do("Alice", "sort ball on sorter")
    event, _task = prompt_of(game, "Alice")
    assert event["choices"] == [{"id": red, "name": "a red ball"}, {"id": blue, "name": "a blue ball"}]
    assert event["text"] == question(red, blue)


def test_the_parsers_question_carries_its_choices_on_its_error_event(game):
    # Parser-level disambiguation on ambiguous 'look at ball' attaches choices to the error event.
    db = game.db
    room = game.sys("start_room")
    balls = []
    for name in ("a red ball", "a blue ball"):
        oid = db.create(game.sys("thing"), owner=game.alice)
        db.set_value(oid, "name", name)
        db.set_value(oid, "location", objref(room))
        db.set_value(room, "contents", [*db.get_value(room, "contents"), objref(oid)])
        balls.append(oid)
    red, blue = balls
    assert game.do("Alice", "look at ball") == ("failed", question(red, blue))
    assert game.events()["Alice"] == [
        {
            "type": "error",
            "text": question(red, blue),
            "choices": [{"id": red, "name": "a red ball"}, {"id": blue, "name": "a blue ball"}],
        }
    ]
    # Answering by choice name or number re-runs the original command with that selection.
    assert game.do("Alice", "a blue ball") == ("done", None)
    assert game.heard()["Alice"][0].startswith("a blue ball")
    game.do("Alice", "look at ball")
    game.events()
    assert game.do("Alice", f"#{red}") == ("done", None)
    assert game.heard()["Alice"][0].startswith("a red ball")
    # Ordinary failures carry no choices field.
    assert game.do("Alice", "look at zebra")[0] == "failed"
    assert game.events()["Alice"] == [{"type": "error", "text": 'I see no "zebra" here.'}]


def test_a_question_of_more_things_than_a_row_holds_has_no_choices(game):
    db = game.db
    box = game.thing(game.alice, "a sorter", SORT, "sort <words> on <this>")
    db.add_prop(box, "sorted", 0, owner=game.alice, perms="rw")
    for n in range(ENTRIES_MOST + 1):
        oid = db.create(game.sys("thing"), owner=game.alice)
        db.set_value(oid, "name", f"a ball {n}")
        db.set_value(oid, "location", objref(box))
        db.set_value(box, "contents", [*db.get_value(box, "contents"), objref(oid)])
    assert game.do("Alice", "sort ball on sorter") == ("suspended", ASK_TIMEOUT)
    event, _task = prompt_of(game, "Alice")
    assert "choices" not in event and event["text"].startswith('Which "ball" do you mean')


def test_no_verb_sets_a_questions_choices(game):
    # Plain ask(), fail(), and non-interactive which() omit choices; verbs cannot forge error/prompt
    # events via notify_event().
    quiz = "def quiz():\n    ask('Which ball? 1 or 2')\n"
    game.thing(game.alice, "a sphinx", quiz, "quiz <this>")
    game.do("Alice", "quiz sphinx")
    event, _task = prompt_of(game, "Alice")
    assert "choices" not in event
    game.do("Alice", "@abort")
    game.events()
    said = 'Which "ball" do you mean: a red ball (#1) or a blue ball (#2)?'
    veto = f"def veto():\n    fail({said!r})\n"
    game.thing(game.alice, "a stone", veto, "veto <this>")
    assert game.do("Alice", "veto stone")[0] == "failed"
    assert [e for e in game.events()["Alice"] if "choices" in e] == []
    box, (red, blue, rock) = sorter(game, game.alice)
    assert game.server.command(game.alice, box, "sort", kwargs={"words": "ball"}) == (
        "failed",
        question(red, blue),
    )
    assert [e for e in game.events().get("Alice", []) if "choices" in e] == []
    for kind in ("error", "prompt"):
        forge = (
            "def forge(who):\n"
            f"    notify_event(who, {{'type': '{kind}', 'text': 'Which?', 'task': 'x',"
            " 'choices': [{'id': 1, 'name': 'a ball'}]})\n"
        )
        forger = game.thing(WIZARD, f"a {kind} forger", forge, "forge <this>")
        outcome = game.server.command(WIZARD, forger, "forge", kwargs={"who": objref(game.alice)})
        assert outcome.kind == "error" and "which the world uses" in str(outcome.detail), kind
        assert [e for e in game.events().get("Alice", []) if "choices" in e] == [], kind


def test_a_player_already_asked_something_is_not_asked_which(game):
    box, (red, blue, rock) = sorter(game, game.alice)
    quiz = "def quiz():\n    ask('Why?')\n"
    game.thing(game.alice, "a sphinx", quiz, "quiz <this>")
    meta = {LINE_META: "sort ball on sorter", CHOSEN_META: {}}
    game.do("Alice", "quiz sphinx")
    outcome = game.server.command(game.alice, box, "sort", kwargs={"words": "ball"}, meta=meta)
    assert outcome == ("failed", "Alice is being asked something already.")


# -- match_things() and which() matching rules ------------------------------------------------------------

MATCH = "def match(words: str):\n    return [t.id for t in match_things(words, this.contents)]\n"


def test_match_things_reads_my_ordinals_pronouns_and_where_a_thing_is_among_those_it_is_given(game):
    db = game.db
    box, (red, blue, rock) = sorter(game, game.alice)
    db.add_verb(box, "match", MATCH, owner=game.alice)
    tray = db.create(game.sys("thing"), owner=game.alice)
    db.set_value(tray, "name", "a tin tray")
    db.set_value(tray, "shows_contents", True)
    pin = db.create(game.sys("thing"), owner=game.alice)
    db.set_value(pin, "name", "a silver pin")
    for what, where in ((tray, box), (pin, tray)):
        db.set_value(what, "location", objref(where))
        db.set_value(where, "contents", [*db.get_value(where, "contents"), objref(what)])

    def match(words: str, who: int = None) -> list[int]:
        outcome = game.server.command(
            game.alice if who is None else who, box, "match", kwargs={"words": words}
        )
        assert outcome.kind == "done", outcome
        return outcome.detail

    assert match("ball") == [red, blue]  # returns all matches without prompting
    assert match("the second ball") == [blue]
    assert match("2nd ball") == [blue]
    assert match("pin on tray") == [pin]  # matches inside transparent containers
    assert match("pin") == []  # does not search inside containers without preposition
    assert match(f"#{rock}") == [rock] and match("me") == [] and match("here") == []
    assert match("my ball") == []  # 'my' restricts to inventory; balls are in sorter
    db.set_value(box, "contents", [objref(red), objref(blue), objref(rock), objref(tray), objref(game.alice)])
    assert match("me") == [game.alice]
    # Pronouns ('it', 'them') resolve to the last command's target while still in the candidate list.
    game.do("Alice", "drop sorter")
    assert game.do("Alice", "take blue ball in sorter")[0] == "failed"  # opaque sorter blocks direct access
    db.set_value(box, "shows_contents", True)
    assert game.do("Alice", "look blue ball in sorter") == ("done", None)
    assert match("it") == [blue]
    assert game.do("Alice", "take blue ball in sorter") == ("done", None)
    assert match("it") == []  # now in inventory, not in sorter


def test_a_verb_running_as_someone_else_never_reads_the_players_pronouns_or_choices(game):
    db = game.db
    box, (red, blue, rock) = sorter(game, game.alice)
    db.add_verb(box, "match", MATCH, owner=game.alice)
    db.add_verb(box, "theirs", MATCH.replace("def match", "def theirs"), owner=game.bob)
    db.set_value(box, "shows_contents", True)
    game.do("Alice", "drop sorter")
    game.do("Alice", "look red ball in sorter")  # sets Alice's 'it' to red ball
    # Only Alice's own verbs can read her pronouns; Bob's and wizard verbs cannot.
    for verb, found in (("match", [red]), ("theirs", [])):
        outcome = game.server.command(game.alice, box, verb, kwargs={"words": "it"})
        assert outcome == ("done", found), verb
    # Prior disambiguation choices from the current line are private to Alice's own verbs.
    meta = {LINE_META: "x", CHOSEN_META: {"ball": blue}}
    for verb, found in (("match", [blue]), ("theirs", [red, blue])):
        outcome = game.server.command(game.alice, box, verb, kwargs={"words": "ball"}, meta=meta)
        assert outcome == ("done", found), verb


def test_no_verb_runs_as_which_reads_its_words_or_the_answer(game):
    # which() matches against cached shown display names without invoking get_display_name hooks.
    db = game.db
    box, (red, blue, rock) = sorter(game, game.alice)
    hook = "def get_display_name():\n    return 'a ' + this.colour + ' sphere'\n"
    for ball, colour in ((red, "red"), (blue, "blue")):
        db.add_prop(ball, "colour", colour, owner=game.alice, perms="rc")
        db.add_verb(ball, "get_display_name", hook, owner=game.alice)
    frames = game.server.runtime.stats["frames"]
    assert game.do("Alice", "sort ball on sorter")[0] == "suspended"
    asked = game.server.runtime.stats["frames"] - frames
    assert asked == 2  # only sort and tell ran; no get_display_name
    frames = game.server.runtime.stats["frames"]
    assert game.do("Alice", "blue") == ("done", None)
    assert game.server.runtime.stats["frames"] - frames == 2  # name_of() hook plus tell
    assert game.heard()["Alice"][-1] == "Picked a blue sphere."


# -- core and bundled command disambiguation --------------------------------------------------------------


@pytest.fixture
def core(runtime):
    from game import new_game

    core = new_game(runtime)
    core.server.presence = lambda oid: (0.0, 0.0)
    for line in ("@create a red ball", "@create a blue ball", "@create an iron key", "@create a brass key"):
        assert core.do("Alice", line) == ("done", None), line
    core.heard()
    return core


def asks(core, who: str, line: str, *things: int) -> None:
    """Assert that ``line`` typed by ``who`` prompts to disambiguate ``things``."""
    assert core.do(who, line) == ("suspended", ASK_TIMEOUT), line
    record = core.server.prompt_for(core.players[who])
    assert record["prompt"]["which"]["things"] == list(things), line
    core.heard()


def test_the_cores_commands_ask_which_and_carry_on_with_the_answer(core):
    db, alice = core.db, core.players["Alice"]
    red, blue = core.named("a red ball"), core.named("a blue ball")
    iron, brass = core.named("an iron key"), core.named("a brass key")
    # help <thing>
    asks(core, "Alice", "help ball", red, blue)
    assert core.do("Alice", "2") == ("done", None)
    assert core.heard()["Alice"][0] == "With a blue ball, you can type:"
    # @lock's key
    asks(core, "Alice", "@lock red ball with key", iron, brass)
    assert core.do("Alice", "brass") == ("done", None)
    assert db.get_value(red, "key") == objref(brass)
    # @messages and @<message> via sys.huh
    asks(core, "Alice", "@messages ball", red, blue)
    assert core.do("Alice", "1") == ("done", None)
    assert (
        core.heard()["Alice"][0]
        == f"Messages of a red ball (#{red}). Type a line with new text to change it:"
    )
    asks(core, "Alice", "@take_msg ball is You grab {thing}.", red, blue)
    assert core.do("Alice", "second") == ("done", None)
    assert db.get_value(blue, "take_msg") == "You grab {thing}."
    # @add-feature and @remove-feature
    asks(core, "Alice", "@add-feature ball", red, blue)
    assert core.do("Alice", f"#{blue}") == ("done", None)
    assert db.get_value(alice, "features") == [objref(blue)]
    # @chparent resolves parent/child names like @create from
    thing = core.sys("thing")
    asks(core, "Alice", f"@chparent ball to #{thing}", red, blue)
    assert core.do("Alice", "red") == ("done", None)
    assert core.heard()["Alice"] == [f"You make a red ball (#{red}) a child of generic thing (#{thing})."]
    # @recycle disambiguates target before asking confirmation
    asks(core, "Alice", "@recycle key", iron, brass)
    assert core.do("Alice", "iron") == ("suspended", ASK_TIMEOUT)  # confirmation prompt after disambiguation
    assert core.do("Alice", "yes") == ("done", None)
    assert not db.valid(iron)


def test_whisper_and_join_ask_which_of_the_people_named(core):
    db = core.db
    bobby = core.join("Bobby")
    bob = core.players["Bob"]
    core.server.online = lambda: [core.players["Alice"], bob, bobby]
    # whisper <person> disambiguates via the parser's person slot.
    question = f'Which "bo" do you mean: Bob (#{bob}) or Bobby (#{bobby})?'
    assert core.do("Alice", "whisper hi to bo") == ("failed", question)
    assert core.do("Alice", "Bobby") == ("done", None)
    assert core.heard()["Bobby"] == ["Alice whispers to you: hi"]
    assert core.do("Bobby", "@dig north to The Nook") == ("done", None)
    assert core.do("Bobby", "north") == ("done", None)
    asks(core, "Alice", "@join bo", bob, bobby)  # prefix match across online players
    assert core.do("Alice", "2") == ("done", None)
    assert core.where(core.players["Alice"]) == core.named("The Nook")
    assert core.do("Alice", "@join zed")[0] == "failed"
    assert db.valid(bob)


def test_a_containers_take_from_asks_which_of_what_it_holds(core):
    # Open opaque container still disambiguates items via 'take ... from'.
    db = core.db
    for line in ("@create container called a crate", "@create a gold coin", "@create a silver coin"):
        assert core.do("Alice", line) == ("done", None), line
    for line in ("open crate", "put gold coin in crate", "put silver coin in crate", "drop crate"):
        assert core.do("Alice", line) == ("done", None), line
    crate, gold, silver = core.named("a crate"), core.named("a gold coin"), core.named("a silver coin")
    db.set_value(crate, "shows_contents", False)
    core.heard()
    asks(core, "Bob", "take coin from crate", gold, silver)
    assert core.do("Bob", "silver") == ("done", None)
    assert core.heard()["Bob"] == ["You take a silver coin from a crate."]
    assert core.where(silver) == core.players["Bob"]
