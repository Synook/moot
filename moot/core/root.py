"""Core `#1` root prototype (`ROOT`).

Every object except `#0` (`sys`) descends from root. Defines baseline properties
(`name`, `description`, `aliases`, `location`, `contents`, `declarations`, `gallery`, etc.)
and default verbs (`tell`, `announce`, `look_self`, `get_display_*`, `before_move`, setters).
"""

from moot.core.prototype import REFUSED, rc, verb

PROPS = {
    # Owner-editable baseline properties.
    "name": rc("generic object"),
    "aliases": rc([]),
    "description": rc("You see nothing special."),
    # declarations lists builder-editable properties for UI forms (see moot.world.editing).
    # gallery controls whether the creation gallery offers this object as a prototype. Only an
    # object's own gallery property is checked, so child objects aren't listed automatically.
    "declarations": rc({}),
    "gallery": rc(False),
    # Containment properties, writable only by wizard-owned verbs. Wizard status itself is a
    # database flag checked with is_wizard(obj).
    "location": None,
    "contents": [],
}

TELL = verb(
    '''
    def tell(text):
        """Do nothing, because most objects don't hear messages.

        The player prototype overrides this to deliver output to the player. Override it on a
        custom object if it should react to messages in the room.
        """
        pass
    '''
)

LOOK_SELF = verb(
    '''
    def look_self():
        """Display this object to the player looking at it (like LambdaMOO's look_self).

        Sends the object's name (marked as this object so the server fills in name_of()) followed
        by get_display_description() if non-empty. If the description is a Text, its marked names
        are preserved too.

        The look command calls this verb. Override get_display_description() to change only the
        description text, or override look_self() to customize the full output (calling inherited()
        first if you want to keep this default output).
        """
        shown = this.get_display_description()
        line = make_text('{thing}', thing=this)
        if isinstance(shown, Text) or isinstance(shown, str) and shown:
            line = line + '\\n' + shown  # append with + so multi-line descriptions keep line breaks
        player.tell(line)
    '''
)

GET_DISPLAY_DESCRIPTION = verb(
    '''
    def get_display_description():
        """Return the description players see when looking at this object.

        Used by look_self() and room cards. By default this returns the description property, or
        '' if it isn't a string. Override it on your object to compute a dynamic description (such
        as showing whether a lamp is lit) without modifying the description property.
        """
        text = this.description
        return text if isinstance(text, str) else ''
    '''
)

ANNOUNCE = verb(
    '''
    def announce(text, exclude=None):
        """Send text to every object inside this one, except exclude.

        In a room, this reaches everyone present. exclude can be a single object or a list of
        objects.

        When text is a Text, players receive it with marked names intact, while non-player objects
        receive plain text via announce_text() so custom tell() verbs that expect a str still work.
        """
        if exclude is None:
            skip = []
        elif isinstance(exclude, list):
            skip = exclude
        else:
            skip = [exclude]
        if isinstance(text, dict) and '__text__' in text:  # Text values arrive as tagged dicts
            # Send the Text directly to players and skip objects that inherit root's no-op tell().
            # On the first object with a custom tell(), delegate the remaining contents to
            # announce_text() so it can flatten the Text to a plain string once. This avoids extra
            # verb calls in rooms containing only players and plain objects.
            stuff = this.contents
            people = root = None
            for i in range(len(stuff)):
                thing = stuff[i]
                if thing in skip:
                    continue
                if people is None:  # look up prototypes lazily once there is a recipient
                    people, root = sys.player, sys.root
                if isa(thing, people):
                    thing.tell(text)
                elif _hears(thing, root):
                    return this.announce_text(text, skip + stuff[:i])  # handle remaining contents
            return
        for thing in this.contents:
            if thing not in skip:
                thing.tell(text)

    def _hears(thing, root):
        # Return whether thing overrides root's no-op tell(). If tell() is missing or unreadable,
        # treat it as custom so we don't silently skip it.
        try:
            return verb_info(thing, 'tell')['definer'] != root
        except (AttributeError, PermissionError):  # missing or unreadable tell()
            return True
    '''
)

