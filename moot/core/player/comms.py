"""Player communication, presence (@who, @lastlog, @away), paging, whisper, and inbox verbs."""

from moot.core.player.profile import LASTLOG_MOST
from moot.core.prototype import (
    command,
    verb,
)

# -- Cross-room communication and presence -------------------------------------------------------------
# @who lists all connected players first, followed by offline players in the current room. Each entry
# shows connection duration (on 3h), presence state, idle time (idle 3m), and location (using
# get_display_name, shown only when sys.read_as allows reading the room's name). @who <person> shows
# one player, including when an offline player was last online. @lastlog lists players active in the
# last day and week.
#
# `page <person> <text...>` sends a message to any player anywhere, queuing it in their inbox when
# offline. `whisper` sends a private line to a connected player in the same room and refuses offline
# recipients (since direct tell output is dropped when offline). It uses a Person slot so a nearby
# object with the same name cannot intercept a whisper after the player leaves. Both commands go
# through tell(), so gags apply.
#
# @quit calls boot_player() on the player to close their active connections with "Goodbye." while
# keeping their HTTP session so the client can reconnect without logging in again.

# Shared helper formatting a player's @away note for @who, page, and look_self.
AWAY_NOTE = """
    def _away(who):
        # Return who's @away note on one line (at most 200 chars), '' for a bare @away, or None if
        # not away. Flattening line breaks prevents a message from forging a new line in output.
        said = who.away_msg
        if not isinstance(said, str) or not said:
            return None
        if said == 'away':
            return ''
        said = one_line(said)
        return said if len(said) <= 200 else said[:197] + '...'
"""

# Shared timestamp and pronoun helpers for @who <person>, @lastlog, and player look_self.
LAST_ON = """
    def _times(who):
        # Return [last_connect_time, last_disconnect_time] as Unix timestamps (seconds). The server
        # updates both properties, and each is None until first set.
        try:
            times = [who.last_connect_time, who.last_disconnect_time]
        except AttributeError:  # object does not inherit from sys.player
            return [None, None]
        return [t if isinstance(t, (int, float)) and not isinstance(t, bool) else None for t in times]

    def _last_on(who):
        # Return when who was last online, or None if they have never connected. Uses the later of
        # connect and disconnect times, because an abrupt server stop may skip the disconnect time.
        found = None
        for when in _times(who):
            if when is not None and (found is None or when > found):
                found = when
        return found

    def _ago(when):
        # Format how long ago when was in its largest whole unit, such as "3 days ago" or
        # "just now". Import time lazily so verbs only load it when formatting timestamps.
        import time

        s = int(time.time() - when)
        for size, unit in ((86400, 'day'), (3600, 'hour'), (60, 'minute')):
            if s >= size:
                n = s // size
                return str(n) + ' ' + unit + ('' if n == 1 else 's') + ' ago'
        return 'just now'

    def _date(when):
        # Format when in UTC (such as "Tue Nov 3 14:03 UTC"), adding the year if it differs from the
        # current year. Uses tm_mday directly because %e pads single-digit days with a leading space.
        import time

        moment = time.gmtime(when)
        year = '' if moment.tm_year == time.gmtime().tm_year else ' %Y'
        return time.strftime('%a %b ' + str(moment.tm_mday) + year + ' %H:%M UTC', moment)

    def _they(who):
        # Return who's capitalized subject pronoun (e.g. "She" or "They").
        they = fill('{they}', {}, who)
        return they[:1].upper() + they[1:]

    def _were(who):
        # Return who's capitalized subject pronoun with past-tense "to be" ("She was", "They were").
        they = _they(who)
        return they + (' were' if they == 'They' else ' was')
"""

# Player look_self hook (analogous to LambdaCore's look_self).
PLAYER_LOOK_SELF = verb(
    '''
    def look_self():
        """Show this player's description, presence status, and carried items to the viewer.

        Calls inherited() for the name and description, then prints:
        - Presence status using the player's pronouns (online, idle, away with any @away note, or
          not connected with when they were last online).
        - A "Carrying:" list of objects returned by get_display_contents(), omitted if empty.

        Custom player prototypes can override this verb and call inherited() first.
        """
        inherited()
        # Build a Text value listing one item per line so each object's name is rendered safely.
        parts = [_how(this)]
        held = this.get_display_contents()
        things = [t for t in held if isinstance(t, Obj) and valid(t)] if isinstance(held, list) else []
        if things:
            parts.append('\\nCarrying:')
            for thing in things:
                parts.extend(['\\n  ', thing])
        player.tell(Text(parts))

    def _how(who):
        # Format who's presence line starting with their pronoun (e.g. "They are idle."). When
        # offline, append how long ago they were last online.
        they = fill('{they}', {}, who)
        start = they[:1].upper() + they[1:] + (' are ' if they == 'they' else ' is ')
        state = status(who)
        if state == 'away':
            said = _away(who)
            if said:
                return start + 'away: ' + said + ('' if said[-1] in '.!?' else '.')
            return start + 'away.'
        if state == 'offline':
            last = _last_on(who)
            if last is None:
                return start + 'not connected.'
            return start + 'not connected. ' + _were(who) + ' last on ' + _ago(last) + '.'
        return start + state + '.'
    '''
    + AWAY_NOTE
    + LAST_ON
)

