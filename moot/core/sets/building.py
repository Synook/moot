"""Building command set prototype and verbs (@dig, @create, @move, @describe, @name, etc.)."""

from moot.core.places import CONNECT_EXIT
from moot.core.prototype import (
    FEATURES,
    REFUSED,
    WRITABLE,
    Prototype,
    command,
    verb,
)
from moot.core.system import MESSAGE_TARGET

# -- building --------------------------------------------------------------------------------------

# Shared helper for @dig and @create. It renames a newly created object through its set_name hook
# under the calling player's permissions so custom prototypes can validate, normalize, or reject
# names. If set_name fails or raises an error, every object created so far is recycled.
NAME_MADE = """
    def _name_made(player, made, thing, name):
        # Name thing through its set_name hook as the player. If set_name rejects the name or
        # raises an error, recycle every object in made so nothing is left behind.
        set_task_perms(player)
        try:
            if 'set_name' in verbs(thing):
                thing.set_name(name)
            else:
                thing.name = name
        except (Failure, PermissionError, ValueError) as e:
            _unmake(made)
            fail(str(e))
        except Exception:
            _unmake(made)
            raise

    def _unmake(made):
        for one in made:
            if valid(one):
                recycle(one)
"""

DIG = command(
    '''
    def dig(direction: str, name: str, door: str | None = None):
        """Dig a new room, with exits there and back.

        - You can dig from your own rooms and from the first room.
        - Some rooms let others dig too. A room's add_exit decides who.
        - With through, a door of yours that you carry or that is here becomes the way there,
          instead of a new exit.
        """
        # The current room's add_exit hook decides whether the player can dig from here. With
        # "through", reuse an existing door the player owns instead of creating a new exit.
        here = player.location
        if not isa(here, sys.room):
            fail('You can only dig from a room.')
        way = ' '.join(direction.lower().split())
        for full, short in sys.abbreviations.items():
            if way in short:
                way = full
        if here.find_exit(way, True) is not None:  # exact match so north won't match northeast
            fail('There is already an exit ' + way + ' from here.')
        gate = _door(player, here, door) if door else None
        sys.check_quota(player, 3 if gate is None else 2)  # room plus one or two new exits
        back = sys.opposites.get(way, 'back')
        room = create(sys.room, owner=player)
        made = [room]
        _name_made(player, made, room, name)  # switches task perms to the player
        there = _exit(player, made, way, room) if gate is None else gate
        home = _exit(player, made, back, here)
        was = None if gate is None else gate.direction
        if gate is not None:
            gate.direction = way  # let add_exit inspect the direction, just like a new exit
        set_task_perms(player)  # run add_exit with the player's permissions
        try:
            here.add_exit(there)
        except (PermissionError, ValueError, Failure) as e:  # core refusal or custom fail()
            if gate is not None:
                gate.direction = was  # dig failed, so restore the door's old direction
            for made in [room, home] if gate is not None else [room, home, there]:
                recycle(made)  # clean up the newly created room and exits
            fail(str(e))
        if gate is not None:
            _connect(gate, way, room)
        room.add_exit(home)
        # Concatenate the typed direction strings with + so they stay literal plain text.
        through = '' if gate is None else make_text(' through {door}', door=gate)
        dug = 'You dig ' + way + through + make_text(' to {room} ({number})', room=room, number=repr(room))
        if back != 'back':
            player.tell(dug + ', with an exit back ' + back + '.')
        else:  # no known opposite direction, so the return exit is named "back"
            player.tell(dug + '. The exit back is called back.')
        if gate is not None and 'set_up' in verbs(gate):
            gate.set_up()  # run the door's setup hook now that it is connected
        player.tell("Look does not list exits. Name them in each room's description with @describe here "
                    + 'as ...')

    def _door(player, here, typed):
        # Find an unconnected exit the player owns in their inventory or this room. When
        # multiple objects match, which() prompts the player to choose.
        gate = which(typed, player.contents + here.contents)
        if gate is None:
            fail('I see no "' + typed + '" here.')
        if not isa(gate, sys.exit) or not (owner(gate) == player or is_wizard(player)):
            fail('You can dig only through an exit of yours, such as a locked door from the gallery.')
        if valid(gate.destination):
            fail(make_text('{Door} already leads somewhere.', door=gate))
        return gate

    def _exit(player, made, direction, destination):
        way = create(sys.exit, owner=player)
        made.append(way)
        _name_made(player, made, way, direction)
        return _connect(way, direction, destination)

    def _connect(way, direction, destination):
        # Point way at destination and add the direction and its abbreviations as aliases so
        # commands can match it. The room's add_exit later sets its source and removes it from
        # any inventory.
        way.direction = direction
        aliases = way.aliases if isinstance(way.aliases, list) else []
        more = ([] if way.name == direction else [direction]) + sys.abbreviations.get(direction, [])
        way.aliases = aliases + [a for a in more if a not in aliases]
        way.destination = destination
        return way
    '''
    + NAME_MADE,
    "@dig <direction> to <name...>",
    "@dig <direction> through <door> to <name...>",
)

