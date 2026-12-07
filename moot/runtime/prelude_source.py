"""Sandboxed Python prelude source strings fed into Monty verb frames.

Defines ``PRELUDE``, ``TEXT_OVERRIDES``, ``PRONOUN_WORDS``, ``ONE_LINE``, and
``WRAP`` along with host-side copies of ``one_line`` and ``pronoun_words``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# Named pronoun sets recognized by fill(), in field order: {they}, {them}, {their},
# {theirs}, {themself}. Keep in sync with the guide's Message fields table (checked by
# tests/gateway/test_guide_building_and_playing.py). PRONOUN_LETTERS and PRONOUN_LONGEST
# also govern custom pronoun validation in core @pronouns.
PRONOUN_FIELDS = ("they", "them", "their", "theirs", "themself")
PRONOUN_SETS = {
    "they": ("they", "them", "their", "theirs", "themself"),
    "she": ("she", "her", "her", "hers", "herself"),
    "he": ("he", "him", "his", "his", "himself"),
    "it": ("it", "it", "its", "its", "itself"),
}
PRONOUN_LETTERS = "abcdefghijklmnopqrstuvwxyz'-"  # allowed characters in custom pronoun words
PRONOUN_LONGEST = 20  # max characters per custom pronoun word

# Shared parser for pronoun values, embedded in PRELUDE (as _fill_words) and core verbs.
PRONOUN_WORDS = (
    """
def _pronoun_words(value):
    # The five words of a pronouns value, or None. The value is a set's name, such as she, or the
    # words with / between, such as she/her or ze/zir/zir/zirs/zirself.
    if not isinstance(value, str):
        return None
    sets = PRONOUN_SETS
    parts = [p.strip() for p in value.strip().lower().split('/')]
    known = sets.get(parts[0])
    if known is not None and len(parts) <= 5 and list(known[:len(parts)]) == parts:
        return list(known)
    if len(parts) != 5:
        return None
    for part in parts:
        if not part or len(part) > PRONOUN_LONGEST or not all(c in PRONOUN_LETTERS for c in part):
            return None
    return parts
""".replace("PRONOUN_SETS", repr({k: list(v) for k, v in PRONOUN_SETS.items()}))
    .replace("PRONOUN_LONGEST", str(PRONOUN_LONGEST))
    .replace("PRONOUN_LETTERS", repr(PRONOUN_LETTERS))
)

# Characters collapsed by one_line(): all str.splitlines() line breaks become single
# spaces, and Unicode bidirectional controls (which can visually reorder text) are dropped
# alongside standard ASCII/C1 control characters.
LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
BIDI_CONTROLS = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"

# Shared one_line() source for both the prelude and host (below). Iterates character by
# character because Monty's str.splitlines() only splits on \n and \r.
ONE_LINE = """
def one_line(text):
    text = text if isinstance(text, str) else str(text)
    if text.isprintable():
        return text
    out = []
    gap = False
    for c in text:
        if c in LINE_BREAKS:
            gap = True
            continue
        code = ord(c)
        if code < 32 or 127 <= code < 160 or c in BIDI_CONTROLS:
            continue
        if gap:
            out.append(' ')
            gap = False
        out.append(c)
    if gap:
        out.append(' ')
    return ''.join(out)
