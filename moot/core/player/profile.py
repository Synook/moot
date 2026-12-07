"""Player identity, home, inventory, pronouns, features, and examine verbs."""

from moot.core.prototype import (
    FEATURES,
    REFUSED,
    command,
    verb,
)
from moot.core.sets import RESTRICTED
from moot.core.system import MESSAGE_TARGET, PRONOUN_SETS, PRONOUNS
from moot.world.commands import COMMAND_SETS, MAX_FEATURES

RESERVED_NAMES = ("wizard", "me", "here", "sys", "root")
NAME_MIN, NAME_MAX = 2, 24
MAX_ROOMS = 100  # maximum saved rooms per player for @go by name
LASTLOG_MOST = 30  # maximum players shown per section in @lastlog before truncating
NAME_MARKS = "-'._"  # punctuation allowed in player names besides letters, digits, and single spaces
NAME_RULES = (
    f"A name has {NAME_MIN} to {NAME_MAX} letters, digits, spaces and the marks - ' . and _. "
    "It starts with a letter."
)

TELL = verb(
    '''
    def tell(text):
        """Deliver text to this player as a single block, dropping output from gagged players.

        - Emits one text event via notify_event(), so embedded newlines stay attributed to the
          same speaker and cannot spoof another player's speech.
        - Accepts either a plain string or a Text dict. For Text values, the server resolves each
          object's name_of() for this player and truncates afterward.
        - Truncates plain strings to 4,000 characters per line and 16,000 characters total so
          oversized text never blocks room display.
        - Silently drops output when the acting player is in this.gagged, unless they are an admin
          or wizard.
        """
        if player != this:
            gagged = this.gagged
            if isinstance(gagged, list) and player in gagged and not has_grant(player, 'admin'):
                return
        if isinstance(text, dict) and '__text__' in text:
            # Because this verb does not reference Text, Text values arrive as raw {'__text__': ...}
            # dicts that notify_event() passes straight to the server for rendering.
            notify_event(this, {'type': 'text', 'text': text})
            return
        lines = [line if len(line) <= 4000 else line[:4000] + ' [cut]' for line in str(text).split('\\n')]
        block = '\\n'.join(lines)
        if len(block) > 16000:
            block = block[:16000] + ' [cut]'
        notify_event(this, {'type': 'text', 'text': block})
    '''
)

INVENTORY = verb(
    '''
    def inventory():
        """List what you are carrying."""
        # english_list() returns a Text value so each object's name is rendered safely.
        things = [thing for thing in player.contents if isinstance(thing, Obj)]
        if things:
            player.tell(make_text('You are carrying {things}.', things=english_list(things)))
        else:
            player.tell('You are empty-handed.')
    ''',
    "i",
    "inv*entory",
)

HOME = command(
    '''
    def go_home():
        """Go home.

        - Your home is the room where you typed @sethome.
        - Until you have one, home takes you to the first room.
        """
        # Verify home is still a valid room, because new players start with None and a room could
        # have been recycled or reassigned by a wizard.
        home = player.home
        if not valid(home) or not isa(home, sys.room):
            start = sys.start_room
            # @dig creates three objects (a room plus exits there and back). If the player's quota
            # has less room left, suggest using @sethome in an allowed room instead.
            objects = quota(player)['objects']
            if objects['limit'] is None or objects['used'] + 3 <= objects['limit']:
                how = 'To make one, @dig a room and type @sethome there.'
            else:
                how = 'To make one, type @sethome in a room that allows you in.'
            if not valid(start) or start == player.location:
                player.tell('You have no home yet. ' + how)
                return
            player.tell('You have no home yet, so you go to the first room. ' + how)
            move(player, start)
            return
        if home == player.location:
            fail('You are already home.')
        move(player, home)
    ''',
    "home",
)

SET_HOME = verb(
    '''
    def set_home(room):
        """Set this player's home room.

        Only this player or a wizard's verb can call this verb, and it is the only way a player's
        home changes.

        - Raises PermissionError if caller_perms() is neither this player nor a wizard.
        - Raises ValueError if room is not a valid room, or if this player is neither a wizard, the
          room's owner, nor listed in room.allowed (set with @allow).
        """
        who = caller_perms()
        if who != this and not is_wizard(who):
            raise PermissionError(repr(who) + ' may not set the home of ' + repr(this))
        if not valid(room) or not isa(room, sys.room):
            raise ValueError('Only a room can be a home.')
        allowed = room.allowed
        if not (owner(room) == this or is_wizard(this) or (isinstance(allowed, list) and this in allowed)):
            raise ValueError('Your home must be your own room, or one that allows you in.')
        this.home = room
    '''
)