CREATE = command(
    '''
    def create_thing(name: str, kind: str = 'thing'):
        """Create a new thing in your hands.

        - The kinds are thing, container, note, sign and chatterbox.
        - @create from makes one from another thing.
        """
        kinds = sys.kinds
        parent = kinds.get(kind.lower())
        if parent is None:
            fail('There is no kind "' + kind + '". You can create ' + english_list(sorted(kinds), 'or')
                 + '.')
        sys.check_quota(player)
        thing = create(parent, owner=player, location=player)  # skip move hooks at creation
        _name_made(player, [thing], thing, name)
        player.tell(make_text('You create {thing} ({number}).', thing=thing, number=repr(thing)))
    '''
    + NAME_MADE,
    "@create <name...>",
    "@create <kind> called <name...>",
)

# Shared helper for commands that resolve an object reference manually (such as @verb, @property,
# @chparent, and @chown). Accepts me, here, #N, or a name held by the player or in the current room.
SOURCE = """
    def _source(player, text):
        # Resolve text to an object: me, here, any valid #N, or an object held or in this
        # room. When multiple objects match, which() prompts the player to choose.
        here = player.location
        words = ' '.join(text.split())
        if words.lower() == 'me':
            return player
        if words.lower() == 'here' and here is not None:
            return here
        if words[:1] == '#' and words[1:].isdigit() and len(words) <= 19:
            found = Obj(int(words[1:]))
            if not valid(found):
                fail('There is no ' + words + '.')
            return found
        things = player.contents + (here.contents if here is not None else [])
        found = which(words, things)
        if found is None:
            fail('I see no "' + words + '" here.')
        return found
"""

# Shared helper for commands with Obj | str slots (such as @create from and @move). When the parser
# cannot resolve the input to an object, it passes the raw string and _missing builds the error.
NOTHING = """
    def _missing(text):
        # Build the error message for an unresolved #N or object name.
        words = ' '.join(text.split())
        if words[:1] == '#' and words[1:].isdigit():
            return 'There is no ' + words + '.'
        return 'I see no "' + words + '" here.'
"""

