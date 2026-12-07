"""Generic exit prototype and exit verbs (use, before_move, connect, @connect)."""

from moot.core.prototype import (
    REFUSED,
    Prototype,
    command,
    declare,
    rc,
    verb,
)

USE = verb(
    '''
    def use(who):
        """Move who through this exit using the caller's permissions.

        Callers can only move objects they own (unless the calling verb is wizard-owned). As an
        exception, when a non-player object's own verb calls use(this) on itself, this verb keeps
        its wizard permissions so autonomous objects created from someone else's prototype can
        walk through exits (similar to LambdaCore's moveto).

        Normal move vetoes still apply, so locked doors and locked rooms still block passage.
        Players only move via their own commands, so a verb on a player prototype still needs
        permission to move them.

        For players, player.on_move() displays this exit's use_msg on arrival, and the source and
        destination rooms announce leave_msg and arrive_msg.
        """
        if caller != who or isa(who, sys.player):
            set_task_perms(caller_perms())
        if not valid(this.destination):
            fail('That exit leads nowhere.')
        move(who, this.destination)
    '''
)

EXIT_BEFORE_MOVE = verb(
    '''
    def before_move(event):
        """Hook called by the source room's before_move() before someone leaves through this exit.

        Call fail() in an override to block passage (for example, a locked door). Generic exits
        allow everyone through. If something tries to move into the exit itself, delegates to
        root.before_move() to refuse it because exits don't hold objects.
        """
        if this == event.destination:
            inherited(event)
    '''
)

CONNECT = verb(
    '''
    def connect(source, destination):
        """Connect this exit from source to destination if the caller has permission.

        Requires caller_perms() to be this exit's owner or a wizard. Calls source.add_exit() with
        the caller's permissions, so the source room decides whether they can build from it (their
        own room, a buildable room, or a custom add_exit()). Destination can be any room.

        If source is None, keeps the exit's current source room and refreshes its exit bar.

        Raises PermissionError if unauthorized. Raises ValueError if source or destination isn't a
        room, or if source already has another exit with this exit's direction (or name when
        direction is empty).
        """
        who = caller_perms()
        if not valid(destination) or not isa(destination, sys.room):
            raise ValueError(_title(_name(destination)) + ' is not a room.')
        if not (is_wizard(who) or owner(this) == who):
            raise PermissionError("You can't connect " + _name(this) + ". It isn't yours.")
        set_task_perms(who)  # run source.add_exit() and updates with caller's permissions
        if source is not None:
            if not valid(source) or not isa(source, sys.room):
                raise ValueError(_title(_name(source)) + ' is not a room.')
            way = this.direction or this.name
            other = source.find_exit(way, True)  # exact match so north won't clash with northeast
            if other is not None and other != this:
                raise ValueError('There is already an exit ' + one_line(way) + ' from ' + _name(source)
                                 + '.')
            source.add_exit(this)  # add_exit() notifies players in source
        else:
            here = this.source  # keep current source, but refresh exits in case direction changed
            if valid(here) and isa(here, sys.room):
                here.tell_exits()
        this.destination = destination

    def _name(thing):
        return name_of(thing) if valid(thing) else repr(thing)

    def _title(text):
        return text[:1].upper() + text[1:]
    '''
)

