"""Tests for Ruff verb formatting via ``POST /api/format`` and format-invariance across core/bundled verbs.

Verifies endpoint behavior (idempotence, error handling, timeouts, concurrency) and confirms formatting every
core and bundled verb preserves ASTs, type checks, ``help`` output, and generated reference docs.
"""

from __future__ import annotations

import ast
import copy
import os
import shutil
import threading
import time

import pytest
import ruff
import website
from starlette.testclient import TestClient
from website import Browser

from moot.core import build_world, make_player
from moot.core.world import _bundled, bundled_package, core_package
from moot.gateway import reference
from moot.gateway.api import FORMAT_BUSY, FORMAT_REFUSED, FORMAT_TOO_SLOW, syntax_error
from moot.gateway.app import Limits
from moot.world import DB, Server, commands, formatting

MESSY = "def wave( who ):\n  player.tell( 'You wave to '+who.name )\n  return {'waved':who}\n"
TIDY = 'def wave(who):\n    player.tell("You wave to " + who.name)\n    return {"waved": who}\n'


def hanging_ruff(tmp_path) -> tuple[str, object]:
    """Create a fake Ruff script that records its PID and sleeps to simulate a hung formatter."""
    pid = tmp_path / "pid"
    stub = tmp_path / "ruff"
    stub.write_text(f'#!/bin/sh\necho $$ > "{pid}"\nexec {shutil.which("sleep")} 60\n')
    stub.chmod(0o755)
    return str(stub), pid


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


# -- the endpoint ----------------------------------------------------------------------------------------


def test_format_answers_the_source_as_ruff_formats_it_and_saves_nothing(site, alice):
    before = alice.get(f"/api/objects/{alice.player}").json()["verbs"]
    reply = alice.post("/api/format", {"source": MESSY})
    assert (reply.status_code, reply.json()) == (200, {"source": TIDY})
    assert alice.get(f"/api/objects/{alice.player}").json()["verbs"] == before
    # Formatting is idempotent and wraps lines longer than 88 characters.
    assert alice.post("/api/format", {"source": TIDY}).json() == {"source": TIDY}
    long = "def f():\n    return [" + ", ".join(f"'item{i}'" for i in range(12)) + "]\n"
    [first, *rest] = alice.post("/api/format", {"source": long}).json()["source"].splitlines()
    assert first == "def f():" and rest[0] == "    return [" and all(len(line) <= 88 for line in rest)


def test_formatting_keeps_the_trailing_newline_the_source_has(site, alice):
    def formatted(source: str) -> str:
        return alice.post("/api/format", {"source": source}).json()["source"]

    assert formatted("x=1\n") == "x = 1\n"
    assert formatted("x=1") == "x = 1"  # preserves absence of trailing newline
    assert formatted("def f():\n  return 1") == "def f():\n    return 1"
    assert formatted("x=1\n\n\n") == "x = 1\n"  # collapses trailing blank lines to one newline
    assert formatted("") == ""


def test_a_syntax_error_is_a_400_that_says_its_line(site, alice):
    source = "def wave():\n    x = 1\n    if x\n        player.tell('hi')\n"
    reply = alice.post("/api/format", {"source": source})
    told = "Line 3 has a syntax error, so it can't be formatted. Fix it and try again."
    assert (reply.status_code, reply.json()) == (400, {"error": told, "line": 3})
    assert told == syntax_error(3)
    # Syntax errors return a plain user message instead of raw Ruff stderr.
    reply = alice.post("/api/format", {"source": "x = (\n"})
    assert reply.status_code == 400 and set(reply.json()) == {"error", "line"}
    assert "Expected" not in reply.json()["error"] and "verb.py" not in reply.json()["error"]


def test_source_too_large_to_save_is_refused_as_a_save_refuses_it(site, alice):
    big = "x = 1\n" * 50_000  # 300 KB exceeds the 256 KiB API body limit
    saved = alice.put(f"/api/objects/{alice.player}/verbs/big", {"source": big})
    formatted = alice.post("/api/format", {"source": big})
    assert (formatted.status_code, formatted.json()) == (saved.status_code, saved.json())
    assert formatted.status_code == 413
    assert alice.post("/api/format", {"source": 3}).status_code == 400
    assert alice.post("/api/format", {"source": "x", "verb": "wave"}).status_code == 400