MAKE_HOME = command(
    '''
    def make_home():
        """Make the room you are in your home.

        - The room must be yours, or one whose owner has let you in with @allow.
        - Then home takes you back here.
        """
        here = player.location
        if here is None:
            fail('You are nowhere.')
        try:
            player.set_home(here)
        except ValueError as e:
            fail(str(e))
        player.tell(make_text('{room} is your home now.', room=here))
    ''',
    "@sethome",
)

SET_NAME = verb(
    '''
    def set_name(text: str):
        """Rename this player and return the new name.

        This is the only way a player's name changes (called by @name me and the editor).

        - Checks request_perms() so overrides calling inherited() still verify the requester,
          failing if they are neither this player nor a wizard.
        - Fails if the name breaks player naming rules or clashes with another player's name
          (ignoring case).
        """
        who = request_perms()  # original requester, even through an override's inherited()
        if who != this and not is_wizard(who):
            fail(make_text("You can't rename {person}. It isn't yours.", person=this))
        if not isinstance(text, str):
            fail('A name is text.')
        name = text.strip()
        problem = _problem(name)
        if problem:
            fail(problem)
        key = name.lower()
        for other in players():  # check all players across every player prototype
            if other != this and str(other.name).lower() == key:
                fail(make_text('Another player is already called {other}.', other=other))
        try:
            this.name = name
        except PermissionError as e:  # core lock applies even to wizards
            _refused(e, make_text("You can't rename {person}. It isn't yours.", person=this))
        return name

    def _problem(name):
        # Return an error message if name is invalid for a player, or '' if valid.
        letters = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'
        if len(name) < NAME_MIN or len(name) > NAME_MAX or name[0] not in letters or '  ' in name:
            return NAME_RULES
        for c in name:
            if c not in letters and c not in '0123456789 ' + NAME_MARKS:
                return NAME_RULES
        if name.lower() in RESERVED_NAMES:
            return 'No player can be called ' + name + '. It means something else.'
        return ''
    '''
    # Keep naming rules aligned with moot.core.world.check_player_name.
    .replace("NAME_MIN", str(NAME_MIN))
    .replace("NAME_MAX", str(NAME_MAX))
    .replace("NAME_MARKS", repr(NAME_MARKS))
    .replace("NAME_RULES", repr(NAME_RULES))
    .replace("RESERVED_NAMES", repr(RESERVED_NAMES))
    + REFUSED
)

ON_MOVE = verb(
    '''
    def on_move(event):
        """Show this player their new location after they move.

        - If they arrived through an exit, displays that exit's use_msg first.
        - Calls look_self() on the new location so the player sees the room card just like typing
          look. The client's exit bar updates independently from server location events.
        """
        if this != event.subject:
            return
        via = event.actor
        if via != this and valid(via) and isa(via, sys.exit):
            text = via.message('use_msg', {'direction': via.direction, 'exit': via}, this)
            if text:
                this.tell(text)
        here = this.location
        if here is None:
            return
        # look_self() sends output to player. When another player's task moves this player (such as
        # @move or @eject), call set_player(this) so they see the room as if they walked in. See
        # "Who may do what" in the programming guide. Skip non-self-owned puppets because nobody
        # plays them and set_player() rejects non-players.
        if player != this:
            if owner(this) != this:
                return
            set_player(this)
        here.look_self()
    '''
)

# -- Connection lifecycle hooks (analogous to LambdaCore's confunc/disfunc) ------------------------
# sys.welcome invokes came_online() at the end of a fresh login, and moot.world.service invokes
# went_offline() when a player's final connection ends permanently. Neither runs during temporary
# grace-period disconnects, reconnects within the grace window, or session replacement.

CONNECT_MSG = "{name} has connected."
DISCONNECT_MSG = "{name} has disconnected."

