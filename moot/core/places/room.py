"""Generic room prototype and room verbs (look, say, emote, go, lock, allow, eject, exits)."""

from moot.core.prototype import (
    ASKER,
    KEYS,
    REACH,
    Prototype,
    command,
    declare,
    message,
    rc,
    verb,
)

GET_DISPLAY_CONTENTS = verb(
    '''
    def get_display_contents():
        """Return the objects and players that look_self() should list in this room.

        Returns contents in order, excluding the looking player, recycled objects, and objects with
        obvious set to False (when owned by the room's owner or a wizard). Does not send any
        output.

        The room's look_self() formats these into lines like "You see a brass lamp here." and
        "Bob is here.". Hidden objects are still physically in the room, so verbs inspecting room
        contents should read this.contents instead.

        Override get_display_contents() on your room to filter or reorder the displayed list.
        """
        # Only hide objects owned by the room's owner or a wizard, so visitors can't plant unseen
        # listening objects in someone else's room.
        stuff = this.contents
        keeper = None
        out = []
        for thing in stuff if isinstance(stuff, list) else []:
            if not isinstance(thing, Obj) or thing == player:
                continue
            try:
                shown = thing.obvious
            except (AttributeError, PermissionError):  # non-thing object (such as a player)
                shown = True
            except ValueError:  # recycled object
                continue
            if shown is False:
                if keeper is None:
                    keeper = owner(this)
                whose = owner(thing)
                if whose == keeper or is_wizard(whose):
                    continue
            out.append(thing)
        return out
    '''
)

GET_DISPLAY_EXITS = verb(
    '''
    def get_display_exits():
        """Return the visible exits from this room, in order.

        By default returns valid entries in this.exits whose obvious property is not False. Does
        not send any output. Each item can be an exit Obj, or a dict like {'direction': 'north'}
        for a custom direction handled by this room's huh() or go().

        Both @exits and the client's exit bar read this list via exits_of(). If this verb fails or
        returns a non-list, they fall back to the room's obvious exits.

        Override get_display_exits() to customize or reorder visible exits. Call this.tell_exits()
        whenever the returned exits change while players are in the room.
        """
        ways = this.exits
        out = []
        for way in ways if isinstance(ways, list) else []:
            if not valid(way):
                continue
            try:
                shown = way.obvious
            except AttributeError:  # custom exit without an obvious property
                shown = True
            if shown is not False:
                out.append(way)
        return out
    '''
)

# Shared helper for room look_self and out-of-reach room looks. Truncates plain-string room
# descriptions to match the server's own look-output limits (see moot.world.server) so huge
# descriptions don't exceed event size limits while showing players the same text.
DESCRIBED = """
    def _described(text):
        # Truncate plain-string descriptions to match the server's look limits (4,000 chars per
        # line, 16,000 chars total) so the room event stays within size limits. Text values are
        # passed through as-is and truncated by the server.
        if not isinstance(text, str) or len(text) <= 16000:
            return text
        lines = [line if len(line) <= 4000 else line[:4000] + ' [cut]' for line in text.split('\\n')]
        return '\\n'.join(lines)[:16000]
"""

ROOM_LOOK_SELF = verb(
    '''
    def look_self():
        """Show this room to the player looking at it.

        Combines the room's name, get_display_description(), and get_display_contents() into one
        Text sent as a 'room' text event so the client renders a room card. Only wizard verbs can
        send typed text events, so only this core verb produces a card.

        Like LambdaCore, room cards don't list exits. Describe exits in the room description, and
        let players use @exits or the client's exit bar. A player's on_move() also calls this on
        arrival.

        To add extra output on your room, override look_self(), call inherited() to keep the room
        card, and then tell the rest.
        """
        notify_event(player, {'type': 'text', 'kind': 'room', 'text': _room_text(this)})

    def _room_text(here):
        # Build the room card as one Text: the marked room name on line 1 (so the client knows
        # which room it is), then the description, then visible objects and players (excluding
        # the looking player and recycled objects).
        told = make_text('{room}', room=here)
        described = here.get_display_description()
        if isinstance(described, Text) or isinstance(described, str) and described:
            told = told + '\\n' + _described(described)  # keep multi-line descriptions intact
        found = here.get_display_contents()
        people = sys.player
        things, players = [], []
        for thing in found if isinstance(found, list) else []:
            if not isinstance(thing, Obj) or thing == player or not valid(thing):
                continue
            if isa(thing, people):
                players.append(thing)
            else:
                things.append(thing)
        if things:
            told = told + '\\n' + make_text('You see {things} here.', things=english_list(things))
        if players:
            are = '{people} is here.' if len(players) == 1 else '{people} are here.'
            told = told + '\\n' + make_text(are, people=english_list(players))
        return told
    '''
    + DESCRIBED
)

