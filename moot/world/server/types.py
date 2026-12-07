"""Server constants, configuration dataclasses, and shared helper functions."""

from __future__ import annotations

import ast
import inspect
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from moot.runtime import (
    Frame,
    Outcome,
    is_objref,
    objref,
)
from moot.runtime.prelude import (
    one_line,
)
from moot.world import cron, events, messages
from moot.world.commands import (
    Question,
)
from moot.world.db import DB
from moot.world.errors import (
    InvalidArgument,
    InvalidValue,
    PermissionDenied,
    PropertyNotFound,
    Vetoed,
    WorldError,
)

STUB_CACHE_SIZE = 256  # Maximum objects cached in Server._stubs for type checking.
SYS = 0  # System object ID.
WELCOME = "welcome"  # Hook `#0.welcome(player)` run when a player connects.
WENT_OFFLINE = "went_offline"  # Player hook run when a player fully disconnects.
LOOK = "look"  # Room verb run by Server.look() for newly attached connections.
# Player presence statuses returned by status(): online, idle (quiet >= IDLE_AFTER), away, or offline.
ONLINE, IDLE, AWAY, OFFLINE = "online", "idle", "away", "offline"
IDLE_AFTER = 600.0
AWAY_MSG = "away_msg"  # Player away message property (cleared on the player's next command line).
_EVENT = "event"  # Outbox sentinel indicating a pre-built structured event dict.
RUN = "run"  # Text event key carrying the monotonic run ID.
VIA = "via"  # Text/room event key listing third-party code owners responsible for output.
PARTS = "parts"  # Text event key carrying structured object spans from a Text value.
CARD = "room"  # Legacy room-card event type (superseded by text events with kind="room").
# Text event kind field and room-card metadata keys (`kind="room"`, per-player `status`, per-thing `owner`).
KIND, ROOM_TEXT, STATUS = "kind", "room", "status"
OWNER = "owner"
# Structured inbox-card event key and reserved kind names (server-only).
CARD_KEY = "card"
CARD_KINDS = messages.CARDS
# Character truncation limits for Text output (per line, per block) and legacy room-card descriptions.
LINE_MOST, BLOCK_MOST, DESCRIPTION_MOST = 4000, 16000, 3000
# Object kinds tagged on Text parts based on prototype ancestry.
PLAYER_KIND, THING_KIND, EXIT_KIND, ROOM_KIND = "player", "thing", "exit", "room"
DISCONNECT = "disconnect"  # Event type telling the gateway to close a player's connections.
DISABLED = "Your account is disabled."
DELETED = "Your account is deleted."
QUIT = "Goodbye."
PROMPT, PROMPT_END = "prompt", "prompt_end"  # Event types for ask()/which() prompt start and end.
CHOICES = "choices"  # Prompt/error event key carrying clickable choices for disambiguation.
QUOTA_EVENT = "quota"  # Event sent when a player's object/schedule quota usage changes.
CHANGED_EVENT = "changed"  # Event notifying the task player that an object changed in their task.
REPORTS_EVENT = "reports"  # Event updating online admins with the open report count.
LOCATION_EVENT = "location"  # Event updating a player's current room, exits, and nearby players.
INBOX_EVENT = messages.INBOX_EVENT  # Event updating a player's unread inbox message count.
# DB change kinds that trigger a `changed` event for the player's objects pane (excludes verb code edits).
CHANGED_KINDS = frozenset({"set_value", "add_prop", "remove_prop", "add_verb", "remove_verb"})
# Event types reserved exclusively for server-emitted events (rejected by notify_event()).
WORLD_EVENTS = (
    "error",
    "system",
    DISCONNECT,
    PROMPT,
    PROMPT_END,
    QUOTA_EVENT,
    CHANGED_EVENT,
    REPORTS_EVENT,
    LOCATION_EVENT,
    INBOX_EVENT,
)
ASK_TIMEOUT = 600.0  # Seconds before an unanswered ask()/which() prompt times out.
ABORT = "@abort"  # Input line that cancels a pending ask()/which() prompt.
# First-frame metadata keys for player-typed commands: raw line, disambiguation choices, and bound slots.
LINE_META, CHOSEN_META, SLOTS_META = "line", "chosen", "slots"
INBOX_REFUSED = "manage_inbox() is for the core's inbox commands alone, in a line their player typed"
REPORT_REFUSED = "report() is for the core's @report alone, in a line its player typed"
INBOX_VERB = "show_inbox"  # Core verb checked to detect whether the world core supports inbox commands.
WHICH_NOT_A_CHOICE = '"{answer}" is not one of the choices. Choose one of them, or type a command.'
# Command words that bypass Server.gate (e.g. consent gate) so a player is never trapped.
UNGATED = ("@quit", ABORT, "help")
# Console evaluation prefix (";"), synthetic verb/label names, and frame metadata flag.
EVAL = ";"
EVAL_VERB, EVAL_LABEL, EVAL_META = "eval", "<eval>", "eval"
EVAL_HEAD = f"def {EVAL_VERB}(me, here):\n"
REQUEST_PERMS = "request_perms"  # Frame metadata storing the original caller perms across inherited().
SET_PLAYER = "set_player"  # Frame metadata storing an overridden target player from set_player().
NOT_PROGRAMMER = "Only a programmer can evaluate code."
COMMENT_ONLY = "#{number} starts a comment in Python, so the line did nothing. Write Obj({number}) instead."