ANNOUNCE_TEXT = verb(
    '''
    def announce_text(text, exclude=None):
        """Send a Text value to every object inside this one, except exclude.

        Called by announce() when delivering a Text. Players receive the Text with marked names
        intact, while non-player objects with a custom tell() receive str(text) as a plain string.
        Objects that inherit root's no-op tell() are skipped.

        exclude can be a single object or a list of objects.
        """
        if not isinstance(text, Text):
            raise TypeError('announce_text() takes a Text, not ' + type(text).__name__)
        skip = [] if exclude is None else exclude if isinstance(exclude, list) else [exclude]
        people, root = sys.player, sys.root
        words = None
        for thing in this.contents:
            if thing in skip:
                continue
            if isa(thing, people):
                thing.tell(text)
            elif _hears(thing, root):
                words = str(text) if words is None else words
                thing.tell(words)

    def _hears(thing, root):
        # Return whether thing overrides root's no-op tell(). If tell() is missing or unreadable,
        # treat it as custom so we don't silently skip it.
        try:
            return verb_info(thing, 'tell')['definer'] != root
        except (AttributeError, PermissionError):  # missing or unreadable tell()
            return True
    '''
)

IS_UNLOCKED_FOR = verb(
    '''
    def is_unlocked_for(who):
        """Return whether who satisfies this object's key lock.

        Returns True if the object has no key, or if who is the object's owner or a wizard.
        Otherwise returns True if who is the key or carries it (even inside a carried container).
        When key is a list, matching any key in the list is enough.

        Override is_unlocked_for() on your object to implement custom lock rules.
        """
        try:
            key = getprop(this, 'key')
        except AttributeError:  # object has no key property
            return True
        if key is None or who == owner(this) or is_wizard(who):
            return True
        for one in (key if isinstance(key, list) else [key])[:20]:
            if isinstance(one, Obj) and (one == who or _carries(who, one)):
                return True
        return False

    def _carries(who, thing):
        # Return whether who carries thing directly or inside another carried object (max depth 20).
        if not valid(thing):
            return False
        try:
            where = thing.location
        except AttributeError:  # no location property (such as sys)
            return False
        for _ in range(20):
            if where == who:
                return True
            if not valid(where):
                return False
            where = where.location
        return False
    '''
)

GET_DISPLAY_NAME = verb(
    '''
    def get_display_name():
        """Return the name players see for this object.

        Shown in room contents, look output, @examine, and {thing} message fields. By default this
        returns the name property. Override get_display_name() to show dynamic text (such as
        whether a lamp is lit) while leaving the name property unchanged.

        Commands match the object by its name, its aliases, and the display name last shown to the
        player. Actors performing actions are still identified by their name property (for example,
        "Bob waves.") so a custom display name can't impersonate another player.

        See What an object shows in the programming guide.
        """
        return this.name
    '''
)

MESSAGE = verb(
    '''
    def message(name: str, fields: object = None, who=None):
        """Return this object's message template for name (such as take_msg), formatted for who.

        If this object defines a get_<name> verb (such as get_take_msg), that verb supplies the
        template when called with fields. Otherwise the template comes from the property name.
        fill() substitutes fields along with the name and pronouns of who (or player if who is
        None). Returns '' if the template is missing, empty, or not a string.

        Runs with caller_perms(), so it can only read properties and call hooks the caller has
        access to. Object values in fields stay marked so the server names them per recipient. If
        any object is marked, the result is a Text (with {name} marked too), otherwise a str.

        Messages are flattened to a single line with one_line(). If you need multi-line output,
        write a verb so each line keeps its attribution tag.
        """
        set_task_perms(caller_perms())
        given = fields if isinstance(fields, dict) else {}
        hook = 'get_' + name
        if hook in verbs(this):
            text = this(hook, given)
        else:
            try:
                text = getprop(this, name)
            except (AttributeError, PermissionError):  # missing message or unreadable by caller
                text = None
        if not isinstance(text, str) or not text:
            return ''
        # Flatten the template and any Text fields to a single line before filling. fill() keeps
        # regular fields single-line and the server names objects on one line.
        flat = {}
        for key in given:
            value = given[key]
            flat[key] = one_line(value) if isinstance(value, dict) and '__text__' in value else value
        said = fill(one_line(text), flat, player if who is None else who)
        if isinstance(said, dict) and all([isinstance(part, str) for part in said['__text__']]):
            return ''.join(said['__text__'])  # return plain str when no object names are marked
        return said
    '''
)

