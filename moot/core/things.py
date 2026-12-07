"""Core generic thing prototype (`sys.thing`).

Defines `take`, `drop`, `give`, `lock_thing`, `unlock_thing`, and `obey` verbs
(plus player multi-item `take`/`drop`/`give` helpers) for portable objects that
players can pick up, carry, lock, and customize via declared message properties.
"""

from moot.core.prototype import KEYS, REACH, SAY_MSG, Prototype, command, declare, message, rc, verb

THING_MESSAGES = {
    "take_msg": message("You take {thing}.", "What someone who picks it up is told."),
    "otake_msg": message("{name} takes {thing}.", "What the others in the room see as someone picks it up."),
    "take_failed_msg": message(
        "You can't take {thing}. It is locked.",
        "What someone is told when it is locked and they lack the key.",
    ),
    "drop_msg": message("You drop {thing}.", "What someone who puts it down is told."),
    "odrop_msg": message("{name} drops {thing}.", "What the others in the room see as someone puts it down."),
    "give_msg": message("You give {thing} to {person}.", "What someone who gives it away is told."),
    "ogive_msg": message(
        "{name} gives {thing} to {person}.", "What the others in the room see as someone gives it away."
    ),
    "receive_msg": message("{name} gives you {thing}.", "What the person it is given to is told."),
}

# Original four message properties, kept first to preserve property ordering in existing worlds.
FIRST_MESSAGES = ("take_msg", "otake_msg", "drop_msg", "odrop_msg")

LOCK_THING = command(
    '''
    def lock_thing(key: str):
        """Lock something of yours with a key.

        - Then only you, wizards and whoever has the key can take it.
        - A locked container opens only for them too.
        - The key is something you carry or that is here, me, or #12.
        - Separate several keys with commas. Any one of them works.
        - @unlock takes the lock off.
        """
        set_task_perms(player)  # restrict key edits to the object's owner or a wizard
        keys = _keys(player, key)
        try:
            this.key = keys
        except PermissionError:
            fail(make_text("You can't lock {thing}. It isn't yours.", thing=this))
        try:
            box = sys.container
        except AttributeError:  # containers package is not installed
            box = None
        opens = box is not None and valid(box) and isa(this, box)
        what = 'take it or open it' if opens else 'take it'
        player.tell(make_text('You lock {thing} with {keys}. Only you, wizards and whoever has the key can '
                              '{what}.', thing=this, keys=_key_names(keys), what=what))
    '''
    + KEYS,
    "@lock <this> with <key>",
)

# Hook called when a player issues an order to a thing, such as "Rex, sit" (see Orders in
# moot.world.commands). Receives the text after the comma and runs as the verb's owner with the
# player as caller. Plain things refuse all orders. Unlike event handlers (moot.world.events),
# obey is a direct hook like look_self.
OBEY = verb(
    '''
    def obey(text: str):
        """Act on an order that a player gives this thing, such as "Rex, sit".

        An order starts with the object's name followed by a comma, and text is everything after
        the comma (for "Rex, sit", text is "sit"). By default this refuses the order with a message
        using the object's display name (such as "Rex doesn't take orders.").

        Override obey() on your object to parse text with match_things(), which(), or the re_
        builtins. It runs with your permissions, with the ordering player as caller. See Orders in
        the programming guide.
        """
        fail(make_text("{Thing} doesn't take orders.", thing=this))
    '''
)

UNLOCK_THING = command(
    '''
    def unlock_thing():
        """Take the lock off something of yours.

        - Then anyone can take it and open it.
        """
        set_task_perms(player)  # restrict key edits to the object's owner or a wizard
        if this.key is None:
            fail(make_text('{Thing} is not locked.', thing=this))
        try:
            this.key = None
        except PermissionError:
            fail(make_text("You can't unlock {thing}. It isn't yours.", thing=this))
        player.tell(make_text('You unlock {thing}. Anyone can take it now.', thing=this))
    ''',
    "@unlock <this>",
)