# Sandbox wrapper run by Server.make_object() to create an object, write its properties through any
# setters, and invoke its optional `set_up()` hook.
MAKE_OBJECT = """
def make(parent, name, props, where):
    thing = create(parent, location=where)
    has = verbs(thing)
    _write(thing, has, 'name', name)
    for key in props:
        _write(thing, has, key, props[key])
    if 'set_up' in has:
        thing.set_up()
    return thing

def _write(thing, has, key, value):
    # Through its setter, where it answers to one for key (setter_of), which may reshape or refuse the value.
    if key == 'name' and 'set_name' in has:
        thing.set_name(value)
    elif key == 'description' and 'set_description' in has:
        thing.set_description(value)
    elif key.endswith('_msg') and 'set_message' in has:
        thing.set_message(key, value)
    else:
        setprop(thing, key, value)
"""

# Core setter verbs used when editing `name`, `description`, or `*_msg` properties via the editor API.
SETTERS = {"name": "set_name", "description": "set_description"}
SET_MESSAGE, MESSAGE_SUFFIX = "set_message", "_msg"

# Sandbox wrapper run by Server.write_through_setter().
WRITE_THROUGH_SETTER = """
def write_through_setter(what, name, value):
    if name == 'name':
        what.set_name(value)
    elif name == 'description':
        what.set_description(value)
    else:
        what.set_message(name, value)
"""
WRITE_THROUGH_SETTER_VERB = "write_through_setter"

# Sandbox wrappers run by Server.move_object() and Server.connect_exit().
MOVE_OBJECT = """
def move_object(what, where):
    move(what, where)
"""

CONNECT_EXIT = """
def connect_exit(way, source, destination, leave):
    if leave:  # from no room: its room's remove_exit
        room = way.source
        if isa(room, sys.room):
            room.remove_exit(way)
    elif destination is None:  # from source, leading where it does: the room's add_exit
        if not isa(source, sys.room):
            raise ValueError(_title(_name(source)) + ' is not a room.')
        other = source.find_exit(way.direction or way.name)
        if other is not None and other != way:
            raise ValueError('There is already an exit ' + str(way.direction or way.name) + ' from '
                             + _name(source) + '.')
        source.add_exit(way)
    else:
        way.connect(source, destination)
        if 'set_up' in verbs(way):
            way.set_up()  # what its owner's verb asks of it, once it leads somewhere, as @connect calls it

def _name(thing):
    return thing.name if valid(thing) else repr(thing)

def _title(text):
    return text[:1].upper() + text[1:]
"""
CONNECT = "connect"  # Exit verb called by CONNECT_EXIT to link source and destination rooms.
NAME_HOOK = "get_display_name"  # Optional verb returning a dynamic display name for an object.
SHOWN_KEPT = 256  # Maximum dynamic display names cached per player.
SHOWN_NAME_MOST = 200  # Maximum length of a cached dynamic display name.
NOTHING_TO_REPEAT = "There is no line to repeat yet. Type a command, then again repeats it."
NOTHING_TO_FIX = "There is nothing to fix. oops fixes a word in a line the world could not read."
OOPS_WHAT = "Type oops and the word to use instead, such as oops lamp."
NO_WORD_TO_FIX = "The world can't tell which word of your last line is wrong. Type the line again."

