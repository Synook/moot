"""Tests ensuring generated guide reference pages stay in sync with builtin stubs, core verbs, and limits."""

from __future__ import annotations

import ast
import re

from conftest import REPO_ROOT
from writing_helpers import MODULE, WIDEST, _prose_only

from moot.core import build_world, make_player
from moot.core.world import _bundled, bundled_package, core_package
from moot.gateway import reference
from moot.runtime import Runtime
from moot.runtime.prelude import BUILTIN_STUBS
from moot.world import DB, Server

GUIDES = REPO_ROOT / "docs" / "guide"
REFERENCE = GUIDES / "reference"


def test_the_generated_pages_are_what_the_code_says_now():
    # Regenerate reference docs with `python -m moot.gateway.reference` after changing builtins, commands, or
    # limits.
    stale = [
        name for name, text in reference.pages().items() if (REFERENCE / f"{name}.md").read_text() != text
    ]
    assert not stale, f"out of date: {stale}. Run: uv run python -m moot.gateway.reference"
    assert set(reference.PAGES) == {"builtins", "commands", "objects", "limits"}
    assert reference.main(["--check"]) == 0


def test_writing_the_pages_writes_each_that_changed_and_check_fails_while_one_is_stale(tmp_path, capsys):
    (tmp_path / "reference").mkdir()
    assert reference.write(tmp_path) == list(reference.PAGES)
    assert reference.write(tmp_path) == []
    assert reference.main(["--check", "--dir", str(tmp_path)]) == 0
    (tmp_path / "reference" / "limits.md").write_text("# Limits\n")
    assert reference.main(["--check", "--dir", str(tmp_path)]) == 1
    assert "docs/guide/reference/limits.md is out of date" in capsys.readouterr().out


def stubs() -> dict[str, ast.FunctionDef | ast.ClassDef]:
    return {n.name: n for n in ast.parse(BUILTIN_STUBS).body if isinstance(n, ast.FunctionDef | ast.ClassDef)}


def test_every_builtin_of_the_stubs_has_a_docstring_and_an_entry_and_nothing_else_has_either():
    # Documented builtins cover stub functions, exceptions, and Text (excluding checker-only Event/Re).
    declared = stubs()
    builtins = {name for name, node in declared.items() if isinstance(node, ast.FunctionDef) or node.bases}
    builtins.add("Text")
    documented = {name for name, node in declared.items() if ast.get_docstring(node) is not None}
    assert documented == builtins and {b.name for b in reference.builtins()} == builtins
    assert {"Event", "Re"} <= set(declared) - documented
    assert len(builtins) >= 85
    page = (REFERENCE / "builtins.md").read_text()
    entries = re.findall(r"^## `(\w+)` \{#(\w+)\}$", page, re.M)  # one h2 section per builtin
    assert [a for a, _ in entries] == [b for _, b in entries]  # anchor ID matches builtin name
    assert sorted(a for a, _ in entries) == sorted(builtins)
    assert [a for a, _ in entries] == sorted(builtins, key=lambda n: (n.lower(), n))  # sorted alphabetically
    # Verify every builtin entry renders its signature followed by its docstring.
    for each in reference.builtins():
        assert f"`{each.name}` {{#{each.name}}}\n\n```python\n{each.signature}\n```\n\n{each.doc}\n" in page


def test_each_builtins_signature_is_its_stubs_as_python_prints_it():
    by_name = {b.name: b for b in reference.builtins()}
    assert by_name["name_of"].signature == "name_of(obj: Obj) -> str"
    assert (
        by_name["add_property"].signature
        == "add_property(obj: Obj, name: str, value: Any, perms: str = 'rc') -> None"
    )
    assert (
        by_name["fork"].signature
        == "fork(delay: float, obj: Obj, verb: str, /, *args: Any, **kwargs: Any) -> str"
    )
    assert by_name["emit"].signature == "emit(name: str, /, **data: Any) -> None"
    assert (
        by_name["Failure"].signature == "class Failure(SystemExit)" and by_name["Failure"].kind == "exception"
    )
    assert (
        by_name["Text"].signature == "Text(parts: Any = None, /) -> Text" and by_name["Text"].kind == "class"
    )
    assert by_name["manage_inbox"].signature == (
        "manage_inbox(action: str, who: Obj | None = None, words: str | None = None, "
        "number: int | None = None)"
        " -> int | None"
    )
    for each in reference.builtins():
        assert not each.signature.startswith("def ") and not each.signature.endswith(":"), each.name
    assert by_name["name_of"].summary == (
        "Returns what the object's get_display_name returns, or its name if that verb raises an error or "
        "doesn't return a string."
    )


