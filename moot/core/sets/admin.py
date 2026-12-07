"""Admin command set prototype and verbs (@grant, @wizard, @invite, @boot, @toad, @chown)."""

from moot.core.prototype import Prototype, command
from moot.core.sets.building import LABELLED, SOURCE
from moot.world.permissions import GRANT_NAMES

# -- admin -----------------------------------------------------------------------------------------

# Shared helpers for @grant and @revoke.
GRANTING = """
    def _grant_named(grant):
        # Match the grant name regardless of case. Because <person> matches the longest
        # player name first, multi-word names like "@grant Ann Lee programmer" work cleanly.
        words = ' '.join(grant.split())
        if words.lower() not in GRANT_NAMES:
            fail('There is no grant called ' + words + '. The grants are wizard, admin and programmer.')
        return words.lower()

    def _may_grant(player, name):
        # Check that player can manage this grant. Wizards can give or revoke any grant,
        # while admins can only give or revoke programmer.
        if is_wizard(player):
            return
        if not has_grant(player, 'admin'):
            fail('Only a wizard or an admin can give or take grants.')
        if name == 'admin':
            fail('Only a wizard can give or take the admin grant.')

    def _held(who):
        # Return the grants list stored on who, falling back to an empty list.
        held = who.grants
        return held if isinstance(held, list) else []
""".replace("GRANT_NAMES", repr(GRANT_NAMES))

GRANT = command(
    '''
    def give_grant(person: Player, grant: str):
        """Give someone the programmer grant or the admin grant.

        - programmer lets them write verbs, and admin lets them run the world.
        - A wizard can give either. An admin can give programmer.
        - <person> can be me. To make someone a wizard, use @wizard.
        """
        # make_text highlights player objects and fills {name} with the caller automatically.
        granted = _grant_named(grant)
        if granted == 'wizard':
            fail(make_text("You can't grant wizard. Type @wizard {person} instead.", person=person))
        _may_grant(player, granted)
        held = _held(person)
        if granted in held:
            fail(make_text('{person} already has {grant}.', person=person, grant=granted))
        person.grants = held + [granted]
        whom = 'yourself' if person == player else person
        player.tell(make_text('You grant {grant} to {whom}.', grant=granted, whom=whom))
        if person != player:
            person.tell(make_text('{name} grants you {grant}.', grant=granted))
    '''
    + GRANTING,
    "@grant <person> <grant...>",
)

REVOKE = command(
    '''
    def take_grant(person: Player, grant: str):
        """Take the programmer grant or the admin grant from someone.

        - A wizard can take either. An admin can take programmer.
        - <person> can be me. To unmake a wizard, use @dewizard.
        """
        # make_text highlights player objects and fills {name} with the caller automatically.
        granted = _grant_named(grant)
        if granted == 'wizard':
            fail(make_text("You can't revoke wizard. Type @dewizard {person} instead.", person=person))
        _may_grant(player, granted)
        held = _held(person)
        if granted not in held:
            fail(make_text('{person} does not have {grant}.', person=person, grant=granted))
        person.grants = [g for g in held if g != granted]
        whom = 'yourself' if person == player else person
        player.tell(make_text('You take {grant} from {whom}.', grant=granted, whom=whom))
        if person != player:
            person.tell(make_text('{name} takes {grant} from you.', grant=granted))
    '''
    + GRANTING,
    "@revoke <person> <grant...>",
)

WIZARD = command(
    '''
    def make_wizard(person: Player):
        """Make a player a wizard.

        - A wizard can do anything, and has every grant.
        - Only a wizard can do this.
        """
        if not is_wizard(player):
            fail('Only a wizard can make a wizard.')
        # make_text highlights player objects and fills {name} with the caller automatically.
        if is_wizard(person):
            fail(make_text('{person} is already a wizard.', person=person))
        set_wizard(person, True)
        player.tell(make_text('{person} is a wizard now.', person=person))
        person.tell(make_text('{name} makes you a wizard.'))
    ''',
    "@wizard <person>",
)

