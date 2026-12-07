"""Player teleportation, saved rooms, and join verbs."""

from moot.core.player.profile import MAX_ROOMS
from moot.core.prototype import (
    command,
    verb,
)

GOING = """
    def _go(player, room):
        # Move player into room through normal move(), so room locks, departure/arrival messages,
        # and on_move look behavior all run just like walking through an exit.
        move(player, room)

    def _label(thing):
        # Format thing with its object number as a Text (e.g. "The Garden (#14)").
        return make_text('{room} ({number})', room=thing, number=repr(thing))

    def _listed(player):
        # Return valid rooms from player.rooms, skipping any that were recycled or changed.
        held = player.rooms
        return [r for r in held if valid(r) and isa(r, sys.room)] if isinstance(held, list) else []

    def _object(words):
        # Parse a "#N" object reference, or return None for other text. Fails if #N does not exist.
        if not (words[:1] == '#' and words[1:].isdigit() and len(words) <= 19):
            return None
        found = Obj(int(words[1:]))
        if not valid(found):
            fail('There is no ' + words + '.')
        return found

    def _a_room(found):
        # Validate that found is a room and return it, or fail with a player-facing error.
        if not isa(found, sys.room):
            fail(make_text('{Found} is not a room.', found=found))
        return found

    def _on_list(player, words):
        # Match words against the player's saved rooms, prompting to disambiguate if multiple match.
        found = which(words, _listed(player))
        if found is None:
            fail('There is no room called "' + words + '" on your list. @addroom adds the room you are '
                 + 'in. Or go by number, such as @go #14.')
        return found
"""

GO_TO = command(
    '''
    def go_to(place: str):
        """Go to a room by its number or its name.

        - A number such as #14 goes to any room.
        - A name goes to a room on your list, which @rooms shows.
        - A locked room lets you in only with its key, or if its owner has let you in with @allow.
        """
        words = ' '.join(place.split())
        room = _object(words)
        room = _on_list(player, words) if room is None else _a_room(room)
        if room == player.location:
            fail(make_text('You are already in {room}.', room=room))
        _go(player, room)
    '''
    + GOING,
    "@go <place>",
)

ADD_ROOM = command(
    '''
    def add_room(place: str | None = None):
        """Add a room to your list, so @go can take you there by name.

        - Without a place, or with here, it adds the room you are in.
        - A place can also be a number, such as #14.
        - @rooms lists them, and @rmroom takes one off.
        - A list holds MAX_ROOMS rooms.
        """
        words = ' '.join((place or '').split())
        if not words or words.lower() == 'here':
            here = player.location
            if not valid(here) or not isa(here, sys.room):
                fail('You are not in a room.')
            room = here
        else:
            room = _object(words)
            if room is None:
                fail('Name the room as here, or by a number such as #14.')
            room = _a_room(room)
        listed = _listed(player)
        if room in listed:
            fail(make_text('{Room} is already on your list.', room=room))
        if len(listed) >= MAX_ROOMS:
            fail('Your list already has MAX_ROOMS rooms. @rmroom one first.')
        player.rooms = listed + [room]
        player.tell(make_text('You add {room} to your rooms.', room=_label(room)))
    '''.replace("MAX_ROOMS", str(MAX_ROOMS))
    + GOING,
    "@addroom",
    "@addroom <place>",
)

REMOVE_ROOM = command(
    '''
    def remove_room(place: str):
        """Take a room off your list.

        - Name it by number, such as #14, or by its name on the list.
        """
        words = ' '.join(place.split())
        room = _object(words)
        listed = _listed(player)
        if room is None:
            room = _on_list(player, words)
        elif room not in listed:
            fail(make_text('{Room} is not on your list.', room=room))
        player.rooms = [r for r in listed if r != room]
        player.tell(make_text('You take {room} off your list.', room=_label(room)))
    '''
    + GOING,
    "@rmroom <place>",
)

SHOW_ROOMS = verb(
    '''
    def show_rooms():
        """List the rooms that @go can take you to by name.

        - @addroom adds one, and @rmroom takes one off.
        """
        listed = _listed(player)
        if not listed:
            player.tell('Your list of rooms is empty. @addroom adds the room you are in.')
            return
        shown = None  # accumulate one Text line per room
        for room in listed:
            shown = _label(room) if shown is None else shown + '\\n' + _label(room)
        player.tell(shown)
    '''
    + GOING,
    "@rooms",
)

# Helpers for @join, which accepts raw text instead of a Player slot so players can match online
# targets by prefix (e.g. "@join bo" -> Bob, prompting via which() on ambiguity) while still allowing
# full names for offline players. Other cross-room commands use a Player slot (requiring a full name)
# and produce the same suggestions as _no_player() on failure.
PLAYER_NAMED = """
    def _player_named(text):
        # Find the player matching text (ignoring case and extra whitespace). Player names are
        # unique across all player prototypes returned by players().
        key = ' '.join(text.split()).lower()
        for someone in players():
            if str(someone.name).lower() == key:
                return someone
        return None

    def _no_player(player, typed):
        # Fail with a helpful suggestion when no player matches typed. List up to six online
        # players (or up to six sharing the first letter), otherwise suggest @who. Concatenate the
        # raw input with + so it is not template-expanded.
        words = ' '.join(typed.split())
        line = 'There is no player called ' + words + '.'
        others = [p for p in connected_players() if p != player]
        if not others:
            fail(line)
        if len(others) <= 6:
            fail(line + make_text(' Connected now: {others}.', others=english_list(others)))
        first = words[:1].lower()
        near = [p for p in others if str(p.name)[:1].lower() == first]
        if 0 < len(near) <= 6:
            fail(line + make_text(' Did you mean {near}?', near=english_list(near, 'or')))
        fail(line + ' @who lists who is connected.')
"""

JOIN = command(
    '''
    def join(person: str):
        """Go to the room someone is in.

        - Name them in full, or by the start of their name if they are connected.
        - A locked room lets you in only with its key, or if its owner has let you in with @allow.
        """
        words = ' '.join(person.split())
        who = player if words.lower() == 'me' else _player_named(words)
        if who is None:  # try prefix-matching connected players, prompting on ambiguity
            who = which(words, [p for p in connected_players() if p != player])
        if who is None:
            _no_player(player, words)  # always fails
            return
        if who == player:
            fail("You can't join yourself.")
        place = who.location
        if not valid(place):
            fail(make_text('{person} is nowhere.', person=who))
        if not isa(place, sys.room):
            fail(make_text('{person} is not in a room.', person=who))
        if place == player.location:
            fail(make_text('You are already with {person}.', person=who))
        _go(player, place)
    '''
    + GOING
    + PLAYER_NAMED,
    "@join <person>",
)
