"""Bundled `containers` package: `sys.container` prototype.

Provides an openable/closable, optionally lockable container with `open`,
`close`, `put ... in ...`, `take ... from ...`, and `before_move` enforcement.
"""

from moot.core.prototype import (
    LISTS,
    REACH,
    SAY_MSG,
    Package,
    Prototype,
    command,
    declare,
    message,
    rc,
    verb,
)
from moot.core.things import AWAY

VERSION = 12  # Increment whenever this package changes.

# Explains what carrying a container's key allows. Like core locks, containers have no separate
# locked/unlocked state, because carrying the key is enough.
KEY_RULE = """
    def _key_rule(this):
        # Describe what carrying the key allows. Containers don't need unlocking because carrying
        # the key is enough to open or reach inside them.
        if this.opened is True:
            return 'Whoever carries its key can reach in.'
        return 'Whoever carries its key can open it.'
"""

# Shared check for unlock/lock with a named key: verifies the player holds it and it fits.
FITS = """
    def _fits(this, player, thing):
        # Fail unless the player carries thing (directly or in a held container, up to 20 levels)
        # and thing is one of this container's keys. Matches the locked door's unlock wording.
        where = thing
        for _ in range(20):
            if where is None or where == player or not valid(where):
                break
            where = _location(where)
        if where != player:
            fail(make_text('You are not holding {thing}.', thing=thing))
        key = this.key
        if thing not in (key if isinstance(key, list) else [key]):
            fail(make_text('{Thing} does not fit {this}.', thing=thing, this=this))
"""

PUT = command(
    '''
    def put(things: list[Obj]):
        """Put something in this container, or several things.

        - Name several with and, such as put rock and lamp in box.
        - put all in box puts in everything you carry but the box's key.
        - The container must be open.
        - If it is locked, you need its key.
        """
        if _all_said():  # "put all" includes everything the player carries except this container.
            things = [t for t in things if _location(t) == player and t != this]
            # Skip keys on "put all" so players don't lock the key inside by accident. A key named
            # explicitly still goes in.
            keys = _carried_keys(this, player)
            kept = [t for t in things if t in keys]
            things = [t for t in things if t not in keys]
            # Build messages with make_text() and object fields so names stay marked and resolve per
            # recipient.
            if kept and not things:
                if len(kept) == 1:
                    fail(make_text('You have nothing to put in {this} but its key. Name it to put it in.',
                                   this=this))
                fail(make_text('You have nothing to put in {this} but its keys. Name one to put it in.',
                               this=this))
            if not things:
                fail(make_text('You have nothing to put in {this}.', this=this))
        unlocked = None
        done, refused = False, []
        for thing in things:
            try:
                if thing == this:
                    fail(make_text("You can't put {this} inside itself.", this=this))
                if not in_reach(player, thing):
                    _away(player, thing)
                if not isa(thing, sys.thing):
                    fail(make_text("You can't put {thing} in anything.", thing=thing))
                fields = {'thing': thing, 'this': this}
                if unlocked is None:
                    unlocked = this.is_unlocked_for(player)
                if not unlocked:
                    locked = make_text('{this} is locked.', this=this)
                    fail(_refusal(this, 'open_failed_msg', fields, player, locked))
                try:
                    move(thing, this)  # before_move rejects moves while this container is closed.
                except ValueError:
                    fail(make_text("You can't put {thing} inside something it holds.", thing=thing))
                _say(player, this, 'put_msg', 'oput_msg', fields)
                done = True
            except Failure as e:
                refused.append(str(e))
        _report(player, done, refused)

    def _carried_keys(this, player):
        # Return top-level items the player carries that are keys to this container or contain one
        # (such as a key ring), walking up to 20 container levels.
        key = this.key
        found = []
        for one in (key if isinstance(key, list) else [key])[:20]:
            for _ in range(20):
                if not isinstance(one, Obj) or not valid(one):
                    break
                where = _location(one)
                if where == player:
                    found.append(one)
                    break
                one = where
        return found
    '''
    + SAY_MSG
    + LISTS
    + REACH
    + AWAY,
    "put <things> in|into|inside|on|onto <this>",
)

TAKE_FROM = command(
    '''
    def take_from(thing: str):
        """Take something out of this container.

        - The container must be open.
        - If it is locked, you need its key.
        - take all from box takes everything in it.
        """
        # While the box shows what it holds, "take coin from box" goes to the player's own take instead.
        # So this verb only runs when the box doesn't show what it holds. Then it says the box is locked
        # or closed, or takes the thing when the box is open and not locked against the player.
        fields = {'this': this}
        if not this.is_unlocked_for(player):
            fail(_refusal(this, 'open_failed_msg', fields, player, make_text('{this} is locked.', this=this)))
        if not this.opened:
            fail(make_text('{This} is closed.', this=this))
        if ' '.join(thing.split()).lower() == 'all':
            found = [t for t in this.contents if valid(t)]
            if not found:
                fail('There is nothing to take.')
        else:
            one = which(thing, this.contents)  # which() prompts the player if several match
            if one is None:  # Join the typed text with + so only {this} is marked.
                fail('There is no "' + thing + '" in ' + make_text('{this}.', this=this))
            found = [one]
        done, refused = False, []
        for item in found:
            try:
                fields['thing'] = item
                if not item.is_unlocked_for(player):
                    refusal = make_text("You can't take {thing}.", thing=item)
                    fail(_refusal(item, 'take_failed_msg', fields, player, refusal))
                move(item, player)
                _say(player, this, 'remove_msg', 'oremove_msg', fields)
                done = True
            except Failure as e:
                refused.append(str(e))
        _report(player, done, refused)
    '''
    + SAY_MSG
    + LISTS,
    "take <thing> from <this>",
    "get <thing> from <this>",
)