DEWIZARD = command(
    '''
    def unmake_wizard(person: Player):
        """Make a wizard a player like any other.

        - Only a wizard can do this.
        - The last wizard stays a wizard, and so does the core's owner.
        """
        if not is_wizard(player):
            fail('Only a wizard can unmake a wizard.')
        # make_text highlights player objects and fills {name} with the caller automatically.
        if not is_wizard(person):
            fail(make_text('{person} is not a wizard.', person=person))
        if not [p for p in players() if p != person and is_wizard(p)]:
            fail(make_text('{person} is the last wizard. Make another wizard first.', person=person))
        if owner(sys) == person:
            fail(make_text('{person} owns the core, so they stay a wizard.', person=person))
        set_wizard(person, False)
        player.tell(make_text('{person} is no longer a wizard.', person=person))
        if person != player:
            person.tell(make_text('{name} makes you no longer a wizard.'))
    ''',
    "@dewizard <person>",
)

INVITE = command(
    '''
    def make_invite(terms: str | None = None):
        """Make an invite for someone to sign up.

        - The first number is how many people can use it, or * for any number. Without it, one can.
        - The second is how many days it lasts. Without it, it never expires.
        - Add for and a note to say who it is for, such as @invite 5 30 for the book club.
        - Send the link to them. It works while sign-up is closed.
        - Only a wizard or an admin can do this.
        """
        if not has_grant(player, 'admin'):
            fail('Only a wizard or an admin can make invites.')
        words = (terms or '').split()
        lowered = [w.lower() for w in words]
        note = ''
        if 'for' in lowered:
            at = lowered.index('for')
            note = ' '.join(words[at + 1:])
            lowered = lowered[:at]
        if len(lowered) > 2:
            fail('Give the uses first, then the days. Try: @invite 5 30 for the book club')
        word = lowered[0] if lowered else '1'
        if word in ('*', 'unlimited'):
            count = None
        elif word.isdigit() and len(word) <= 4 and 1 <= int(word) <= 1000:
            count = int(word)
        else:
            fail('Invite a number of people from 1 to 1000, or * for any number.')
        span = lowered[1] if len(lowered) > 1 else 'never'
        if span == 'never':
            lasting = None
        elif span.isdigit() and len(span) <= 4 and 1 <= int(span) <= 3650:
            lasting = int(span)
        else:
            fail('An invite lasts a number of days from 1 to 3650, or never.')
        if len(note) > 200:
            fail("An invite's note is 200 characters at most.")
        set_task_perms(player)  # check the player's perms and attribute the invite to them
        made = invite(count, lasting, note)
        if count is None:
            many = 'unlimited uses'
        else:
            many = '1 use' if count == 1 else str(count) + ' uses'
        if lasting is None:
            until = 'never expires'
        else:
            until = 'expires in ' + ('1 day' if lasting == 1 else str(lasting) + ' days')
        player.tell('You make an invite with ' + many + ' that ' + until + '. Send this link:')
        player.tell(made['url'] if made['url'] else made['path'] + " after this world's address")
    ''',
    "@invite",
    "@invite <terms...>",
)

# Account moderation commands (@boot, @disable, @enable, @toad). Each command switches to the
# calling player's permissions so the moderation host functions enforce the caller's access rules.
BOOT = command(
    '''
    def boot(person: Player):
        """Disconnect someone, who can connect again.

        - An admin can boot anyone but wizards and admins.
        - A wizard can boot anyone else.
        """
        set_task_perms(player)  # check moderation permissions as the calling player
        try:
            connected = boot_player(person)
        except (PermissionError, ValueError) as e:
            fail(str(e))
        said = 'You disconnect {person}.' if connected else '{person} is not connected.'
        player.tell(make_text(said, person=person))
    ''',
    "@boot <person>",
)

DISABLE = command(
    '''
    def disable(person: Player, reason: str | None = None):
        """Disable someone's account and disconnect them.

        - They can't log in until you @enable them.
        - The reason is kept for the admins.
        - An admin can disable anyone but wizards and admins.
        - A wizard can disable anyone else.
        """
        set_task_perms(player)  # check moderation permissions as the calling player
        try:
            set_disabled(person, True, reason or '')
        except (PermissionError, ValueError) as e:
            fail(str(e))
        why = ' '.join((reason or '').split())
        # Append the typed reason with + so it stays literal plain text in the Text message.
        disabled = make_text('You disable the account of {person}', person=person)
        disabled = disabled + (' for ' + why if why else '')
        player.tell(disabled + make_text(". They can't log in until you @enable {person}.", person=person))
    ''',
    "@disable <person>",
    "@disable <person> for <reason...>",
)

ENABLE = command(
    '''
    def enable(person: Player):
        """Let someone with a disabled account log in again.

        - Only a wizard or an admin can do this.
        """
        set_task_perms(player)  # check moderation permissions as the calling player
        try:
            set_disabled(person, False)
        except (PermissionError, ValueError) as e:
            fail(str(e))
        player.tell(make_text('You enable the account of {person}. They can log in again.', person=person))
    ''',
    "@enable <person>",
)

