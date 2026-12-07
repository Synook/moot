"""Core library object declarations, bundled package definitions, and shared verb helpers."""

from __future__ import annotations

import ast
import re
import textwrap
from dataclasses import dataclass, field
from typing import Any

from moot.world.db import LOCKED

_DEF = re.compile(r"^def (\w+)\(", re.M)


@dataclass(frozen=True)
class Verb:
    """Verb source code, named after its first function, along with its command patterns.

    Core verbs default to ``rx`` so any player can read and call them.
    """

    name: str
    code: str
    commands: tuple[str, ...] = ()
    perms: str = "rx"


def verb(code: str, *commands: str, perms: str = "rx") -> Verb:
    """Build a ``Verb`` from indented source code in a Python string."""
    code = textwrap.dedent(code).strip("\n") + "\n"
    found = _DEF.search(code)
    if found is None:
        raise ValueError(f"verb source defines no function:\n{code}")
    return Verb(found.group(1), code, commands, perms)


# Shared helper for commands whose slot accepts an object. A slot can match any object by ID
# (such as #12) regardless of location (see moot.world.commands), so each command must decide how
# to handle out-of-reach objects. The in_reach() builtin applies the parser's reachability rule:
# the player, their inventory, the room, its contents, its exits, and objects inside containers
# here that expose their contents (such as "note on desk").
REACH = """
    def _location(thing):
        # Return thing's location, or None if it is nowhere or has no location property (like sys).
        try:
            return thing.location
        except AttributeError:
            return None

    def _not_here(thing):
        # Refuse an out-of-reach object with the same message the parser uses for an unmatched slot.
        fail('I see no "' + repr(thing) + '" here.')
"""

# Shared helper for commands that take a list of objects via a <things> slot (see
# moot.world.commands), such as a container's put and take ... from commands. Each verb processes
# objects one by one, announces each success as it happens, and reports deduplicated refusals on
# separate lines (preserving each refuser's attribution tag). For "all" queries (_all_said), the
# verb filters out ineligible objects up front. If nothing succeeded and there was a single
# refusal, it re-raises that refusal directly so single-object commands preserve the original
# message. The player's take, drop, and give inline this logic in moot.core.things to save call
# overhead.
LISTS = """
    def _all_said():
        words = argstr.split()
        return len(words) > 0 and words[0].lower() == 'all'

    def _report(player, done, refused):
        said = []
        for text in refused:
            if text not in said:
                said.append(text)
        if not done and len(said) == 1:
            fail(said[0])  # re-raise directly so the refusal keeps its original attribution
        for text in said:
            # Print each refusal on its own line so it keeps the refuser's attribution tag.
            player.tell(one_line(text))
        if not done:
            fail('')  # nothing succeeded, so end the task quietly
"""

# Shared helper for commands that add, remove, and list features. @messages also uses _numbered
# to format object names in error messages.
FEATURES = """
    def _features(player):
        # Return the player's valid features, skipping any that were recycled.
        held = player.features
        return [f for f in held if valid(f)] if isinstance(held, list) else []

    def _title(text):
        return text[:1].upper() + text[1:]

    def _numbered(thing):
        # Format thing with its name and ID for error messages (for example, "social poses #10")
        # as a Text so the object name stays marked.
        return make_text('{thing} {number}', thing=thing if valid(thing) and name_of(thing) else 'it',
                         number=repr(thing))
"""