PRESENCE = """
    def _presence(name, hook):
        # Announce this player's message property `name` to connected players in the room, then run
        # `hook` on each usable feature with this player's permissions. Only allowed inside this
        # player's own task when called by sys (via sys.welcome) or by this player directly.
        if player != this or (caller != sys and caller != this):
            raise PermissionError(repr(caller) + ' may not ' + hook + ' for ' + repr(this))
        here = this.location
        if valid(here):
            text = this.message(name, {'here': here, 'this': here}, this)
            if text:
                _tell_connected(here, text)
        held = this.features
        set_task_perms(this)  # run feature hooks with the player's own permissions
        for feature in held[:MAX_FEATURES] if isinstance(held, list) else []:
            if valid(feature) and feature != this and _usable(this, feature) and hook in verbs(feature):
                feature(hook)

    def _tell_connected(here, text):
        # Send text to every other currently connected player in the room (including players in
        # their reconnect grace period). Offline players and non-player objects are skipped.
        stuff = here.contents
        for someone in stuff if isinstance(stuff, list) else []:
            if someone != this and valid(someone) and isa(someone, sys.player) and connected(someone):
                someone.tell(text)

    def _usable(who, feature):
        # Return whether who is allowed to use feature (matching the command parser's rule).
        if owner(feature) == who or is_wizard(who) or fertile(feature):
            return True
        try:
            return feature.feature is True
        except (AttributeError, PermissionError):
            return False
""".replace("MAX_FEATURES", str(MAX_FEATURES))

CAME_ONLINE = verb(
    '''
    def came_online():
        """Run when this player enters the world with no other active connection.

        Called last by sys.welcome (analogous to LambdaCore's confunc), after welcoming the player
        and showing their room. Does not run when reconnecting within the grace period.

        - Announces this.connect_msg to other connected players in the room (including those in
          their grace period). Offline players, non-players, and this player do not receive it.
        - Calls came_online() on each of the player's usable features that defines it, using the
          player's permissions (for example, to show waiting notifications).

        Custom player prototypes can override this verb and call inherited() for the default
        behavior.
        """
        _presence('connect_msg', 'came_online')
    '''
    + PRESENCE
)

WENT_OFFLINE = verb(
    '''
    def went_offline():
        """Run when this player's final connection ends permanently.

        Called by the server (analogous to LambdaCore's disfunc) on @quit, logout, boot, or when
        the reconnect grace period expires. Does not run when a connection first drops into grace.

        - Announces this.disconnect_msg to other connected players in the room (the same audience
          as came_online).
        - Calls went_offline() on each of the player's usable features that defines it, using the
          player's permissions.
        """
        _presence('disconnect_msg', 'went_offline')
    '''
    + PRESENCE
)

GRANTS = verb(
    '''
    def show_grants(person: Player | None = None):
        """Show the grants someone holds, such as admin or programmer.

        - @grants alone shows yours.
        - A wizard has every grant.
        - An admin runs the world's players, quotas and invites.
        - A programmer writes verbs.
        """
        who = player if person is None else person
        held = grants(who)
        named, holds, are = ('You', 'have', 'are') if who == player else (who, 'has', 'is')
        if 'wizard' in held:
            player.tell(make_text('{who} {are} a wizard, with every grant.', who=named, are=are))
        elif held:
            player.tell(make_text('{who} {holds} {held}.', who=named, holds=holds, held=english_list(held)))
        else:
            player.tell(make_text('{who} {holds} no grants.', who=named, holds=holds))
    ''',
    "@grants",
    "@grants <person>",
)

# -- Pronouns and features -----------------------------------------------------------------------
# Shared helper formatting a player's pronouns for @pronouns and @examine.
PRONOUNS_SHOWN = (
    """
    def _shown(who):
        # Format who's pronouns: standard sets display as two words (e.g. "she/her"), while custom
        # sets display all five forms (e.g. "ze/zir/zir/zirs/zirself").
        try:
            value = who.pronouns
        except AttributeError:  # object does not inherit from sys.player
            value = None
        words = _pronoun_words(value) or _pronoun_words('they')
        short = SHORT
        if words == _pronoun_words(words[0]) and words[0] in short:
            return short[words[0]]
        return '/'.join(words)
""".replace("SHORT", repr({"they": "they/them", "she": "she/her", "he": "he/him", "it": "it/its"}))
    + PRONOUNS
)

