"""In-world ``help`` command source for the generic player prototype."""

from moot.core.player.profile import SETS_HELD
from moot.core.prototype import verb
from moot.core.sets import RESTRICTED

HELP = verb(
    '''
    def help(topic: str | None = None):
        """Show what you can type here, or what a command does.

        - help alone lists the commands you can use, on you and on what is in reach.
        - It names your command sets, such as help building for the building commands.
        - help and a command shows how to use it, such as help give.
        - help and a thing lists what you can do with it.
        """
        # Bare "help" lists the player's own commands first (grouped briefly by command word), then
        # nearby objects and features, and finally available command sets by name. "help <command>"
        # searches all command sets plus sys.thing and sys.room, deduplicating verbs already offered
        # by the current room.
        set_task_perms(player)  # only inspect verbs the player has permission to read
        here = player.location
        given = [found for found, grant in _command_sets()]
        extra = _sets(player) + [f for f in _features(player) if f not in given]
        things = _reach(player, here, extra)
        usable = _usable(player)
        generic = _generic()
        topic = ' '.join((topic or '').split())
        if not topic:
            player.tell('\\n'.join(_everything(player, here, things, extra, given, usable, generic)))
            return
        named = _set_named(topic)
        if named is not None:  # topic matches a command set name such as "building"
            player.tell('\\n'.join(_set_help(named[0], named[1], player, here, extra, usable, generic)))
            return
        if topic.lower() in ('mail', 'messages'):
            # "messages" can mean either player inbox messages or object message properties
            # (@messages), so disambiguate instead of showing only @messages.
            player.tell('To send and read messages, type help @send, help @inbox or help @read.\\n'
                        + 'For the messages an object shows, such as take_msg, type help @messages.')
            return
        word = topic.split()[0].lower()
        stood = [found for found, said in generic if said == 'here' and here is not None and isa(here, found)]
        every = things + [s for s in given + [found for found, said in generic] if s not in things + stood]
        # Show help for any command regardless of grants, but hide stub commands that only refuse.
        anyone = {'rules': usable['rules'], 'held': ['wizard']}
        found = _called(word, player, here, every, extra + given, generic, anyone)
        if not found and word[:1] != '@':
            # Allow "help dig" to find "@dig".
            found = _called('@' + word, player, here, every, extra + given, generic, anyone)
        if found:
            player.tell('\\n'.join(_explain(found)))
            return
        key = topic.lower()
        named = player if key == 'me' else here if key == 'here' else None
        if named is None:  # prompts the player to disambiguate when multiple objects match
            named = which(topic, things)
        if named is None:
            fail('There is no command or thing here called "' + topic + '". Type help for a list.')
        player.tell('\\n'.join(_about(named, player, here, extra, usable, generic)))

    def _usable(player):
        # Build a lookup of restricted verbs (keyed as "#id:verb") and the player's current grants
        # so help can filter out commands the player cannot run.
        rules = {}
        table = RESTRICTED
        for key in table:
            where, name = key.split(':')
            try:
                found = getprop(sys, where)
            except (AttributeError, PermissionError):  # sys does not define this object
                continue
            if valid(found):
                rules[repr(found) + ':' + name] = table[key]
        return {'rules': rules, 'held': grants(player)}

    def _may(usable, player, thing, c, pattern):
        # Return whether player can run pattern of command c on thing. Rules specify a required
        # grant, "owner" (object owner or wizard), or "nobody" (stub verbs that only refuse).
        if usable is None:
            return True
        need = usable['rules'].get(repr(c['definer']) + ':' + c['verb'], '')
        if isinstance(need, dict):
            need = need.get(pattern, '')
        held = usable['held']
        if need == 'nobody':
            return False
        if not need or 'wizard' in held:
            return True
        if need == 'owner':
            return owner(thing) == player
        return need in held

    def _generic():
        # Return [object, placeholder] pairs for sys.room ("here") and sys.thing ("<thing>"), used
        # to replace <this> in help output for inherited generic commands.
        out = []
        for key, said in (('room', 'here'), ('thing', '<thing>')):
            try:
                found = getprop(sys, key)
            except (AttributeError, PermissionError):  # sys does not define this object
                continue
            if valid(found):
                out.append([found, said])
        return out

    def _said(generic, definer, name):
        # Return the label to display for <this>: the generic placeholder if definer is sys.room or
        # sys.thing, otherwise the specific object's name.
        for found, said in generic:
            if found == definer:
                return said
        return name

    def _reach(player, here, extra):
        # Collect all objects whose commands are reachable here: player, inventory, command sets and
        # features (in parser search order), current room, room contents, and room exits.
        things = [player] + _list(player.contents) + extra
        if here is not None:
            things = things + [here] + _list(here.contents)
            if isa(here, sys.room):
                things = things + _list(here.exits)
        out = []
        for thing in things:
            if valid(thing) and thing not in out:
                out.append(thing)
        return out

    def _list(value):
        return value if isinstance(value, list) else []

    def _features(player):
        # Return valid objects in player.features, skipping any that have been recycled.
        try:
            held = player.features
        except AttributeError:  # object does not inherit from sys.player
            return []
        return [f for f in held if valid(f)] if isinstance(held, list) else []

    def _offers(thing, player, here, extra, generic, usable=None):
        # Return command records offered by thing as dicts with key, patterns, typed, shown, and
        # doc. "typed" substitutes thing's name for <this>, while "shown" uses generic placeholders
        # for sys.thing and sys.room verbs.
        # On player, here, and sys.room, all patterns apply. On command sets and features, patterns
        # without <this> always apply and <this> patterns apply only when the object is nearby. On
        # other objects, only <this> patterns apply. When usable is given, filter via _may().
        mine = thing == player or thing == here or _said(generic, thing, '') == 'here'
        featured = not mine and thing in extra
        held = _list(player.contents) + (_list(here.contents) if here is not None else [])
        near = not featured or thing in held
        name = 'me' if thing == player else 'here' if thing == here else name_of(thing)
        out = []
        for c in commands(thing):
            patterns = []
            for p in c['patterns']:
                on_thing = '<this>' in p.split()
                offered = mine or (featured and not on_thing) or (on_thing and near)
                if offered and _may(usable, player, thing, c, p):
                    patterns.append(p)
            if patterns:
                said = _said(generic, c['definer'], name)
                typed = [_with(p, name) for p in patterns]
                shown = [_with(p, said) for p in patterns]
                offer = {'key': [c['definer'], c['verb']], 'patterns': patterns, 'doc': c['doc']}
                offer['typed'], offer['shown'] = typed, shown
                out.append(offer)
        return out

    def _with(pattern, name):
        # Replace <this> in pattern with name.
        return ' '.join([name if w == '<this>' else w for w in pattern.split()])

    def _word(pattern):
        # Extract the leading command token: a punctuation shorthand (like ") or the first word.
        first = pattern.strip()[:1]
        if first and not first.isalnum() and first not in '@_<>':
            return first
        words = pattern.split()
        return words[0].lower() if words else ''

    def _spells(pattern, word):
        # Return whether word matches pattern's command verb. A * marks the shortest valid prefix,
        # so "l*ook" matches "l", "lo", "loo", and "look".
        head = _word(pattern)
        cut = head.find('*') if len(head) > 1 else -1
        if cut < 0:
            return head == word
        whole = head.replace('*', '')
        return cut <= len(word) <= len(whole) and whole[:len(word)] == word

    def _called(word, player, here, things, extra, generic, usable=None):
        # Return unique commands across things whose command word matches word, filtered by usable.
        found, seen = [], []
        for thing in things:
            for offer in _offers(thing, player, here, extra, generic, usable):
                if offer['key'] not in seen and any([_spells(p, word) for p in offer['patterns']]):
                    seen.append(offer['key'])
                    found.append(offer)
        return found

    def _explain(offers):
        # Format each command offer as a summary line followed by indented patterns and rule bullets.
        lines = []
        for offer in offers:
            summary, shown, rules = _parts(offer)
            if summary:
                lines.append(summary)
            lines.extend([('    ' if summary else '') + way for way in shown])
            lines.extend(['    ' + rule for rule in rules])
        return lines

    def _parts(offer):
        # Extract (summary, shown_patterns, rules) from a command offer. Summary is the first
        # docstring paragraph joined onto one line. Rules are "- " bullet paragraphs, with wrapped
        # lines folded. Non-bullet paragraphs are skipped so source notes do not appear in help.
        paragraphs = [p.strip() for p in str(offer['doc']).split('\\n\\n') if p.strip()]
        summary = ' '.join(paragraphs[0].split()) if paragraphs else ''
        rules = []
        for paragraph in paragraphs[1:]:
            if paragraph[:2] != '- ':
                continue
            for line in paragraph.split('\\n'):
                line = ' '.join(line.split())
                if line[:2] == '- ':
                    rules.append(line)
                else:
                    rules[-1] = rules[-1] + ' ' + line
        return summary, offer['shown'], rules

    def _title(name):
        return name[:1].upper() + name[1:]

    def _shared(offer, generic, usable):
        # Return whether offer is an unrestricted sys.thing command. Bare help groups these once
        # under "Things:" instead of repeating them under every object.
        definer, name = offer['key']
        rule = usable['rules'].get(repr(definer) + ':' + name)
        return _said(generic, definer, '') == '<thing>' and not rule

    def _everything(player, here, things, extra, given, usable, generic):
        # Build the full "help" overview: player commands grouped briefly by word, unrestricted
        # generic thing commands grouped once under "Things:", then per-object commands for the
        # room, nearby items, and features, followed by a line pointing to available command sets.
        listed = [[thing, _offers(thing, player, here, extra, generic, usable)] for thing in things]
        listed = [[thing, offers] for thing, offers in listed if thing not in given]
        shared, keys = [], []
        for thing, offers in listed:
            for offer in offers:
                if offer['key'] not in keys and _shared(offer, generic, usable):
                    keys.append(offer['key'])
                    shared.append(offer)
        lines = ['What you can type here:']
        for thing, offers in listed:
            own = [offer for offer in offers if offer['key'] not in keys]
            if shared and len(own) < len(offers):
                lines.append('Things:')
                lines.extend(['    ' + ', '.join(offer['shown']) for offer in shared])
                shared = []
            if not own:
                continue
            if thing == player:
                lines.append('You:')
                lines.extend(['    ' + line for line in _brief(own)])
                continue
            if thing == here:
                lines.append('Here, in ' + name_of(here) + ':')
            elif thing in extra:
                lines.append(_title(name_of(thing)) + ', a feature of yours:')
            else:
                lines.append(_title(name_of(thing)) + ':')
            for offer in own:
                lines.append('    ' + ', '.join(offer['typed']))
        sets = [found for found in extra if found in given]
        if sets:
            lines.append('More commands: ' + ', '.join(['help ' + _set_word(found) for found in sets]) + '.')
        lines.append('To go through an exit, type its direction, such as north. @exits lists them.')
        lines.append('Type help and a command to see how to use it, such as help give.')
        lines.append('Type help and a thing to see what you can do with it.')
        lines.append('The Help link at the top right opens the guides: playing, building and programming.')
        return lines

    def _brief(offers):
        # List unique full command words wrapped to ~60 characters per line, with regular commands
        # first and @-prefixed commands second.
        words = []
        for offer in offers:
            for pattern in offer['patterns']:
                word = _word(pattern).replace('*', '')
                if word not in words:
                    words.append(word)
        lines = []
        for kind in ([w for w in words if w[:1] != '@'], [w for w in words if w[:1] == '@']):
            line = ''
            for word in kind:
                if line and len(line) + len(word) > 60:
                    lines.append(line)
                    line = ''
                line = line + (', ' if line else '') + word
            if line:
                lines.append(line)
        return lines

    def _set_word(found):
        # Return the short topic name for a command set (its first word, e.g. "building").
        words = name_of(found).lower().split()
        return words[0] if words else repr(found)

    def _set_named(topic):
        # Match topic against each command set's short word (e.g. "building") or full name
        # (e.g. "building commands"), returning [set_obj, grant] or None.
        key = topic.lower()
        for found, grant in _command_sets():
            if key == _set_word(found) or key == name_of(found).lower():
                return [found, grant]
        return None

    def _set_help(found, grant, player, here, extra, usable, generic):
        # Format help for a command set, listing its usable commands or stating which grant is
        # required when the player does not have access.
        name = name_of(found)
        if found not in extra:
            return [_title(name) + ' take the ' + str(grant) + ' grant.']
        offers = _offers(found, player, here, extra, generic, usable)
        if not offers:
            return ['There are no ' + name + ' you can use.']
        lines = [_title(name) + ':'] + ['    ' + ', '.join(offer['typed']) for offer in offers]
        example = _word(offers[0]['patterns'][0]).replace('*', '')
        lines.append('Type help and a command to see how to use it, such as help ' + example + '.')
        return lines

    def _obeys(thing):
        # Return whether thing overrides sys.thing's default obey verb (which refuses all orders).
        # See Orders in the programming guide.
        try:
            return verb_info(thing, 'obey')['definer'] != sys.thing
        except (AttributeError, PermissionError):  # no obey verb, or not readable by player
            return False

    def _about(thing, player, here, extra, usable, generic):
        # Format help for one reachable object, showing its usable commands with its own name.
        # Also note whether it accepts orders ("Name, <text...>") and how to use an exit.
        offers = _offers(thing, player, here, extra, generic, usable)
        for offer in offers:
            offer['shown'] = offer['typed']  # show this object's actual name instead of <thing>
        name = name_of(thing)
        lines = _explain(offers)
        if _obeys(thing):
            lines = lines + [_title(name) + ' takes orders.', '    ' + name + ', <text...>']
        if lines:
            heading = 'With ' + name + ', you can type:'
            if thing == player or thing == here:
                heading = 'You can type:' if thing == player else 'Here, you can type:'
            lines = [heading] + lines
        else:
            lines = ['There are no commands for ' + name + '.']
        if isa(thing, sys.exit):
            lines.append('Type ' + one_line(thing.direction) + ' to go through it.')
        return lines
    '''.replace("RESTRICTED", repr(RESTRICTED))
    + SETS_HELD,
    "help",
    "help <topic...>",
)