# Taking, dropping, and giving. Each thing controls its own take, drop, and give behavior while in
# reach, guarded so they run only for the typing player (GUARD), and builders can override them.
# The actual commands live on the player prototype (TAKE_THINGS, DROP_THINGS, GIVE_THINGS), which
# accept a <things> list and dispatch to each thing in turn. For things that still use the generic
# implementations, the player commands call the shared helpers below directly to avoid extra call
# frames.

# Refusal helper for out-of-reach targets in take, drop, and give. If another player in the room
# is carrying the object (for example, matched via possessive "Bob's hat" in moot.world.commands),
# say who holds it; otherwise report it as not here.
AWAY = """
    def _away(player, thing):
        # Refuse an out-of-reach thing. If another player in the room carries it, say who has it
        # (such as "Bob has a red hat."). Otherwise report it as not here.
        holder = _location(thing)
        if holder is not None and holder != player and _location(holder) == player.location:
            kind = holder
            while kind is not None and kind != sys.player:
                kind = parent(kind)
            if kind is not None:
                fail(make_text('{Holder} has {thing}.', holder=holder, thing=thing))
        _not_here(thing)
"""

TAKING = """
    def _take(player, thing):
        # Generic thing take logic. If the object was inside or on a container or surface with a
        # remove_msg, use that holder's remove_msg and oremove_msg instead of take_msg/otake_msg.
        # Pass objects in fields so names stay marked in Text messages.
        if not in_reach(player, thing):
            _away(player, thing)
        if player == thing.location:
            fail(make_text('You already have {thing}.', thing=thing))
        where = thing.location
        fields = {'thing': thing, 'this': where if valid(where) else ''}
        if not thing.is_unlocked_for(player):
            refused = make_text("You can't take {thing}.", thing=thing)
            fail(_refusal(thing, 'take_failed_msg', fields, player, refused))
        move(thing, player)
        if valid(where) and where != player.location:
            said = where.message('remove_msg', fields, player)
            if said:
                _tell(player, said, where.message('oremove_msg', fields, player))
                return
        _say(player, thing, 'take_msg', 'otake_msg', fields)
"""

DROPPING = """
    def _drop(player, thing):
        # Generic thing drop logic. Uses Text messages so object names stay marked.
        if player != _location(thing):
            if not in_reach(player, thing):
                _away(player, thing)
            fail(make_text("You don't have {thing}.", thing=thing))
        here = player.location
        if here is None:
            fail('There is nowhere to drop it.')
        move(thing, here)
        _say(player, thing, 'drop_msg', 'odrop_msg', {'thing': thing, 'this': here})
"""

GIVING = """
    def _give(player, thing, person):
        # The generic thing's give. move() runs the recipient's before_move(), so the recipient
        # decides whether to accept it: players accept anything, open containers accept items put
        # inside them, and plain things refuse. Uses Text messages so object names stay marked.
        if player != _location(thing):
            if not in_reach(player, thing):
                _away(player, thing)
            fail(make_text("You don't have {thing}.", thing=thing))
        if person == player:
            fail(make_text('You already have {thing}.', thing=thing))
        if not in_reach(player, person):
            _not_here(person)
        if person == thing:
            fail(make_text("You can't give {thing} to itself.", thing=thing))
        try:
            move(thing, person)
        except ValueError:  # person is inside thing (containment cycle)
            fail(make_text("You can't give {thing} to something it holds.", thing=thing))
        here = player.location
        fields = {'thing': thing, 'person': person, 'this': here if here is not None else ''}
        _say(player, thing, 'give_msg', 'ogive_msg', fields, person)
        if not isa(person, sys.player):
            # Non-player listeners (such as a donation box) expect plain strings, just like
            # announce() delivers. Flatten object fields to display names before formatting.
            fields = {key: name_of(v) if isinstance(v, Obj) else v for key, v in fields.items()}
        said = thing.message('receive_msg', fields, player)
        if said:
            person.tell(said)
"""

TAKE = command(
    '''
    def take():
        """Pick up this thing (called by the player's take command for each target).

        If the thing is locked, the player must carry its key.
        """
        _take(player, this)
    '''
    + TAKING
    + SAY_MSG
    + REACH
    + AWAY,
)

