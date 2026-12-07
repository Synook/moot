"""Shared helpers for loading guides, extracting code examples, and running guide transcripts."""

from __future__ import annotations

import ast
import re
import textwrap
from pathlib import Path

from conftest import REPO_ROOT

from moot.core import build_world, make_player
from moot.gateway.guide import Guides
from moot.runtime import Runtime
from moot.world import DB, Server

GUIDES = REPO_ROOT / "docs" / "guide"
# Guide sections and titles matching the client contract.
SECTIONS = [
    ("playing", "Playing"),
    ("building", "Building"),
    ("programming", "Programming"),
    ("reference", "Reference"),
    ("moderating", "Running a world"),
    ("lambdamoo", "For LambdaMOO players"),
]


def guide_files(guide: str) -> list[Path]:
    """Return a guide section's markdown files in reading order (index first)."""
    found = Guides(GUIDES).site().section(guide)
    assert found is not None, guide
    return [GUIDES / guide / "index.md", *(GUIDES / guide / f"{p.slug}.md" for p in found.pages)]


def guide_text(guide: str) -> str:
    """Return a guide section's pages concatenated in reading order."""
    return "\n".join(path.read_text() for path in guide_files(guide))


def all_examples(guide: str = "programming") -> list[tuple[str, str]]:
    """Return ``(verb_name, source)`` pairs for each Python block defining a top-level function."""
    found = []
    for block in re.findall(r"```python\n(.*?)```", guide_text(guide), re.S):
        tree = ast.parse(block)  # Verify every Python code block parses.
        first = next((n for n in tree.body if not isinstance(n, ast.Import | ast.ImportFrom)), None)
        if isinstance(first, ast.FunctionDef):
            found.append((first.name, textwrap.dedent(block)))
    return found


def examples(guide: str = "programming") -> dict[str, str]:
    """Return the first Python example for each verb name in ``guide``."""
    found: dict[str, str] = {}
    for name, block in all_examples(guide):
        found.setdefault(name, block)
    return found


def card_of(events: list[dict]) -> dict:
    """Return the single ``room``-kind text event from ``events``, enriched with ``lines`` and ``things``."""
    [card] = [e for e in events if e["type"] == "text" and e.get("kind") == "room"]
    things = [
        {"id": p["id"], "name": p["name"]}
        for p in card["parts"]
        if isinstance(p, dict) and p["kind"] == "thing"
    ]
    return {**card, "lines": card["text"].split("\n"), "things": things}


def section(guide: str, heading: str) -> str:
    """Return whitespace-normalized text under ``heading`` up to the next equal or higher heading."""
    lines = guide_text(guide).split("\n")
    fenced, start, level = False, None, 0
    for i, line in enumerate(lines):
        fenced = fenced != line.startswith("```")
        found = None if fenced else re.match(r"(#{1,3}) (.+?)\s*$", line)
        if found and start is None and found.group(2) == heading:
            start, level = i + 1, len(found.group(1))
        elif found and start is not None and len(found.group(1)) <= level:
            return " ".join(" ".join(lines[start:i]).split())
    assert start is not None, f"no heading {heading!r} in {guide}"
    return " ".join(" ".join(lines[start:]).split())


def listed_modules(said: str, opening: str) -> list[str]:
    """Return backtick-quoted module names from the sentence starting with ``opening``."""
    sentence = said.split(opening, 1)[1].split(". ", 1)[0]
    return re.findall(r"`(\w+)`", sentence)


def fenced_blocks(guide: str) -> list[list[str]]:
    """Return the line lists of all fenced code blocks in ``guide`` in order."""
    blocks: list[list[str]] = []
    fenced = False
    for line in guide_text(guide).splitlines():
        if line.startswith("```"):
            fenced = not fenced
            if fenced:
                blocks.append([])
        elif fenced:
            blocks[-1].append(line)
    return blocks


def transcript(guide: str, first: str) -> list[tuple[str, list[str]]]:
    """Return ``(command, expected_output_lines)`` steps for the console block starting with ``first``."""
    for block in fenced_blocks(guide):
        steps: list[tuple[str, list[str]]] = []
        for line in block:
            if line.startswith("> "):
                steps.append((line[2:], []))
            elif steps:
                steps[-1][1].append(line)
        if steps[:1] and steps[0][0] == first:
            return steps
    raise AssertionError(f"no console block in {guide} starts with {first!r}")


def console_lines(guide: str, first: str) -> list[str]:
    """Return the typed commands from the console block starting with ``first``."""
    return [typed for typed, _shown in transcript(guide, first)]


def play(server: Server, who: int, steps: list[tuple[str, list[str]]]) -> None:
    """Execute transcript steps as ``who`` and verify output matches (supporting trailing ``...``)."""
    for typed, shown in steps:
        outcome = server.run_command(who, typed)
        assert outcome[0] in ("done", "failed", "suspended"), (typed, outcome)
        told = [part for whom, text in server.drain() if whom == who for part in str(text).split("\n")]
        if shown[-1:] == ["..."]:
            assert told[: len(shown) - 1] == shown[:-1], typed
        elif shown:
            assert told == shown, typed


def guide_world(runtime: Runtime) -> tuple[DB, Server, dict[str, int]]:
    """Create a fresh core world with Alice (#21), Bob (#22), and Carol (#23), matching guide IDs."""
    db = DB()
    build_world(db)
    players = {name: make_player(db, name) for name in ("Alice", "Bob", "Carol")}
    server = Server(db, runtime)
    server.set_default_quota(20)
    return db, server, players


def recipe(guide: str, name: str, words: str) -> str:
    """Return the unique verb example named ``name`` in ``guide`` containing ``words``."""
    [block] = [block for found, block in all_examples(guide) if found == name and words in block]
    return block


def told(server: Server, who: int) -> list[str]:
    """Drain and return text lines sent to ``who``."""
    return [part for whom, text in server.drain() if whom == who for part in str(text).split("\n")]