BEFORE_MOVE = verb(
    '''
    def before_move(event):
        """Refuse moves into this object unless it is a player.

        A plain thing holds nothing, while players accept items given to them. This hook replaces
        LambdaCore's accept verb.

        During a move, the server runs before_move() on the moved object (event.subject), its
        source (event.source), its destination (event.destination), and other objects in those
        places. This default only vetoes moves where this object is the destination.

        Rooms and open containers override before_move() to accept incoming objects. Override it
        on your object to accept gifts (like the gallery's donation box) or on a player prototype
        to filter incoming items. See Events in the programming guide.
        """
        if this != event.destination or this == event.subject or this == event.source:
            return
        if isa(this, sys.player):  # players accept objects they pick up or are given
            return
        if event.source == player:  # coming from the player's inventory means a gift
            fail(make_text("You can't give things to {thing}.", thing=this))
        fail(make_text("You can't put things in {thing}.", thing=this))
    '''
)

# Shared helper for root setters to format this object in refusal messages.
CALLED = """
    def _called(thing):
        # Return thing for use in a Text refusal (so the server formats it with name_of()), or
        # fall back to its #N ID if its name is empty.
        return thing if name_of(thing) else repr(thing)
"""

SET_NAME = verb(
    '''
    def set_name(text: str):
        """Rename this object if the caller has permission.

        Called by @name, @create, @dig, and the editor. Uses request_perms() so writes run with
        the caller's permissions, or the outer caller's permissions when invoked via inherited().
        Calls fail() if the caller can't write the name property, and returns the new name.

        Override set_name() on your object to validate or transform names, calling fail() to reject
        a name or inherited(text) to save it.
        """
        called = _called(this)
        set_task_perms(request_perms())
        try:
            this.name = text
        except PermissionError as e:
            _refused(e, make_text("You can't rename {thing}. It isn't yours.", thing=called))
        return text
    '''
    + CALLED
    + REFUSED
)

SET_DESCRIPTION = verb(
    '''
    def set_description(text: str):
        """Set this object's description if the caller has permission.

        Called by @describe and the editor. Uses request_perms() so writes run with the caller's
        permissions, or the outer caller's permissions when invoked via inherited(). Calls fail()
        if the caller can't write the description property, and returns the new description.

        Override set_description() on your object to validate or transform descriptions, calling
        fail() to reject one or inherited(text) to save it.
        """
        called = _called(this)
        set_task_perms(request_perms())
        try:
            this.description = text
        except PermissionError as e:
            _refused(e, make_text("You can't describe {thing}. It isn't yours.", thing=called))
        return text
    '''
    + CALLED
    + REFUSED
)