# Shared helper for key-locking commands (@lock <thing> with <key> and @lock here with <key>).
# Parses comma-separated key references and formats them for display (e.g. "brass key (#12) or
# silver key (#13)").
KEYS = """
    def _keys(player, text):
        # Parse comma-separated key references from text. Each entry can be "me", "here", an object
        # ID like #12, or an object carried by the player or in the room. If several objects match,
        # which() asks the player to choose. Returns one Obj for a single key, or a list when
        # multiple keys are given (any one of them unlocks the object).
        here = player.location
        found = []
        for part in text.split(','):
            words = ' '.join(part.split())
            if not words:
                continue
            if words.lower() == 'me':
                one = player
            elif words.lower() == 'here' and here is not None:
                one = here
            elif words[:1] == '#' and words[1:].isdigit() and len(words) <= 19:
                one = Obj(int(words[1:]))
                if not valid(one):
                    fail('There is no ' + words + '.')
            else:
                things = player.contents + (here.contents if here is not None else [])
                one = which(words, things)
                if one is None:
                    fail('I see no "' + words + '" here.')
            if one not in found:
                found.append(one)
        if not found:
            fail('Name a key: something you carry or that is here, me, or #12.')
        if len(found) > 20:
            fail('A lock takes 20 keys at most.')
        return found[0] if len(found) == 1 else found

    def _key_names(key):
        # Format key or keys as a Text list with IDs (such as "brass key (#12) or silver key (#13)").
        # english_list() preserves Text markup when given Text items.
        keys = key if isinstance(key, list) else [key]
        named = [make_text('{key} ({number})', key=k, number=repr(k)) if valid(k) else repr(k) for k in keys]
        return english_list(named, 'or')
"""

# Shared helper for verbs that send one message to the acting player and another to the room.
SAY_MSG = """
    def _say(player, thing, msg, omsg, fields, also=None):
        # Tell the player thing's msg and announce omsg to everyone else in the room, filling in
        # fields and the player's name and pronouns. Pass also to exclude another object from the
        # announcement (for example, a recipient who gets their own message).
        _tell(player, thing.message(msg, fields, player), thing.message(omsg, fields, player), also)

    def _tell(player, text, otext, also=None):
        # Tell the player text and announce otext to the room, excluding also. Empty strings are
        # skipped.
        if text:
            player.tell(text)
        here = player.location
        if otext and here is not None:
            here.announce(otext, [player] if also is None else [player, also])

    def _refusal(thing, name, fields, player, default):
        # Return thing's message for name, or default if that message is empty.
        return thing.message(name, fields, player) or default
"""

# Preamble prepended to command verbs that act on behalf of the player who typed them. When a
# player types a command, caller == player. This guard rejects indirect calls from another player's
# verb or an event handler (such as a room's entered hook calling say or take for a visitor).
# Overrides that call inherited() preserve the original caller (see moot.world.server), so a
# custom say override still works for a typing player while an indirect call from entered fails.
GUARD = (
    "    if caller != player:\n"
    "        raise PermissionError(repr(caller) + ' may not ' + verb + ' for ' + repr(player))\n"
)

# Shared helper for verbs that fail with a custom ownership message (such as "It isn't yours.").
# Core-locked objects refuse wizards too with a specific PermissionError message (see
# moot.world.db), so we preserve that wording rather than blaming ownership.
REFUSED = """
    def _refused(error, text):
        # Fail with text, unless error is a core-lock refusal. Core locks refuse wizards too, so
        # keep the lock error's explanation instead of saying the object isn't yours.
        why = str(error)
        fail(why if why.endswith(LOCKED_WORDS) else text)
""".replace("LOCKED_WORDS", repr(LOCKED))

# Shared helper for commands that update names, descriptions, or messages via object setters
# (moot.core.root). Checks write permission before calling the setter, matching the editor's check
# (moot.world.editing.check_write), so unauthorized callers cannot trigger custom setter overrides.
WRITABLE = """
    def _writable(who, thing, name):
        # Return whether who can write thing's property name: true if it has the w flag, who owns
        # it, or who is a wizard. Returns None if the property does not exist, or False if
        # property_info() denies access.
        try:
            info = property_info(thing, name)
        except AttributeError:
            return None
        except PermissionError:
            return False
        return 'w' in info['perms'] or info['owner'] == who or is_wizard(who)
"""