CONNECT_EXIT = command(
    '''
    def connect_exit(exit: str, destination: str, source: str | None = None, direction: str | None = None):
        """Connect an exit of yours from one room to another.

        - The exit is one you hold or that is here, an exit from here, or #12.
        - A room is here, a number such as #14, or the name of a room of yours.
        - Without from, the exit keeps the room it leads from.
        - You can connect from a room you can dig from, to any room.
        - With as, the direction is the word that takes people through it, such as down.
        """
        # Set the new direction before calling connect() so connect() can reject duplicate
        # directions in the source room. Restore the old direction if connect() fails. Once
        # connected, add the direction and its abbreviations to aliases (like @dig does).
        set_task_perms(player)  # run exit.connect() with the player's permissions
        way = _exit_named(player, exit)
        start = _room_named(player, source) if source else None
        end = _room_named(player, destination)
        word = ' '.join((direction or '').lower().split())
        for full, short in sys.abbreviations.items():
            if word in short:
                word = full
        was = way.direction
        if word:
            try:
                way.direction = word
            except PermissionError as e:
                _refused(e, make_text("You can't connect {way}. It isn't yours.", way=way))
        try:
            way.connect(start, end)
        except (PermissionError, ValueError) as e:
            if word:
                way.direction = was  # restore previous direction after failure
            fail(str(e))
        if word:
            aliases = way.aliases if isinstance(way.aliases, list) else []
            more = ([] if way.name == word else [word]) + sys.abbreviations.get(word, [])
            way.aliases = aliases + [a for a in more if a not in aliases]
        start = way.source
        start = _label(start) if valid(start) else 'no room yet'
        line = make_text('You connect {way} from {start} to {end}', way=_label(way), start=start,
                         end=_label(end))
        player.tell(line + (', going ' + word if word else '') + '.')  # append direction text
        if not way.direction:
            player.tell('It has no direction yet. Add one at the end, such as: @connect ' + repr(way) + ' to '
                        + repr(end) + ' as down')
        if 'set_up' in verbs(way):
            way.set_up()  # run custom setup now that the exit is connected

    def _label(thing):
        # Format thing as "name (#12)" in a Text so its name stays marked.
        return make_text('{thing} ({number})', thing=thing, number=repr(thing))

    def _numbered(words):
        # Parse a #N object reference and return the Obj, or None if words isn't an ID. Fails if
        # the object doesn't exist.
        if not (words[:1] == '#' and words[1:].isdigit() and len(words) <= 19):
            return None
        found = Obj(int(words[1:]))
        if not valid(found):
            fail('There is no ' + words + '.')
        return found

    def _exit_named(player, typed):
        # Resolve typed to an exit: a #N ID, an object carried or in the room, or an exit from
        # here. If several objects match, which() asks the player to choose.
        words = ' '.join(typed.split())
        here = player.location
        found = _numbered(words)
        if found is None:
            things = player.contents + (here.contents if here is not None else [])
            found = which(words, things)
            if found is None and here is not None and isa(here, sys.room):
                found = here.find_exit(words)
        if found is None:
            fail('I see no "' + words + '" here.')
        if not isa(found, sys.exit):
            fail(make_text('{Found} is not an exit.', found=found))
        return found

    def _room_named(player, typed):
        # Resolve typed to a room: "here", a #N ID, or the name of a room the player owns.
        words = ' '.join(typed.split())
        here = player.location
        if words.lower() == 'here':
            if here is None or not isa(here, sys.room):
                fail('You are not in a room.')
            return here
        found = _numbered(words)
        if found is not None:
            if not isa(found, sys.room):
                fail(make_text('{Found} is not a room.', found=found))
            return found
        key = words.lower()
        rooms = [r for r in children(sys.room) if owner(r) == player and str(r.name).lower() == key]
        if not rooms:
            fail('You have no room called "' + words + '". Use its number instead, such as #12.')
        if len(rooms) > 1:
            fail('You have ' + str(len(rooms)) + ' rooms called "' + words + '". Use the number of the one '
                 + 'you mean.')
        return rooms[0]
    '''
    + REFUSED,
    "@connect <exit> from <source> to <destination>",
    "@connect <exit> to <destination>",
    "@connect <exit> from <source> to <destination> as <direction>",
    "@connect <exit> to <destination> as <direction>",
)

EXIT = Prototype(
    "exit",
    "generic exit",
    "A way from one room to another.",
    props={
        "direction": rc(""),
        "source": None,  # wizard-owned so it stays in sync with the source room's exits list
        "destination": rc(None),  # owner-editable destination room (like LambdaMOO's dest)
        "use_msg": rc("You go {direction}."),
        "leave_msg": rc("{name} goes {direction}."),
        "arrive_msg": rc(None),  # None falls back to the destination room's arrive_msg
        "obvious": rc(True),  # whether @exits and the client exit bar list this exit
    },
    verbs=(USE, EXIT_BEFORE_MOVE, CONNECT),
    declarations={
        "direction": declare("str", "The word that takes people through it, such as north."),
        "destination": declare("obj", "The room it leads to.", default=None),
        "aliases": declare("list", "Other words that take people through it, such as n.", default=[]),
        "use_msg": declare("str", "What someone who goes through it is told.", default="You go {direction}."),
        "leave_msg": declare(
            "str",
            "What the others in the room see as someone leaves through it.",
            default="{name} goes {direction}.",
        ),
        "arrive_msg": declare("str", "What the others in the next room see as someone arrives through it."),
        "obvious": declare("bool", "Whether @exits lists it.", default=True),
        "description": declare("text", "A phrase such as an oak door, which look shows."),
    },
)