TELL_EXITS = verb(
    '''
    def tell_exits():
        """Refresh the exit bar for every player in this room.

        Sends each player a location event with the exits returned by get_display_exits(). Because
        only wizard verbs can call notify_location() for other players, this core verb wraps it for
        any caller.

        Called automatically by add_exit(), remove_exit(), and exit.connect(). Call it yourself
        whenever a room's dynamic exits change while players are present.
        """
        notify_location(this)
    '''
)

SHOW_EXITS = verb(
    '''
    def show_exits():
        """List the exits from here and where they lead.

        - An exit that is not obvious is left out. Its direction still works.
        """
        # exits_of() reads this room's get_display_exits(). Real exits show their destination,
        # while custom directions (without an exit Obj) show only the direction. Override this verb
        # and call exits_of(this) to format exits differently. Each direction links to its exit,
        # and room names stay marked in the Text.
        ways = exits_of(this)
        if not ways:
            player.tell('There are no obvious exits.')
            return
        listed = 'Obvious exits:'
        for way in ways:
            door = way['exit']
            if door is None:
                listed = listed + '\\n    ' + way['direction']
                continue
            try:
                there = door.destination
            except AttributeError:  # custom exit without a destination property
                there = None
            words = way['direction']
            shown = link(door, words) if words.strip() else make_text('{door}', door=door)
            listed = listed + '\\n    ' + shown
            if isinstance(there, Obj) and valid(there):
                listed = listed + make_text(' to {room} ({number})', room=there, number=repr(there))
            else:
                listed = listed + ' to nowhere yet'
        player.tell(listed)
    ''',
    "@exits",
)

FIND_EXIT = verb(
    '''
    def find_exit(name, exact=False):
        """Return the exit from this room matching name, or None.

        Matching priority:
        - Exact direction match first (so "north" beats "northeast").
        - Direction abbreviations from sys.abbreviations (so "s" finds south before "stairs").
        - Name or alias match via match_things() (full name, word, or unambiguous prefix).

        When exact is True, only full direction, name, or alias matches count. Commands like @dig
        use exact=True so "north" doesn't collide with "northeast".
        """
        key = ' '.join(str(name).lower().split())
        if not key:
            return None
        ways = [way for way in this.exits if valid(way)] if isinstance(this.exits, list) else []
        goes = []  # normalized direction of each exit, parallel to ways
        for way in ways:
            direction = way.direction
            going = ' '.join(direction.lower().split()) if isinstance(direction, str) else None
            if going == key:
                return way
            goes.append(going)
        if exact:
            for way in ways:
                aliases = way.aliases
                names = [way.name] + (aliases if isinstance(aliases, list) else [])
                if key in [' '.join(str(n).lower().split()) for n in names]:
                    return way
            return None
        known = sys.abbreviations
        for full, short in known.items() if isinstance(known, dict) else []:
            if isinstance(short, list) and key in short and full in goes:
                return ways[goes.index(full)]
        found = match_things(key, ways)
        return found[0] if len(found) == 1 else None
    '''
)

