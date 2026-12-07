"""Mechanical checks enforcing ``docs/writing.md`` across player-facing copy and verb docs.

Checks core/bundled messages, form hints, descriptions, server/gateway/upgrade errors, command help
docstrings, comments/docstrings inside verb code, and prose in player guides and builtin docstrings.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from collections.abc import Iterator

from conftest import REPO_ROOT as ROOT
from writing_helpers import (
    ALLOWED,
    FIRST_LINE,
    MODULE,
    WIDEST,
    _prose_only,
    core_strings,
    entries,
    problems,
    refused,
    server_strings,
    string_nodes,
)

from moot.gateway import reference
from moot.world import typecheck
from moot.world.commands import SLOTTED


def commands() -> Iterator[tuple[str, list[str], str]]:
    """Yield ``(key, patterns, docstring)`` for every core and bundled verb with command patterns."""
    for entry in entries():
        for verb in entry["verbs"]:
            if verb["commands"]:
                func = next(n for n in ast.parse(verb["code"]).body if isinstance(n, ast.FunctionDef))
                yield f"{entry['sys']}:{verb['name']}", verb["commands"], ast.get_docstring(func) or ""


# Imperative verbs allowed as the first word of a command's help summary. Add new verbs here as needed.
IMPERATIVES = {
    "Add", "Bow", "Close", "Connect", "Create", "Delete", "Describe", "Dig", "Disable", "Disconnect",
    "Give", "Go", "Hear", "Hug", "Leave", "Let", "List", "Lock", "Look", "Make", "Move", "Open", "Pick",
    "Put", "Read", "Recycle", "Remove", "Rename", "Say", "Send", "Set", "Show", "Stop", "Take", "Tell",
    "Unlock", "Wave", "Whisper",
}  # fmt: skip


def word(pattern: str) -> str:
    """Extract the leading command token from a pattern (e.g. ``"`` or ``look`` for ``l*ook``)."""
    first = pattern.strip()[:1]
    if first and not first.isalnum() and first not in "@_<>":
        return first
    return pattern.split()[0].lower().replace("*", "")


def help_problems(patterns: list[str], doc: str) -> list[str]:
    """Check command help rules: imperative first line under 60 chars, bullet-list paragraphs, no usage."""
    paragraphs = [p for p in doc.split("\n\n") if p.strip()]
    first = paragraphs[0] if paragraphs else ""
    found = []
    if "\n" in first or len(first) >= FIRST_LINE:
        found.append(f"a first paragraph of {len(first)} characters, not one line under {FIRST_LINE}")
    if first.split()[:1] and first.split()[0].strip(",") not in IMPERATIVES:
        found.append(f"a first word, {first.split()[0]!r}, that is none of IMPERATIVES")
    words = {word(p) for p in patterns}
    for p in paragraphs[1:]:
        if all(word(line) in words for line in p.strip().split("\n")):
            found.append(f"a usage paragraph, which help shows from the patterns: {p.strip()[:40]!r}")
        elif not p.strip().startswith("- "):
            found.append(f"a paragraph that is no list: {p.strip()[:40]!r}")
    return found


# -- Player-facing copy checks ------------------------------------------------------------------


def test_a_string_is_read_whole_as_its_pieces_join_it_with_a_gap_for_each_not_written_out():
    def read(source: str) -> list[str]:
        return [text for _, text in string_nodes(ast.parse(source))]

    assert read("fail('You may not lock ' + this.name + ': it is not yours.')") == [
        "You may not lock …: it is not yours."
    ]
    assert read("x = f'#{oid} is {what}.'") == ["#… is …."]
    assert read("'Which ' + ('a' if b else 'c') + '?'") == ["Which …?", "a", "c"]
    assert read('def f():\n    """A docstring."""\n    return "{x} y.".format(x=1)') == ["{x} y."]
    # Tagged Text dicts join their literal parts and replace dynamic object entries with a gap.
    assert read("player.tell({'__text__': ['You take ', thing, '.']})") == ["You take …."]
    assert read("fail({'__text__': [{'obj': this, 'capital': True}, ' is ' + how + '.'] + rest})") == [
        "… is ….…"
    ]
    assert problems('Send {"to": id}, or {"to": null} for nowhere.') == []
    assert problems('I see no "x" here: try: this; or that') == ["a semicolon", "more than one colon"]
    assert problems("A brass lamp, say.") == ["'say'"]


def test_the_server_says_what_it_says_by_the_style_sheet():
    found = list(server_strings())
    texts = [text for _, text in found]
    assert "I don't understand that." in texts and "That login is taken." in texts  # Verify extraction.
    assert any(text.endswith("This version of Moot can't open it.") for text in texts)  # Upgrade and store.
    assert len(found) > 300
    assert not refused(iter(found)), "\n".join(refused(iter(found)))


def test_the_core_says_what_it_says_by_the_style_sheet():
    found = list(core_strings())
    texts = [text for _, text in found]
    assert "You take {thing}." in texts and "I don't understand that." in texts  # Verify extraction coverage.
    assert "What someone sees when they look at it." in texts  # Prototype declaration hints.
    assert len(found) > 500
    assert not refused(iter(found)), "\n".join(refused(iter(found)))


def test_what_who_lastlog_and_a_look_at_a_player_say_of_when_players_were_on_keeps_to_the_sheet():
    # Presence messages for offline players in @who <person>, @lastlog, and player look_self.
    verbs = ("player:show_who", "player:show_lastlog", "player:look_self")
    found = [(where, text) for where, text in core_strings() if where in verbs]
    texts = {text for _, text in found}
    for said in (
        "… has never connected.",
        "… is not connected. … last on ….",  # e.g. "Bob is not connected. He was last on 3 days ago..."
        "…not connected. … last on ….",  # e.g. "She is not connected. She was last on 3 days ago."
        "On in the last day:",
        "On in the last week:",
        "  and … more.",
        "No one was on in the last week.",
        "… last on before that.",
        "Type @lastlog and a name to see one player.",
        "… is on now. … connected ….",
        "… last connected ….",
        "… last disconnected ….",
    ):
        assert said in texts, said
    assert not refused(iter(found)), "\n".join(refused(iter(found)))


def test_each_commands_help_says_what_it_does_then_its_rules_with_no_usage_lines():
    found = list(commands())
    assert len(found) > 70
    wrong = [f"{key}: {', '.join(help_problems(patterns, doc))}" for key, patterns, doc in found]
    wrong = [line for line in wrong if not line.endswith(": ")]
    assert not wrong, "\n".join(wrong)
    assert help_problems(["polish <this>"], "Polishes it, which it says.\n\nThen it shines.") == [
        "a first word, 'Polishes', that is none of IMPERATIVES",
        "a paragraph that is no list: 'Then it shines.'",
    ]
    # Reject manual usage paragraphs that duplicate patterns (help renders patterns automatically).
    old = "Make it shine.\n\npolish <this>\nrub <this> with <cloth>\n\n- It shines."
    assert help_problems(["polish <this>", "rub <this> with <cloth>"], old) == [
        "a usage paragraph, which help shows from the patterns: 'polish <this>\\nrub <this> with <cloth>'"
    ]
    assert help_problems(["polish <this>"], "Make it shine.\n\n- It shines.\n- Then it gleams.") == []
    assert help_problems(["polish <this>"], "Make it shine.") == []


def test_every_allowed_string_is_still_one_the_server_says():
    said = {text for _, text in [*server_strings(), *core_strings()]}
    assert not set(ALLOWED) - said, set(ALLOWED) - said


def test_the_warning_at_a_call_of_a_hidden_builtin_says_what_happened_then_what_to_do():
    # Hidden-builtin warnings are assembled dynamically; test every binding kind with the longest name.
    longest = max(sorted(typecheck.BUILTIN_NAMES), key=len)
    kinds = [typecheck.PARAMETER, typecheck.LOCAL, typecheck.LOOP, typecheck.GLOBAL, typecheck.FUNCTION]
    kinds += [typecheck.CLASS, typecheck.IMPORT, typecheck.VERB]
    for kind in kinds:
        for line in (None, 999):
            said = typecheck._hidden_message(longest, kind, line)
            assert not problems(said), (said, problems(said))
            happened, todo = said.rsplit(". ", 1)
            assert happened.count(",") == 1 and f"the builtin {longest}()" in happened
            assert todo == "Rename it."
    assert typecheck._hidden_message("owner", typecheck.PARAMETER, 1) == (
        "The parameter owner on line 1 hides the builtin owner(), so owner(...) here calls the parameter. "
        "Rename it."
    )


def test_the_warning_at_an_overrides_person_says_what_it_takes_then_what_to_write():
    # Slotted-verb override warnings are assembled dynamically; test all combinations with the longest name.
    longest = max(sorted(SLOTTED), key=len)
    for kind in ("Person", "Player"):
        for annotated in ("", "Obj", "Person", "Player", "str", "int", "list[Obj]"):
            if annotated == kind:
                continue
            for defaults in (True, False):
                said = typecheck._person_message(longest, kind, annotated, defaults)
                assert not problems(said), (said, problems(said))
                taken, core, todo = said.rsplit(". ", 2)
                assert taken.startswith("`person` ") and core.startswith(f"The core's `{longest}` takes")
                assert todo == f"Write `person: {kind}{' | None' if defaults else ''}`."


# -- Comments in verb code ----------------------------------------------------------------------

# Mechanical checks for "Comments in verb code" in docs/writing.md: no semicolons, no Python module
# references (builders cannot open server files), and lines within editor width (no soft wrapping).
# Colons and banned phrases are skipped here because comments legitimately include dicts and "say".


def verb_notes() -> Iterator[tuple[str, str, str]]:
    """Yield ``(verb_key, full_line, text)`` for every comment and docstring line in core/bundled verbs."""
    for entry in entries():
        for verb in entry["verbs"]:
            where = f"{entry['sys']}:{verb['name']}"
            code = verb["code"]
            lines = code.split("\n")
            for token in tokenize.generate_tokens(io.StringIO(code).readline):
                if token.type == tokenize.COMMENT:
                    yield where, lines[token.start[0] - 1], token.string
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.FunctionDef) and ast.get_docstring(node) is not None:
                    doc = node.body[0]
                    source = lines[doc.lineno - 1 : doc.end_lineno]
                    words = doc.value.value.split("\n")
                    yield from ((where, line, said) for line, said in zip(source, words, strict=True))