# Sandbox wrapper run by Server.exit_named() to query the current room's `find_exit` hook for `@commands`.
EXIT_NAMED = """
def exit_named(line):
    here = player.location
    if not valid(here) or 'find_exit' not in verbs(here):
        return None
    way = here.find_exit(line)
    if not valid(way):
        return None
    try:
        there = way.destination
    except (AttributeError, PermissionError):
        there = None
    if not valid(there):
        return [way, name_of(way), None, '']
    return [way, name_of(way), there, name_of(there)]
"""
EXIT_NAMED_VERB = "exit_named"
ROOT_BEFORE_MOVE = "before_move"  # Root's default before_move hook (only relevant on destination objects).
EXITS_HOOK = "get_display_exits"  # Optional room verb returning the room's displayed exits.
# Properties and change kinds that may invalidate a room's displayed exits in location events.
WAYS = frozenset({"exits", "direction", "obvious", "destination"})
WRITES = frozenset({"set_value", "add_prop", "remove_prop"})
VERB_WRITES = frozenset({"add_verb", "set_verb", "set_verb_code", "remove_verb"})
# Truncation limits for location events (room name, entry labels, and max exits/players listed).
PLACE_NAME_MOST, ENTRY_MOST, ENTRIES_MOST = 200, 80, 30

# Sandbox wrapper run by Server.locate() to emit a location event through room display hooks.
LOCATE = """
def locate():
    _notify_location(player.id)
"""
LOCATE_VERB = "locate"

# Host functions dispatched by Server.call(). _callverb and _inherited push new frames and are
# routed to start_verb() and start_inherited() by the runtime instead.
HOST_CALLS = (
    "_getprop",
    "_setprop",
    "_notify",
    "_create",
    "_move",
    "_parent",
    "_isa",
    "_children",
    "_owner",
    "_is_wizard",
    "_set_wizard",
    "_grants",
    "_set_task_perms",
    "_set_player",
    "_fertile",
    "_set_fertile",
    "_valid",
    "_caller_perms",
    "_request_perms",
    "_suspend",
    "_fail",
    "_emit",
    "_subscribe",
    "_unsubscribe",
    "_fork",
    "_kill_task",
    "_tasks",
    "_schedule",
    "_unschedule",
    "_quota",
    "_commands",
    "_notify_event",
    "_notify_room_event",
    "_notify_location",
    "_invite",
    "_boot_player",
    "_set_disabled",
    "_delete_player",
    "_send_report",
    "_verbs",
    "_properties",
    "_property_info",
    "_verb_info",
    "_add_property",
    "_add_verb",
    "_delete_verb",
    "_set_verb_perms",
    "_name_of",
    "_text_make",
    "_text_fill",
    "_text_list",
    "_text_words",
    "_text_compose",
    "_exits_of",
    "_match_things",
    "_which",
    "_in_reach",
    "_ask",
    "_recycle",
    "_chparent",
    "_chown",
    "_connected_players",
    "_players",
    "_idle_seconds",
    "_connected_seconds",
    "_status",
    "_manage_inbox",
)


def _fixed(recall: Recall, words: str) -> str | None:
    """Return the player's last failed line with ``words`` substituted for its failing word, or ``None``."""
    if recall.oops is None or not words.strip():
        return None
    line, span = recall.oops
    if span is None:
        return None
    start, end = span
    return line[:start] + words.strip() + line[end:]


def _unfixed(recall: Recall) -> str:
    """Return the appropriate error message when ``oops`` cannot fix the previous line."""
    if recall.oops is None:
        return NOTHING_TO_FIX
    return NO_WORD_TO_FIX if recall.oops[1] is None else OOPS_WHAT


@dataclass
class Recall:
    """In-memory per-player command recall state.

    Tracks current pronoun bindings, the last repeatable line (with disambiguation choices) for
    ``again``, any pending disambiguation ``question``, and the last failed line with its
    replaceable word span for ``oops``.
    """

    pronouns: dict[str, tuple[int, ...]] = field(default_factory=dict)
    last: tuple[str, Mapping[str, int]] | None = None
    question: Question | None = None
    oops: tuple[str, tuple[int, int] | None] | None = None


@dataclass(frozen=True)
class Quotas:
    """Default per-owner resource limits.

    Wizards are still subject to ``max_tasks``, but exempt from object and schedule limits.
    """

    max_tasks: int = 20  # Maximum waiting (suspended + forked) tasks per owner.
    max_schedules: int = 10  # Default recurring schedule limit when no per-player or world quota is set.
    min_interval_secs: float = 10.0  # Minimum interval between schedule runs (non-wizards).
    max_failures: int = 3  # Consecutive schedule errors before auto-pausing.
    max_objects: int = 100  # Default owned object limit (excluding self) when no quota override is set.