TOAD = command(
    '''
    def toad(person: Player):
        """Delete someone's account and make them a toad.

        - A toad is a thing called <name> (former player), and it is left in no room.
        - It keeps what they owned, verbs too, for a wizard to recycle.
        - With their things, the player and what they own are recycled.
        - An admin can toad anyone but wizards and admins.
        - A wizard can toad anyone else but the last wizard and the core's owner.
        """
        # Distinguish the two command patterns. Ending with "with their things" selects the
        # second pattern, unless the whole argument matches the player's own name.
        typed = ' '.join(argstr.split()).lower()
        name = person.name
        whole = ' '.join(str(name).split()).lower()
        everything = typed.endswith(' with their things') and typed != whole
        set_task_perms(player)  # check moderation permissions as the calling player
        try:
            done = delete_player(person, 'delete' if everything else 'keep')
        except (PermissionError, ValueError) as e:
            fail(str(e))
        recycled, kept = done['recycled'], done['kept']
        # Insert the deleted player's old name as plain text, because they are no longer a
        # player object. Use make_text for the toad and new owner so their names are highlighted.
        if everything:
            line = 'You toad ' + name + '. Their account, player and ' + _count(recycled) + ' are gone.'
            if kept:
                line = line + make_text(' {owner} now owns the {kept} that others made things from.',
                                        owner=owner(sys), kept=_count(kept))
        else:
            toad = done['toad']
            line = 'You toad ' + name + '. Their account is gone.'
            if kept:
                line = line + make_text(' The toad {toad} ({number}) keeps their {kept}.', toad=toad,
                                        number=repr(toad), kept=_count(kept))
            else:
                line = line + make_text(' They owned nothing. The toad {toad} ({number}) is left.', toad=toad,
                                        number=repr(toad))
        player.tell(line)

    def _count(n):
        return str(n) + (' object' if n == 1 else ' objects')
    ''',
    "@toad <person>",
    "@toad <person> with their things",
)

CHOWN = command(
    '''
    def chown_thing(thing: str, person: Player):
        """Make someone else the owner of something.

        - Its properties and verbs that were its owner's change owner too.
        - With its things, what it holds that was its owner's changes owner too.
        - A player owns themself, so you can't chown one.
        - Only a wizard can do this.
        - To give someone a thing of yours, make it fertile. They create their own from it.
        """
        if not is_wizard(player):
            fail('Only a wizard can change who owns something. Make it fertile with @fertile instead. '
                 + 'Then the other player can make their own with @create from.')
        what = _source(player, thing)
        # Distinguish the two command patterns. Ending with "with its things" selects the
        # second pattern, unless those words are part of the target player's full name.
        typed = ' '.join(argstr.split()).lower()
        named = ' '.join((thing + ' to ' + str(person.name)).split()).lower()
        everything = typed.endswith(' with its things') and typed != named
        label, was = _label(what), owner(what)
        whose = was if valid(was) else repr(was)
        set_task_perms(player)  # enforce ownership permissions as the calling player
        try:
            changed = chown(what, person, everything)
        except (PermissionError, ValueError) as e:
            fail(str(e))
        if not changed:
            player.tell(make_text('{Thing} already belongs to {person}.', thing=label, person=person))
            return
        line = "{person} now owns {thing}. So do its properties and verbs that were {whose}'s."
        if everything:
            more = len(changed) - 1
            if more == 0:
                line = line + " Nothing in it was {whose}'s."
            else:
                count = str(more) + (' thing' if more == 1 else ' things')
                line = line + ' So ' + ('does ' if more == 1 else 'do ') + count + ' in it that ' + (
                    'was ' if more == 1 else 'were ') + "{whose}'s."
        player.tell(make_text(line, person=person, thing=label, whose=whose))
    '''
    + SOURCE
    + LABELLED,
    "@chown <thing> to <person>",
    "@chown <thing> to <person> with its things",
)


ADMIN = Prototype(
    "admin",
    "admin commands",
    "The commands an admin or a wizard runs the world with, such as @grant, @boot and @toad.",
    verbs=(
        GRANT,
        REVOKE,
        WIZARD,
        DEWIZARD,
        INVITE,
        BOOT,
        DISABLE,
        ENABLE,
        TOAD,
        CHOWN,
    ),
)