OPEN = command(
    '''
    def open():
        """Open this container.

        - If it is locked, you need its key.
        """
        fields = {'thing': this, 'this': this}
        # Check the lock first so someone without the key hears it is locked instead of already open.
        # look_self uses the same order.
        if not this.is_unlocked_for(player):
            fail(_refusal(this, 'open_failed_msg', fields, player, make_text('{this} is locked.', this=this)))
        if this.opened:
            fail(make_text('{This} is already open.', this=this))
        this.opened = True
        this.shows_contents = True  # Let anyone see and reference contents, with or without the key.
        _say(player, this, 'open_msg', 'oopen_msg', fields)
    '''
    + SAY_MSG,
    "open <this>",
)

CLOSE = command(
    '''
    def close():
        """Close this container.

        - Nothing goes in or comes out until you open it again.
        - If it is locked, you need its key.
        """
        fields = {'thing': this, 'this': this}
        # Require the key to close as well as open, so nobody without the key can shut a locked
        # container for good. Check the lock before checking opened, matching open().
        if not this.is_unlocked_for(player):
            fail(_refusal(this, 'open_failed_msg', fields, player, make_text('{this} is locked.', this=this)))
        if not this.opened:
            fail(make_text('{This} is already closed.', this=this))
        this.opened = False
        # Transparent containers (such as a glass case) still show their contents while closed.
        this.shows_contents = this.transparent is True
        _say(player, this, 'close_msg', 'oclose_msg', fields)
    '''
    + SAY_MSG,
    "close <this>",
)

# Containers use the core key lock, which has no locked/unlocked toggle because carrying the key is
# enough. These commands handle players typing "unlock" or "lock" (like on a door) and explain the rule.
UNLOCK = command(
    '''
    def unlock(thing=None):
        """Unlock this container with its key.

        - It needs no unlocking. Whoever carries its key can open it.
        - Its owner chooses its key with @lock.
        """
        # Containers have no lock state to toggle because carrying the key is enough. Report the
        # lock status and explain what the key allows.
        if this.key is None:
            fail(make_text('{This} is not locked.', this=this))
        if thing is not None:
            _fits(this, player, thing)
        if not this.is_unlocked_for(player):
            fields = {'thing': this, 'this': this}
            locked = make_text('{this} is locked.', this=this)
            refusal = _refusal(this, 'open_failed_msg', fields, player, locked)
            fail(refusal + ' ' + _key_rule(this))
        fail(make_text('{This} needs no unlocking. {rule}', this=this, rule=_key_rule(this)))
    '''
    + KEY_RULE
    + FITS
    + SAY_MSG
    + REACH,
    "unlock <this>",
    "unlock <this> with <thing>",
)

LOCK = command(
    '''
    def lock(thing=None):
        """Lock this container.

        - It is locked while it has a key. Whoever carries the key can open it.
        - Its owner chooses its key with @lock.
        """
        # Like unlock, this changes no state. Any container with a key is always locked to players
        # without that key, whether open or closed.
        if this.key is None:
            fail(make_text('{This} has no key. Its owner can give it one with @lock.', this=this))
        if thing is not None:
            _fits(this, player, thing)
        fail(make_text('{This} is already locked. {rule}', this=this, rule=_key_rule(this)))
    '''
    + KEY_RULE
    + FITS
    + REACH,
    "lock <this>",
    "lock <this> with <thing>",
)

CONTAINER_SET_UP = verb(
    '''
    def set_up():
        """Sync shows_contents with the container's opened and transparent properties.

        The create form calls this after setting initial properties, so a new container that starts
        open or transparent immediately reveals its contents. Only the owner or a wizard can call
        this verb.
        """
        who = caller_perms()
        if who != owner(this) and not is_wizard(who):
            raise PermissionError("You can't set up " + name_of(this) + ". It isn't yours.")
        this.shows_contents = this.opened is True or this.transparent is True
    '''
)