@dataclass(frozen=True)
class Sizes:
    """Payload size limits for sandbox host calls and player outboxes.

    Inputs exceeding limits raise ``ValueError``. Server-generated output (``print()``, error
    reports) is truncated instead, and outbox overflow past ``max_output`` drops further output
    until the next drain with a single system notice. Sizes are measured in characters or JSON length.
    """

    max_value: int = 64 * 1024  # Property value or fork() argument payload.
    max_event: int = 16 * 1024  # Event data dict passed to emit().
    max_notify: int = 4 * 1024  # Single notify(), fail(), or print() message.
    max_line: int = 1000  # Player command input line (also enforced by gateway Limits.max_line).
    max_name: int = 100  # Property, verb, or event name, task ID, or cron expression.
    max_subscriptions: int = 50  # Distinct event names one object may subscribe to.
    max_report: int = 64 * 1024  # Error traceback report before middle truncation.
    max_output: int = 1024 * 1024  # Total queued outbox characters per player between drains.
    # Direct messaging limits (moot.world.messages): message length, inbox capacity, hourly rate.
    max_message: int = 2000
    max_inbox: int = 500
    messages_per_hour: int = 30


DEFAULT_QUOTA = "default_quota"  # DB meta key for the world's default object quota.
QUOTA_OBJECTS = "quota_objects"  # Player property overriding the default object quota.
DEFAULT_SCHEDULES = "default_schedules"  # DB meta key for the world's default schedule quota.
QUOTA_SCHEDULES = "quota_schedules"  # Player property overriding the default schedule quota.


def objects_owned(db: DB, owner: int) -> int:
    """Count objects owned by ``owner``, excluding ``owner`` itself."""
    return sum(1 for oid, o in db.objects.items() if o["owner"] == owner and oid != owner)


def quota_number(value: Any) -> int | None:
    """Validate ``value`` as an integer quota in ``[0, MAX_QUOTA]``, or return ``None``."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_QUOTA:
        return None
    return value


MAX_QUOTA = 1_000_000  # Upper bound for object and schedule quotas.

# Server-managed timestamp properties declared on sys.player.
LAST_CONNECT, LAST_DISCONNECT = "last_connect_time", "last_disconnect_time"


def write_time(db: DB, player: int, name: str, when: float) -> bool:
    """Write ``int(when)`` to ``player``'s ``LAST_CONNECT`` or ``LAST_DISCONNECT`` property.

    Creates/updates an owned property record on ``player`` with the defining prototype's owner and
    permissions so players cannot overwrite it. Returns False if ``player`` is invalid, core-locked,
    not descended from ``sys.player``, or does not inherit ``name`` from an ancestor.
    """
    if not db.valid(player) or not db.valid(SYS) or db.core_locked(player):
        return False
    proto = _ref_id(db.get_value(SYS, "player"))
    if proto is None or proto == player or not db.valid(proto) or proto not in db.ancestors(player):
        return False
    try:
        definer = db.definer(player, name)
    except PropertyNotFound:
        return False
    if definer == player:  # Skip if defined directly on the player instead of inherited from core.
        return False
    record = db.objects[definer]["props"][name]
    db.add_prop(player, name, int(when), owner=record["owner"], perms=record["perms"])
    return True


def _a_time(value: Any) -> bool:
    """Return True if ``value`` is a finite non-boolean numeric timestamp."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def task_owner(record: dict) -> int:
    """Return the owning object ID of a waiting task record (forker's or top frame's perms)."""
    if "fork" in record:
        return record["fork"]["perms"]
    frames = record.get("frames") or []
    return frames[-1]["meta"].get("perms", record["player"]) if frames else record["player"]


SCHEDULE_ID = "schedule-"  # Synthetic ID prefix for schedules in the task inspector.


def schedule_id(schedule: dict) -> str:
    """Build a synthetic task-inspector ID (``schedule-<obj>-<verb>``) distinct from task UUIDs."""
    return f"{SCHEDULE_ID}{schedule['obj']}-{schedule['verb']}"