SET_PRONOUNS = command(
    '''
    def set_pronouns(words: str | None = None):
        """Set the pronouns that messages use for you.

        - @pronouns alone shows yours.
        - Choose she, he, they or it.
        - Or give five words with / between, such as ze/zir/zir/zirs/zirself.
        - The five are subject, object, possessive, possessive noun and reflexive.
        """
        typed = ' '.join((words or '').split())
        if not typed:
            player.tell('Your pronouns are ' + _shown(player) + '. Type @pronouns she, he, they or it to '
                        + 'change them. Or give five, such as @pronouns ze/zir/zir/zirs/zirself.')
            return
        if '/' not in typed and len(typed.split()) == 5:
            typed = '/'.join(typed.split())
        found = _pronoun_words(typed)
        if found is None:
            fail('Pronouns are she, he, they or it. Or give five words with / between, such as '
                 + 'ze/zir/zir/zirs/zirself. Each is LONGEST letters at most.')
        known = found[0] in SET_NAMES and _pronoun_words(found[0]) == found
        player.pronouns = found[0] if known else '/'.join(found)
        # make_text() resolves the player's newly updated pronouns in the example sentence.
        player.tell(make_text('Your pronouns are now {words}. For example: {name} sees {themself} in {their} '
                              'mirror.', words=english_list(found)))
    '''.replace("SET_NAMES", repr(tuple(PRONOUN_SETS))).replace("LONGEST", "20")
    + PRONOUNS_SHOWN,
    "@pronouns",
    "@pronouns <words...>",
)

# Shared helpers for @features, @add-feature, and help to resolve grant-backed command sets in the
# same order as moot.world.commands.command_sets.
SETS_HELD = """
    def _command_sets():
        # Return [set_obj, grant] pairs defined on sys, with grant=None for universal sets.
        out = []
        for key, grant in COMMAND_SETS:
            try:
                found = getprop(sys, key)
            except (AttributeError, PermissionError):  # sys does not define this command set
                continue
            if valid(found):
                out.append([found, grant])
        return out

    def _sets(player):
        # Return the command sets enabled by player's grants, in parser search order.
        return [found for found, grant in _command_sets() if grant is None or has_grant(player, grant)]
""".replace("COMMAND_SETS", repr(COMMAND_SETS))

ADD_FEATURE = command(
    '''
    def add_feature(thing: str):
        """Add a feature, whose commands work anywhere.

        - The thing is something you carry or that is here, or #12.
        - It must be yours, fertile, or a feature its owner shares.
        - The social poses in the gallery are a feature anyone can add.
        - @features lists yours, and @remove-feature takes one away.
        - A command set can't be a feature, because your grants give you those.
        """
        words = ' '.join(thing.split())
        feature = _target(player, words)
        if feature is None:
            fail('I see no "' + words + '" here.')
        named = _numbered(feature)
        for given, grant in _command_sets():  # command sets are granted, not added as features
            if feature == given:
                why = 'Every player has it.' if grant is None else 'The ' + grant + ' grant gives it.'
                if feature in _sets(player):
                    fail(make_text('You already have {feature}. {why}', feature=named, why=why))
                fail(make_text("You can't add {feature} as a feature. {why}", feature=named, why=why))
        if isa(feature, sys.player) or isa(feature, sys.room):
            fail(make_text("{Feature} can't be a feature. A feature is a thing.", feature=named))
        try:
            shared = feature.feature
        except (AttributeError, PermissionError):
            shared = False
        if not (owner(feature) == player or is_wizard(player) or fertile(feature) or shared is True):
            fail(make_text("You can't add {feature}. It isn't yours or fertile, and its owner hasn't made "
                           'it a feature.', feature=named))
        held = _features(player)
        if feature in held:
            fail(make_text('{Feature} is already one of your features.', feature=named))
        if len(held) >= MAX_FEATURES:
            fail('You already have MAX_FEATURES features. @remove-feature one first.')
        player.features = held + [feature]
        offered = []
        for c in commands(feature):
            offered.extend([p for p in c['patterns'] if '<this>' not in p.split() and p not in offered])
        named = _label(feature)
        if offered:  # concatenate raw pattern strings with + so placeholders are not expanded
            line = make_text('You add {feature} as a feature. Its commands work anywhere: ', feature=named)
            player.tell(line + ', '.join(offered[:20]) + '.')
        else:
            player.tell(make_text('You add {feature} as a feature. It has no commands yet.', feature=named))
    '''.replace("MAX_FEATURES", str(MAX_FEATURES))
    + FEATURES
    + SETS_HELD
    + MESSAGE_TARGET,
    "@add-feature <thing...>",
)