CONTAINER_LOOK_SELF = verb(
    '''
    def look_self():
        """Show this container's description, contents, and open or locked state.

        Calls inherited() for the name and description, then lists contents whenever shows_contents
        is true (even if locked).

        Next, reports the open or locked state. Players without the key are told it is locked (or
        closed and locked) along with the key rule, rather than being told it is open.
        """
        inherited()
        opened = this.opened is True
        shows = this.shows_contents is True
        if shows:
            # english_list() returns a Text for objects, so make_text() keeps each item name marked.
            held = [thing for thing in this.contents if isinstance(thing, Obj)]
            if held:
                player.tell(make_text('It contains {held}.', held=english_list(held)))
            else:
                player.tell('It is empty.')
        if not this.is_unlocked_for(player):
            said = 'It is locked. ' if opened else 'It is closed and locked. '
            player.tell(said + _key_rule(this))
        elif not opened:
            player.tell('It is closed.')
        elif not shows:  # Open, but shows_contents is disabled.
            player.tell('It is open.')
    '''
    + KEY_RULE
)

CONTAINER_BEFORE_MOVE = verb(
    '''
    def before_move(event):
        """Block moves into or out of this container when closed, locked, or moving a player in.

        Players can only be located in rooms, so this hook always rejects moves that would place a
        player inside a container. To build something players can enter (such as a boat or wardrobe),
        inherit from sys.room instead.

        If the container is locked against the actor, all moves in or out are refused regardless of
        how the move was initiated.
        """
        who = event.subject
        if this == event.destination and isa(who, sys.player):
            if who == player:
                fail(make_text("You can't get into {this}.", this=this))
            fail(make_text("You can't put {who} in {this}.", who=who, this=this))
        if this == who or (this != event.destination and this != event.source):
            return
        if this.key and not this.is_unlocked_for(player):  # Check lock before opened, like open().
            fields = {'this': this, 'thing': who}
            fail(_refusal(this, 'open_failed_msg', fields, player, make_text('{this} is locked.', this=this)))
        if not this.opened:
            fail(make_text('{This} is closed.', this=this))
    '''
    + SAY_MSG
)

CONTAINER_MESSAGES = {
    "open_msg": message("You open {this}.", "What someone who opens it is told."),
    "oopen_msg": message("{name} opens {this}.", "What the others in the room see as someone opens it."),
    "close_msg": message("You close {this}.", "What someone who closes it is told."),
    "oclose_msg": message("{name} closes {this}.", "What the others in the room see as someone closes it."),
    "put_msg": message("You put {thing} in {this}.", "What someone who puts a thing in it is told."),
    "oput_msg": message(
        "{name} puts {thing} in {this}.", "What the others in the room see as someone puts a thing in it."
    ),
    "remove_msg": message(
        "You take {thing} from {this}.", "What someone who takes a thing out of it is told."
    ),
    "oremove_msg": message(
        "{name} takes {thing} from {this}.", "What the others in the room see as someone takes a thing out."
    ),
    "open_failed_msg": message(
        "{This} is locked.", "What someone is told when it is locked and they lack the key."
    ),
}

CONTAINER = Prototype(
    "container",
    "generic container",
    "Something to keep things in.",
    parent="thing",
    props={
        "opened": rc(False),
        **{name: rc(d["default"]) for name, d in CONTAINER_MESSAGES.items()},
        # Added in v6 (appended after messages so upgrades preserve property order).
        # When true, close() keeps shows_contents enabled.
        "transparent": rc(False),
    },
    verbs=(
        PUT,
        TAKE_FROM,
        OPEN,
        CLOSE,
        CONTAINER_LOOK_SELF,
        CONTAINER_BEFORE_MOVE,
        CONTAINER_SET_UP,
        UNLOCK,  # Added in v6 (appended last for upgrade compatibility).
        LOCK,
    ),
    declarations={
        "opened": declare("bool", "Whether it is open, so that things can go in and out.", default=False),
        "transparent": declare(
            "bool",
            "Whether people can see what is in it while it is closed, such as a glass case.",
            default=False,
        ),
        "shows_contents": declare(
            "bool", "Whether people can name what is in it, such as coin in box.", default=False
        ),
        **CONTAINER_MESSAGES,
    },
    gallery=True,
)

KINDS = ("container",)

# Package and verb fingerprints for the current baseline version.
VERSIONS: dict[int, str] = {
    12: "f26e12cf0fbfe216",
}
SHIPPED: dict[str, tuple[str, ...]] = {
    "container:put": ("6ae88184253f745e",),
    "container:take_from": ("ebd55e5518db122e",),
    "container:open": ("f0bfba2a1a8ce402",),
    "container:close": ("9accf907f4a59858",),
    "container:look_self": ("20489178e1aee48f",),
    "container:before_move": ("216cac7d58113632",),
    "container:set_up": ("e283a68a737526f7",),
    "container:unlock": ("f61ed23890c3b523",),
    "container:lock": ("e5aa9eb0126d0ba8",),
}

PACKAGE = Package(
    "containers",
    VERSION,
    "The generic container, a thing that holds things while it is open, and never a player.",
    (CONTAINER,),
    KINDS,
    VERSIONS,
    SHIPPED,
)