def note_problems(line: str, words: str) -> list[str]:
    """Return style violations for a verb comment or docstring line."""
    found = []
    if ";" in _prose_only(words):
        found.append("a semicolon")
    if MODULE.search(words):
        found.append("a pointer to a Python module, which a builder can't open")
    if len(line) > WIDEST:
        found.append(f"{len(line)} characters, over {WIDEST}")
    return found


def test_the_comments_in_verb_code_keep_to_the_sheet():
    found = list(verb_notes())
    said = " ".join(words for _, _, words in found)
    assert "# The generic thing's give." in said  # Includes comments.
    assert "A plain thing holds nothing" in said and "Act on an order that a player gives this thing" in said
    assert len(found) > 1000  # Includes docstring lines.
    wrong = [
        f"{where}: {line.strip()[:50]!r}: {', '.join(note_problems(line, words))}"
        for where, line, words in found
        if note_problems(line, words)
    ]
    assert not wrong, "\n".join(wrong)
    assert note_problems("    # Fail; then stop.", "# Fail; then stop.") == ["a semicolon"]
    assert note_problems("x = 'a;b'  # a quoted ';' is code", "# a quoted ';' is code") == []
    assert note_problems("    # See moot.world.commands, Orders.", "# See moot.world.commands, Orders.") == [
        "a pointer to a Python module, which a builder can't open"
    ]
    assert note_problems("    # " + "word " * 19, "# " + "word " * 19) == ["101 characters, over 100"]


