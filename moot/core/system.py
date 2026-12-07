"""Core `#0` system registry object (`SYS`).

Exposed in verbs as `sys`. Holds references to core prototypes (`root`, `room`,
`exit`, `thing`, `player`, command sets), world defaults (`abbreviations`,
`start_room`), and wizard-only administration hooks. Has no parent or children.
"""

import textwrap

from moot.core.prototype import REFUSED, WRITABLE, verb
from moot.runtime.prelude import PRONOUN_SETS, PRONOUN_WORDS

__all__ = [
    "CHECK_QUOTA",
    "HUH",
    "MESSAGE_TARGET",
    "PRONOUNS",
    "PRONOUN_SETS",
    "PROPS",
    "READ_AS",
    "SET_MESSAGE",
    "VERBS",
    "WELCOME",
]

PROPS = {"name": "The System Object"}

# Indented copy of PRONOUN_WORDS (the helper fill() uses to read player pronouns), spliced into
# player verbs in moot.core.player that display pronouns.
PRONOUNS = textwrap.indent(PRONOUN_WORDS, "    ")

CHECK_QUOTA = verb(
    '''
    def check_quota(who, count: int = 1):
        """Fail if who cannot own count more objects, explaining why.

        Compares who's current object count against quota(who)['objects']['limit'].
        A limit of None (such as for wizards) means unlimited, so this check always passes.
        """
        objects = quota(who)['objects']
        used, limit = objects['used'], objects['limit']
        if limit is None or used + count <= limit:
            return
        if limit == 0:
            fail("You can't own objects yet. A wizard can give you a quota.")
        if used == limit:
            fail('You own ' + _objects(used) + ', which is your quota. A wizard can give you more.')
        if used > limit:  # quota was lowered below what they already own
            fail('You own ' + _objects(used) + '. Your quota is ' + _objects(limit) + '. '
                 + 'A wizard can give you more.')
        more = limit - used
        fail('That needs ' + _objects(count) + '. You can own ' + str(more) + ' more.')

    def _objects(n):
        # Format an object count for messages (for example, "1 object" or "2 objects").
        return str(n) + (' object' if n == 1 else ' objects')
    '''
)

# Shared helpers for commands that resolve an object by text (@messages, @<message>, @add-feature).
# _target matches names the same way a command slot does.
MESSAGE_TARGET = """
    def _target(player, words):
        # Resolve words to an object like a command slot: "me", "here", #N, an object carried or in
        # the room, or an exit from the room. Returns None if nothing matches. If multiple objects
        # match, which() asks the player to choose.
        here = player.location
        words = ' '.join(words.split())
        key = words.lower()
        if key == 'me':
            return player
        if key == 'here':
            return here
        if words[:1] == '#' and words[1:].isdigit() and len(words) <= 19:
            found = Obj(int(words[1:]))
            return found if valid(found) else None
        things = player.contents + (here.contents if here is not None else [])
        found = which(words, things)
        if found is None and here is not None:
            try:
                ways = here.exits
            except AttributeError:  # location is not a room
                ways = []
            found = which(words, [w for w in ways if valid(w)] if isinstance(ways, list) else [])
        return found

    def _label(thing):
        # Format thing as "name (#12)" in a Text so its name stays marked. Falls back to "it" if
        # thing has no name.
        named = thing if valid(thing) and name_of(thing) else 'it'
        return make_text('{thing} ({number})', thing=named, number=repr(thing))

    def _numbered(thing):
        # Format thing as "name #12" in a Text for error messages.
        named = thing if valid(thing) and name_of(thing) else 'it'
        return make_text('{thing} {number}', thing=named, number=repr(thing))
"""

