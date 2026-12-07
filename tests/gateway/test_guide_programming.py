"""Runnable examples and claims in the programming guide."""

from __future__ import annotations

import re
import textwrap
from unittest.mock import ANY

import pytest
from guide_helpers import (
    GUIDES,
    all_examples,
    card_of,
    console_lines,
    examples,
    fenced_blocks,
    guide_text,
    guide_world,
    listed_modules,
    play,
    recipe,
    section,
    transcript,
)

from moot.core import build_world, make_player
from moot.core.world import core_package
from moot.runtime import Runtime, objref
from moot.runtime.engine import (
    DEFAULT_LIMITS,
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_PARKED_BYTES,
    DEFAULT_TASK_BUDGET_SECS,
)
from moot.world import DB, Server, editing
from moot.world.server import Quotas, Sizes


def test_the_programming_guides_examples_run_as_it_says(runtime: Runtime):
    verbs = examples()
    assert {"rub", "wave", "on_say", "entered", "before_move", "brew", "chime", "riddle"} <= set(verbs)
    assert {"get_display_name", "get_take_msg", "get_display_description"} <= set(verbs)
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    server = Server(db, runtime)
    server.set_default_quota(10)
    for line in ("@create a brass lamp", "drop lamp", "@create a green parrot", "drop parrot"):
        assert server.run_command(alice, line) == ("done", None)
    lamp, parrot = (
        next(o for o in db.objects if db.get_value(o, "name") == n)
        for n in ("a brass lamp", "a green parrot")
    )
    db.add_verb(lamp, "rub", verbs["rub"], owner=alice, perms="rx", commands=["rub <this>"])
    db.add_verb(parrot, "on_say", verbs["on_say"], owner=alice, perms="rx")
    server.drain()
    assert server.run_command(bob, "rub lamp") == ("done", None)
    assert server.drain() == [
        (bob, "The lamp glows warmly in your hands."),
        (alice, "Bob rubs a brass lamp."),
    ]
    assert server.run_command(bob, "say Polly wants a cracker") == ("done", None)
    heard = server.drain()
    assert (alice, "The parrot squawks: CRACKER!") in heard and (bob, "The parrot squawks: CRACKER!") in heard
    # Verify dynamic lamp name and take message when lit vs unlit.
    db.add_prop(lamp, "lit", True, owner=alice, perms="rc")
    db.add_verb(lamp, "get_display_name", verbs["get_display_name"], owner=alice, perms="rx")
    db.add_verb(lamp, "get_take_msg", verbs["get_take_msg"], owner=alice, perms="rx")
    assert server.run_command(bob, "take brass lamp") == ("done", None)
    assert server.drain() == [
        (bob, "You take a lit lamp. Its light swings across the walls."),
        (alice, "Bob takes a lit lamp."),
    ]
    db.set_value(lamp, "lit", False)
    for line in ("drop lamp", "take lamp", "drop lamp"):
        assert server.run_command(bob, line) == ("done", None)
    told = [text for who, text in server.drain() if who == bob]
    assert told[1] in ("You take a brass lamp.", "You pick up a brass lamp, which is cold.")
    # Verify dynamic lamp description hook reports lit state.
    db.add_verb(lamp, "get_display_description", verbs["get_display_description"], owner=alice, perms="rx")
    db.set_value(lamp, "description", "A brass lamp, much rubbed.")
    assert server.run_command(bob, "look at lamp") == ("done", None)
    assert server.drain() == [(bob, "a brass lamp"), (bob, "A brass lamp, much rubbed. It is cold.")]
    # Verify vault before_move example requires a golden key while preserving default room checks.
    assert server.run_command(alice, "@dig north to The Vault") == ("done", None)
    vault = next(o for o in db.objects if db.get_value(o, "name") == "The Vault")
    source = verbs["before_move"]
    db.add_verb(vault, "before_move", source, owner=alice, perms="rx")
    db.add_verb(vault, "entered", verbs["entered"], owner=alice, perms="rx")
    server.drain()
    assert server.run_command(bob, "north") == ("failed", "The vault door will not open for you.")
    assert server.run_command(alice, "@create a golden key") == ("done", None)
    assert server.run_command(alice, "give key to bob") == ("done", None)
    server.drain()
    assert server.run_command(bob, "north") == ("done", None)
    assert (bob, "Bees hum among the roses.") in server.drain()
    # Verify brew sleep suspension and chime scheduled task examples.
    db.add_verb(lamp, "brew", verbs["brew"], owner=alice, perms="rx", commands=["brew <this>"])
    db.add_verb(lamp, "chime", verbs["chime"], owner=alice, perms="rx")
    assert server.run_command(alice, "brew lamp") == ("suspended", 60)
    assert server.command(alice, lamp, "chime") == ("done", None)
    assert (alice, "a brass lamp chimes.") in server.drain()
    # Verify riddle ask() example accepts the next line and returns None on @abort.
    db.add_verb(lamp, "riddle", verbs["riddle"], owner=alice, perms="rx", commands=["riddle <this>"])
    assert server.run_command(alice, "riddle lamp") == ("suspended", 600)
    assert server.drain() == [(alice, "What walks on four legs at dawn, two at noon, and three at dusk?")]
    assert server.run_command(alice, "A man") == ("done", None)
    assert server.drain() == [(alice, "The sphinx steps aside.")]
    server.run_command(alice, "riddle lamp")
    assert server.run_command(alice, "@abort") == ("done", None)
    assert server.drain()[-1] == (alice, "The sphinx yawns.")
    # Verify inline ; console evaluation examples.
    assert server.run_command(alice, ";here.name") == ("done", "'The First Room'")
    assert server.run_command(alice, ";me.location == here") == ("done", "True")
    # Programming index introduces console evaluation with an example.
    intro = " ".join((GUIDES / "programming" / "index.md").read_text().split())
    assert "starts with `;` runs the rest as code" in intro and "`;1 + 1` shows `=> 2`" in intro
    assert server.run_command(alice, ";1 + 1") == ("done", "2")