REMOVE_FEATURE = command(
    '''
    def remove_feature(thing: str):
        """Remove one of your features.

        - Its commands stop working for you.
        - @features lists yours.
        """
        words = ' '.join(thing.split())
        held = player.features if isinstance(player.features, list) else []
        if words[:1] == '#' and words[1:].isdigit() and len(words) <= 19:
            feature = Obj(int(words[1:]))
        else:
            feature = which(words, _features(player))
        if feature is None or feature not in held:
            fail('You have no feature "' + words + '". @features lists yours.')
        player.features = [f for f in held if f != feature]
        named = _label(feature) if valid(feature) else repr(feature)  # fall back to #N if recycled
        player.tell(make_text('You remove {feature} from your features.', feature=named))
    '''
    + FEATURES
    + MESSAGE_TARGET,
    "@remove-feature <thing...>",
)

FEATURES_LIST = verb(
    '''
    def show_features():
        """List your command sets and your features.

        - Your grants give you command sets, such as the building commands.
        - A feature's commands work for you anywhere, as a set's do.
        """
        # List command sets before features to match parser search order, and omit any command set
        # that was manually added to player.features.
        sets = _sets(player)
        if sets:
            player.tell(make_text('Your command sets: {sets}.', sets=english_list([_label(s) for s in sets])))
        given = [s for s, grant in _command_sets()]
        held = [f for f in _features(player) if f not in given]
        if held:
            player.tell(make_text('Your features: {held}.', held=english_list([_label(f) for f in held])))
            return
        try:
            poses = sys.pose_feature
        except AttributeError:  # bundled poses package is not installed
            poses = None
        if poses is not None and valid(poses):
            player.tell(make_text('You have no features. @add-feature {number} adds {poses}: wave, bow and '
                                  'hug.', number=repr(poses), poses=poses))
        else:
            player.tell('You have no features. @add-feature and a thing adds one.')
    '''
    + FEATURES
    + SETS_HELD
    + MESSAGE_TARGET,
    "@features",
)