CREATE_FROM = command(
    '''
    def create_from(thing: Obj | str, name: str):
        """Create a thing from another, in your hands.

        - The thing is something you carry or that is here, or #12.
        - It must be yours, or fertile like the gallery's prototypes.
        - A room starts nowhere. Connect an exit to it, or go there with @go.
        """
        # Create rooms with location=None (like @dig) because players cannot carry rooms.
        # The command parser resolves the parent slot and prompts if multiple objects match.
        if isinstance(thing, str):
            fail(_missing(thing))
        parent = thing
        if not (fertile(parent) or owner(parent) == player or is_wizard(player)):
            fail(make_text("You can't make things from {parent}. It isn't fertile or yours.", parent=parent))
        sys.check_quota(player)
        room = isa(parent, sys.room)
        # Set location directly at creation so move hooks do not run.
        made = create(parent, owner=player, location=None if room else player)
        kept = _kept(made, player)  # inspect property perms before _name_made changes task perms
        _name_made(player, [made], made, name)
        player.tell(make_text('You create {made} ({number}) from {parent} ({source}).', made=made,
                              number=repr(made), parent=parent, source=repr(parent)))
        for whose, names in kept:
            # Properties without the c permission keep the prototype owner's ownership on
            # every child, so warn the player using the same wording as the gallery form.
            who = whose if valid(whose) else repr(whose)
            listed = english_list(names[:8] + (['more'] if len(names) > 8 else []))
            if len(names) == 1:
                player.tell(make_text("The value of {listed} stays {who}'s on your copy. Only {who} and "
                                      'wizards can change it.', listed=listed, who=who))
            else:
                player.tell(make_text("The values of {listed} stay {who}'s on your copy. Only {who} and "
                                      'wizards can change them.', listed=listed, who=who))
        if room:
            player.tell('It is nowhere, so nobody can reach it yet. Connect an exit to it with @connect, or '
                        + 'go there with @go ' + repr(made) + '.')

    def _kept(made, player):
        # Return [owner, [prop_names]] pairs for inherited properties without c that belong
        # to another non-wizard player, because the copy's owner cannot edit them. Wizard
        # properties like location are omitted.
        kept = []
        for name in properties(made):
            info = property_info(made, name)
            whose = info['owner']
            if 'c' in info['perms'] or whose == player or is_wizard(whose):
                continue
            pair = [p for p in kept if p[0] == whose]
            if pair:
                pair[0][1].append(name)
            else:
                kept.append([whose, [name]])
        return kept
    '''
    + NOTHING
    + NAME_MADE,
    "@create from <thing> called <name...>",
)

# -- moving things -------------------------------------------------------------------------------
# @move is defined here, and @connect is defined in moot.core.places alongside the exit verbs.

MOVE_THING = command(
    '''
    def move_thing(thing: Obj | str, place: Obj | str | None = None):
        """Move something of yours somewhere else.

        - The thing is something you carry or that is here, or #12.
        - The place is me, here, nowhere, #12, or something you carry or that is here.
        - A wizard can move anything.
        """
        # The parser resolves both slots and prompts when multiple objects match. Ending with
        # "nowhere" matches the second pattern because literal words take priority over slots.
        set_task_perms(player)  # enforce move permissions as the calling player
        if isinstance(thing, str):
            fail(_missing(thing))
        if isinstance(place, str):
            fail(_missing(place))
        what = thing
        where = place  # None when moving to nowhere
        if what == player:
            fail("You can't @move yourself. Walk, or type home.")
        try:
            at = what.location
        except AttributeError:  # sys has no location
            fail(make_text("You can't move {thing}.", thing=what))
        if at == where:
            fail(make_text('{Thing} is already there.', thing=what))
        inside = where
        for _ in range(100):
            if inside is None:
                break
            if inside == what:
                fail(make_text("You can't move {thing} into something inside it.", thing=what))
            try:
                inside = inside.location
            except AttributeError:  # sys has no location
                break
        try:
            move(what, where)
        except PermissionError as e:
            _refused(e, make_text("You can't move {thing}. It isn't yours.", thing=what))
        except ValueError:
            place = 'nowhere' if where is None else where
            fail(make_text("You can't move {thing} to {place}.", thing=what, place=place))
        there = 'nowhere' if where is None else _label(where)
        player.tell(make_text('You move {thing} to {there}.', thing=_label(what), there=there))

    def _label(thing):
        # Format an object with its ID, such as "a lantern (#12)", as a highlighted Text.
        return make_text('{thing} ({number})', thing=thing, number=repr(thing))
    '''
    + NOTHING
    + REFUSED,
    "@move <thing> to|into <place>",
    "@move <thing> to|into nowhere",
)