def test_an_on_say_of_your_own_hears_what_is_said_and_a_rooms_before_say_stops_it_as_the_guide_says(
    runtime: Runtime,
):
    # Verify player on_say and room before_say veto examples: fail('') suppresses output, skips on_say,
    # and preserves DB writes made before failing.
    [overhear] = [block for name, block in all_examples() if name == "on_say" and "near me" in block]
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    room = db.get_value(0, "start_room")["__obj__"]
    db.add_prop(bob, "overheard", [], owner=bob, perms="c")
    db.add_verb(bob, "on_say", overhear, owner=bob, perms="rx")
    server = Server(db, runtime)
    assert server.run_command(alice, "say the word is ashlar") == ("done", None)
    assert db.get_value(bob, "overheard") == ["the word is ashlar"]
    wizard = db.owner(room)
    db.add_prop(room, "asked", 0, owner=wizard, perms="r")
    hush = "def before_say(event):\n    this.asked = this.asked + 1\n    fail('')\n"
    db.add_verb(room, "before_say", hush, owner=wizard, perms="rx")
    server.drain_events()
    assert server.run_command(alice, "say again") == ("failed", "")
    told = server.drain()
    assert (alice, 'You say, "again"') in told and (
        bob,
        'Alice says, "again"',
    ) in told  # text output only
    assert all(text for _, text in told)  # fail('') emitted no blank line
    assert db.get_value(bob, "overheard") == ["the word is ashlar"]  # veto blocked Bob's on_say
    assert db.get_value(room, "asked") == 1  # DB mutation before fail() persisted