def test_each_builtins_docstring_says_what_it_does_then_what_it_takes_returns_and_raises_by_the_sheet():
    # Builtin stub docstrings follow docs/writing.md: no semicolons, module pointers, or lines over 100 chars.
    stub_lines = BUILTIN_STUBS.split("\n")
    wrong = []
    for name, node in stubs().items():
        doc = ast.get_docstring(node)
        if doc is None:
            continue
        first = node.body[0]
        for line in stub_lines[first.lineno - 1 : first.end_lineno]:
            if len(line) > WIDEST:
                wrong.append(f"{name}: {len(line)} characters")
        if ";" in _prose_only(doc):
            wrong.append(f"{name}: a semicolon")
        if MODULE.search(doc):
            wrong.append(f"{name}: a pointer to a Python module")
        summary = " ".join(doc.split("\n\n")[0].split())
        if not summary.endswith((".", ".`")) or len(summary) > 160:
            wrong.append(f"{name}: a first paragraph that is no sentence or two, {summary!r}")
        # Function summaries open with an active verb (e.g. Returns); classes describe what they represent.
        first = summary.split()[0].strip(",")
        if not (first.endswith("s") or first in ("Raised", "What", "Your", "In")):
            wrong.append(f"{name}: a first word that says no doing, {first!r}")
    assert not wrong, "\n".join(wrong)
    # Every raising builtin documents the exceptions it can raise.
    raising = [b for b in reference.builtins() if b.kind == "function" and "raise" in b.doc]
    assert len(raising) > 40


def told(server: Server, who: int) -> list[str]:
    return [part for whom, text in server.drain() if whom == who for part in str(text).split("\n")]


def test_the_commands_page_says_of_each_command_what_help_says(runtime: Runtime):
    db = DB()
    build_world(db)
    alice = make_player(db, "Alice")
    db.set_wizard(alice, True)  # wizard sees all command sets for completeness
    server = Server(db, runtime)
    server.drain()
    page = (REFERENCE / "commands.md").read_text()
    entries = {e["sys"]: e for p in [core_package(), *map(bundled_package, _bundled())] for e in p["objects"]}
    for key in ("player", "room", "building", "programming", "admin"):
        for verb in [v for v in entries[key]["verbs"] if v["commands"]]:
            word = reference._word(verb["commands"][0])
            assert server.run_command(alice, f"help {word}") == ("done", None), word
            shown = told(server, alice)
            summary = shown[0]
            assert f"\n\n{summary}\n\n" in page, (word, summary)
            for line in shown[1:]:
                said = line.strip()
                if said.startswith("- "):
                    assert f"\n{said}\n" in page or page.count(f"\n{said}") >= 1, (word, said)
                else:  # formatted command pattern (e.g. 'here' for room <this>)
                    assert f"\n{said}\n" in page, (word, said)
    # Every core and gallery command has its own reference entry with source metadata.
    count = sum(len([v for v in e["verbs"] if v["commands"]]) for e in entries.values())
    headings = re.findall(r"^## (.+)$", page, re.M)
    assert len(headings) == count and not re.findall(r"^### ", page, re.M)
    assert headings[:3] == ["`i`, `inventory`", "`take`, `get`", "`drop`"] and "`@dig`" in headings
    dig = page.split("\n## `@dig`\n\n", 1)[1].split("\n## ", 1)[0]
    assert dig.startswith("Dig a new room, with exits there and back.\n\nOne of the building commands, ")
    poses = "One of the commands of the gallery's social poses, and of everything made from it."
    assert f"\n\n{poses}\n" in page
    assert "- Only a wizard can use it." in page and "- Only its owner or a wizard can use it." in page


def test_the_objects_page_names_each_object_of_the_core_and_the_gallery_with_its_verbs():
    page = (REFERENCE / "objects.md").read_text()
    entries = [e for p in [core_package(), *map(bundled_package, _bundled())] for e in p["objects"]]
    headings = re.findall(r"^## `(.+)`$", page, re.M)
    assert headings == ["sys" if e["sys"] == "sys" else f"sys.{e['sys']}" for e in entries]
    for entry in entries:
        part = page.split(f"## `{'sys' if entry['sys'] == 'sys' else 'sys.' + entry['sys']}`\n", 1)[1]
        part = part.split("\n## ", 1)[0]
        for verb in entry["verbs"]:
            assert f"`{verb['name']}(" in part or "/guide/reference/commands#" in part, (
                entry["sys"],
                verb["name"],
            )
    room = page.split("## `sys.room`\n", 1)[1].split("\n## ", 1)[0]
    assert "- `add_exit(way)`: Attach exit way as an outgoing exit from this room." in room
    assert "- `exits`, `r`: Its exits, which only its `add_exit` and `remove_exit` change." in room
    assert "Its messages: `arrive_msg`, `leave_msg`," in room


def test_the_limits_page_gives_the_numbers_the_world_holds_a_task_to():
    from moot.runtime.engine import DEFAULT_LIMITS, DEFAULT_TASK_BUDGET_SECS
    from moot.world.server import Quotas, Sizes

    limits = " ".join((REFERENCE / "limits.md").read_text().split())
    for said in (
        f"at most {DEFAULT_LIMITS['max_turn_duration_secs']:g} seconds between calls into the world",
        f"task time budget of {DEFAULT_TASK_BUDGET_SECS:g}s exceeded",
        f"A property holds at most {Sizes().max_value:,} characters of JSON",
        f"You can have {Quotas().max_tasks} tasks waiting",
    ):
        assert said in limits, said