# -- Guides and builtin docstrings --------------------------------------------------------------

# Mechanically enforce the no-semicolon prose rule across hand-written guides and builtin docstrings
# (ignoring code blocks, inline code spans, and URLs). Tone is handled in review.
GUIDE = ROOT / "docs" / "guide"
# Markdown code blocks, inline code spans, and URLs excluded from prose checks.
GUIDE_CODE = re.compile(r"```.*?```|``.*?``|`[^`\n]*`|\w+://\S+", re.S)


def guide_prose() -> Iterator[tuple[str, str]]:
    """Yield ``(source_label, markdown)`` for hand-written guide pages and builtin docstrings.

    Generated reference pages are excluded because their source strings are checked directly.
    """
    for path in sorted(GUIDE.glob("*/*.md")):
        if path.parent.name == "reference" and path.stem in reference.PAGES:
            continue
        yield str(path.relative_to(ROOT)), path.read_text()
    opening = reference.builtins_page().split("\n## ", 1)[0]
    yield "the builtins page's opening, in moot/gateway/reference.py", opening
    for each in reference.builtins():
        yield f"the docstring of {each.name}, in moot/runtime/stubs.py", each.doc


def semicolons(text: str) -> list[str]:
    """Return lines in ``text`` containing a semicolon outside code spans, fences, and URLs."""
    prose = GUIDE_CODE.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)  # Preserve line breaks.
    return [line for line, words in zip(text.split("\n"), prose.split("\n"), strict=True) if ";" in words]


def test_the_guides_and_the_builtins_docstrings_have_no_semicolon_in_their_prose():
    found = list(guide_prose())
    wheres = [where for where, _ in found]
    assert "docs/guide/programming/commands.md" in wheres and "docs/guide/playing/talking.md" in wheres
    assert "docs/guide/reference/slot-types.md" in wheres and "docs/guide/lambdamoo/index.md" in wheres
    assert "docs/guide/reference/commands.md" not in wheres  # Generated from core verbs.
    assert "the docstring of name_of, in moot/runtime/stubs.py" in wheres
    assert len(found) > 100
    wrong = [f"{where}: {line.strip()[:90]!r}" for where, text in found for line in semicolons(text)]
    assert not wrong, "\n".join(wrong)
    assert semicolons("It waits.\nIt waits; then it runs.") == ["It waits; then it runs."]
    code = "Type `;1 + 1` at https://example.com/a;b.\n\n```\n> ;here.name\n```\n``a;b``"
    assert semicolons(code) == []