def test_each_module_the_programming_guide_lists_imports_in_a_verb_and_each_it_says_is_missing_does_not(
    runtime: Runtime,
):
    # Verify documented stdlib modules import and type-check cleanly in Monty, and documented unavailable
    # modules raise ModuleNotFoundError and trigger type diagnostics.
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    server = Server(db, runtime)
    said = section("programming", "Python's modules")
    working = listed_modules(said, "These modules work in a verb: ")
    missing = listed_modules(said, "These common ones are missing: ")
    assert {"random", "time", "datetime", "re", "math", "json", "decimal", "statistics"} <= set(
        working
    ) and len(working) >= 20
    assert {"string", "textwrap", "operator", "heapq", "uuid"} <= set(missing)
    for name in working:
        source = f"import {name}\n\ndef probe():\n    return type({name}).__name__\n"
        assert server.check_verb(alice, "probe", source) == [], name
        db.add_verb(alice, "probe", source, owner=alice, perms="rx")
        assert server.command(alice, alice, "probe") == ("done", "module"), name
        db.remove_verb(alice, "probe")
    for name in missing:
        source = f"def probe():\n    import {name}\n"
        [marked] = server.check_verb(alice, "probe", source)
        assert marked["code"] == "import-not-found", name
        db.add_verb(alice, "probe", source, owner=alice, perms="rx")
        kind, report = server.command(alice, alice, "probe")
        assert kind == "error" and report.split("\n")[-1].startswith("ModuleNotFoundError"), (name, report)
        db.remove_verb(alice, "probe")
    # Guide documents sandbox restrictions and directs builders to sleep().
    for words in (
        "`open()`, `os.listdir()`, `pathlib`'s reads and `os.environ` are refused",
        "So is `time.sleep()`, which would hold the world. Use `suspend(seconds)` instead",
        "An import goes at the top of the verb's source, before its `def`",
        "Each time a verb runs, it starts from a fresh seed.",
    ):
        assert words in said, words
    objects = " ".join((GUIDES / "programming" / "objects.md").read_text().split())
    path = "/guide/programming/first-steps#python-s-modules"
    modules = f"[Python's modules]({path})"
    assert f"Python's own modules, which a verb imports, as {modules} explains." in objects
    assert "## Python's modules\n" in (GUIDES / "programming" / "first-steps.md").read_text()
    # LambdaMOO reference links random() and ctime() to the Python modules guide.
    rows = {
        line.split(" | ")[0]: line
        for line in (GUIDES / "lambdamoo" / "index.md").read_text().splitlines()
        if line.startswith("| ")
    }
    for row in (
        "| `random(n)`, `random()`",
        "| `time()`, `ctime()`",
        "| `match()`, `rmatch()`, `substitute()`",
    ):
        assert f"See Python's modules in [Programming]({path})." in rows[row], row


def test_the_programming_guides_limits_are_the_ones_the_world_holds_a_task_to():
    # Verify every documented runtime/size/quota limit and timeout message matches code constants.
    limits, sizes, quotas = section("reference", "Limits"), Sizes(), Quotas()
    for said in (
        f"at most {DEFAULT_LIMITS['max_turn_duration_secs']:g} seconds between calls into the world",
        "turn time limit exceeded",
        f"at most {DEFAULT_TASK_BUDGET_SECS:g} seconds in all between waits",
        f"task time budget of {DEFAULT_TASK_BUDGET_SECS:g}s exceeded",  # matches runtime budget error
        f"at most {DEFAULT_LIMITS['max_memory'] >> 20} MiB of memory",
        "memory limit exceeded",
        f"hold at most {DEFAULT_MAX_PARKED_BYTES >> 20} MiB between them",
        f"at most {DEFAULT_MAX_DEPTH} deep",
        f"at most {sizes.max_value:,} characters of JSON",
        f"an event's data {sizes.max_event:,}",
        f"`notify()` sends at most {sizes.max_notify:,} characters at once",
        f"A line you type is at most {sizes.max_line:,} characters, and so is a line of code at the console.",
        f"{quotas.max_tasks} tasks waiting",
        f"{quotas.max_schedules} schedules unless your quota says otherwise",
        f"at least {quotas.min_interval_secs:g} seconds apart",
    ):
        assert said in limits, said
    # Verify documented tell() line and block truncation limits match core constants.
    found = re.search(
        r"`tell` cuts a line longer than ([\d,]+) characters, and what it tells at once past ([\d,]+)\.",
        limits,
    )
    line, block = (int(n.replace(",", "")) for n in found.groups())
    [tell] = [
        v
        for e in core_package()["objects"]
        if e["sys"] == "player"
        for v in e["verbs"]
        if v["name"] == "tell"
    ]
    assert f"line[:{line}] + ' [cut]'" in tell["code"] and f"block[:{block}] + ' [cut]'" in tell["code"]