# Helper for @<message> <thing> is <text...>. Because the first word varies with the message name,
# static command patterns cannot match it, so huh() handles it instead.
SET_MESSAGE = (
    """
    def _set_message(player, line, asker):
        # Handle "@<message> <thing> is <text...>". Updates the message using asker's permissions
        # when both asker and player can write it (for typed input, asker is player). Tells the
        # player the new value and returns True, or returns False if the line doesn't match.
        spans = _spans(line)
        word = line[1:spans[0][1]].lower()
        letters = 'abcdefghijklmnopqrstuvwxyz_'
        if not word or len(word) > 60 or word[0] not in letters:
            return False
        if not all(c in letters or c in '0123456789' for c in word):
            return False
        suffixed = word.endswith('_msg')
        name = word if suffixed else word + '_msg'
        missing = ''
        # Scan "is" tokens from right to left so an object can be named "this is it".
        for k in range(len(spans) - 1, 1, -1):
            start, end = spans[k]
            if line[start:end].lower() != 'is':
                continue
            words = line[spans[1][0]:spans[k - 1][1]]
            thing = _target(player, words)
            if thing is None:
                missing = words  # keep the leftmost "is" split, which is the most likely object name
                continue
            # Use Text values so object names stay marked, and append typed words with +.
            named = _numbered(thing)
            try:
                getprop(thing, name)
            except AttributeError:
                if not suffixed:
                    return False
                absent = make_text('{Thing} has no message {message}. Type @messages ', thing=named,
                                   message=name)
                fail(absent + words + ' to list its messages.')
            except PermissionError:
                pass  # the write below runs with asker's permissions and enforces access
            written = line[end:].strip()
            set_task_perms(asker)
            # Update via set_message so custom overrides can validate or format the text. Check
            # _writable() for both asker and player first so unauthorized callers can't trigger an
            # override, and a room's huh() calling inherited() can't lend its owner's permissions.
            refused = make_text("You can't change the messages of {thing}. It isn't yours.", thing=named)
            if not _writable(asker, thing, name) or not _writable(player, thing, name):
                fail(refused)
            try:
                if 'set_message' in verbs(thing):
                    thing.set_message(name, written)
                else:
                    setprop(thing, name, written)
            except PermissionError as e:
                _refused(e, refused)
            try:
                value = getprop(thing, name)
            except (AttributeError, PermissionError):
                value = written
            written = one_line(value if isinstance(value, str) else written)  # single-line only
            said = ' is now: ' + written if written else ' is now empty.'
            player.tell(make_text('The {message} of {thing}', message=name, thing=_label(thing)) + said)
            return True
        if missing and suffixed:
            fail('I see no "' + missing + '" here.')
        return False

    def _spans(text):
        # Return (start, end) character index pairs for each whitespace-separated word in text.
        spans = []
        i = 0
        while i < len(text):
            if text[i].isspace():
                i += 1
                continue
            j = i
            while j < len(text) and not text[j].isspace():
                j += 1
            spans.append((i, j))
            i = j
        return spans
"""
    + MESSAGE_TARGET
    + WRITABLE
    + REFUSED
)

# Unguarded because it checks caller_perms() and also requires player write access before setting a
# message. For direct player input, caller_perms() is the player whether forwarded by room.huh or
# invoked directly by the server.
HUH = verb(
    '''
    def huh(line):
        """Handle an input line that no command matched.

        Only recognizes message-setting commands of the form "@<message> <thing> is <text...>" for
        messages listed by @messages (for example, "@take_msg box is You lift {thing}."). The short
        form without "_msg" also works, such as "@take box is ...".

        Writes using caller_perms() through the object's set_message verb, after verifying write
        permission. Any other input fails with "I don't understand that."

        The generic room's huh forwards unmatched non-direction lines here with the player's
        permissions. The server calls sys.huh directly only when neither the room nor the player
        defines huh(line).
        """
        line = line.strip()
        if line[:1] == '@' and _set_message(player, line, caller_perms()):
            return
        fail("I don't understand that.")
    '''
    + SET_MESSAGE
)

# Called by the server as the player when they connect after being offline.
WELCOME = verb(
    '''
    def welcome(who):
        """Welcome a newly connected player and show them their current room.

        Sends a greeting, suggests how to set a home if they don't have one, calls look() on their
        room, and then runs who.came_online() (LambdaCore's confunc) to announce their arrival to
        other connected players in the room.
        """
        if not valid(who) or not isa(who, sys.player):
            return
        # Build a Text so the player's name stays marked.
        who.tell(make_text('Welcome, {who}. Type help to see what you can do here, and look to look around.',
                           who=who))
        home = who.home
        if not valid(home):
            # @dig creates three objects (a room and two exits). Players with less quota remaining
            # can still set their home to an existing room that allows them in.
            objects = quota(who)['objects']
            if objects['limit'] is None or objects['used'] + 3 <= objects['limit']:
                who.tell('You have no home yet. To make one, @dig a room and type @sethome there.')
            else:
                who.tell('You have no home yet. To make one, type @sethome in a room that allows you in.')
        here = who.location
        if valid(here) and 'look' in verbs(here):
            here.look()  # show the room just as if they typed look
        else:
            who.tell('You are nowhere.')
        who.came_online()
    '''
)

# Helper for wizard verbs that need to read a property with the player's permissions without
# downgrading their own frame (for example, @examine reads descriptions as the player and then
# emits a wizard-only event). Because this runs in its own call frame, set_task_perms() does not
# affect the caller.
READ_AS = verb(
    '''
    def read_as(who, thing, name: str):
        """Return thing's property name read with who's permissions, or None on error.

        Returns None if the property does not exist or who cannot read it. A wizard verb can read
        as anyone, while other verbs can only read as their own owner (otherwise PermissionError
        is raised).
        """
        asker = caller_perms()
        if who != asker and not is_wizard(asker):
            raise PermissionError(repr(asker) + ' may not read as ' + repr(who))
        set_task_perms(who)
        try:
            return getprop(thing, name)
        except (PermissionError, AttributeError):
            return None
    '''
)

VERBS = (CHECK_QUOTA, HUH, WELCOME, READ_AS)