ROOM_ON_MOVE = verb(
    '''
    def on_move(event):
        """Announce arrivals and departures, then call entered() or left().

        Announces moves through an exit, as well as players moving themselves (such as typing
        "home"). Uses the exit's arrive_msg or leave_msg if set, falling back to this room's
        message, filled with the mover's name and pronouns.

        Non-player objects that move directly with move() are not announced automatically. Their
        own verbs should announce the move, or walk through an exit with way.use(this).
        """
        who = event.subject
        via = event.actor
        # Set way to the exit if the move went through one, or None for other actors (like a
        # player picking up a thing).
        way = via if via != who and via != player and valid(via) and isa(via, sys.exit) else None
        # Announce exit travel and self-initiated player moves between rooms (not inventory moves),
        # so taking, dropping, giving, or scripted object moves stay quiet here.
        walked = way is not None or (via == who and isa(who, sys.player) and not _held(event))
        # When a room ejects a player, the source room is the actor and already announced the
        # ejection, so only the destination room announces the arrival.
        sent = this == event.destination and via == event.source and via != who and isa(who, sys.player)
        if (walked and (this == event.destination or this == event.source)) or sent:
            # Pass objects in fields so the server marks and names them for each recipient.
            fields = {
                'here': this,
                'this': this,
                'direction': '' if way is None else way.direction,
                'exit': '' if way is None else way,
            }
            text = _said(this, way, 'arrive_msg' if this == event.destination else 'leave_msg', fields, who)
            if text:
                this.announce(text, who)
        if this == event.destination:
            this.entered(who)
        elif this == event.source:
            this.left(who)

    def _said(this, way, name, fields, who):
        # Use the exit's message if it defines a get_<name> verb or a non-None property (an exit's
        # arrive_msg defaults to None). Otherwise fall back to this room's message.
        if way is not None:
            try:
                own = getprop(way, name)
            except AttributeError:  # custom exit without this message property
                own = None
            if own is not None or 'get_' + name in verbs(way):
                return way.message(name, fields, who)
        return this.message(name, fields, who)

    def _held(event):
        # Return whether either end of the move is a player's inventory.
        for end in (event.source, event.destination):
            if valid(end) and isa(end, sys.player):
                return True
        return False
    '''
)

ROOM_BEFORE_MOVE = verb(
    '''
    def before_move(event):
        """Let exits veto outgoing moves and block unauthorized entry when locked.

        Because exits aren't in room contents, the move event doesn't automatically invoke the
        exit's before_move(). This room calls it so locked doors and custom exits can veto leaving
        with fail(). When this room is locked, it also blocks entry unless admits() returns True.
        """
        way = event.actor  # exit object when leaving through an exit
        leaving = this == event.source and way != event.subject and way != player
        if leaving and valid(way) and isa(way, sys.exit):
            way.before_move(event)
        arriving = this == event.destination and this != event.source
        if arriving and this.locked and not this.admits(event.subject):
            fail(make_text('{Room} is locked.', room=this))
    '''
)

ADMITS = verb(
    '''
    def admits(who):
        """Return whether who is allowed to enter this room.

        Anyone can enter an unlocked room. A locked room admits its owner, wizards, players in
        this.allowed, and anyone who satisfies its key (via is_unlocked_for()).

        Non-player objects are admitted if their owner is admitted, or if the active player is
        already in this room (for example, when dropping an object here).
        """
        if not this.locked:
            return True
        if _admitted(this, who):
            return True
        if isa(who, sys.player):
            return False
        return _admitted(this, owner(who)) or (valid(player) and player.location == this)

    def _admitted(this, who):
        allowed = this.allowed
        if who == owner(this) or is_wizard(who) or (isinstance(allowed, list) and who in allowed):
            return True
        return this.key is not None and this.is_unlocked_for(who)
    '''
)

LOCK_ROOM = command(
    '''
    def lock_room(key: str | None = None):
        """Lock this room of yours.

        - Then only you, wizards and those you @allow can come in.
        - With a key, whoever has it can come in too.
        - The key is something you carry or that is here, me, or #12.
        - Separate several keys with commas. Any one of them works.
        """
        set_task_perms(player)  # restrict lock changes to the room's owner or a wizard
        if this.locked and not key:
            fail(make_text('{Room} is already locked.', room=this))
        keys = _keys(player, key) if key else None
        try:
            if keys is not None:
                this.key = keys
            this.locked = True
        except PermissionError:
            fail(make_text("You can't lock {room}. It isn't yours.", room=this))
        if keys is None:
            player.tell(make_text('{Room} is locked. Only you and those you @allow can come in.', room=this))
        else:
            player.tell(make_text('{Room} is locked with {keys}. Only you, those you @allow and whoever '
                                  'has the key can come in.', room=this, keys=_key_names(keys)))
    '''
    + KEYS,
    "@lock <this>",
    "@lock <this> with <key>",
)