""".replace("LINE_BREAKS", repr(LINE_BREAKS)).replace("BIDI_CONTROLS", repr(BIDI_CONTROLS))


def _host_one_line() -> Callable[[object], str]:
    space: dict[str, Any] = {}
    exec(ONE_LINE, space)  # execute the exact prelude source so host and sandbox match
    return space["one_line"]


# Host copy of one_line(): collapses line breaks to spaces and strips control and bidi
# characters. Used for object names (name_of(), DB.name) and exit labels (exits_of()).
one_line = _host_one_line()

# Prelude variant of one_line() also accepts Text values (delegating to _text_make);
# the host version handles strings only.
_ONE_LINE_STR = "    text = text if isinstance(text, str) else str(text)\n"
_ONE_LINE_TEXT = (
    "    if not isinstance(text, str):\n"
    "        if isinstance(text, dict) and '__text__' in text or type(text).__name__ == 'Text':\n"
    "            return _wrap(_text_make(text, True))\n"
    "        text = str(text)\n"
)
assert _ONE_LINE_STR in ONE_LINE

# Bounds for sandbox-side Text construction (keeping Obj instances inside the sandbox):
# english_list() builds Text directly for up to LISTED_MOST objects and conjunctions up
# to CONJUNCTION_MOST chars (within Sizes.max_value / max_name). Object IDs must fit
# within signed 64-bit integers (matching moot.runtime.values.check_oid).
ID_LIMIT = 2**63
LISTED_MOST = 400
CONJUNCTION_MOST = 20

# Sandbox wrapper for values arriving from the host: converts object refs to Obj and
# events to Event. In SLIM_PRELUDE, tagged texts ({'__text__': ...}) remain plain dicts.
WRAP = """
def _wrap(v):
    if isinstance(v, dict):
        if len(v) == 1 and '__obj__' in v:
            return Obj(v['__obj__'])
        if len(v) == 1 and '__event__' in v and isinstance(v['__event__'], dict):
            return _event(v['__event__'])
        return {k: _wrap(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_wrap(x) for x in v]
    return v
"""
_WRAP_EVENT = "            return _event(v['__event__'])\n"
assert _WRAP_EVENT in WRAP

# Overrides appended after ON_DEMAND definitions when a frame loads Text. Replaces
# _wrap, _text_listing, and fail with Text-aware versions, plus compact helpers that
# send encoded part lists (ints and small lists) to _text_words/_text_compose so Obj
# proxies avoid crossing the sandbox boundary. Kept comment-free and minimal because
# dumped Text frames embed all fed source.
#
# _text_held encodes parts as str, int (Obj id), [id] (capitalized), or [id, words]
# (link), returning None if any part needs host validation or adjacent-string merging.
# _text_of constructs a Text from encoded parts, fetching rendered words via _text_words
# unless already provided. _text_listing handles Obj-only lists locally and falls back
# to _text_list otherwise.
_WRAP_TEXT = """\
        if len(v) == 1 and '__text__' in v:
            parts = _wrap(v['__text__'])
            held = _text_held(parts, True) if isinstance(parts, list) else None
            return Text(parts) if held is None else _text_of(held)
"""
TEXT_OVERRIDES = (
    WRAP.replace(_WRAP_EVENT, _WRAP_EVENT + _WRAP_TEXT).lstrip("\n")
    + """
def _text_of(held, words=None):
    made = Text()
    made.parts = [p if isinstance(p, str) else Obj(p) if isinstance(p, int) else
                  {'obj': Obj(p[0]), 'capital': True} if len(p) < 2 else {'obj': Obj(p[0]), 'words': p[1]}
                  for p in held]
    made._words = _text_words(held) if words is None else words
    return made

def _text_listing(words, conjunction):
    parts, last = [], len(words) - 1
    for i in range(len(words)):
        if not isinstance(words[i], Obj):
            return _wrap(_text_list(words, conjunction))
        parts += [', ' if i < last else ' ' + conjunction + ' ', words[i]] if i else [words[i]]
    held = _text_held(parts) if len(conjunction) <= CONJUNCTION_MOST and len(words) <= LISTED_MOST else None
    return _wrap(_text_list(words, conjunction)) if held is None else _text_of(held)

def _text_held(parts, joined=False):
    held = []
    for part in parts:
        if isinstance(part, str):
            if joined and (not part or held and isinstance(held[-1], str)):
                return None
            held.append(part)
            continue
        tail = None
        if isinstance(part, dict) and len(part) == 2:
            tail = [] if part.get('capital') is True else [part.get('words')]
            part = part.get('obj')
        n = part.id if isinstance(part, Obj) else None
        if type(n) is not int or abs(n) >= ID_LIMIT or tail and not isinstance(tail[0], str):
            return None
        held.append(n if tail is None else [n] + tail)
    return held

def fail(message):
    _fail(message if isinstance(message, dict) or isinstance(message, Text) else str(message))
""".replace("CONJUNCTION_MOST", str(CONJUNCTION_MOST))
    .replace("LISTED_MOST", str(LISTED_MOST))
    .replace("ID_LIMIT", str(ID_LIMIT))
)


def _host_pronoun_words() -> Callable[[object], list[str] | None]:
    space: dict[str, Any] = {}
    exec(PRONOUN_WORDS, space)  # execute the exact prelude source so host and sandbox match
    return space["_pronoun_words"]


# Host copy of _pronoun_words(), used when filling pronouns in host-rendered Texts.
pronoun_words = _host_pronoun_words()

PRELUDE = (
    """
class Obj:
    def __init__(self, id):
        self.id = id
    def _get(self, name):
        return _wrap(_getprop(self.id, name))
    def _set(self, name, value):
        _setprop(self.id, name, _unwrap(value))
        return value
    def _call(self, *args, **kwargs):
        if not args:
            raise TypeError('an object is called with the name of a verb')
        return _wrap(_callverb(self.id, args[0], _unwrap(list(args[1:])), _unwrap(kwargs)))
    def __call__(self, *args, **kwargs):
        return self._call(*args, **kwargs)
    def __eq__(self, other):
        return isinstance(other, Obj) and other.id == self.id
    def __ne__(self, other):
        return not self.__eq__(other)
    def __hash__(self):
        return self.id
    def __repr__(self):
        return '#' + str(self.id)

WRAP_HERE

def _unwrap(v):
    if isinstance(v, Obj):
        return {'__obj__': v.id}
    if isinstance(v, Event):
        return {'__event__': {'name': v.name, 'actor': _unwrap(v.actor), 'subject': _unwrap(v.subject),
                              'data': _unwrap(v.data)}}
    if isinstance(v, dict):
        return {k: _unwrap(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_unwrap(x) for x in v]
    if isinstance(v, tuple):
        return [_unwrap(x) for x in v]
    return v

def _text_listing(words, conjunction):
    return _wrap(_text_list(words, conjunction))

def notify(who, text):
    _notify(who.id, text if isinstance(text, dict) or type(text).__name__ == 'Text' else str(text))

def notify_event(who, event):
    _notify_event(who.id, _unwrap(event))

def notify_room_event(room, event):
    _notify_room_event(room.id, _unwrap(event))

def notify_location(where):
    if not isinstance(where, Obj):
        raise TypeError('notify_location() needs an object, not ' + type(where).__name__)
    _notify_location(where.id)

def suspend(seconds=0):
    return _suspend(seconds)

def create(parent, owner=None, location=None):
    return _wrap(_create(None if parent is None else parent.id, None if owner is None else owner.id,
                         None if location is None else location.id))

def fertile(obj):
    return _fertile(obj.id)

def set_fertile(obj, flag):
    _set_fertile(obj.id, flag)

def move(what, where):
    _move(what.id, None if where is None else where.id)

def valid(obj):
    return isinstance(obj, Obj) and _valid(obj.id)

def parent(obj):
    return _wrap(_parent(obj.id))

def isa(obj, ancestor):
    if not isinstance(ancestor, Obj):
        raise TypeError('isa() needs an object as the ancestor, not ' + type(ancestor).__name__)
    if obj is None:
        return False
    if not isinstance(obj, Obj):
        raise TypeError('isa() needs an object, not ' + type(obj).__name__)
    return _isa(obj.id, ancestor.id)

def children(obj):
    return _wrap(_children(obj.id))

def owner(obj):
    return _wrap(_owner(obj.id))

def is_wizard(obj):
    return _is_wizard(obj.id)

def set_wizard(obj, flag):
    if not isinstance(obj, Obj):
        raise TypeError('set_wizard() needs an object, not ' + type(obj).__name__)
    _set_wizard(obj.id, flag)

def grants(obj):
    if not isinstance(obj, Obj):
        raise TypeError('grants() needs an object, not ' + type(obj).__name__)
    return _grants(obj.id)

def has_grant(obj, name):
    held = grants(obj)
    return 'wizard' in held or name in held

def set_task_perms(who):
    _set_task_perms(who.id)

def set_player(who):
    if not isinstance(who, Obj):
        raise TypeError('set_player() needs a player, not ' + type(who).__name__)
    _set_player(who.id)

def caller_perms():
    return _wrap(_caller_perms())

def request_perms():
    return _wrap(_request_perms())

def inherited(*args, **kwargs):
    return _wrap(_inherited(_unwrap(list(args)), _unwrap(kwargs)))

Failure = SystemExit  # what fail() raises: SystemExit, as Monty has no class inheritance (FAILURE)

def fail(message):
    _fail(message if isinstance(message, dict) else str(message))

sys = Obj(0)

def getprop(obj, name):
    if not isinstance(obj, Obj):
        raise TypeError('getprop() needs an object, not ' + type(obj).__name__)
    return obj._get(name)

def setprop(obj, name, value):
    if not isinstance(obj, Obj):
        raise TypeError('setprop() needs an object, not ' + type(obj).__name__)
    obj._set(name, value)

_EVENT_FIELDS = ('name', 'actor', 'subject', 'data')

class Event:
    def __init__(self, name, actor, subject, data):
        self.name = name
        self.actor = actor
        self.subject = subject
        self.data = data
        for key in data:
            if _event_attribute(key):
                setattr(self, key, data[key])
    def __repr__(self):
        return '<' + str(self.name) + ' event from ' + repr(self.actor) + ' about ' + repr(self.subject) + '>'

def _event_attribute(key):
    return isinstance(key, str) and key.isidentifier() and key[0] != '_' and key not in _EVENT_FIELDS

def _event(e):
    data = _wrap(e.get('data'))
    data = data if isinstance(data, dict) else {}
    return Event(e.get('name'), _wrap(e.get('actor')), _wrap(e.get('subject')), data)

def emit(*args, **data):
    # Not emit(name, /, **data): Monty rejects a keyword named like a positional-only parameter.
    if len(args) != 1:
        raise TypeError('emit() takes the name of an event, then its data as keyword arguments')
    _emit(args[0], _unwrap(data))

def subscribe(name):
    _subscribe(name)

def unsubscribe(name):
    _unsubscribe(name)

def fork(*args, **kwargs):
    # Not fork(delay, obj, verb, *args, **kwargs): the verb's own keyword arguments may have any name.
    if len(args) < 3:
        raise TypeError('fork() takes a delay, an object and the name of a verb, then its arguments')
    if not isinstance(args[1], Obj):
        raise TypeError('fork() needs an object, not ' + type(args[1]).__name__)
    return _fork(args[0], args[1].id, args[2], _unwrap(list(args[3:])), _unwrap(kwargs))

def kill_task(task_id):
    _kill_task(task_id)

def tasks():
    return _wrap(_tasks())

def schedule(obj, verb, every=None, cron=None):
    if not isinstance(obj, Obj):
        raise TypeError('schedule() needs an object, not ' + type(obj).__name__)
    return _schedule(obj.id, verb, every, cron)

def unschedule(obj, verb):
    if not isinstance(obj, Obj):
        raise TypeError('unschedule() needs an object, not ' + type(obj).__name__)
    return _unschedule(obj.id, verb)

def quota(obj):
    if not isinstance(obj, Obj):
        raise TypeError('quota() needs an object, not ' + type(obj).__name__)
    return _quota(obj.id)

def commands(obj):
    if not isinstance(obj, Obj):
        raise TypeError('commands() needs an object, not ' + type(obj).__name__)
    return _wrap(_commands(obj.id))

def invite(uses=1, days=None, note=''):
    return _invite(uses, days, note)

def boot_player(who):
    if not isinstance(who, Obj):
        raise TypeError('boot_player() needs an object, not ' + type(who).__name__)
    return _boot_player(who.id)

def set_disabled(who, flag, reason=''):
    if not isinstance(who, Obj):
        raise TypeError('set_disabled() needs an object, not ' + type(who).__name__)
    _set_disabled(who.id, flag, reason)

def delete_player(who, objects='keep'):
    if not isinstance(who, Obj):
        raise TypeError('delete_player() needs an object, not ' + type(who).__name__)
    return _wrap(_delete_player(who.id, objects))

def report(text):
    return _send_report(text)

def manage_inbox(action, who=None, words=None, number=None):
    if who is not None and not isinstance(who, Obj):
        raise TypeError('manage_inbox() needs an object to send to, not ' + type(who).__name__)
    return _manage_inbox(action, None if who is None else who.id, words, number)

def verbs(obj):
    if not isinstance(obj, Obj):
        raise TypeError('verbs() needs an object, not ' + type(obj).__name__)
    return _verbs(obj.id)

def properties(obj):
    if not isinstance(obj, Obj):
        raise TypeError('properties() needs an object, not ' + type(obj).__name__)
    return _properties(obj.id)

def property_info(obj, name):
    if not isinstance(obj, Obj):
        raise TypeError('property_info() needs an object, not ' + type(obj).__name__)
    if not isinstance(name, str):
        raise TypeError("property_info() needs a property's name as a str, not " + type(name).__name__)
    return _wrap(_property_info(obj.id, name))

def verb_info(obj, name):
    if not isinstance(obj, Obj):
        raise TypeError('verb_info() needs an object, not ' + type(obj).__name__)
    if not isinstance(name, str):
        raise TypeError("verb_info() needs a verb's name as a str, not " + type(name).__name__)
    return _wrap(_verb_info(obj.id, name))

def add_property(obj, name, value, perms='rc'):
    if not isinstance(obj, Obj):
        raise TypeError('add_property() needs an object, not ' + type(obj).__name__)
    if not isinstance(name, str):
        raise TypeError("add_property() needs a property's name as a str, not " + type(name).__name__)
    _add_property(obj.id, name, _unwrap(value), perms)

def add_verb(obj, name, source, commands=None):
    if not isinstance(obj, Obj):
        raise TypeError('add_verb() needs an object, not ' + type(obj).__name__)
    if not isinstance(name, str):
        raise TypeError("add_verb() needs a verb's name as a str, not " + type(name).__name__)
    if isinstance(commands, str):
        raise TypeError('add_verb() takes its commands as a list of patterns, not one str')
    _add_verb(obj.id, name, source, [] if commands is None else list(commands))

def delete_verb(obj, name):
    if not isinstance(obj, Obj):
        raise TypeError('delete_verb() needs an object, not ' + type(obj).__name__)
    if not isinstance(name, str):
        raise TypeError("delete_verb() needs a verb's name as a str, not " + type(name).__name__)
    _delete_verb(obj.id, name)

def set_verb_perms(obj, name, perms):
    if not isinstance(obj, Obj):
        raise TypeError('set_verb_perms() needs an object, not ' + type(obj).__name__)
    if not isinstance(name, str):
        raise TypeError("set_verb_perms() needs a verb's name as a str, not " + type(name).__name__)
    if not isinstance(perms, str):
        raise TypeError("set_verb_perms() takes the perms as a str of r and x, not " + type(perms).__name__)
    _set_verb_perms(obj.id, name, perms)

def name_of(obj):
    if not isinstance(obj, Obj):
        raise TypeError('name_of() needs an object, not ' + type(obj).__name__)
    return _name_of(obj.id)

def exits_of(room):
    if not isinstance(room, Obj):
        raise TypeError('exits_of() needs an object, not ' + type(room).__name__)
    return _wrap(_exits_of(room.id))

def fill(template, fields, who=None):
    if not isinstance(template, str):
        return ''
    if _fill_too_wide(template):
        return template
    given = fields if isinstance(fields, dict) else {}
    for key in given:
        value = given[key]
        if isinstance(key, str) and (isinstance(value, Obj) or type(value).__name__ == 'Text' or (
                isinstance(value, dict) and '__text__' in value)):
            return _wrap(_text_fill(template, given, who, False))  # a Text, which the world fills in
    out = {}
    if who is not None:
        out['name'] = _fill_name(who)
        words = _fill_words(_fill_pronouns(who)) or _fill_words('they')
        for i in range(5):
            out[_PRONOUN_FIELDS[i]] = words[i]
    for key in given:
        if isinstance(key, str):
            out[key] = given[key]
    for key in list(out):
        value = out[key]
        if isinstance(value, str):
            value = one_line(value)
            out[key] = value
        if key[:1].islower() and isinstance(value, str):
            big = key[:1].upper() + key[1:]
            if big not in out:
                out[big] = value[:1].upper() + value[1:]
    try:
        return template.format(**out)
    except (KeyError, IndexError, ValueError, AttributeError):
        return _fill_each(template, out)

def _fill_each(template, out):
    # template with each field filled in that out has, and each other left as written, as {nmae} is.
    parts = []
    i = 0
    while i < len(template):
        opens, closes = template.find('{', i), template.find('}', i)
        if opens < 0 and closes < 0:
            parts.append(template[i:])
            break
        if opens < 0 or 0 <= closes < opens:
            parts.append(template[i:closes + 1])
            i = closes + 2 if template[closes + 1:closes + 2] == '}' else closes + 1
            continue
        parts.append(template[i:opens])
        if template[opens + 1:opens + 2] == '{':
            parts.append('{')
            i = opens + 2
            continue
        end = template.find('}', opens)
        if end < 0:
            parts.append(template[opens:])
            break
        field = template[opens:end + 1]
        try:
            parts.append(field.format(**out))
        except (KeyError, IndexError, ValueError, AttributeError):
            parts.append(field)
        i = end + 1
    return ''.join(parts)

_PRONOUN_FIELDS = PRONOUN_FIELDS_HERE

def _fill_name(who):
    # who's name as written, which says who did something: no get_display_name, which shows how a thing
    # appears, so that nothing passes off what it does as another's. Its number for what has no name of text.
    if not isinstance(who, Obj):
        return repr(who)
    try:
        name = getprop(who, 'name')
    except (AttributeError, PermissionError):
        return repr(who)
    return name if isinstance(name, str) and name else repr(who)

def _fill_pronouns(who):
    # who's pronouns, as the calling verb may read them: it for what has none, None for what it may not read.
    if not isinstance(who, Obj):
        return 'it'
    try:
        return getprop(who, 'pronouns')
    except AttributeError:
        return 'it'
    except PermissionError:
        return None

def _fill_too_wide(template):
    # Whether a {field} of template has a number over 200 in it, as a width or a precision that would make
    # a long string has, or a field inside it, which might be one.
    inside = False
    number = 0
    i = 0
    while i < len(template):
        c = template[i]
        if not inside:
            if c == '{':
                if template[i + 1:i + 2] == '{':
                    i += 1
                else:
                    inside = True
                    number = 0
        elif c == '{':
            return True
        elif c == '}':
            inside = False
        elif c in '0123456789':
            number = number * 10 + int(c)
            if number > 200:
                return True
        else:
            number = 0
        i += 1
    return False
FILL_WORDS_HERE
ONE_LINE_HERE
def english_list(words, conjunction='and'):
    words = list(words)
    for w in words:  # an object or a Text among them: a Text
        if not isinstance(w, str) and (
                isinstance(w, Obj) or type(w).__name__ == 'Text' or isinstance(w, dict) and '__text__' in w):
            return _text_listing(words, str(conjunction))
    words = [str(w) for w in words]
    if len(words) < 2:
        return ''.join(words)
    return ', '.join(words[:-1]) + ' ' + str(conjunction) + ' ' + words[-1]

class Text:
    def __init__(self, parts=None):
        self.parts, self._words = ([], '') if parts is None else _wrap(_text_make(parts, False))
    def __str__(self):
        return self._words
    def __add__(self, other):
        return _text_join(self, other, False)
    def __radd__(self, other):
        return _text_join(self, other, True)
    def __contains__(self, item):
        return item in self._words
    def __eq__(self, other):
        return isinstance(other, Text) and self.parts == other.parts
    def __ne__(self, other):
        return not self.__eq__(other)
    def __repr__(self):
        return 'Text(' + repr(self.parts) + ')'

def _text_join(text, other, before):
    if isinstance(other, str):
        parts, words = [other] if other else [], other
    elif isinstance(other, Text):
        parts, words = other.parts, other._words
    else:
        raise TypeError('a Text joins a str or a Text, not ' + type(other).__name__)
    first, then = (parts, text.parts) if before else (text.parts, parts)
    out = Text()
    if first and then and isinstance(first[-1], str) and isinstance(then[0], str):
        out.parts = first[:-1] + [first[-1] + then[0]] + then[1:]
    else:
        out.parts = first + then
    out._words = words + text._words if before else text._words + words
    return out

def make_text(*args, **fields):
    # Not make_text(template, **fields): a field may have any name, as emit()'s data may.
    if len(args) != 1:
        raise TypeError('make_text() takes a template, then its fields as keyword arguments')
    given, held = fields, {}
    for key in fields:
        if isinstance(fields[key], Text):
            held[key] = _text_held(fields[key].parts)
            if held[key] is None:
                made = _wrap(_text_fill(args[0], fields, player, True))
                return _text_of(_text_held(made[0]), made[1])
            given = dict(given) if given is fields else given
            given[key] = None
    made = _text_compose(args[0], given, held, player)
    return _text_of(made[0], made[1])

def link(obj, words):
    if not isinstance(obj, Obj):
        raise TypeError('link() needs an object, not ' + type(obj).__name__)
    if not isinstance(words, str):
        raise TypeError('link() needs the words to show as a str, not ' + type(words).__name__)
    if not words.strip():
        raise ValueError('link() needs words to show, and these are blank')
    return Text([{'obj': obj, 'words': words}])

def match_things(text, things):
    things = list(things)
    for thing in things:
        if not isinstance(thing, Obj):
            raise TypeError('match_things() needs a list of objects, not of ' + type(thing).__name__)
    return _wrap(_match_things(str(text), [thing.id for thing in things]))

def which(text, things):
    things = list(things)
    for thing in things:
        if not isinstance(thing, Obj):
            raise TypeError('which() needs a list of objects, not of ' + type(thing).__name__)
    return _wrap(_which(str(text), [thing.id for thing in things]))

def in_reach(who, thing):
    if not isinstance(who, Obj) or not isinstance(thing, Obj):
        wrong = thing if isinstance(who, Obj) else who
        raise TypeError('in_reach() needs objects, not ' + type(wrong).__name__)
    return _in_reach(who.id, thing.id)

def ask(prompt, who=None):
    if who is not None and not isinstance(who, Obj):
        raise TypeError('ask() asks an object, not ' + type(who).__name__)
    return _ask(None if who is None else who.id, str(prompt))

def confirm(prompt, who=None):
    if who is not None and not isinstance(who, Obj):
        raise TypeError('confirm() asks an object, not ' + type(who).__name__)
    answer = _ask(None if who is None else who.id, str(prompt))
    return isinstance(answer, str) and answer.strip().lower() in ('yes', 'y', 'true')

def recycle(obj):
    if not isinstance(obj, Obj):
        raise TypeError('recycle() needs an object, not ' + type(obj).__name__)
    _recycle(obj.id)

def chparent(obj, parent):
    if not isinstance(obj, Obj):
        raise TypeError('chparent() needs an object, not ' + type(obj).__name__)
    if parent is not None and not isinstance(parent, Obj):
        raise TypeError('chparent() needs an object as the parent, not ' + type(parent).__name__)
    return _chparent(obj.id, None if parent is None else parent.id)

def chown(obj, who, contents=False):
    if not isinstance(obj, Obj):
        raise TypeError('chown() needs an object, not ' + type(obj).__name__)
    if not isinstance(who, Obj):
        raise TypeError('chown() needs an object as the owner, not ' + type(who).__name__)
    return _wrap(_chown(obj.id, who.id, contents))

def connected_players():
    return _wrap(_connected_players())

def players():
    return _wrap(_players())

def connected(who):
    if not isinstance(who, Obj):
        raise TypeError('connected() needs an object, not ' + type(who).__name__)
    return _connected_seconds(who.id) is not None

def idle_seconds(who):
    if not isinstance(who, Obj):
        raise TypeError('idle_seconds() needs an object, not ' + type(who).__name__)
    return _idle_seconds(who.id)

def connected_seconds(who):
    if not isinstance(who, Obj):
        raise TypeError('connected_seconds() needs an object, not ' + type(who).__name__)
    return _connected_seconds(who.id)

def status(who):
    if not isinstance(who, Obj):
        raise TypeError('status() needs an object, not ' + type(who).__name__)
    return _status(who.id)
""".replace("PRONOUN_FIELDS_HERE", repr(PRONOUN_FIELDS))
    .replace("ID_LIMIT_HERE", str(ID_LIMIT))
    .replace("FILL_WORDS_HERE", PRONOUN_WORDS.replace("def _pronoun_words(", "def _fill_words("))
    .replace("ONE_LINE_HERE", ONE_LINE.replace(_ONE_LINE_STR, _ONE_LINE_TEXT))
    .replace("WRAP_HERE", WRAP.strip("\n"))
)
