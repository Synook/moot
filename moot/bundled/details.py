"""Bundled `details` package: `sys.detailed_room` prototype.

Extends `sys.room` with a `details` dict mapping noun/alias keys to descriptions
inspectable via `look <detail>` without creating separate world objects.
"""

from moot.core.prototype import Package, Prototype, declare, rc, verb

VERSION = 7  # Increment whenever this package changes.

DETAILED_LOOK = verb(
    '''
    def look(thing: Obj | str | None = None):
        """Look around, or at something.

        - The thing can be here, in your hands, or anywhere by its number, such as #12.
        - Out of reach, you see only its name and description.
        - This room shows more of what you name, such as a window.
        """
        # If the player gave no target or named a real object, delegate to the generic room's look.
        # Unmatched text arrives as a str, so look it up in this.details (case-insensitively, with
        # or without a leading article: a, an, or the).
        if not isinstance(thing, str):
            return inherited(thing)
        try:
            details = this.details
        except AttributeError:  # Handle rooms whose details property was removed.
            details = None
        key = ' '.join(thing.lower().split())
        parts = key.split()
        if isinstance(details, dict) and parts:
            said = _detail(details, key)
            if said is None and len(parts) > 1 and parts[0] in ('a', 'an', 'the'):
                said = _detail(details, ' '.join(parts[1:]))
            if isinstance(said, str) and said:
                player.tell(said)
                return
        # No detail matched either, so delegate to the generic room's look for the standard error.
        return inherited(thing)

    def _detail(details, key):
        # Look up key in details case-insensitively, normalizing whitespace.
        for name in list(details)[:200]:
            if isinstance(name, str) and ' '.join(name.lower().split()) == key:
                return details[name]
        return None
    ''',
    "l*ook",
    "l*ook [at|in|on] <thing>",
)

DETAILED_ROOM = Prototype(
    "detailed_room",
    "generic detailed room",
    "A room like any other, with details to look at.",  # Default description for new child rooms.
    parent="room",
    props={"details": rc({})},  # Maps detail names to descriptions shown by look.
    verbs=(DETAILED_LOOK,),
    declarations={
        "details": declare(
            "dict",
            "Words someone can look at here, such as window, each with what they see.",
            default={},
        ),
    },
    gallery=True,
)

KINDS = ()  # Room prototype: created via @dig or "@create from", not bare @create.

# Package and verb fingerprints for the current baseline version.
VERSIONS: dict[int, str] = {
    7: "0d3c63f3bf614059",
}
SHIPPED: dict[str, tuple[str, ...]] = {
    "detailed_room:look": ("99d560c928565a2b",),
}

PACKAGE = Package(
    "details",
    VERSION,
    "The generic detailed room, which shows more of what someone names from its details.",
    (DETAILED_ROOM,),
    KINDS,
    VERSIONS,
    SHIPPED,
)