UNLOCK_ROOM = command(
    '''
    def unlock_room():
        """Unlock this room of yours.

        - Then anyone can come in.
        - This takes away its key too.
        """
        set_task_perms(player)  # restrict lock changes to the room's owner or a wizard
        if not this.locked and this.key is None:
            fail(make_text('{Room} is not locked.', room=this))
        try:
            this.locked = False
            if this.key is not None:
                this.key = None
        except PermissionError:
            fail(make_text("You can't unlock {room}. It isn't yours.", room=this))
        player.tell(make_text('{Room} is unlocked. Anyone can come in.', room=this))
    ''',
    "@unlock <this>",
)

ALLOW = command(
    '''
    def allow(person: Player):
        """Let a player into this room while it is locked.

        - @disallow undoes it.
        """
        set_task_perms(player)
        allowed = this.allowed if isinstance(this.allowed, list) else []
        if person in allowed:
            fail(make_text('{person} can already come into {room}.', person=person, room=this))
        try:
            this.allowed = allowed + [person]
        except PermissionError:
            fail(make_text("You can't change who comes into {room}. It isn't yours.", room=this))
        player.tell(make_text('{person} can come into {room} even when it is locked.', person=person,
                              room=this))
    ''',
    "@allow <person> <this>",
)

DISALLOW = command(
    '''
    def disallow(person: Player):
        """Stop letting a player into this room while it is locked.

        - This undoes @allow.
        """
        set_task_perms(player)
        allowed = this.allowed if isinstance(this.allowed, list) else []
        if person not in allowed:
            fail(make_text('{person} is not allowed into {room}.', person=person, room=this))
        try:
            this.allowed = [p for p in allowed if p != person]
        except PermissionError:
            fail(make_text("You can't change who comes into {room}. It isn't yours.", room=this))
        player.tell(make_text('{person} can no longer come into {room} while it is locked.', person=person,
                              room=this))
    ''',
    "@disallow <person> <this>",
)

