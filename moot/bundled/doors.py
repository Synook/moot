"""Bundled `doors` package: `sys.locked_door` prototype.

Extends `sys.exit` with a key/open/locked state checked in `before_move` so
locked doors refuse passage while remaining visible in room exits.
"""

from moot.core.prototype import REACH, Package, Prototype, command, declare, rc, verb

VERSION = 9  # Increment whenever this package changes.

# Property-driven locked door controlled by locked, key, and locked_msg.

DOOR_BEFORE_MOVE = verb(
    '''
    def before_move(event):
        """Block passage through this locked door unless the mover owns it or carries its key.

        The source room's before_move calls this hook when someone exits through the door. If an
        object tries to move into the door itself, inherited() rejects it because exits cannot hold
        objects.
        """
        if this == event.destination:
            inherited(event)
        who = event.subject
        if event.actor != this or who == this or not this.locked:
            return
        if who == owner(this) or _carries(who, this.key):
            return
        fail(this.message('locked_msg', {'direction': this.direction, 'exit': this}, who))

    def _carries(who, thing):
        # Return True if who carries thing directly or inside a held container (up to 20 levels deep).
        if not valid(thing):
            return False
        where = thing.location
        for _ in range(20):
            if where == who:
                return True
            if not valid(where):
                return False
            where = where.location
        return False
    '''
)

UNLOCK = command(
    '''
    def unlock(thing):
        """Unlock this door with its key.

        - You must hold the key.
        """
        if not this.locked:
            fail(make_text('{Door} is not locked.', door=this))
        if _location(thing) != player:
            fail(make_text('You are not holding {thing}.', thing=thing))
        if thing != this.key:
            fail(make_text('{Thing} does not fit {door}.', thing=thing, door=this))
        this.locked = False
        player.tell(make_text('You unlock {door}.', door=this))
        player.location.announce(make_text('{name} unlocks {door}.', door=this), player)
    '''
    + REACH,
    "unlock <this> with <thing>",
)

LOCK = command(
    '''
    def lock():
        """Lock this door.

        - Anyone can lock it, but only its key unlocks it.
        - Its owner and whoever has the key can still go through.
        """
        if this.locked:
            fail(make_text('{Door} is already locked.', door=this))
        this.locked = True
        player.tell(make_text('You lock {door}.', door=this))
        player.location.announce(make_text('{name} locks {door}.', door=this), player)
    ''',
    "lock <this>",
)

LOCKED_DOOR = Prototype(
    "locked_door",
    "generic locked door",
    "A door with a lock.",
    parent="exit",
    props={
        "locked": rc(True),
        "key": rc(None),
        "locked_msg": rc("The way {direction} is locked."),
    },
    verbs=(DOOR_BEFORE_MOVE, UNLOCK, LOCK),
    declarations={
        "locked": declare(
            "bool",
            "Whether only you and whoever has its key can go through.",
            default=True,
        ),
        "key": declare(
            "obj",
            "The thing that unlocks it.",
            default=None,
        ),
        "locked_msg": declare(
            "str",
            "What someone who can't go through is told.",
            default="The way {direction} is locked.",
        ),
    },
    gallery=True,
)

KINDS = ()

# Package and verb fingerprints for the current baseline version.
VERSIONS: dict[int, str] = {
    9: "e69e8c720b4aaa9d",
}
SHIPPED: dict[str, tuple[str, ...]] = {
    "locked_door:before_move": ("0ddebcc69f418a33",),
    "locked_door:unlock": ("c8f2dee38ee78bac",),
    "locked_door:lock": ("424d78912cdb97e4",),
}

PACKAGE = Package(
    "doors",
    VERSION,
    "The generic locked door, an exit that only its owner and whoever has its key can go through.",
    (LOCKED_DOOR,),
    KINDS,
    VERSIONS,
    SHIPPED,
)