DROP = command(
    '''
    def drop():
        """Put down this thing (called by the player's drop command for each target)."""
        _drop(player, this)
    '''
    + DROPPING
    + SAY_MSG
    + REACH
    + AWAY,
)

GIVE = command(
    '''
    def give(person):
        """Give this thing to person (called by the player's give command for each target).

        Players accept gifts by default. Most non-player things refuse gifts, while custom objects
        such as a donation box can accept them via before_move().
        """
        _give(player, this, person)
    '''
    + GIVING
    + SAY_MSG
    + REACH
    + AWAY,
)

# Player-level take, drop, and give commands installed on the player prototype. Each accepts a
# <things> list (see moot.world.commands) and processes each target in turn after checking reach
# and type:
# - If the thing uses the generic verb on sys.thing, run the shared helper directly to avoid an
#   extra call frame.
# - If the thing overrides the verb, verify reachability and call the override.
# - If the target has no such verb or is not a thing (such as a player, room, or exit), refuse it.
#
# Deduplicated refusals are printed after all successes, one per line, preserving each refuser's
# attribution tag (see moot.world.server). If nothing succeeded and there was only one refusal,
# re-raise it directly so single-object commands show the exact refusal (e.g. "You can't take
# Bob."). For "all" commands, pre-filter out ineligible targets (non-things, items already carried
# for take, and items not carried for drop/give). The loop is inlined rather than shared via LISTS
# to minimize call overhead per command.

TAKE_THINGS = command(
    '''
    def take(things: list[Obj]):
        """Pick up something here, or several things.

        - Name several with and, such as take rock and lamp.
        - take all takes everything here you can, and take all but rock leaves the rock.
        - take all from box takes what is in a box that is open.
        - If a thing is locked, you need its key.
        """
        kind = sys.thing
        words = argstr.split()
        if words and words[0].lower() == 'all':  # "all" targets every thing here not yet carried
            things = [t for t in things if isa(t, kind) and _location(t) != player]
            if not things:
                fail('There is nothing to take.')
        done, refused = False, []
        for thing in things:
            try:
                try:
                    definer = verb_info(thing, 'take')['definer']
                except AttributeError:  # target has no take verb
                    definer = None
                if definer == kind:
                    _take(player, thing)
                else:
                    if not in_reach(player, thing):
                        _away(player, thing)
                    if definer is None or not isa(thing, kind):
                        fail(make_text("You can't take {thing}.", thing=thing))
                    thing.take()
                done = True
            except Failure as e:
                if str(e) not in refused:
                    refused.append(str(e))
        if not done and len(refused) == 1:
            fail(refused[0])  # re-raise directly to preserve original attribution
        for line in refused:
            # Print each refusal on its own line so it keeps the refuser's attribution tag.
            player.tell(one_line(line))
        if not done:
            fail('')  # nothing succeeded, so end the task quietly
    '''
    + TAKING
    + SAY_MSG
    + REACH
    + AWAY,
    "take <things>",
    "get <things>",
)

DROP_THINGS = command(
    '''
    def drop(things: list[Obj]):
        """Put down something you carry, or several things.

        - Name several with and, such as drop rock and lamp.
        - drop all puts down everything you carry.
        """
        kind = sys.thing
        words = argstr.split()
        if words and words[0].lower() == 'all':  # "all" targets every carried thing
            things = [t for t in things if isa(t, kind) and _location(t) == player]
            if not things:
                fail('You have nothing to drop.')
        done, refused = False, []
        for thing in things:
            try:
                try:
                    definer = verb_info(thing, 'drop')['definer']
                except AttributeError:  # target has no drop verb
                    definer = None
                if definer == kind:
                    _drop(player, thing)
                else:
                    if not in_reach(player, thing):
                        _away(player, thing)
                    if definer is None or not isa(thing, kind):
                        fail(make_text("You don't have {thing}.", thing=thing))
                    thing.drop()
                done = True
            except Failure as e:
                if str(e) not in refused:
                    refused.append(str(e))
        if not done and len(refused) == 1:
            fail(refused[0])  # re-raise directly to preserve original attribution
        for line in refused:
            # Print each refusal on its own line so it keeps the refuser's attribution tag.
            player.tell(one_line(line))
        if not done:
            fail('')  # nothing succeeded, so end the task quietly
    '''
    + DROPPING
    + SAY_MSG
    + REACH
    + AWAY,
    "drop <things>",
)