def test_a_verb_names_an_object_by_its_number_as_the_programming_guide_says(runtime: Runtime):
    text = guide_text("programming")
    [line] = [b.strip() for b in re.findall(r"```python\n(.*?)```", text, re.S) if "Obj(14)" in b]
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    server = Server(db, runtime)
    server.set_default_quota(10)
    for name in ("a rock", "a stick", "a tin box"):
        assert server.run_command(alice, f"@create {name}") == ("done", None)
    found = next(o for o in db.objects if db.get_value(o, "name") == "a tin box")
    verb = f"def find():\n    {line.replace('14', str(found))}\n    return box\n"
    assert server.check_verb(alice, "find", verb) == []  # type-checks cleanly on save
    db.add_verb(alice, "find", verb, owner=alice, perms="rx")
    assert server.command(alice, alice, "find") == ("done", {"__obj__": found})
    db.set_verb_code(alice, "find", verb.replace(str(found), "999"), author=alice)
    assert server.command(alice, alice, "find") == ("done", None)  # nonexistent #999 handled safely


def test_a_name_that_hides_a_builtin_is_marked_as_the_programming_guide_says(runtime: Runtime):
    # Verify shadowed-builtin diagnostic example: parameter 'owner' triggers the documented warning, while
    # renaming it to 'who' checks cleanly and runs.
    text = guide_text("programming")
    [block] = [b for b in re.findall(r"```python\n(.*?)```", text, re.S) if "def appraise(" in b]
    quoted = " ".join(re.search(r"says why: \*(The\s+parameter\s+owner.*?)\*", text, re.S)[1].split())
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    server = Server(db, runtime)
    [marked] = server.check_verb(alice, "appraise", block)
    assert (marked["line"], marked["severity"]) == (3, "error")
    assert marked["message"].endswith(f". {quoted}") and marked["message"] != quoted
    renamed = block.replace("thing, owner)", "thing, who)").replace("== owner", "== who")
    assert server.check_verb(alice, "appraise", renamed) == []
    db.add_verb(alice, "appraise", renamed, owner=alice, perms="rx")
    server.drain()
    assert server.command(alice, alice, "appraise", [objref(alice), objref(alice)]) == ("done", None)
    assert server.drain() == [(alice, "It is theirs.")]


def test_a_value_read_into_a_variable_is_a_copy_as_the_programming_guide_says(runtime: Runtime):
    # Verify mutable-property writeback example: mutating a local copy does not persist, direct mutation does.
    text = guide_text("programming")
    [block] = [b for b in re.findall(r"```python\n(.*?)```", text, re.S) if 'saved.remove("temp")' in b]
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    server = Server(db, runtime)
    server.set_default_quota(10)
    assert server.run_command(alice, "@create a tin box") == ("done", None)
    box = next(o for o in db.objects if db.get_value(o, "name") == "a tin box")
    db.add_prop(box, "items", [], owner=alice, perms="rc")
    verb = "def tidy():\n" + textwrap.indent(block, "    ")
    db.add_verb(box, "tidy", verb, owner=alice, perms="rx")
    assert server.command(alice, box, "tidy") == ("failed", "refused")
    assert db.get_value(box, "items") == ["temp"]  # mutating local copy did not persist
    db.set_value(box, "items", [])
    fixed = verb.replace('saved.remove("temp")', 'this.items.remove("temp")')
    db.set_verb_code(box, "tidy", fixed, author=alice)
    assert server.command(alice, box, "tidy") == ("failed", "refused")
    assert db.get_value(box, "items") == []