EJECT = command(
    '''
    def eject(person: Person | None = None, thing: Obj | None = None):
        """Make someone or something leave this room of yours.

        - People go home, or to the first room when their home is here.
        - A thing goes back to its owner, into their hands.
        - A thing whose owner is gone goes nowhere.
        - You can't eject a wizard, an admin or a wizard's thing.
        - Lock the room with @lock here to keep people out.
        """
        # Either person or thing is populated by the matched pattern. A player given by ID while
        # out of reach arrives in thing, so check for a real player (an object that descends from
        # sys.player and owns itself). Puppets descend from sys.player without owning themselves,
        # so they are handled as things.
        what = person if person is not None else thing
        if what is None:
            return
        someone = isa(what, sys.player) and owner(what) == what
        if owner(this) != player and not is_wizard(player):
            if someone:
                fail(make_text("You can't eject anyone from {room}. It isn't yours.", room=this))
            fail(make_text("You can't eject anything from {room}. It isn't yours.", room=this))
        if someone:
            _eject_person(this, what)
        else:
            _eject_thing(this, what)

    def _eject_person(this, person):
        # Because the room is the actor, neither the room nor its contents (nor the player) can
        # block leaving. set_player(person) makes the move run as them, so only the destination
        # room is consulted. Tries their home, then sys.start_room, and finally None (nowhere,
        # from which "home" can bring them back). See Who may do what in the programming guide.
        if person == player:
            fail("You can't eject yourself. Type home to leave.")
        if is_wizard(person):
            fail(make_text("You can't eject {person}, a wizard.", person=person))
        if has_grant(person, 'admin'):
            fail(make_text("You can't eject {person}, an admin.", person=person))
        if person.location != this:
            fail(make_text("{person} isn't here.", person=person))
        fields = {'here': this, 'this': this, 'person': person}  # objects stay marked in Text
        person.tell(this.message('ejected_msg', fields, player))
        this.announce(this.message('oeject_msg', fields, player), [player, person])
        player.tell(this.message('eject_msg', fields, player))
        set_player(person)  # subsequent calls run with person as player
        for there in _ways_out_for(this, person):
            try:
                move(person, there)
                return
            except Failure:  # destination refused them, so try the next fallback
                pass
        move(person, None)

    def _ways_out_for(this, person):
        # Return fallback destinations: the player's home, then sys.start_room (excluding this room).
        out = []
        for there in (person.home, sys.start_room):
            if valid(there) and isa(there, sys.room) and there != this and there not in out:
                out.append(there)
        return out

    def _eject_thing(this, thing):
        # Return thing to its owner's inventory wherever they are. set_player(keeper) makes the
        # move act like their own take, so only the owner's before_move() is consulted (not the
        # room or thing). If refused, or if the owner is gone (so set_player() can't target them),
        # move thing to nowhere. Any contents move with it. See Events in the programming guide.
        _ejectable(this, thing)
        keeper = owner(thing)
        if valid(keeper) and isa(keeper, sys.player) and owner(keeper) == keeper:
            set_player(keeper)  # subsequent move runs with keeper as player
            _send(thing, keeper)
            if thing.location == this:  # owner refused it, is inside it, or it moved back
                _send(thing, None)
            set_player(player)  # restore the ejecting player
        else:
            _send(thing, None)
        # An on_move() handler on the thing might immediately move it back. Locking the room stops
        # it from re-entering unless its owner is here.
        if thing.location == this:
            fail(make_text('{Thing} came back. Lock the room with @lock here, then eject it again.',
                           thing=thing))
        fields = {'here': this, 'this': this, 'thing': thing}  # objects stay marked in Text
        player.tell(this.message('eject_thing_msg', fields, player))
        this.announce(this.message('oeject_thing_msg', fields, player), [player, keeper])
        # Only notify the owner if the thing actually reached them and they are connected, because
        # tell() output is not stored for offline players.
        if thing.location == keeper and connected(keeper):
            keeper.tell(this.message('ejected_thing_msg', fields, player))

    def _send(thing, where):
        # Move thing to where. A fail() inside on_move() runs after the move and can't undo it,
        # while a veto before the move leaves thing in place (which the caller checks).
        try:
            move(thing, where)
        except (Failure, ValueError):  # move was vetoed or would create a containment cycle
            pass

    def _ejectable(this, thing):
        # Verify thing is directly in this room and owned by someone other than the ejecting player
        # or a wizard. Puppets (children of sys.player that don't own themselves) count as things.
        if isa(thing, sys.room):
            fail(make_text('{Room} is a room. You can eject only people and things.', room=thing))
        # Exits aren't stored in room.contents. Room owners disconnect them in the objects pane,
        # which calls remove_exit().
        if isa(thing, sys.exit) and thing in this.exits:
            fail(make_text('{Exit} is an exit. To take it out of {room}, choose none as its From in the '
                           'objects pane.', exit=thing, room=this))
        try:
            where = thing.location
        except AttributeError:  # objects like sys have no location property
            where = None
        if where != this:
            if where == player:
                fail(make_text('You have {thing}. Drop it, then eject it.', thing=thing))
            if valid(where) and isa(where, sys.player):
                fail(make_text('{Holder} has {thing}. You can eject only what is in {room}.',
                               holder=where, thing=thing, room=this))
            if where is not None and valid(where) and where.location == this:
                fail(make_text('{Thing} is in {holder}. You can eject only what is in {room}.',
                               thing=thing, holder=where, room=this))
            fail(make_text("{Thing} isn't here.", thing=thing))
        keeper = owner(thing)
        if keeper == player:
            fail(make_text('{Thing} is yours. Take it, or move it with @move.', thing=thing))
        if valid(keeper) and is_wizard(keeper):
            fail(make_text("You can't eject {thing}. A wizard owns it.", thing=thing))
    ''',
    "@eject <person>",
    "@eject <thing>",
)

# -- room exits (add_exit / remove_exit) -------------------------------------------------------

# Shared helpers for room exit management. Only the room's owner or a wizard may remove exits.
MAY_REWIRE = """
    def _name(thing):
        return name_of(thing) if valid(thing) else repr(thing)

    def _title(text):
        return text[:1].upper() + text[1:]

    def _may_rewire(room, who):
        if not (owner(room) == who or is_wizard(who)):
            raise PermissionError("You can't change the exits of " + _name(room) + ". It isn't yours.")
"""