PLAYER_GET_DISPLAY_CONTENTS = verb(
    '''
    def get_display_contents():
        """Return the carried objects shown when someone looks at this player.

        Returns valid objects from this.contents in order, skipping any object whose obvious
        property is False when owned by this player or a wizard. Does not print anything itself
        because look_self renders the returned list under "Carrying:".

        Hidden objects remain in this.contents, so verbs acting on inventory should read
        this.contents directly. Custom player prototypes can override this to filter or reorder
        what is shown.
        """
        # Only honor obvious=False for objects owned by this player or a wizard, so nobody can
        # slip an invisible object into someone else's inventory.
        held = this.contents
        out = []
        for thing in held if isinstance(held, list) else []:
            if not isinstance(thing, Obj):
                continue
            try:
                shown = thing.obvious
            except (AttributeError, PermissionError):  # object does not inherit from sys.thing
                shown = True
            except ValueError:  # recycled
                continue
            if shown is False:
                whose = owner(thing)
                if whose == this or is_wizard(whose):
                    continue
            out.append(thing)
        return out
    '''
)

WHO = verb(
    '''
    def show_who(person: Player | None = None):
        """List who is connected, and who is here.

        - on 3h means they connected 3 hours ago.
        - Each player is online, idle, away or offline.
        - Idle means they have typed nothing for ten minutes or more, such as idle 12m.
        - Away shows what they said with @away.
        - It shows the room each is in, by name and number, if you can read its name.
        - With a name, it shows that player. If they aren't connected, it says when they were last on.
        """
        if person is not None:
            player.tell(_one(player, person))
            return
        here = player.location
        people = [p for p in connected_players() if valid(p) and isa(p, sys.player)]
        stuff = here.contents if here is not None else []
        for thing in stuff if isinstance(stuff, list) else []:
            if valid(thing) and isa(thing, sys.player) and thing not in people:
                people.append(thing)
        if player not in people:
            people.append(player)
        player.tell('\\n'.join([_line(player, someone) for someone in people]))

    def _line(viewer, someone):
        # Format one player's summary line (e.g. "Bob: on 3h, idle 12m, in The Hall (#12)."). Uses
        # their real unique name rather than get_display_name so @who cannot be spoofed.
        on = connected_seconds(someone)
        line = str(someone.name) + ': ' + ('' if on is None else 'on ' + _idle(on) + ', ')
        line = line + _state(someone)
        where = _where(viewer, someone)
        return line + ('' if where is None else ', ' + where) + '.'

    def _one(viewer, someone):
        # Format @who output for one player. Connected players get their normal summary line, while
        # offline players show when they were last online (or that they have never connected).
        if connected(someone):
            return _line(viewer, someone)
        name = str(someone.name)
        last = _last_on(someone)
        if last is None:
            return name + ' has never connected.'
        when = _ago(last) + ', ' + _date(last)
        return name + ' is not connected. ' + _were(someone) + ' last on ' + when + '.'

    def _state(someone):
        # Format someone's status. Idle and bare away include idle time, while away with a note
        # shows that note in parentheses instead.
        state = status(someone)
        said = _away(someone) if state == 'away' else None
        if said:
            return 'away (' + said + ')'
        if state in ('idle', 'away'):
            return state + ' ' + _idle(idle_seconds(someone) or 0)
        return state

    def _idle(seconds):
        # Format a duration in its largest whole unit (e.g. 40s, 3m, 2h, 5d).
        s = int(seconds)
        if s < 60:
            return str(s) + 's'
        if s < 3600:
            return str(s // 60) + 'm'
        if s < 86400:
            return str(s // 3600) + 'h'
        return str(s // 86400) + 'd'

    def _where(viewer, who):
        # Format who's location if viewer has permission to read the room's name. Returns
        # "in <name> (#N)", "nowhere", or None when the room name is unreadable.
        place = who.location
        if not valid(place):
            return 'nowhere'
        name = sys.read_as(viewer, place, 'name')
        if not isinstance(name, str) or not name:
            return None
        return 'in ' + name_of(place) + ' (' + repr(place) + ')'
    '''
    + AWAY_NOTE
    + LAST_ON,
    "@who",
    "@who <person>",
)