@pytest.mark.parametrize("guide", ["programming", "building"])
def test_the_guides_add_exit_lets_each_player_dig_one_door_from_a_hall(runtime: Runtime, guide: str):
    # Verify shared-building hall example overriding add_exit.
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    server = Server(db, runtime)
    server.set_default_quota(10)
    assert server.run_command(alice, "@dig north to The Hall") == ("done", None)
    hall = next(o for o in db.objects if db.get_value(o, "name") == "The Hall")
    db.add_verb(hall, "add_exit", examples(guide)["add_exit"], owner=alice, perms="rx")
    for who in (alice, bob):
        assert server.run_command(who, "north") == ("done", None)
    assert server.run_command(bob, "@dig east to Bob's Home") == ("done", None)
    assert server.run_command(bob, "@dig west to Bob's Shed") == (
        "failed",
        "This hall already has a door of yours. It takes one each.",
    )
    assert server.run_command(alice, "@dig west to The Library") == ("done", None)  # owner can dig freely
    assert [db.owner(ref["__obj__"]) for ref in db.get_value(hall, "exits")] == [alice, bob, alice]
    # Verify room get_display_description example listing attached exits.
    hall_description = recipe("programming", "get_display_description", "Doors lead")
    db.add_verb(hall, "get_display_description", hall_description, owner=alice, perms="rx")
    db.set_value(hall, "description", "A long hall.")
    server.drain()
    assert server.run_command(bob, "look") == ("done", None)
    assert [text for _, text in server.drain()][1] == "A long hall. Doors lead south, east and west."
    db.set_value(next(ref["__obj__"] for ref in db.get_value(hall, "exits")), "obvious", False)
    assert server.run_command(bob, "look") == ("done", None)
    assert [text for _, text in server.drain()][1] == "A long hall. Doors lead east and west."


def test_the_programming_guides_trapdoor_is_no_part_of_a_look_and_its_look_self_adds_a_line_after_the_card(
    runtime: Runtime,
):
    # Verify non-obvious trapdoor stays hidden from room look/card while remaining inspectable, and custom
    # look_self appends a line after the room card.
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    server = Server(db, runtime)
    server.set_default_quota(10)
    for line in ("@dig north to The Study", "north"):
        assert server.run_command(alice, line) == ("done", None), line
    steps = transcript("programming", "@create a trapdoor")
    looks = [typed for typed, _shown in steps].index("look")
    play(server, alice, steps[:looks])
    study = next(o for o in db.objects if db.get_value(o, "name") == "The Study")
    trapdoor, rug = (
        next(o for o in db.objects if db.get_value(o, "name") == n) for n in ("a trapdoor", "a rug")
    )
    editing.write_prop(db, alice, trapdoor, "obvious", False)  # uncheck obvious via editor
    play(server, alice, steps[looks:])
    assert db.get_value(trapdoor, "location") == {"__obj__": study}  # remains in room contents
    shows = section("programming", "What an object shows")
    assert "`look trapdoor`, `open trapdoor` and `take trapdoor` still find it" in shows
    verbs = examples()
    db.add_verb(study, "look_self", verbs["look_self"], owner=alice, perms="rx")
    server.drain()
    assert server.run_command(bob, "north") == ("done", None)
    events = [e for who, e in server.drain_events() if who == bob]
    card = card_of(events)
    assert card["lines"] == ["The Study", "A room like any other.", "You see a rug here.", "Alice is here."]
    assert card["things"] == [{"id": rug, "name": "a rug"}]  # trapdoor omitted from card
    # Custom room look_self output carries via attribution to Alice.
    via = [{"id": alice, "name": "Alice"}]
    assert events[-1] == {
        "type": "text",
        "text": "A cold draught blows from the north.",
        "run": ANY,
        "via": via,
    }
    # Extra look_self line shares the same run ID as the room card.
    assert len({e["run"] for e in events if e["type"] == "text"}) == 1
    assert server.run_command(bob, "look") == ("done", None)
    assert [text for _, text in server.drain()][-2:] == [
        "Alice is here.",
        "A cold draught blows from the north.",
    ]