ADD_EXIT = verb(
    '''
    def add_exit(way):
        """Attach exit way as an outgoing exit from this room.

        Controls who can build from this room. Allows callers where caller_perms() is the room's
        owner or a wizard, or when this.buildable is True (like the start room). Called by @dig,
        @connect, and the client's exit controls (similar to LambdaCore's $room:add_exit).
        Override add_exit() on your room to allow other builders, using fail() to refuse and
        inherited(way) to finish attaching the exit.

        The exit must be owned by the caller (or any exit for a wizard verb). When a room's custom
        add_exit() runs as the room's owner for a building player, the player's own unattached exit
        is also allowed (preventing exits from being stolen from another room).

        Updates way.source and this.exits, removes way from its previous room's exits, moves way to
        None (exits aren't stored in room contents), and notifies affected rooms via tell_exits().
        Raises PermissionError on unauthorized attempts or ValueError if way is not an exit.
        """
        who = caller_perms()
        if not (owner(this) == who or is_wizard(who) or this.buildable):
            raise PermissionError("You can't dig from " + _name(this) + ". It isn't yours. Ask its owner to "
                                  + 'let you, or dig from a room of yours.')
        if not valid(way) or not isa(way, sys.exit):
            raise ValueError(_title(_name(way)) + ' is not an exit.')
        old = way.source
        if not (owner(way) == who or is_wizard(who)):
            refused = "You can't add " + _name(way) + ' to ' + _name(this) + '.'
            if owner(way) != player:
                raise PermissionError(refused + " It isn't yours.")
            if valid(old):
                raise PermissionError(refused + ' It leads from ' + _name(old) + '.')
        moved = valid(old) and old != this and isa(old, sys.room)
        if moved:
            ways = old.exits
            if isinstance(ways, list) and way in ways:
                old.exits = [w for w in ways if w != way]
        way.source = this
        ways = this.exits if isinstance(this.exits, list) else []
        if way not in ways:
            this.exits = ways + [way]
        if way.location is not None:
            move(way, None)
        this.tell_exits()  # refresh exits for players in this room
        if moved:
            old.tell_exits()  # refresh exits for players in the previous room
    '''
    + MAY_REWIRE
)

REMOVE_EXIT = verb(
    '''
    def remove_exit(way):
        """Remove exit way from this room's exits.

        Requires caller_perms() to be this room's owner or a wizard. Clears way.source (leaving
        way's destination and location untouched), even if way wasn't listed in this.exits. Calls
        tell_exits() to refresh players in the room.

        Raises PermissionError if unauthorized, or ValueError if way doesn't lead from this room.
        """
        _may_rewire(this, caller_perms())
        ways = this.exits if isinstance(this.exits, list) else []
        leads = valid(way) and isa(way, sys.exit) and way.source == this
        if way not in ways and not leads:
            raise ValueError(_title(_name(way)) + ' is not an exit from ' + _name(this) + '.')
        if way in ways:
            this.exits = [w for w in ways if w != way]
        if leads:
            way.source = None
        this.tell_exits()  # refresh exits for players in this room
    '''
    + MAY_REWIRE
)

ENTERED = verb(
    '''
    def entered(who):
        """Hook called by on_move() after who arrives here. Override on your room to react."""
        pass
    '''
)

LEFT = verb(
    '''
    def left(who):
        """Hook called by on_move() after who leaves here. Override on your room to react."""
        pass
    '''
)

# -- room commands: look, say, emote, go, and huh ----------------------------------------------