LASTLOG = verb(
    '''
    import time


    def show_lastlog(person: Player | None = None):
        """List who was on in the last day, then in the last week.

        - Each list starts with the most recent, and names LASTLOG_MOST at most.
        - A player who is connected now shows as on now.
        - With a name, it shows when that player last connected and disconnected.
        """
        if person is not None:
            player.tell('\\n'.join(_lastlog_of(person)))
            return
        # Read only timestamps during scanning and look up names only for listed players, so this
        # stays cheap in worlds with many accounts. Connected players count as online now.
        now = time.time()
        online = connected_players()
        day, week, before = [], [], 0
        for n, who in enumerate(players()):
            on = who in online
            when = now if on else _last_on(who)
            if when is None:  # never connected, skip
                continue
            if now - when < 86400:
                day.append([-when, n, who, on])
            elif now - when < 7 * 86400:
                week.append([-when, n, who, on])
            else:
                before += 1
        lines = []
        for title, found in (('On in the last day:', day), ('On in the last week:', week)):
            if not found:
                continue
            found.sort()
            lines.append('Also ' + title.lower() if lines else title)
            for earlier, n, who, on in found[:LASTLOG_MOST]:
                lines.append('  ' + str(who.name) + ': ' + ('on now' if on else _ago(-earlier)))
            if len(found) > LASTLOG_MOST:
                lines.append('  and ' + str(len(found) - LASTLOG_MOST) + ' more.')
        if not lines:
            lines.append('No one was on in the last week.')
        if before:
            told = ' player was' if before == 1 else ' players were'
            lines.append(str(before) + told + ' last on before that.')
        lines.append('Type @lastlog and a name to see one player.')
        player.tell('\\n'.join(lines))

    def _lastlog_of(who):
        # Format when who last connected and disconnected (relative time and UTC date), or note
        # that they are online now with their current connect time.
        name = str(who.name)
        connect, disconnect = _times(who)
        if connected(who):
            if connect is None:
                return [name + ' is on now.']
            return [name + ' is on now. ' + _they(who) + ' connected ' + _when(connect) + '.']
        lines = []
        if connect is not None:
            lines.append(name + ' last connected ' + _when(connect) + '.')
        if disconnect is not None:
            whose = _they(who) if lines else name
            lines.append(whose + ' last disconnected ' + _when(disconnect) + '.')
        return lines or [name + ' has never connected.']

    def _when(moment):
        # Combine relative elapsed time and UTC date (e.g. "3 days ago, Tue Nov 3 14:03 UTC").
        return _ago(moment) + ', ' + _date(moment)
    '''.replace("LASTLOG_MOST", str(LASTLOG_MOST))
    + LAST_ON,
    "@lastlog",
    "@lastlog <person>",
)

PAGE = command(
    '''
    def page(person: Player, text: str):
        """Send someone a line wherever they are.

        - If they aren't connected, it waits in their messages.
        - A name can have spaces, such as page Ann Lee hello.
        """
        # Use real player names rather than get_display_name so one player cannot impersonate
        # another. Build each line as a Text and concatenate message text with + so literal player
        # input is never template-expanded.
        if not connected(person):
            # Deliver offline pages to the recipient's inbox. manage_inbox() stores the message
            # and confirms delivery, or raises an error (for example, if their inbox is full).
            try:
                manage_inbox('page', person, text)
            except (PermissionError, ValueError) as e:
                fail(str(e))
            return
        player.tell(make_text('You page {person}: ', person=person) + text)
        person.tell(make_text('{name} pages you: ') + text)
        away = _away(person)  # the page went through, but let the sender know if they are away
        if away == '':
            player.tell(make_text('{person} is away.', person=person))
        elif away is not None:
            said = away + ('' if away[-1] in '.!?' else '.')
            player.tell(make_text('{person} is away: ', person=person) + said)
    '''
    + AWAY_NOTE,
    "page <person> <text...>",
)

# -- Inbox and private messages ------------------------------------------------------------------------
# The server intercepts @send and @reply before verb dispatch so message bodies never enter verb code.
# Their stub verbs exist only for help, @commands, and client autocomplete. The other inbox commands
# delegate to manage_inbox(), converting PermissionError and ValueError into player-facing failures.

SEND_MESSAGE = command(
    '''
    def send_message(person: Player, text: str | None = None):
        """Send someone a message, to read when they like.

        - It waits in their inbox. If they are connected, they see it at once.
        - @send and a name alone opens a box to write a longer one in.
        - A message is 2,000 characters at most. You can send 30 an hour.
        - @inbox lists your conversations, and @read shows one.
        """
        # The server handles @send before verb dispatch so no verb ever sees private message bodies.
        # This stub exists only to supply command patterns and help text. Calling it directly from
        # code does not send a message. See Messages in the playing guide.
        fail('Type @send, a name and your message.')
    ''',
    "@send <person> <text...>",
    "@send <person>",
)