def test_the_programming_guides_kit_keeps_each_players_state_and_anyones_monster_changes_it(runtime: Runtime):
    # Adventurer's kit example: Carol adds her copy as a feature, Bob's goblin damages her via Alice-owned
    # take_damage, and read-only ('r') health blocks direct tampering by both Carol and Bob.
    db = DB()
    build_world(db)
    alice, bob, carol = (make_player(db, name) for name in ("Alice", "Bob", "Carol"))
    server = Server(db, runtime)
    server.set_default_quota(10)
    for line in console_lines("programming", "@create a generic adventurer's kit"):
        assert server.run_command(alice, line) == ("done", None), line
    kit = next(o for o in db.objects if db.get_value(o, "name") == "a generic adventurer's kit")
    verbs = examples()
    db.set_verb_code(kit, "stats", verbs["stats"], author=alice)
    assert server.run_command(alice, "@verb kit.take_damage") == ("done", None)
    db.set_verb_code(kit, "take_damage", verbs["take_damage"], author=alice)
    assert server.run_command(alice, "drop kit") == ("done", None)
    for line in (f"@create from #{kit} called my kit", "@add-feature my kit", "stats"):
        assert server.run_command(carol, line) == ("done", None), line
    assert server.drain()[-1] == (carol, "Health 20, strength 12.")
    mine = next(o for o in db.objects if db.get_value(o, "name") == "my kit")
    assert server.run_command(bob, "@create a goblin") == ("done", None)
    assert server.run_command(bob, "drop goblin") == ("done", None)
    goblin = next(o for o in db.objects if db.get_value(o, "name") == "a goblin")
    db.add_verb(goblin, "fight_back", verbs["fight_back"], owner=bob)
    server.drain()
    assert server.command(bob, goblin, "fight_back") == ("done", None)
    left = db.get_value(mine, "health")
    assert 16 <= left < 20 and db.objects[mine]["props"]["health"]["owner"] == alice
    assert server.drain() == [(carol, f"a goblin hits you. Your health is {left}.")]
    for who in (carol, bob):
        kind, text = server.run_command(who, f";Obj({mine}).health = 99")
        assert kind == "error" and text.endswith(f"PermissionError: #{mine}.health is not writable by #{who}")
    assert db.get_value(mine, "health") == left


def test_the_programming_guides_wanderer_walks_on_its_owners_schedule_and_the_console_runs_it_by_obj(
    runtime: Runtime,
):
    # Wanderer example: Bob schedules inherited wander on his child object, moves it back via console Obj(N),
    # and confirms locked rooms block it.
    said = section("programming", "Trying code at the console")
    assert "`;#115.wander()` is all comment, so it does nothing." in said and ";Obj(115).wander()" in said
    assert "Open the verb from the goblin's view in the Objects pane." in section("programming", "Time")
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    server = Server(db, runtime)
    server.set_default_quota(10)
    for line in ("@dig north to The Garden", "@create a generic wanderer", "@fertile wanderer"):
        assert server.run_command(alice, line) == ("done", None), line
    proto = next(o for o in db.objects if db.get_value(o, "name") == "a generic wanderer")
    assert server.save_verb(alice, proto, "wander", examples()["wander"]) == []  # type-checks cleanly
    for line in (f"@create from #{proto} called a minstrel", "drop minstrel"):
        assert server.run_command(bob, line) == ("done", None), line
    minstrel = next(o for o in db.objects if db.get_value(o, "name") == "a minstrel")
    garden = next(o for o in db.objects if db.get_value(o, "name") == "The Garden")
    start = db.get_value(minstrel, "location")["__obj__"]
    [(_task, outcome)] = server.run_schedules(server.schedule(bob, minstrel, "wander", every=60))
    assert outcome == ("done", None) and db.get_value(minstrel, "location") == objref(garden)
    assert server.run_command(bob, f";Obj({minstrel}).wander()") == ("done", "None")  # walks back south
    assert db.get_value(minstrel, "location") == objref(start)
    told = f"#{minstrel} starts a comment in Python, so the line did nothing. Write Obj({minstrel}) instead."
    assert server.run_command(bob, f";#{minstrel}.wander()") == ("failed", told)
    db.set_value(garden, "locked", True)
    assert server.run_command(bob, f";Obj({minstrel}).wander()") == ("failed", "The Garden is locked.")
    assert db.get_value(minstrel, "location") == objref(start)