LOOK = verb(
    '''
    def look(thing=None):
        """Look around, or at something.

        - The thing can be here, in your hands, or anywhere by its number, such as #12.
        - Out of reach, you see only its name and description.
        """
        # Objects in reach render via look_self() and receive a 'look' event from this room.
        # Out-of-reach objects show only their name and description as a Text (with no look event).
        # Out-of-reach rooms still emit a 'room' card event without contents, and clients check the
        # room ID to tell it isn't the player's current room.
        # Detailed rooms may pass plain text strings through inherited(), which fail with the same
        # "I see no ..." message as an unmatched slot.
        if thing is None:  # bare "look" targets this room
            thing = this
        if isinstance(thing, str):
            words = thing.split(None, 1)  # strip leading article to match parser error wording
            if len(words) > 1 and words[0].lower() in ('a', 'an', 'the'):
                thing = words[1]
            fail('I see no "' + thing + '" here.')
        if not in_reach(player, thing):
            # Objects that don't descend from root (such as sys) have no get_display_description().
            shown = thing.get_display_description() if 'get_display_description' in verbs(thing) else None
            line = make_text('{thing}', thing=thing)
            if isa(thing, sys.room):
                if isinstance(shown, Text) or isinstance(shown, str) and shown:
                    line = line + '\\n' + _described(shown)  # keep multi-line descriptions intact
                notify_event(player, {'type': 'text', 'kind': 'room', 'text': line})
                return
            if isinstance(shown, Text) and str(shown) or isinstance(shown, str) and shown:
                line = line + '\\n' + shown  # keep multi-line descriptions intact
            player.tell(line)
            return
        thing.look_self()
        emit('look', subject=thing)
    '''
    + REACH
    + DESCRIBED,
    "l*ook",
    "l*ook [at|in|on] <thing>",
)

SAY = command(
    '''
    def say(text: str, person: Person | None = None):
        """Say something to everyone here.

        - say to Bob hello says it to Bob. Everyone here hears it.
        - If the words after to name nobody here, the whole line is said.
        - If they start with the name of a player who isn't here, nothing is said.
        """
        # Only "say to <person> <text...>" populates person. Plain speech ("say hello", '"hello',
        # or "say to be or not to be" when nobody matches) leaves person as None. Addressing
        # yourself says the full argstr aloud. Orders directed at a player also pass them as person
        # (see Orders in the programming guide).
        # Announces to everyone in the room, then emits a 'say' event with to=person (or None).
        # Lines naming people use Text so names stay marked, with spoken text appended via +.
        to = person
        if person is not None and person == player:
            to, text = None, argstr
        if to is None:
            player.tell('You say, "' + text + '"')
            this.announce(make_text('{name} says, "') + text + '"', player)
        else:
            player.tell(make_text('You say to {person}, "', person=to) + text + '"')
            to.tell(make_text('{name} says to you, "') + text + '"')
            this.announce(make_text('{name} says to {person}, "', person=to) + text + '"', [player, to])
        emit('say', subject=player, text=text, emote=False, to=to)
    ''',
    "say <text...>",
    "say to <person> <text...>",
    '"<text...>',
)

EMOTE = command(
    '''
    def emote(text):
        """Show everyone here something you do.

        - Type :waves and everyone here sees your name, then waves.
        """
        # Announce to everyone in the room (including the player), marking the player's name in a
        # Text and appending the emote text with +. Then emit a 'say' event with emote=True.
        joint = '' if text[:1] in ("'", ',') else ' '
        this.announce(make_text('{name}') + joint + text)
        emit('say', subject=player, text=text, emote=True, to=None)
    ''',
    "emote <text...>",
    ":<text...>",
)

GO = command(
    '''
    def go(direction: str):
        """Go through an exit.

        - Typing the direction alone works too, such as north.
        """
        way = this.find_exit(direction)
        if way is None:
            fail("You can't go that way.")
        way.use(player)
    ''',
    "go <direction>",
)

# Guarded like a command because it acts for the player. Walks them through matching exits with
# wizard permissions, and forwards unmatched lines using _asker() permissions.
ROOM_HUH = command(
    '''
    def huh(line):
        """Handle an input line that no command matched in this room.

        If line matches an exit from this room, moves the player through it. If line is a known
        direction (from sys.abbreviations or its short forms) with no exit here, fails with
        "You can't go that way."

        Otherwise forwards line to player.huh() if defined, or to sys.huh() (which handles
        "@<message> <thing> is <text...>"), using the player's permissions for direct input.

        Override huh() on your room to handle custom input (like the gallery's echoing hall). Call
        inherited(line) for everything else, which runs with your verb's permissions because your
        override controls the text passed on.
        """
        way = this.find_exit(line)
        if way is not None:
            way.use(player)
            return
        # Directions aren't registered as commands, so all direction input reaches huh(). Reject
        # unmatched directions here instead of passing them to player.huh() or sys.huh().
        word = ' '.join(line.lower().split())
        known = sys.abbreviations
        for full, short in known.items() if isinstance(known, dict) else []:
            if word == full or (isinstance(short, list) and word in short):
                fail("You can't go that way.")
        set_task_perms(_asker(player))  # player for direct input, or override owner
        if 'huh' in verbs(player):
            player('huh', line)  # call by name because sys.player defines no huh() for typecheck
        else:
            sys.huh(line)
    '''
    + ASKER
)