GIVE_THINGS = command(
    '''
    def give(things: list[Obj], person):
        """Give someone here something you carry, or several things.

        - Name several with and, such as give rock and lamp to Bob.
        - give all to Bob gives everything you carry.
        - A player takes what you give them.
        - A player who isn't connected finds it when they come back.
        - Most things refuse a gift, but a donation box takes it.
        """
        kind = sys.thing
        words = argstr.split()
        if words and words[0].lower() == 'all':  # "all" targets every carried thing
            things = [t for t in things if isa(t, kind) and _location(t) == player and t != person]
            if not things:
                fail('You have nothing to give.')
        done, refused = 0, []
        for thing in things:
            try:
                try:
                    definer = verb_info(thing, 'give')['definer']
                except AttributeError:  # target has no give verb
                    definer = None
                if definer == kind:
                    _give(player, thing, person)
                else:
                    if not in_reach(player, thing):
                        _away(player, thing)
                    if definer is None or not isa(thing, kind):
                        fail(make_text("You don't have {thing}.", thing=thing))
                    thing.give(person)
                done += 1
            except Failure as e:
                if str(e) not in refused:
                    refused.append(str(e))
        if not done and len(refused) == 1:
            fail(refused[0])  # re-raise directly to preserve original attribution
        for line in refused:
            # Print each refusal on its own line so it keeps the refuser's attribution tag.
            player.tell(one_line(line))
        if not done:
            fail('')  # nothing succeeded, so end the task quietly
        if isa(person, sys.player) and not connected(person):
            # Offline players don't receive tell() output (including receive_msg), so let the giver
            # know the items will be waiting when they return.
            it = 'it' if done == 1 else 'them'
            # Pass person as who to fill() so pronouns match them and their name stays marked.
            player.tell(fill('{person} is not connected. {They} will find ' + it + ' on {their} return.',
                             {'person': person}, person))
    '''
    + GIVING
    + SAY_MSG
    + REACH
    + AWAY,
    "give <things> to <person>",
)

THING = Prototype(
    "thing",
    "generic thing",
    "You see nothing special.",
    props={
        **{name: rc(THING_MESSAGES[name]["default"]) for name in FIRST_MESSAGES},
        # Remaining message properties added in later core versions, kept in upgrade order.
        **{name: rc(d["default"]) for name, d in THING_MESSAGES.items() if name not in FIRST_MESSAGES},
        # Lock key set by the owner: an Obj, a list of Objs, or None when unlocked (see moot.core.root).
        "key": rc(None),
        # Whether any player can attach this object with @add-feature.
        "feature": rc(False),
        # Whether commands can match objects inside or on this thing (e.g. "note on table";
        # see moot.world.commands).
        "shows_contents": rc(False),
        # Whether room looks list this thing. Only the room owner's or a wizard's objects can be hidden.
        "obvious": rc(True),
    },
    verbs=(TAKE, DROP, GIVE, LOCK_THING, UNLOCK_THING, OBEY),
    declarations={
        "name": declare("str", "What everyone calls it, such as a brass lamp."),
        "description": declare("text", "What someone sees when they look at it."),
        "aliases": declare("list", "Other words for it, such as lamp for a brass lamp.", default=[]),
        **THING_MESSAGES,
        "feature": declare(
            "bool", "Whether anyone can @add-feature it to use its commands anywhere.", default=False
        ),
        "shows_contents": declare(
            "bool", "Whether people can name what is on it or in it, such as note on table.", default=False
        ),
        "obvious": declare("bool", "Whether a look around lists it.", default=True),
    },
    gallery=True,
)