def test_the_building_guides_locked_door_locks_only_that_way_in_and_the_room_locks_itself(runtime: Runtime):
    # Verify locked-door gallery recipe: door blocks exit traversal only until the room itself is also locked.
    gallery = section("building", "The gallery")
    for said in ("A locked door locks only that way in.", "`@lock here with brass key`"):
        assert said in gallery, said
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    server = Server(db, runtime)
    server.set_default_quota(10)
    assert server.run_command(alice, "@create a brass key") == ("done", None)
    key = next(o for o in db.objects if db.get_value(o, "name") == "a brass key")
    door = db.get_value(0, "locked_door")["__obj__"]
    server.make_object(alice, door, "an oak door", {"key": f"#{key}"}, "inventory")
    for line in console_lines("building", "@dig north through oak door to The Vault"):
        assert server.run_command(alice, line) == ("done", None), line
    start = db.get_value(alice, "location")["__obj__"]
    vault = next(o for o in db.objects if db.get_value(o, "name") == "The Vault")
    assert server.run_command(bob, "north")[0] == "failed"
    for line in (f"@go #{vault}", f"@go #{start}"):
        assert server.run_command(bob, line) == ("done", None), line
    for line in ("north", "@lock here with brass key"):
        assert server.run_command(alice, line) == ("done", None), line
    for line in (f"@go #{vault}", "@join Alice"):
        assert server.run_command(bob, line) == ("failed", "The Vault is locked."), line
    assert db.get_value(bob, "location")["__obj__"] == start


def test_the_playing_guide_names_the_commands_that_keep_someone_out_of_a_room_of_yours(runtime: Runtime):
    # Verify playing guide documents room @lock, @allow, @disallow, and @eject beside @gag.
    unkind = section("playing", "When someone is unkind")
    for typed in (
        "@lock here",
        "@allow Carol here",
        "@disallow Carol here",
        "@unlock here",
        "@eject Bob",
        "@gag Bob",
    ):
        assert f"`{typed}`" in unkind, typed
    db = DB()
    build_world(db)
    alice, bob, carol = (make_player(db, name) for name in ("Alice", "Bob", "Carol"))
    server = Server(db, runtime)
    server.set_default_quota(10)
    for line in ("@dig north to My Den", "north", "@sethome", "@lock here"):
        assert server.run_command(alice, line) == ("done", None), line
    den = db.get_value(alice, "location")
    for who, line in ((bob, "north"), (bob, "@join Alice"), (carol, "@join Alice")):
        assert server.run_command(who, line)[0] == "failed", line  # walking, @go, and @join all fail
    assert server.run_command(alice, "@allow Carol here") == ("done", None)
    assert server.run_command(carol, "@join Alice") == ("done", None)
    assert server.run_command(alice, "@disallow Carol here") == ("done", None)
    assert db.get_value(carol, "location") == den  # locking does not auto-eject visitors
    # @eject sends Carol to the start room (no home set) and the room lock prevents re-entry.
    assert server.run_command(alice, "@eject Carol") == ("done", None)
    assert db.get_value(carol, "location") == db.get_value(bob, "location")
    assert server.run_command(carol, "@join Alice")[0] == "failed"
    assert server.run_command(alice, "@unlock here") == ("done", None)
    assert server.run_command(bob, "north") == ("done", None)