# Default @eject messages for ejecting a player (to actor, room, and ejected player).
EJECT_MSG = "You eject {person} from {here}."
OEJECT_MSG = "{name} ejects {person}."
EJECTED_MSG = "{name} ejects you from {here}."
# Default @eject messages for ejecting a thing (to actor, room, and thing's owner).
EJECT_THING_MSG = "You eject {thing} from {here}."
OEJECT_THING_MSG = "{name} ejects {thing}."
EJECTED_THING_MSG = "{name} ejects {thing} from {here}. You have it now."

ROOM = Prototype(
    "room",
    "generic room",
    "A room like any other.",
    props={
        # Wizard-owned so only add_exit and remove_exit modify it, keeping it in sync with exit.source.
        "exits": [],
        "arrive_msg": rc("{name} arrives."),
        "leave_msg": rc("{name} leaves."),
        "buildable": False,  # whether any player can @dig from this room
        "locked": rc(False),  # whether entry is restricted to owner, wizards, allowed, and keyholders
        "allowed": rc([]),  # players permitted to enter while locked
        "key": rc(None),  # optional key object(s) granting entry while locked (see moot.core.root)
        "eject_msg": rc(EJECT_MSG),  # shown to the player ejecting someone
        "oeject_msg": rc(OEJECT_MSG),  # shown to others when someone is ejected
        "ejected_msg": rc(EJECTED_MSG),  # shown to the ejected player
        "eject_thing_msg": rc(EJECT_THING_MSG),  # shown to the player ejecting a thing
        "oeject_thing_msg": rc(OEJECT_THING_MSG),  # shown to others when a thing is ejected
        "ejected_thing_msg": rc(EJECTED_THING_MSG),  # shown to the ejected thing's owner
    },
    verbs=(
        LOOK,
        SAY,
        EMOTE,
        GO,
        ROOM_HUH,
        ROOM_LOOK_SELF,
        GET_DISPLAY_CONTENTS,
        GET_DISPLAY_EXITS,
        FIND_EXIT,
        ROOM_BEFORE_MOVE,
        ADMITS,
        ROOM_ON_MOVE,
        ENTERED,
        LEFT,
        LOCK_ROOM,
        UNLOCK_ROOM,
        ALLOW,
        DISALLOW,
        EJECT,
        SHOW_EXITS,
        TELL_EXITS,
        ADD_EXIT,
        REMOVE_EXIT,
    ),
    declarations={
        "description": declare(
            "text",
            "What someone sees when they look around, exits included.",
        ),
        "arrive_msg": declare(
            "str",
            "What the others here see when someone walks in.",
            default="{name} arrives.",
        ),
        "leave_msg": declare(
            "str",
            "What the others here see when someone walks out.",
            default="{name} leaves.",
        ),
        "locked": declare(
            "bool",
            "Whether only you, wizards and those you @allow can come in.",
            default=False,
        ),
        "eject_msg": message(EJECT_MSG, "What you are told as you eject someone."),
        "oeject_msg": message(OEJECT_MSG, "What the others here see as someone is ejected."),
        "ejected_msg": message(EJECTED_MSG, "What someone you eject is told."),
        "eject_thing_msg": message(EJECT_THING_MSG, "What you are told as you eject a thing."),
        "oeject_thing_msg": message(OEJECT_THING_MSG, "What the others here see as a thing is ejected."),
        "ejected_thing_msg": message(EJECTED_THING_MSG, "What the owner of a thing you eject is told."),
    },
)