# -- Object inspection (@examine) ----------------------------------------------------------------
EXAMINE = verb(
    '''
    def examine(thing: Obj | str):
        """Show what something is, whose it is and where.

        - Name it as in any command, or by its number, such as #12.
        - Name a player in full to find them wherever they are.
        - You also see its description, as look shows it, and its commands.
        - For an exit, you see where it leads from and to.
        """
        # The parser resolves local objects (and prompts on ambiguity). If nothing nearby matched,
        # thing arrives as raw text so we can still look up any player globally by full name.
        found = _player_named(thing) if isinstance(thing, str) else thing
        if found is None:
            fail(_missing(thing))
        here = player.location
        name = _label(found)
        made_from = parent(found)
        whose = owner(found)
        try:
            where = found.location
        except AttributeError:  # objects like sys have no location property
            where = None
        if not valid(where):
            where = None
        if 'get_display_description' in verbs(found):  # match what look displays
            said = found.get_display_description()
        else:  # fall back to permission-checked property read for objects like sys
            said = sys.read_as(player, found, 'description')
        # Convert Text descriptions to plain strings. Because this verb references Text below,
        # Text values arrive wrapped as Text objects rather than raw dicts.
        said = str(said) if isinstance(said, Text) else said
        description = _short(said if isinstance(said, str) else '', 400)
        mine = found == player or found == here
        shown = 'me' if found == player else 'here' if found == here else name
        refusing = _refusing()
        patterns = []
        for offer in commands(found):
            if repr(offer['definer']) + ':' + offer['verb'] in refusing:
                continue  # hide stub commands that only refuse (matching help)
            for pattern in offer['patterns']:
                if (mine or '<this>' in pattern.split()) and pattern not in patterns:
                    patterns.append(_short(pattern, 200))
        patterns = patterns[:20]
        # Build the summary header as a Text with object name, parent, owner, location, and
        # exit endpoints.
        parts = [_part(found), ' (' + repr(found) + ') is ']
        if made_from is not None:
            parts.extend(_a(made_from) + [' '])
        parts.extend(['owned by ', _part(whose), ' (' + repr(whose) + ').'])
        if where is not None:
            parts.extend([' It is in ', _part(where), ' (' + repr(where) + ').'])
        leads = _leads(player, found) if isa(found, sys.exit) else None
        if leads is not None:
            parts.extend([' It leads from '] + _end(leads['from'], 'no room') + [' to ']
                         + _end(leads['to'], 'nowhere') + ['.'])
        lines = [(None, Text(parts))]
        if description:
            lines.append(('description', description))
        pronouns = _shown(found) if isa(found, sys.player) else None
        if pronouns is not None:
            lines.append((None, 'Pronouns: ' + pronouns + '.'))
        if patterns:
            typed = [' '.join([shown if w == '<this>' else w for w in p.split()]) for p in patterns]
            lines.append((None, 'Commands: ' + ', '.join(typed)))
        for role, said in lines:
            if isinstance(said, Text):  # server resolves names and truncates lines
                notify_event(player, {'type': 'text', 'kind': 'examine', 'text': said})
                continue
            for part in said.split('\\n'):
                part = part if len(part) <= 4000 else part[:4000] + ' [cut]'
                event = {'type': 'text', 'kind': 'examine', 'text': part}
                if role is not None:  # tag object-authored text so clients style it distinctly
                    event['part'] = role
                notify_event(player, event)
        notify_event(player, {
            'type': 'examine',
            'id': found.id,
            'name': _short(name, 200),
            'parent': None if made_from is None else _ref(made_from),
            'owner': _ref(whose),
            'location': None if where is None else _ref(where),
            'leads': leads,
            'description': description,
            'fertile': fertile(found),
            'commands': patterns,
            'pronouns': pronouns,
        })

    def _player_named(text):
        # Find any player by full name (ignoring case and extra whitespace), or return None.
        key = ' '.join(text.split()).lower()
        for one in players():
            if ' '.join(str(one.name).split()).lower() == key:
                return one
        return None

    def _missing(text):
        # Format the not-found error to match the command parser, stripping a leading article
        # ("a", "an", "the") from non-#N input.
        words = ' '.join(text.split())
        if words[:1] == '#' and words[1:].isdigit():
            return 'There is no ' + words + '.'
        parts = words.split(' ', 1)
        if len(parts) > 1 and parts[0].lower() in ('a', 'an', 'the'):
            words = parts[1]
        return 'I see no "' + words + '" here.'

    def _refusing():
        # Collect stub commands that only refuse, keyed as "#id:verb" (e.g. "#6:take").
        out = []
        for key in REFUSING:
            where, name = key.split(':')
            try:
                found = getprop(sys, where)
            except (AttributeError, PermissionError):  # sys does not define this object
                continue
            if valid(found):
                out.append(repr(found) + ':' + name)
        return out

    def _label(obj):
        # Return name_of(obj), falling back to its #N number if unnamed.
        name = name_of(obj)
        return name if name else repr(obj)

    def _part(obj):
        # Return obj for inclusion in a Text, or its #N string if it has no display name.
        return obj if name_of(obj) else repr(obj)

    def _a(obj):
        # Prepend "a " or "an " before obj unless its name already starts with an article.
        low = _label(obj).lower()
        if low.startswith('a ') or low.startswith('an ') or low.startswith('the '):
            return [_part(obj)]
        return [('an ' if low[:1] in ('a', 'e', 'i', 'o', 'u') else 'a '), _part(obj)]

    def _ref(obj):
        return {'id': obj.id, 'name': _short(_label(obj), 200)}

    def _leads(player, way):
        # Return an exit's readable source and destination as {'from': ref|None, 'to': ref|None}.
        ends = {}
        for end, name in (('from', 'source'), ('to', 'destination')):
            room = sys.read_as(player, way, name)
            ends[end] = _ref(room) if isinstance(room, Obj) and valid(room) else None
        return ends

    def _end(ref, none):
        # Format an exit endpoint as Text parts (e.g. "The Garden (#14)"), or [none] if unset.
        return [none] if ref is None else [_part(Obj(ref['id'])), ' (#' + str(ref['id']) + ')']

    def _short(value, most):
        text = '' if value is None else str(value)
        return text if len(text) <= most else text[:most - 3] + '...'
    '''.replace("REFUSING", repr(sorted(key for key, need in RESTRICTED.items() if need == "nobody")))
    + PRONOUNS_SHOWN,
    "@exam*ine <thing>",
)