def test_nobody_logged_in_may_format_nor_a_player_who_may_not_write_verbs(site, bob, wizard):
    reply = TestClient(site.app).post("/api/format", json={"source": MESSY})
    assert (reply.status_code, reply.json()) == (401, {"error": "Not logged in."})
    assert wizard.post("/api/format", {"source": MESSY}).json() == {"source": TIDY}
    assert wizard.put(f"/api/admin/players/{bob.player}", {"grants": []}).status_code == 200
    saved = bob.put(f"/api/objects/{bob.player}/verbs/wave", {"source": MESSY})
    reply = bob.post("/api/format", {"source": MESSY})
    assert (reply.status_code, reply.json()) == (403, saved.json())
    assert reply.json()["error"].startswith(f"#{bob.player} needs the programmer grant")


def test_only_so_many_verbs_are_formatted_at_once(tmp_path, pool, check_pool, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    real = formatting.format_source

    def held(source: str, **kwargs) -> str:
        entered.set()
        release.wait(10)
        return real(source, **kwargs)

    monkeypatch.setattr(formatting, "format_source", held)
    with website.running(
        tmp_path / "world.sqlite", pool, check_pool=check_pool, limits=Limits(formats=1)
    ) as site:
        alice, bob = Browser(site, "Alice"), Browser(site, "Bob")
        first: dict = {}
        asking = threading.Thread(
            target=lambda: first.update(reply=alice.post("/api/format", {"source": MESSY}))
        )
        asking.start()
        try:
            assert entered.wait(10)
            reply = bob.post("/api/format", {"source": MESSY})
            assert (reply.status_code, reply.json()) == (503, {"error": FORMAT_BUSY})
            assert reply.headers["Retry-After"] == "1"
        finally:
            release.set()
            asking.join(10)
        assert first["reply"].json() == {"source": TIDY}
        # Concurrency slot is released after the first request finishes.
        assert bob.post("/api/format", {"source": MESSY}).json() == {"source": TIDY}


def test_a_ruff_that_hangs_is_killed_at_the_time_limit(tmp_path, pool, check_pool, monkeypatch):
    stub, pid = hanging_ruff(tmp_path)
    monkeypatch.setattr(formatting, "ruff_binary", lambda: stub)
    started = time.monotonic()
    with pytest.raises(formatting.TookTooLong):
        formatting.format_source(MESSY, time_limit=0.5)
    assert time.monotonic() - started < 5
    assert gone(int(pid.read_text()))  # hung process terminated and reaped
    # Formatter timeout maps to HTTP 503.
    pid.unlink()
    limits = Limits(format_seconds=0.5)
    with website.running(tmp_path / "world.sqlite", pool, check_pool=check_pool, limits=limits) as site:
        alice = Browser(site, "Alice")
        reply = alice.post("/api/format", {"source": MESSY})
        assert (reply.status_code, reply.json()) == (503, {"error": FORMAT_TOO_SLOW})
        assert gone(int(pid.read_text()))


def test_ruff_is_the_installed_packages_and_runs_with_its_options_whatever_the_path(monkeypatch):
    assert formatting.ruff_binary() == ruff.find_ruff_bin()
    assert formatting.command("ruff")[1:] == [
        "format",
        "--isolated",
        "--line-length",
        "88",
        "--target-version",
        "py312",
        "--stdin-filename",
        "verb.py",
        "-",
    ]
    monkeypatch.setenv("PATH", "")
    assert formatting.format_source(MESSY) == TIDY


def test_what_ruff_cannot_format_for_another_reason_is_refused_without_its_words(site, alice):
    deep = "x = " + "[" * 20_000 + "]" * 20_000 + "\n"  # triggers Ruff parser stack overflow
    reply = alice.post("/api/format", {"source": deep})
    assert (reply.status_code, reply.json()) == (400, {"error": FORMAT_REFUSED})
    assert FORMAT_REFUSED == "This code can't be formatted. You can still save it as it is."
    with pytest.raises(formatting.Unformattable):
        formatting.format_source("x = '\ud800'\n")  # lone surrogate invalid in UTF-8


# -- formatting all core and bundled verbs ------------------------------------------------------------------


Formatted = dict[tuple[int, str], str]


@pytest.fixture(scope="module")
def formatted() -> Formatted:
    """Return ``{(oid, verb_name): formatted_source}`` for every core and bundled verb."""
    db = DB()
    build_world(db)
    return {
        (oid, name): formatting.format_source(record["code"])
        for oid, o in db.objects.items()
        for name, record in o["verbs"].items()
    }


def worlds(formatted: Formatted) -> tuple[DB, DB]:
    """Return ``(original_db, formatted_db)`` built from ``build_world``."""
    plain, tidy = DB(), DB()
    build_world(plain)
    build_world(tidy)
    with tidy.writing_core():
        for (oid, name), code in formatted.items():
            tidy.set_verb_code(oid, name, code)
    return plain, tidy


def functions(tree: ast.AST) -> list[ast.AST]:
    return [n for n in ast.walk(tree) if isinstance(n, ast.Module | ast.FunctionDef | ast.ClassDef)]


def test_every_verb_formatted_parses_the_same_formats_the_same_again_and_keeps_its_help(formatted):
    plain, _tidy = worlds(formatted)
    changed = 0
    for (oid, name), code in formatted.items():
        source = plain.objects[oid]["verbs"][name]["code"]
        changed += code != source
        assert ast.dump(ast.parse(code)) == ast.dump(ast.parse(source)), f"#{oid}.{name}"
        assert formatting.format_source(code) == code, f"#{oid}.{name}"
        # Docstrings of entry verbs and helpers must remain identical after formatting.
        docs = [ast.get_docstring(n) for n in functions(ast.parse(code))]
        assert docs == [ast.get_docstring(n) for n in functions(ast.parse(source))], f"#{oid}.{name}"
        doc = commands.docstring(code, name)
        assert reference._parts(doc) == reference._parts(commands.docstring(source, name)), f"#{oid}.{name}"
    assert len(formatted) >= 140 and changed >= 100  # sanity check that formatting actually exercised changes


def test_every_verb_formatted_passes_the_type_check_a_save_runs(runtime, formatted):
    _plain, tidy = worlds(formatted)
    server = Server(tidy, runtime)
    started = time.monotonic()
    for (oid, name), code in formatted.items():
        assert server.check_verb(oid, name, code) == [], f"#{oid}.{name}"
    assert time.monotonic() - started < 60


def test_help_says_the_same_of_every_command_with_every_verb_formatted(runtime, formatted):
    def helped(db: DB) -> list[tuple[str, list[str]]]:
        alice = make_player(db, "Alice")
        db.set_wizard(alice, True)  # wizard sees all command sets for complete help diff
        server = Server(db, runtime)
        server.drain()
        words = sorted(
            {
                reference._word(verb["commands"][0])
                for o in db.objects.values()
                for verb in o["verbs"].values()
                if verb.get("commands")
            }
        )
        out = []
        for line in ["help", *(f"help {word}" for word in words)]:
            kind = server.run_command(alice, line).kind  # out-of-reach thing commands still report not found
            out.append((kind, [str(text) for whom, text in server.drain() if whom == alice]))
        return out

    plain, tidy = worlds(formatted)
    shown = helped(plain)
    assert len(shown) > 50 and sum(kind == "done" for kind, _lines in shown) > 50
    assert helped(tidy) == shown


def test_the_reference_says_the_same_of_every_command_and_object_with_every_verb_formatted(monkeypatch):
    packages = [core_package(), *(bundled_package(p) for p in _bundled())]
    tidy = copy.deepcopy(packages)
    for package in tidy:
        for entry in package["objects"]:
            for verb in entry["verbs"]:
                verb["code"] = formatting.format_source(verb["code"])
    pages = {"commands": reference.commands_page(), "objects": reference.objects_page()}
    monkeypatch.setattr(reference, "_packages", lambda: copy.deepcopy(tidy))
    assert {"commands": reference.commands_page(), "objects": reference.objects_page()} == pages