def parse_schedule_id(text: str) -> tuple[int, str] | None:
    """Parse ``schedule-<obj>-<verb>`` back into ``(obj, verb)``, or return ``None``."""
    if not text.startswith(SCHEDULE_ID):
        return None
    number, _, verb = text.removeprefix(SCHEDULE_ID).partition("-")
    if not (number.isascii() and number.isdigit() and len(number) <= 18 and verb.isidentifier()):
        return None
    return int(number), verb


def _next_run(schedule: dict, now: float) -> float:
    """Compute the next scheduled run timestamp after ``now`` without catching up missed runs."""
    if schedule["cron"] is not None:
        return cron.parse(schedule["cron"]).next_after(now)
    step = schedule["interval_secs"]
    after = schedule["next_run"] + step
    return after if after > now else now + step  # Skip missed intervals instead of firing repeatedly.


def _oid(v: Any) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise InvalidArgument(f"expected an object id, not {type(v).__name__}")
    if v.bit_length() >= 64:  # Reject oversized ints before formatting or DB lookup.
        raise InvalidValue("an object id fits in 64 bits")
    return v


def _str(v: Any, what: str = "name", limit: int | None = None) -> str:
    if not isinstance(v, str):
        raise InvalidArgument(f"{what} must be a str, not {type(v).__name__}")
    if limit is not None and len(v) > limit:  # Enforce length before echoing the string in errors.
        raise InvalidValue(f"{what} is {len(v)} characters long, and may be {limit} at most")
    return v