DESCRIBE_THING = command(
    '''
    def describe_thing(thing, text):
        """Describe something of yours.

        - here is the room you are in, and me is you.
        - Name anything of yours by its number, such as #12.
        """
        # Verify write permission first, then update via set_description if present so custom
        # prototypes can validate, normalize, or reject the text.
        set_task_perms(player)
        refused = make_text("You can't describe {thing}. It isn't yours.", thing=thing)
        writable = _writable(player, thing, 'description')
        if writable is None:  # objects like sys have no description property
            fail(make_text('{thing} has no description.', thing=thing))
        if not writable:
            fail(refused)
        try:
            if 'set_description' in verbs(thing):
                thing.set_description(text)
            else:
                thing.description = text
        except PermissionError as e:
            _refused(e, refused)
        except ValueError as e:
            fail(str(e))
        player.tell(make_text('You describe {thing}.', thing=thing))
    '''
    + WRITABLE
    + REFUSED,
    "@describe <thing> as <text...>",
)

NAME_THING = command(
    '''
    def name_thing(thing, text):
        """Rename something of yours.

        - @name me as <name> renames you.
        - No two players have the same name.
        """
        # Verify permission first, then rename via set_name so prototypes can validate or
        # reject the new name. A player's name property is wizard-owned, so player.set_name
        # enforces player-name rules and performs the write itself.
        # Print the old and new names as plain strings to show the exact change.
        set_task_perms(player)
        old = one_line(thing.name)
        refused = make_text("You can't rename {thing}. It isn't yours.", thing=thing)
        if isa(thing, sys.player):
            if thing != player and not is_wizard(player):
                fail(refused)
        elif not _writable(player, thing, 'name'):
            fail(refused)
        if 'set_name' in verbs(thing):
            thing.set_name(text)  # raises Failure with a reason if rejected
        else:  # objects that do not inherit from root, such as sys
            try:
                thing.name = text
            except PermissionError as e:
                _refused(e, refused)
        player.tell('You rename ' + old + ' to ' + one_line(thing.name) + '.')
    '''
    + WRITABLE
    + REFUSED,
    "@name <thing> as <text...>",
)

# Shared helper that prints object and schedule quotas for @quota.
QUOTA_SHOWN = """
    def _show_quota(player, who, kinds):
        # Display who's current usage and limit for each quota kind ("objects" or "schedules").
        you = who == player
        named = 'You' if you else who
        counts = quota(who)
        for kind in kinds:
            used, limit = counts[kind]['used'], counts[kind]['limit']
            do, does = ('own', 'owns') if kind == 'objects' else ('have', 'has')
            if limit is None:
                line = '{who} ' + ('are' if you else 'is') + ' a wizard, with no quota of {kind}.'
            else:
                own = who.quota_objects if kind == 'objects' else who.quota_schedules
                line = ('Your' if you else "{who}'s") + ' quota is {limit} {unit}' + (
                    ", the world's default." if own is None else '.')
            unit = kind[:-1] if limit == 1 else kind
            player.tell(make_text(line + ' {who} {does} {used}.', who=named, kind=kind, limit=limit,
                                  unit=unit, does=do if you else does, used=used))
"""

SHOW_QUOTA = command(
    '''
    def show_quota(person: Player, n: str | None = None):
        """Show how many objects and schedules someone can have.

        - <person> can be me.
        - A wizard has no quota.
        - Only a wizard or an admin can change a quota.
        - A quota is a whole number, or default for the world's default.
        """
        if n is None:
            _show_quota(player, person, ['objects', 'schedules'])
            return
        if not has_grant(player, 'admin'):
            fail('Only a wizard or an admin can change a quota.')
        # Distinguish the two setter patterns using the text before "is". Ending in
        # "schedules" selects the schedule quota unless it matches the player's full name.
        typed = ' '.join(argstr.split()).lower()
        before = typed[:len(typed) - len(' '.join(n.split()))].strip()[:-2].strip()
        name = ' '.join(str(person.name).split()).lower()
        of_schedules = before.endswith(' schedules') and before != name
        kind = 'schedules' if of_schedules else 'objects'
        word = n.strip().lower()
        if word == 'default':
            value = None
        elif word.isdigit() and len(word) <= 7 and int(word) <= 1000000:
            value = int(word)
        else:
            fail('A quota is a whole number of ' + kind + ' up to a million, or default.')
        if of_schedules:
            person.quota_schedules = value
        else:
            person.quota_objects = value
        _show_quota(player, person, [kind])
    '''
    + QUOTA_SHOWN,
    "@quota <person>",
    "@quota <person> is <n>",
    "@quota <person> schedules is <n>",
)