def test_the_guides_eject_of_a_thing_sends_it_back_into_its_owners_hands(runtime: Runtime):
    # Verify ejecting another player's item returns it to their inventory and matches guide transcripts.
    assert "`@eject a notice from lark`" in section("playing", "When someone is unkind")
    told = "Vex ejects a notice from lark from The Parlour. You have it now."
    assert [told] in fenced_blocks("playing")
    db = DB()
    build_world(db)
    alice, bob = make_player(db, "Alice"), make_player(db, "Bob")
    server = Server(db, runtime)
    server.set_default_quota(10)
    server.presence = lambda oid: (0.0, 0.0)  # mark all players online
    for who, line in ((alice, "@dig north to The Garden"), (alice, "north"), (bob, "north")):
        assert server.run_command(who, line) == ("done", None), line
    for line in ("@create a notice from lark", "drop notice", "south"):
        assert server.run_command(bob, line) == ("done", None), line
    notice = next(o for o in db.objects if db.get_value(o, "name") == "a notice from lark")
    server.drain()
    play(server, alice, transcript("building", "@eject a notice from lark"))
    assert db.get_value(notice, "location") == objref(bob)
    assert server.run_command(bob, "north") == ("done", None)
    assert server.run_command(bob, "drop notice") == ("done", None)
    server.drain()
    assert server.run_command(alice, "@eject notice") == ("done", None)
    garden = db.get_value(alice, "location")["__obj__"]
    assert (bob, told.replace("Vex", "Alice").replace("The Parlour", db.name(garden))) in server.drain()


def test_the_programming_guides_purse_pays_its_owners_verbs_alone_and_checks_what_it_is_given(
    runtime: Runtime,
):
    # Helper-verb security example: pay() validates caller and amount, and removing 'x' restricts calls to
    # Alice's own verbs.
    helpers = section("programming", "Protecting helper verbs")
    assert (
        "`set_verb_perms(this, 'name', 'r')`" in helpers and "only a wizard's `set_player()` can" in helpers
    )
    db, server, players = guide_world(runtime)
    alice, bob = players["Alice"], players["Bob"]
    assert server.run_command(alice, "@create a leather purse") == ("done", None)
    purse = next(o for o in db.objects if db.get_value(o, "name") == "a leather purse")
    db.add_prop(purse, "coins", 10, owner=alice, perms="r")
    db.add_verb(purse, "pay", recipe("programming", "pay", "caller_perms()"), owner=alice, perms="rx")
    assert server.run_command(alice, f";Obj({purse}).pay(3)") == ("done", "3")
    assert db.get_value(purse, "coins") == 7
    kind, detail = server.run_command(bob, f";Obj({purse}).pay(3)")
    assert kind == "error" and detail.endswith("PermissionError: Only the purse's owner can pay from it.")
    for amount in ("0", "8", "'all'"):
        kind, detail = server.run_command(alice, f";Obj({purse}).pay({amount})")
        assert kind == "error" and detail.endswith("ValueError: The purse can't pay that."), amount
    assert db.get_value(purse, "coins") == 7
    # Removing 'x' blocks Bob's verb from calling pay() while Alice's own verbs still can.
    assert server.run_command(alice, f";set_verb_perms(Obj({purse}), 'pay', 'r')")[0] == "done"
    kind, detail = server.run_command(bob, f";Obj({purse}).pay(1)")
    assert kind == "error" and "PermissionError" in detail and "pay" in detail
    assert server.run_command(alice, f";Obj({purse}).pay(1)") == ("done", "1")