# Shared helper for huh verbs (room.huh, sys.huh, and the echoing hall's huh) that act on an
# unmatched input line. Although GUARD preserves caller across inherited() calls, an override could
# pass fabricated text to inherited(). We therefore act with the player's permissions only when the
# call comes directly from the server (caller_perms() == player) or a wizard's verb; otherwise we
# use the overriding verb owner's permissions. sys.huh's _set_message also checks that the player
# themselves has permission, so an override cannot grant a visitor extra privileges.
ASKER = """
    def _asker(player):
        # Return whose permissions should apply to the input line. If the server or a wizard's verb
        # forwarded it, use the player's permissions. Otherwise a custom override passed the line
        # on, so use that override owner's permissions.
        who = caller_perms()
        return player if who == player or is_wizard(who) else who
"""


def command(code: str, *commands: str) -> Verb:
    """Build a player-guarded ``Verb`` by inserting ``GUARD`` right after the function docstring."""
    code = textwrap.dedent(code).strip("\n") + "\n"
    func = next(node for node in ast.parse(code).body if isinstance(node, ast.FunctionDef))
    first = func.body[0]
    at = (
        first.end_lineno
        if isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
        else first.lineno - 1
    )
    lines = code.splitlines(keepends=True)
    return verb("".join(lines[:at]) + GUARD + "".join(lines[at:]), *commands)


@dataclass(frozen=True)
class Prop:
    """Property default value and permission flags (used when perms differ from ``r``)."""

    value: Any
    perms: str


def rc(value: Any) -> Prop:
    """Declare an ``rc`` property whose value is owned by each child object's owner.

    The ``c`` flag (see ``moot.world.permissions``) lets an object's owner modify the
    property even though a wizard owns the prototype definition.
    """
    return Prop(value, "rc")


def declared(value: Any) -> tuple[Any, str]:
    """Extract ``(default, perms)`` from a prototype ``props`` entry (defaulting perms to ``r``)."""
    return (value.value, value.perms) if isinstance(value, Prop) else (value, "r")


_NO_DEFAULT = object()


def declare(kind: str, description: str, default: Any = _NO_DEFAULT) -> dict:
    """Declare a builder-editable property of type ``kind`` for the UI form.

    ``description`` explains the property in plain language for non-programmers.
    See ``moot.world.editing`` for supported types.
    """
    out = {"type": kind, "description": description}
    if default is not _NO_DEFAULT:
        out["default"] = default
    return out


def message(default: str, description: str) -> dict:
    """Declare a customizable ``str`` message property shown in UI forms and ``@messages``."""
    return declare("str", description, default=default)


@dataclass(frozen=True)
class Prototype:
    """Definition of a wizard-owned prototype object registered on ``sys.<key>``.

    ``props`` maps property names to default values (default perms ``r``; wrap in
    ``rc(default)`` so each instance's owner can edit it). ``parent`` is the parent
    prototype's key, or ``None`` for ``#1`` (root). ``declarations`` defines the
    builder-editable properties exposed in UI forms, and ``gallery`` controls whether
    the prototype appears in the creation gallery. Command sets (``moot.core.sets``)
    also use this dataclass as children of root.
    """

    key: str
    name: str
    description: str
    parent: str | None = None
    props: dict[str, Any] = field(default_factory=dict)
    verbs: tuple[Verb, ...] = ()
    declarations: dict[str, dict] = field(default_factory=dict)
    gallery: bool = False


@dataclass(frozen=True)
class Package:
    """Definition of an optional bundled prototype package (see ``moot.bundled``).

    ``key`` is the package identifier (such as ``containers``) and ``version`` increments
    on each release that modifies it. ``prototypes`` lists its fertile objects in creation
    order (each after its parent), and ``kinds`` lists keys registered in ``sys.kinds`` for
    ``@create``. ``versions``, ``shipped``, and ``retired`` track package fingerprints,
    historical verb fingerprints, and removed verbs/properties for upgrades (see
    ``moot.core.upgrade`` and ``moot.core.world.install_package``).
    """

    key: str
    version: int
    description: str
    prototypes: tuple[Prototype, ...]
    kinds: tuple[str, ...] = ()
    versions: dict[int, str] = field(default_factory=dict)
    shipped: dict[str, tuple[str, ...]] = field(default_factory=dict)
    retired: dict[str, tuple[str, ...]] = field(default_factory=dict)