FERTILE = command(
    '''
    def make_fertile(thing):
        """Let anyone make things from something of yours.

        - To list it in the gallery too, set its gallery to true.
        - On each copy, a property without c keeps your value, which the copy's owner can't change.
        - @infertile undoes it.
        """
        set_task_perms(player)
        try:
            set_fertile(thing, True)
        except PermissionError as e:
            _refused(e, make_text("You can't change who makes things from {thing}. It isn't yours.",
                                  thing=thing))
        player.tell(make_text('Anyone can make things from {thing} now. To list it in the gallery, set its '
                              'gallery to true in the objects pane.', thing=thing))
        kept = _kept(thing)
        if not kept:
            return
        whose = 'yours' if owner(thing) == player else "{owner}'s"
        if len(kept) == 1:
            player.tell(make_text('The value of {kept} stays ' + whose + " on every copy, so the copy's "
                                  "owner can't change it. Give it c in the objects pane for each owner to "
                                  'have their own.', kept=kept[0], owner=owner(thing)))
        else:
            player.tell(make_text('The values of {kept} stay ' + whose + " on every copy, so the copy's "
                                  "owner can't change them. Give them c in the objects pane for each owner "
                                  'to have their own.', kept=english_list(kept), owner=owner(thing)))

    def _kept(thing):
        # Return readable properties defined directly on thing that lack the c permission.
        # Child objects inherit these as owned by thing's owner, so child owners cannot edit them.
        out = []
        for name in properties(thing):
            info = property_info(thing, name)
            if info['definer'] == thing and 'r' in info['perms'] and 'c' not in info['perms']:
                out.append(name)
        return out
    '''
    + REFUSED,
    "@fertile <thing>",
)

INFERTILE = command(
    '''
    def make_infertile(thing):
        """Stop others making things from something of yours.

        - You and wizards still can.
        """
        set_task_perms(player)
        try:
            set_fertile(thing, False)
        except PermissionError as e:
            _refused(e, make_text("You can't change who makes things from {thing}. It isn't yours.",
                                  thing=thing))
        player.tell(make_text('Only you and wizards can make things from {thing} now.', thing=thing))
    '''
    + REFUSED,
    "@infertile <thing>",
)

MESSAGES = verb(
    '''
    def messages(thing: str):
        """List something's messages and what each says.

        - Each line is a command. Type it with new text to change the message.
        - {name} is who does it, and {thing} is the thing.
        - {this} is the container or room.
        - {they}, {them}, {their}, {theirs} and {themself} are their pronouns.
        - {They} and the other capitalised fields start with a capital.
        """
        # Only list messages declared on the object or its prototype chain.
        words = ' '.join(thing.split())
        target = _target(player, words)
        if target is None:
            fail('I see no "' + words + '" here.')
        lines = []
        for name in _message_names(target):
            try:
                value = getprop(target, name)
            except (AttributeError, PermissionError):
                continue
            if isinstance(value, str):
                shown = one_line(value)  # collapse line breaks to match how messages render
            else:
                shown = '(unset)' if value is None else repr(value)
            lines.append('@' + name + ' ' + words + ' is ' + shown)
        # Append the formatted message lines with + so placeholder braces stay literal.
        if not lines:
            player.tell(make_text('{Target} has no messages.', target=_label(target)))
            return
        head = make_text('Messages of {target}. Type a line with new text to change it:',
                         target=_label(target))
        fields = '{name} is who does it, {thing} the thing and {this} the container or room.'
        pronouns = ('{they}, {them}, {their}, {theirs} and {themself} are their pronouns, and {They} '
                    + 'starts with a capital.')
        player.tell(head + '\\n' + '\\n'.join(lines + [fields, pronouns]))

    def _message_names(target):
        # Collect declared *_msg property names from the furthest ancestor down to target.
        chain = []
        obj = target
        while obj is not None and len(chain) < 50:
            chain.append(obj)
            obj = parent(obj)
        names = []
        for ancestor in reversed(chain):
            try:
                declared = getprop(ancestor, 'declarations')
            except (AttributeError, PermissionError):
                continue
            for name in declared if isinstance(declared, dict) else {}:
                if isinstance(name, str) and name.endswith('_msg') and name not in names:
                    names.append(name)
        return names
    '''
    + MESSAGE_TARGET
    + FEATURES,
    "@messages <thing...>",
)