SET_MESSAGE = verb(
    '''
    def set_message(name, text):
        """Set one of this object's message properties if the caller has permission.

        Called by @<message> and the editor. Message property names end in _msg (such as take_msg).
        Uses request_perms() so writes run with the caller's permissions, or the outer caller's
        when invoked via inherited(). Calls fail() if the caller can't write the property, and
        returns the saved text.

        Still saves messages that contain unknown {field} placeholders (which display literally).
        When the player sets the message directly, warns them and lists the supported fields.

        Override set_message() on your object to validate placeholders or text, calling fail() to
        reject a message or inherited(name, text) to save it.
        """
        if not isinstance(name, str) or not name.endswith('_msg'):
            fail(str(name) + " is not a message. A message's name ends in _msg, such as take_msg.")
        called = _called(this)
        number = ' ' + repr(this)
        asker = request_perms()
        # Inspect the property definition before dropping task permissions.
        unknown, known = _fields_of(this, name, text)
        set_task_perms(asker)
        try:
            setprop(this, name, text)
        except AttributeError:  # object has no message with this name
            # Append the message name with + so it displays verbatim.
            missing = make_text('{Thing}{number} has no message ', thing=called, number=number)
            fail(missing + name + '. Type @messages ' + repr(this) + ' to list its messages.')
        except PermissionError as e:
            refusal = make_text("You can't change the messages of {thing}{number}. It isn't yours.",
                                thing=called, number=number)
            _refused(e, refusal)
        if unknown and asker == player:  # only warn on direct player edits, not scripted writes
            shows = 'it shows' if len(unknown) == 1 else 'they show'
            player.tell('Nothing fills in ' + english_list(unknown, 'or') + ' in ' + name + ', so '
                        + shows + ' as written. The fields it can use are ' + english_list(known) + '.')
        return text

    def _fields_of(thing, name, text):
        # Return (unknown, known) placeholder lists for text so we can warn the player about typos.
        # Every message supports {name}, pronouns, and their capitalized forms, plus the fields
        # passed by core/bundled verbs and any fields found in the defining prototype's default.
        if not isinstance(text, str) or '{' not in text:
            return [], []
        try:
            first = getprop(property_info(thing, name)['definer'], name)
        except (AttributeError, PermissionError):  # missing message or unreadable here
            first = None
        pronouns = ['they', 'them', 'their', 'theirs', 'themself']
        own = []
        for field in _given(name) + _fields(first if isinstance(first, str) else ''):
            if field and field != 'name' and field not in pronouns and field not in own:
                own.append(field)
        known = ['name'] + pronouns + own
        known = known + [f[:1].upper() + f[1:] for f in known]
        unknown = []
        for field in _fields(text):
            shown = '{' + field + '}'
            if field not in known and shown not in unknown:
                unknown.append(shown)
        return unknown, ['{name}'] + ['{' + f + '}' for f in own] + ['pronouns such as {they}']

    def _given(name):
        # Return the extra fields passed by core and bundled verbs for message name. A prototype's
        # default template might not use all of them (for example, arrive_msg is "{name} arrives.").
        for names, fields in (
            (('take_msg', 'otake_msg', 'take_failed_msg', 'drop_msg', 'odrop_msg'), ['thing', 'this']),
            (('give_msg', 'ogive_msg', 'receive_msg'), ['thing', 'person', 'this']),
            (('arrive_msg', 'leave_msg'), ['here', 'this', 'direction', 'exit']),
            (('use_msg',), ['direction', 'exit']),
            (('eject_msg', 'oeject_msg', 'ejected_msg'), ['here', 'this', 'person']),
            (('eject_thing_msg', 'oeject_thing_msg', 'ejected_thing_msg'), ['here', 'this', 'thing']),
            (('connect_msg', 'disconnect_msg'), ['here', 'this']),
            (('open_msg', 'oopen_msg', 'close_msg', 'oclose_msg'), ['thing', 'this']),
            (('put_msg', 'oput_msg', 'remove_msg', 'oremove_msg', 'open_failed_msg'), ['thing', 'this']),
            (('hug_msg', 'ohug_msg', 'hugged_msg'), ['person']),
            (('thanks_msg',), ['thing']),
            (('echo_msg',), ['line']),
        ):
            if name in names:
                return fields
        return []

    def _fields(text):
        # Extract placeholder field names from text (like "name" in "{name}" or "{Name:>8}"),
        # skipping escaped "{{" braces.
        found = []
        i = text.find('{')
        while i >= 0:
            if text[i + 1:i + 2] == '{':
                i = text.find('{', i + 2)
                continue
            end = text.find('}', i)
            if end < 0:
                break
            field = text[i + 1:end]
            for mark in '!:.[':
                at = field.find(mark)
                if at >= 0:
                    field = field[:at]
            found.append(field)
            i = text.find('{', end)
        return found
    '''
    + CALLED
    + REFUSED
)

VERBS = (
    TELL,
    LOOK_SELF,
    GET_DISPLAY_DESCRIPTION,
    ANNOUNCE,
    ANNOUNCE_TEXT,
    IS_UNLOCKED_FOR,
    GET_DISPLAY_NAME,
    MESSAGE,
    BEFORE_MOVE,
    SET_NAME,
    SET_DESCRIPTION,
    SET_MESSAGE,
)