def _seconds(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise InvalidArgument(f"{what} must be a number of seconds, not {type(v).__name__}")
    try:
        seconds = float(v)
    except OverflowError:
        raise InvalidValue(f"{what} is too many seconds") from None
    if not math.isfinite(seconds) or seconds < 0:
        raise InvalidValue(f"{what} cannot be {v} seconds")
    return seconds


def _contents(value: Any) -> list:
    """Return ``value`` as a shallow list copy, or an empty list if it is not a list."""
    return list(value) if isinstance(value, list) else []


def _cut(text: str, limit: int) -> str:
    """Truncate the middle of ``text`` if it exceeds ``limit`` characters, noting how many were cut."""
    if len(text) <= limit:
        return text
    half = max(limit // 2, 1)
    return f"{text[:half]}\n[... {len(text) - 2 * half} characters cut ...]\n{text[-half:]}"


def _choices(things: Sequence[int], name: Callable[[int], str]) -> list[dict] | None:
    """Format up to ``ENTRIES_MOST`` disambiguation candidates as ``[{"id", "name"}]``, else ``None``."""
    if not things or len(things) > ENTRIES_MOST:
        return None
    return [{"id": t, "name": name(t)} for t in things]


def _short(text: str, most: int) -> str:
    """Truncate ``text`` to at most ``most`` characters, appending ``...`` when truncated."""
    return text if len(text) <= most else text[: most - 3] + "..."


def _ref_id(v: Any) -> int | None:
    return v["__obj__"] if is_objref(v) else None


def _ref(oid: int | None) -> dict | None:
    return None if oid is None else objref(oid)


@dataclass
class _Handling:
    """State for an active event handler call: whether it is in scope, the wire event, and any veto."""

    in_scope: bool
    wire: dict
    vetoed: str | None = None


def setter_of(name: str) -> str | None:
    """Return the core setter verb for ``name`` (``name``, ``description``, or ``*_msg``), else ``None``."""
    if name in SETTERS:
        return SETTERS[name]
    return SET_MESSAGE if name.endswith(MESSAGE_SUFFIX) else None


def _refusal(outcome: Outcome) -> WorldError:
    """Convert a non-``done`` sandbox task ``outcome`` from an API wrapper into a ``WorldError``."""
    kind, detail = outcome
    if kind == "failed":
        return Vetoed(str(detail))
    if kind == "suspended":
        return InvalidValue("a verb it ran suspended, so it was stopped")
    last = str(detail).split("\n")[-1]
    exc, _, message = last.partition(": ")
    if exc == "PermissionError":
        return PermissionDenied(message or last)
    return InvalidValue(message or last)


def _passes(frame: Frame) -> int:
    """Return the effective player ID propagated from ``frame`` to callees (respecting ``set_player()``)."""
    return frame.meta.get(SET_PLAYER, frame.player)


def _author(frame: Frame) -> int:
    """Return the original verb owner for ``frame``, even after ``set_task_perms()``."""
    return frame.meta.get("owner", frame.meta["perms"])


# Suffix appended when a print() or Text line is truncated.
CUT = " [cut]"


def _told(text: str, message: str) -> bool:
    """Return True if ``text`` (or any line of it, possibly truncated) echoes exception ``message``."""
    forms = {message, one_line(message)}
    forms.discard("")
    if not forms:
        return False
    if text in forms:
        return True
    for line in text.split("\n") if "\n" in text else (text,):
        if line in forms:
            return True
        if line.endswith(CUT) and len(line) > len(CUT):
            head = line[: -len(CUT)]
            if any(form.startswith(head) for form in forms):
                return True
    return False


def _origin(frame: Frame, line: int | None) -> dict | None:
    """Build error origin metadata ``{"object", "verb", "line"}``, or ``None`` for console eval frames."""
    if EVAL_META in frame.meta:
        return None
    return {"object": frame.meta.get("definer", frame.this), "verb": frame.verb, "line": line}


def eval_source(code: str) -> tuple[str, bool]:
    """Wrap console ``code`` in ``def eval(me, here):`` and return ``(source, returns_repr)``.

    If the last statement is an expression, wraps it in ``return repr((...))`` so its sandbox repr
    is returned (using UTF-8 byte offsets from ``ast``). Raises ``SyntaxError`` with line/column
    numbers adjusted back to ``code``.
    """
    lines = ["    " + line for line in code.split("\n")]
    if all(not line.strip() or line.strip().startswith("#") for line in lines):
        lines.append("    pass")  # Ensure comment-only input still produces a valid function body.
    try:
        tree = _parse(EVAL_HEAD + "\n".join(lines))
    except SyntaxError as e:
        e.filename = EVAL_LABEL
        if e.lineno is not None and e.lineno > 1:  # Adjust line/column offsets back to user code.
            e.lineno -= 1
            e.end_lineno = None if e.end_lineno is None else e.end_lineno - 1
            if e.text is not None and e.text.startswith("    "):
                e.text = e.text[4:]
                e.offset = None if e.offset is None else max(e.offset - 4, 1)
                e.end_offset = None if e.end_offset is None else max(e.end_offset - 4, 1)
        raise
    fn = tree.body[0]
    assert isinstance(fn, ast.FunctionDef)
    last = fn.body[-1]
    if not isinstance(last, ast.Expr) or last.end_lineno is None:
        return EVAL_HEAD + "\n".join(lines) + "\n", False
    first, end = last.lineno - 2, last.end_lineno - 2  # Line indices relative to `lines`.
    shown = list(lines)
    tail = shown[end].encode()
    shown[end] = (tail[: last.end_col_offset] + b"))" + tail[last.end_col_offset :]).decode()
    head = shown[first].encode()
    shown[first] = (head[: last.col_offset] + b"return repr((" + head[last.col_offset :]).decode()
    source = EVAL_HEAD + "\n".join(shown) + "\n"
    try:
        _parse(source)
    except SyntaxError:  # Fall back to executing unwrapped if expression cannot be wrapped in repr((...)).
        return EVAL_HEAD + "\n".join(lines) + "\n", False
    return source, True


def _parse(source: str) -> ast.Module:
    """Parse ``source`` with ``ast.parse``, turning value/memory/recursion errors into ``SyntaxError``."""
    try:
        return ast.parse(source, EVAL_LABEL)
    except SyntaxError:
        raise
    except (ValueError, RecursionError, MemoryError) as e:
        raise SyntaxError(str(e) or type(e).__name__) from None


def _repr(value: Any) -> str:
    """Format a MOO value like the sandbox ``repr()``, rendering object refs as ``#id``."""
    if is_objref(value):
        return f"#{value['__obj__']}"
    if isinstance(value, list):
        return "[" + ", ".join(_repr(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k!r}: {_repr(v)}" for k, v in value.items()) + "}"
    return repr(value)


def _asked(record: dict) -> int | None:
    """Return the player ID prompted by waiting task ``record``, or ``None``."""
    asked = record.get("prompt")
    return asked.get("player") if isinstance(asked, dict) else None


def _arity(fn: Callable) -> int:
    """Return the number of arguments host handler ``fn`` accepts after its ``frame`` parameter."""
    return len(inspect.signature(fn).parameters) - 1


def _carry_depth(caller: Frame, callee: Frame) -> Frame:
    """Propagate ``caller``'s event emission nesting depth onto ``callee``."""
    if events.DEPTH in caller.meta:
        callee.meta[events.DEPTH] = caller.meta[events.DEPTH]
    return callee