# Object management commands (@chparent, @recycle, @rmverb, @property). Their helpers are also
# shared with @verb (programming set) and @chown (admin set).

# Shared display helpers for formatting objects with their #N IDs (such as "a lantern (#12)").
LABELLED = """
    def _name(thing):
        # Return thing for make_text when it has a name, or fall back to its #N ID.
        return thing if name_of(thing) else repr(thing)

    def _label(thing):
        # Format thing with its #N ID, such as "a lantern (#12)", falling back to "something"
        # if it has no name.
        named = thing if name_of(thing) else 'something'
        return make_text('{thing} ({number})', thing=named, number=repr(thing))
"""

CHPARENT = command(
    '''
    def change_parent(thing: str, parent: str):
        """Make something of yours from another parent.

        - Name each as for @create from.
        - The parent must be fertile or yours.
        - It keeps the values its old parent gave it.
        """
        set_task_perms(player)  # enforce chparent permissions as the calling player
        what = _source(player, thing)
        new = _source(player, parent)
        if owner(what) != player and not is_wizard(player):
            fail(make_text("You can't change what {thing} is made from. It isn't yours.", thing=_name(what)))
        if not (fertile(new) or owner(new) == player or is_wizard(player)):
            fail(make_text("You can't make things from {thing}. It isn't fertile or yours.",
                           thing=_name(new)))
        try:
            kept = chparent(what, new)
        except (PermissionError, ValueError) as e:
            fail(str(e))
        if kept:
            player.tell(make_text('You make {thing} a child of {parent}. It keeps its values of {kept}.',
                                  thing=_label(what), parent=_label(new), kept=english_list(kept)))
        else:
            player.tell(make_text('You make {thing} a child of {parent}.', thing=_label(what),
                                  parent=_label(new)))
    '''
    + SOURCE
    + LABELLED,
    "@chparent <thing> to <parent>",
)

RECYCLE = command(
    '''
    def recycle_thing(thing: str):
        """Recycle something of yours for good.

        - You type yes first, to be sure.
        - What it holds is left where it was.
        - You can't recycle a player, or what others are made from.
        """
        set_task_perms(player)  # enforce recycle permissions as the calling player
        what = _recyclable(player, thing)
        # Real players inherit from sys.player and own themselves. Other children of
        # sys.player (such as puppets or player prototypes) belong to another owner and can
        # be recycled.
        if isa(what, sys.player) and owner(what) == what:
            fail("You can't recycle a player.")
        if owner(what) != player and not is_wizard(player):
            fail(make_text("You can't recycle {thing}. It isn't yours.", thing=_name(what)))
        # Save the name as plain text before recycling, because confirm() takes a string and
        # the object no longer exists after recycle() succeeds.
        name = name_of(what)
        words = (name if name else 'something') + ' (' + repr(what) + ')'
        if not confirm('Recycle ' + words + ' for good? Type yes to recycle it.'):
            player.tell(make_text('You keep {thing}.', thing=_label(what)))
            return
        try:
            recycle(what)
        except (PermissionError, ValueError) as e:
            fail(str(e))
        player.tell('You recycle ' + words + '.')

    def _recyclable(player, typed):
        # Resolve the target to recycle: me, here, any valid #N, an object held or in this
        # room, or an exit of this room matched by direction or name. When multiple objects
        # match, which() prompts the player to choose.
        here = player.location
        words = ' '.join(typed.split())
        if words.lower() == 'me':
            return player
        if words.lower() == 'here' and here is not None:
            return here
        if words[:1] == '#' and words[1:].isdigit() and len(words) <= 19:
            found = Obj(int(words[1:]))
            if not valid(found):
                fail('There is no ' + words + '.')
            return found
        things = player.contents + (here.contents if here is not None else [])
        found = which(words, things)
        if found is not None:
            return found
        if here is not None and isa(here, sys.room):
            way = here.find_exit(words)
            if way is not None:
                return way
        fail('I see no "' + words + '" here.')
    '''
    + LABELLED,
    "@recycle <thing...>",
)