REPLY = command(
    '''
    def reply(text: str | None = None):
        """Send a message to whoever sent you the latest one.

        - @reply alone says whom it goes to, and opens a box to write in.
        """
        # Like @send, the server intercepts @reply before verb dispatch. This stub exists only for
        # help, @commands, and client command hints. Calling it from code sends nothing.
        fail('Type @reply and your message.')
    ''',
    "@reply <text...>",
    "@reply",
)

SHOW_INBOX = command(
    '''
    def show_inbox():
        """List your conversations, and how many messages are new.

        - Each shows who it is with and the latest message.
        - @read and a name shows a conversation.
        """
        try:
            manage_inbox('list')
        except (PermissionError, ValueError) as e:
            fail(str(e))
    ''',
    "@inbox",
    "@mail",
)

READ_MESSAGES = command(
    '''
    def read_messages(person: str | None = None, number: int | None = None):
        """Read your messages with someone.

        - It starts at the first new one, or shows the latest.
        - Name a player in full, or a player who is gone by number, such as #23.
        - @read alone shows your new messages, from anyone.
        - @read bob before 12 shows the 20 messages with Bob before message 12.
        - Each message has a number, for @delete and @report.
        """
        try:
            manage_inbox('read', None, person, number)
        except (PermissionError, ValueError) as e:
            fail(str(e))
    ''',
    "@read",
    "@read <person>",
    "@read <person> before <number>",
)

DELETE_MESSAGES = command(
    '''
    def delete_messages(number: int | None = None, person: str | None = None):
        """Delete a message, or every message with someone.

        - @delete message 12 deletes message 12, as @read numbers it.
        - @delete and a name deletes your conversation with them.
        - Only your inbox loses it. The other player keeps theirs.
        """
        try:
            if number is not None:
                manage_inbox('delete', None, None, number)
            else:
                manage_inbox('delete', None, person)
        except (PermissionError, ValueError) as e:
            fail(str(e))
    ''',
    "@delete message <number>",
    "@delete <person>",
)

REPORT_MESSAGE = command(
    '''
    def report_message(number: int, text: str | None = None):
        """Tell the admins about a message someone sent you.

        - Give its number, as @read shows it, and why if you like.
        - The report holds a copy of the message, which only the admins see.
        - You can report once a minute.
        """
        try:
            manage_inbox('report', None, text, number)
        except (PermissionError, ValueError) as e:
            fail(str(e))
        # manage_inbox() alerts online admins and saves the report for offline ones. Tell the
        # sender only how many admins are online without revealing their names.
        admins = [p for p in connected_players() if p != player and has_grant(p, 'admin')]
        if not admins:
            now = 'No admin is connected now, so it waits for them.'
        elif len(admins) == 1:
            now = 'An admin is connected and sees it now.'
        else:
            now = str(len(admins)) + ' admins are connected and see it now.'
        player.tell('Your report of message ' + str(number) + ' is recorded for the admins. ' + now)
    ''',
    "@report message <number>",
    "@report message <number> <text...>",
)

AWAY = command(
    '''
    def away(text: str | None = None):
        """Say that you are away, until your next line.

        - Any line you type brings you back. So does @back.
        - @who and page show what you said.
        - It is 200 characters at most.
        """
        text = ' '.join((text or '').split())
        if len(text) > 200:
            fail('An away message is 200 characters at most, not ' + str(len(text)) + '.')
        player.away_msg = text or 'away'
        said = 'You are away: ' + text if text else 'You are away'
        player.tell(said + '. Your next line brings you back.')
    ''',
    "@away",
    "@away <text...>",
)

BACK = command(
    '''
    def back():
        """Say that you are back, after @away.

        - Any line you type does this too.
        """
        player.away_msg = ''
        player.tell('You are back.')
    ''',
    "@back",
)

WHISPER = command(
    '''
    def whisper(text: str, person: Person):
        """Whisper something to someone here.

        - Only they hear it, and they must be connected.
        - Their name comes after to, before or after what you whisper.
        """
        # Both patterns match input like "whisper to Ann give it to Bob". The first pattern wins,
        # so Ann is the recipient. Refuse offline targets because direct tell() output would be lost.
        if person == player:
            fail("You can't whisper to yourself.")
        # Concatenate text with + instead of interpolating it so whispered words are never expanded.
        if not connected(person):
            fail(make_text('{person} is not connected.', person=person))
        player.tell(make_text('You whisper to {person}: ', person=person) + text)
        person.tell(make_text('{name} whispers to you: ') + text)
    ''',
    "whisper to <person> <text...>",
    "whisper <text> to <person>",
)

QUIT = command(
    '''
    def quit():
        """Leave the world for now.

        - This closes your connections. You stay logged in.
        - Connect again takes you back in with no password. Log out ends your session.
        """
        set_task_perms(player)  # players are allowed to disconnect themselves
        boot_player(player)
    ''',
    "@quit",
)
