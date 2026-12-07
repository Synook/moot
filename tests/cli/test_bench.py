"""Tests for ``python -m moot bench``: measurements, environment metadata, and failure checks."""

import datetime
import importlib.metadata
import json
import os
import platform
import re
import subprocess
from pathlib import Path

import pytest

from moot import __main__ as cli
from moot import bench
from moot.core import build_world
from moot.core.world import CORE_LINE, CORE_VERSION

TINY = bench.Settings(repeats=2, call_repeats=1, warmup=1, calls=5, look_sizes=(0, 3), players=3, listeners=2)
MEASURED = [
    "verb_call",
    "look_0",
    "look_3",
    "look_3_get_name",
    "say",
    "take",
    "drop",
    "text_tell",
    "tagged_tell",
]


@pytest.fixture
def on_pools(monkeypatch, pool, check_pool):
    """Run ``bench.run`` on the session's shared worker pools instead of spawning new ones."""
    run = bench.run
    monkeypatch.setattr(bench, "run", lambda settings: run(settings, pool=pool, check_pool=check_pool))


def test_the_bench_takes_every_measurement_and_each_is_a_time(pool, check_pool):
    results = bench.run(TINY, pool=pool, check_pool=check_pool)

    assert list(results["results"]) == MEASURED
    for name, measured in results["results"].items():
        assert 0 < measured["min_ms"] <= measured["median_ms"], name
        assert measured["runs"] == (TINY.call_repeats if name == "verb_call" else TINY.repeats), name
        assert measured["frames"] > 0, name
    frames = {name: measured["frames"] for name, measured in results["results"].items()}
    assert frames["verb_call"] == TINY.calls + 1  # Loop frame plus one frame per call.
    assert frames["look_3_get_name"] >= frames["look_3"] + 3  # One get_display_name frame per thing.
    assert frames["text_tell"] == frames["tagged_tell"] == 2  # Benchmark verb plus player.tell.
    assert results["core_version"] == {"line": CORE_LINE, "version": CORE_VERSION}

    lines = bench.report(results)
    assert lines[0].startswith("Moot bench at ") and f"core {CORE_VERSION}," in lines[0]
    assert [line.split()[0] for line in lines[2:]] == MEASURED
    assert all(" ms median " in line and " ms min " in line for line in lines[2:])


def test_bench_with_json_writes_the_results_and_where_they_were_taken(tmp_path, capsys, on_pools):
    path = tmp_path / "bench.json"
    flags = "--repeats 1 --call-repeats 1 --warmup 0 --calls 3 --look-sizes 2 --players 2 --listeners 1"
    assert cli.main(["bench", *flags.split(), "--json", str(path)]) == 0

    data = json.loads(path.read_text(encoding="utf-8"))
    assert list(data) == ["commit", "python", "monty", "cpus", "date", "core_version", "settings", "results"]
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=Path(bench.__file__).parent
    )
    assert data["commit"] == (head.stdout.strip() if head.returncode == 0 else "unknown")
    assert data["python"] == platform.python_version() and data["cpus"] == os.cpu_count()
    assert data["monty"] == importlib.metadata.version("pydantic-monty")
    taken = datetime.datetime.fromisoformat(data["date"])
    assert abs(datetime.datetime.now(datetime.UTC) - taken) < datetime.timedelta(minutes=5)
    assert data["settings"] == {
        "repeats": 1,
        "call_repeats": 1,
        "warmup": 0,
        "calls": 3,
        "look_sizes": [2],
        "players": 2,
        "listeners": 1,
    }
    assert list(data["results"]) == [
        "verb_call",
        "look_2",
        "look_2_get_name",
        "say",
        "take",
        "drop",
        "text_tell",
        "tagged_tell",
    ]
    for measured in data["results"].values():
        assert list(measured) == ["median_ms", "min_ms", "runs", "frames"]
        assert measured["median_ms"] > 0 and measured["runs"] == 1

    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Moot bench at ") and out[-1] == f"Wrote the results to {path}."
    assert [line.split()[0] for line in out[2:-1]] == list(data["results"])


def test_the_commit_is_unknown_without_git(monkeypatch):
    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", no_git)
    assert bench.environment()["commit"] == "unknown"


def test_a_command_that_fails_stops_the_bench(monkeypatch, pool, check_pool):
    # Veto moving any sys.thing child so "take" fails and the benchmark aborts instead of timing failure.
    def stuck(db):
        build_world(db)
        thing = db.get_value(0, "thing")["__obj__"]
        source = "def before_move(event):\n    if this == event.subject:\n"
        source += "        fail('It is stuck to the floor.')\n"
        with db.writing_core():  # Unlock core to install test hook.
            db.add_verb(thing, "before_move", source, owner=db.owner(0))

    monkeypatch.setattr(bench, "build_world", stuck)
    with pytest.raises(bench.BenchError, match=re.escape("take: 'take widget' ended failed: It is stuck")):
        bench.run(TINY, pool=pool, check_pool=check_pool)


@pytest.mark.parametrize("step, verb", [("text_tell", "TEXT_TELL"), ("tagged_tell", "TAGGED_TELL")])
def test_a_line_told_wrong_stops_the_bench(monkeypatch, pool, check_pool, step, verb):
    # Both tell variants must produce the exact same line so their timings remain comparable.
    wrong = getattr(bench, verb).replace("You take ", "You drop ")
    monkeypatch.setattr(bench, verb, wrong)
    told = f"{step}: bench_{step} told the player 'You drop brass lamp.', not 'You take brass lamp.'"
    with pytest.raises(bench.BenchError, match=re.escape(told)):
        bench.run(TINY, pool=pool, check_pool=check_pool)


QUIET_SAY = """
def say(text):
    player.tell('You say, "' + text + '"')
    player.location.announce(player.name + ' says, "' + text + '"', player)
"""


def test_a_say_that_reaches_no_listener_stops_the_bench(monkeypatch, capsys, on_pools):
    # Replace say with a version that skips emitting the say event so on_say listeners never run.
    def quiet(db):
        build_world(db)
        with db.writing_core():  # Unlock core to replace room:say.
            db.set_verb_code(db.get_value(0, "room")["__obj__"], "say", QUIET_SAY.lstrip("\n"))

    monkeypatch.setattr(bench, "build_world", quiet)
    flags = "--repeats 1 --warmup 0 --calls 1 --look-sizes 0 --listeners 2"
    assert cli.main(["bench", *flags.split()]) == 1
    err = capsys.readouterr().err
    assert err == (
        "python -m moot bench: say: the 2 listeners' on_say added 0 frames to a say, not one each, "
        "so the say did not reach them\n"
    )


def test_the_settings_are_checked():
    with pytest.raises(ValueError, match="--repeats"):
        bench.Settings(repeats=0)
    with pytest.raises(ValueError, match="each once"):
        bench.Settings(look_sizes=(3, 3))
    with pytest.raises(ValueError, match="--players"):
        bench.Settings(players=0)
    assert bench.parse_sizes("0,20,100") == (0, 20, 100)