REMOVE_VERB = command(
    '''
    def remove_verb(what: str):
        """Remove a verb from something.

        - Name the thing as for @create from, such as me, here or #12.
        - Put a dot between the thing and the verb, such as @rmverb lamp.rub.
        - The verb must be on the thing itself, not on what it is made from.
        - You can remove a verb of yours, or any verb on something of yours.
        - A wizard can remove any verb.
        """
        # Split on the last dot so names containing dots (such as "Mr. Smith.greet") work.
        set_task_perms(player)  # enforce verb deletion permissions as the calling player
        words = ' '.join(what.split())
        at = words.rfind('.')
        thing, name = words[:at].strip(), words[at + 1 :].strip()
        if at < 0 or not thing or not name.isidentifier():
            fail('Name the thing and its verb with a dot between, such as lamp.light.')
        found = _source(player, thing)
        shown = _name(found)
        try:
            delete_verb(found, name)
        except PermissionError as e:
            _refused(e, make_text("You can't remove {verb} from {thing}. It isn't yours, and neither is "
                                  'the verb.', verb=name, thing=shown))
        except AttributeError:  # not defined on this object (either inherited or missing)
            if name in verbs(found):
                fail(make_text('{Thing} gets {verb} from what it is made from. Remove it there.', thing=shown,
                               verb=name))
            fail(make_text('{Thing} has no verb called {verb}.', thing=shown, verb=name))
        player.tell(make_text('You remove {verb} from {thing}.', verb=name, thing=_label(found)))
    '''
    + SOURCE
    + LABELLED
    + REFUSED,
    "@rmverb <what...>",
)

# Shared parsing and error-formatting helpers for @property and @verb.
DEFINING = """
    def _named(text, mark):
        # Split text into [target, identifier, rest] at the first mark followed by a valid
        # identifier and either whitespace or end-of-string. For example, "brass lamp.glow
        # true" returns ['brass lamp', 'glow', 'true']. Returns None if no match is found.
        at = text.find(mark)
        while at > 0:
            end = at + 1
            while end < len(text) and (text[end].isalnum() or text[end] == '_'):
                end += 1
            name = text[at + 1:end]
            if name.isidentifier() and (end == len(text) or text[end].isspace()) and text[:at].strip():
                return [text[:at].strip(), name, text[end:].strip()]
            at = text.find(mark, at + 1)
        return None

    def _title(text):
        return text[:1].upper() + text[1:]

    def _said(error):
        # Format an error message as a capitalized sentence ending with punctuation.
        text = _title(str(error))
        return text if text[-1:] in ('.', '?', '!') else text + '.'
"""

