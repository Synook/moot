"""Programming command set prototype and verbs (@verb)."""

from moot.core.prototype import REFUSED, Prototype, command
from moot.core.sets.building import DEFINING, LABELLED, SOURCE

# -- programming -----------------------------------------------------------------------------------

DEFINE_VERB = command(
    '''
    def define_verb(what: str):
        """Add a verb to something of yours, to write in the editor.

        - Name the thing as for @create from, such as me, here or #12.
        - Put a dot between the thing and the verb's name, such as @verb lamp.rub.
        - A command after the name is the pattern that runs the verb, such as rub <this>.
        - A name can't be a word Python keeps for itself, such as break.
        - Name such a verb break_it, and give it the command break <this>.
        - A new verb does nothing until you write it. Open it from the objects pane.
        - If the thing only inherits that verb, @verb overrides it there. For example, @verb
          here.say overrides the say your room gets from the generic room.
        - An override passes everything on until you change it. It inherits the commands too.
        - Adding verbs takes the programmer grant.
        """
        # Run with the player's permissions so add_verb() enforces the same rules as the
        # editor. New verbs start as a pass stub with parameters matching the command slots.
        # Inherited verbs are overridden by passing source=None, which generates a forwarding
        # wrapper that inherits the parent's commands and docstring. Verbs already defined on
        # the object are rejected because existing verbs are edited in the editor.
        set_task_perms(player)
        parts = _named(what.strip(), '.')
        if parts is None:
            fail('Name the thing and the verb with a dot between, such as lamp.rub.')
        thing, name, pattern = parts
        if len(pattern) > 1 and pattern[0] == '"' and pattern[-1] == '"':
            # Strip optional outer quotes around the command pattern (LambdaMOO style).
            pattern = pattern[1:-1].strip()
        found = _source(player, thing)
        shown = _name(found)
        if not has_grant(player, 'programmer'):
            fail('Adding verbs takes the programmer grant. A wizard or an admin can give it.')
        if owner(found) != player and not is_wizard(player):
            fail(make_text("You can't add verbs to {thing}. It isn't yours.", thing=shown))
        try:
            info = verb_info(found, name)
        except AttributeError:  # no existing or inherited verb with this name
            info = None
        except PermissionError:  # verb exists, but player can neither read nor call it
            fail(make_text("{Thing} has a verb called {verb} that you can't read. Choose another name.",
                           thing=shown, verb=name))
        if info is not None and info['definer'] == found:
            fail(make_text('{Thing} has a verb called {verb} already. Open it from the objects pane.',
                           thing=shown, verb=name))
        if name in properties(found):
            fail(make_text('{Thing} has a property called {verb}. Give the verb another name.', thing=shown,
                           verb=name))
        overridden = '' if info is None else repr(info['definer']) + '.' + name
        readable = info is None or 'r' in info['perms'] or info['owner'] == player or is_wizard(player)
        if not readable:
            fail("You can't read " + overridden + '. You can override only a verb you can read.')
        try:
            # Passing source=None creates a pass-through override of the inherited verb.
            source = None if info is not None else _stub(name, pattern)
            add_verb(found, name, source, [pattern] if pattern else [])
        except PermissionError as e:
            _refused(e, make_text("You can't add verbs to {thing}. It isn't yours.", thing=shown))
        except ValueError as e:
            fail(_said(e))
        added = make_text('You add the verb {verb} to {thing}', verb=name, thing=_label(found))
        if pattern:  # append with + so angle brackets and braces stay literal
            player.tell(added + '. Its command is ' + pattern + '.')
        else:
            player.tell(added + '.')
        if overridden:
            player.tell('It overrides ' + overridden + '. It passes everything on to it until you change it.')
        player.tell('To write it, open ' + repr(found) + ' in the objects pane and choose ' + name + '.')

    def _stub(name, pattern):
        # Generate a pass stub accepting every slot in pattern except <this>, because every
        # verb already receives this and player. Add a placeholder docstring when a command
        # pattern is given so help has text to display.
        params = []
        for word in pattern.split():
            if len(word) > 2 and word[0] == '<' and word[-1] == '>':
                slot = word[1:-1]
                slot = slot[:-3] if slot[-3:] == '...' else slot
                if slot != 'this' and slot not in params:
                    params.append(slot)
        head = 'def ' + name + '(' + ', '.join(params) + '):\\n'
        if not pattern:
            return head + '    pass\\n'
        return head + '    """Say here what ' + name + ' does."""\\n    pass\\n'
    '''
    + SOURCE
    + LABELLED
    + DEFINING
    + REFUSED,
    "@verb <what...>",
)


PROGRAMMING = Prototype(
    "programming",
    "programming commands",
    "The commands a programmer writes verbs with, such as @verb.",
    verbs=(DEFINE_VERB,),
)
