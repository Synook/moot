"""Player gagging and abuse reporting verbs."""

from moot.core.prototype import (
    command,
    verb,
)

GAGGING = """
    def _gagged(player):
        # Return valid objects in player.gagged, skipping any that have been recycled.
        held = player.gagged
        return [who for who in held if valid(who)] if isinstance(held, list) else []
"""

GAG = command(
    '''
    def gag(person: Player):
        """Hear nothing more from someone.

        - What they say, emote, do and page no longer reaches you.
        - @ungag lets you hear them again, and @gags lists whom you gag.
        - Wizards and admins can't be gagged.
        """
        if person == player:
            fail("You can't gag yourself.")
        if has_grant(person, 'admin'):
            fail(make_text("You can't gag {person}. Wizards and admins can't be gagged.", person=person))
        gagged = _gagged(player)
        if person in gagged:
            fail(make_text('You already gag {person}.', person=person))
        if len(gagged) >= 100:
            fail('You already gag 100 people. @ungag someone first.')
        player.gagged = gagged + [person]
        player.tell(make_text('You gag {person}. You hear nothing more from them until you @ungag {person}.',
                              person=person))
    '''
    + GAGGING,
    "@gag <person>",
)

UNGAG = command(
    '''
    def ungag(person: Player):
        """Hear someone you gag again."""
        gagged = _gagged(player)
        if person not in gagged:
            fail(make_text("You don't gag {person}.", person=person))
        player.gagged = [g for g in gagged if g != person]
        player.tell(make_text('You hear {person} again.', person=person))
    '''
    + GAGGING,
    "@ungag <person>",
)

GAGS = verb(
    '''
    def show_gags():
        """List whom you gag."""
        gagged = _gagged(player)
        if gagged:  # english_list() returns a Text so each player's name is formatted safely
            player.tell(make_text('You gag {gagged}.', gagged=english_list(gagged)))
        else:
            player.tell('You gag no one.')
    '''
    + GAGGING,
    "@gags",
)

REPORT = command(
    '''
    def make_report(text: str):
        """Tell the admins about something wrong.

        - Describe who did what.
        - You can report once a minute.
        - The admins online hear it at once.
        - The rest find it waiting when they connect.
        """
        set_task_perms(player)  # attribute the report to the calling player
        try:
            report(text)
        except (PermissionError, ValueError) as e:
            fail(str(e))
        # report() alerts online admins immediately and stores the report for offline ones. Tell
        # the player only how many admins are online, without naming them.
        admins = [p for p in connected_players() if p != player and has_grant(p, 'admin')]
        if not admins:
            now = 'No admin is connected now, so it waits for them.'
        elif len(admins) == 1:
            now = 'An admin is connected and sees it now.'
        else:
            now = str(len(admins)) + ' admins are connected and see it now.'
        player.tell('Your report is recorded for the admins. ' + now + ' Thank you.')
    ''',
    "@report <text...>",
)