DEFINE_PROPERTY = command(
    '''
    def define_property(what: str):
        """Add a property to something of yours.

        - Name the thing as for @create from, such as me, here or #12.
        - Put a dot between the thing and the name, such as @property lamp.uses 0.
        - The value is JSON, such as 12, "text", true or [1, 2]. Without one, it is null.
        - Write an object as its number, such as #12.
        - The perms are letters of rwc, after the value. Without them, they are rc.
        - With c, the owner of each thing made from it can change its value there.
        """
        # Run with the player's permissions so add_property() enforces the same rules as the
        # editor. Treat the final word as permissions when it consists only of r, w, and c
        # (never valid JSON). Default to "rc" so child objects own their own property values.
        set_task_perms(player)
        parts = _named(what.strip(), '.')
        if parts is None:
            fail('Name the thing and the property with a dot between, such as lamp.glow.')
        thing, name, typed = parts
        perms = 'rc'
        words = typed.split()
        if words and all(letter in 'rwc' for letter in words[-1]):
            perms = words[-1]
            typed = typed[:len(typed) - len(perms)].strip()
        found = _source(player, thing)
        shown = _name(found)
        if owner(found) != player and not is_wizard(player):
            fail(make_text("You can't add properties to {thing}. It isn't yours.", thing=shown))
        if name in properties(found):
            # Tell the player whether they can edit the existing property in the objects
            # pane, or whether it belongs to someone else (such as an inherited non-c prop).
            whose = property_info(found, name)['owner']
            if whose != player and not is_wizard(player):
                who = whose if valid(whose) else repr(whose)
                fail(make_text("{Thing} has a property called {prop} already. It is {who}'s, so only {who} "
                               'can change it.', thing=shown, prop=name, who=who))
            fail(make_text('{Thing} has a property called {prop} already. Change it in the objects pane.',
                           thing=shown, prop=name))
        if name in verbs(found):
            fail(make_text('{Thing} has a verb called {prop}. Give the property another name.', thing=shown,
                           prop=name))
        value = _value(typed) if typed else None
        try:
            add_property(found, name, value, perms)
        except PermissionError as e:
            _refused(e, make_text("You can't add properties to {thing}. It isn't yours.", thing=shown))
        except ValueError as e:
            fail(_said(e))
        value = typed if typed else 'null'  # keep typed JSON literal so braces aren't formatted
        value = value if len(value) <= 80 else value[:77] + '...'
        added = make_text('You add the property {prop} to {thing}. Its value is ', prop=name,
                          thing=_label(found))
        player.tell(added + value + '. Its perms are ' + perms + '.')

    def _value(text):
        # Parse text as JSON, converting unquoted #12 references into {"__obj__": 12} dicts.
        import json
        out, quoted, escaped, at = [], False, False, 0
        while at < len(text):
            mark = text[at]
            if quoted:
                if escaped:
                    escaped = False
                elif mark == '\\\\':
                    escaped = True
                elif mark == '"':
                    quoted = False
            elif mark == '"':
                quoted = True
            elif mark == '#':
                end = at + 1
                while end < len(text) and text[end].isdigit() and end - at <= 18:
                    end += 1
                if end > at + 1:
                    out.append('{"__obj__": ' + text[at + 1:end] + '}')
                    at = end
                    continue
            out.append(mark)
            at += 1
        try:
            value = json.loads(''.join(out))
        except ValueError:
            fail('That value is not JSON. Write text in double quotes, such as "red", and an object as #12.')
        todo = [value]
        while todo:  # verify every referenced object exists and reject NaN/Infinity
            item = todo.pop()
            if isinstance(item, dict) and len(item) == 1 and '__obj__' in item:
                number = item['__obj__']
                if isinstance(number, int) and not isinstance(number, bool) and not valid(Obj(number)):
                    fail('There is no #' + str(number) + '.')
            elif isinstance(item, float) and item - item != 0:
                # Reject NaN and Infinity, which Python's json.loads accepts by default.
                fail("A property can't hold NaN or Infinity. Write a number, such as 1.5.")
            elif isinstance(item, dict):
                todo.extend(item.values())
            elif isinstance(item, list):
                todo.extend(item)
        return value
    '''
    + SOURCE
    + LABELLED
    + DEFINING
    + REFUSED,
    "@property <what...>",
)


BUILDING = Prototype(
    "building",
    "building commands",
    "The commands every player builds with, such as @dig, @create and @describe.",
    verbs=(
        DIG,
        CREATE,
        CREATE_FROM,
        MOVE_THING,  # moving objects and exits
        CONNECT_EXIT,
        DESCRIBE_THING,
        NAME_THING,
        SHOW_QUOTA,
        FERTILE,
        INFERTILE,
        MESSAGES,
        CHPARENT,
        RECYCLE,
        REMOVE_VERB,
        DEFINE_PROPERTY,
    ),
)
