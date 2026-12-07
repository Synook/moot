"""Bundled `notes` package: `sys.note` and `sys.sign` prototypes.

Provides readable text objects:
- `sys.note`: anyone can read with `read <this>` or append lines with `write <text> on <this>`.
- `sys.sign`: readable via `look` and `read <this>`, editable only by its owner.
"""

from moot.core.prototype import Package, Prototype, command, declare, rc, verb

VERSION = 6  # Increment whenever this package changes.

READ = verb(
    '''
    def read():
        """Read what is written on this."""
        # Send the header and body in a single tell() call so they arrive as one block and a line
        # in the note can't spoof standalone output. Concatenate the body with + instead of a
        # make_text() field so line breaks are preserved while keeping the note name marked.
        if not this.text:
            player.tell(make_text('There is nothing written on {note}.', note=this))
            return
        player.tell(make_text('{Note} reads:', note=this) + '\\n' + str(this.text))
    ''',
    "read <this>",
)

# Rest slots (<text...>) must appear at the end of a pattern, so <text> is a plain str slot
# matching everything before the last "on" that still resolves to this note.
WRITE = command(
    '''
    def write(text: str):
        """Add a line to what is written on this note.

        - The text is everything before the last on.
        """
        this.text = text if not this.text else this.text + '\\n' + text
        player.tell(make_text('You write on {note}.', note=this))
    ''',
    "write <text> on <this>",
)

NOTE_LOOK_SELF = verb(
    '''
    def look_self():
        """Show this note's description, then mention if anything is written on it."""
        inherited()
        if this.text:
            player.tell('Something is written on it.')
    '''
)

NOTE = Prototype(
    "note",
    "generic note",
    "A piece of paper.",
    parent="thing",
    props={"text": rc("")},
    verbs=(READ, WRITE, NOTE_LOOK_SELF),
    declarations={
        "text": declare("text", "What is written on it, which anyone can read and add to.", default=""),
    },
    gallery=True,
)

# Sign: readable by anyone, editable only by its owner.

SIGN_LOOK_SELF = verb(
    '''
    def look_self():
        """Show this sign's description followed by its text, if any."""
        inherited()
        if this.text:
            player.tell('It reads:\\n' + str(this.text))
    '''
)

SIGN = Prototype(
    "sign",
    "generic sign",
    "A sign with something written on it.",
    parent="thing",
    props={"text": rc("")},
    verbs=(READ, SIGN_LOOK_SELF),
    declarations={
        "text": declare(
            "text",
            "What the sign says when someone reads it or looks at it.",
            default="",
        ),
    },
    gallery=True,
)

KINDS = ("note", "sign")

# Package and verb fingerprints for the current baseline version.
VERSIONS: dict[int, str] = {
    6: "62c6bc95881cbb6a",
}
SHIPPED: dict[str, tuple[str, ...]] = {
    "note:read": ("6ffc664c84fca7c9",),
    "note:write": ("9a3f1d8da4e01d33",),
    "note:look_self": ("07b9922b03a6484b",),
    "sign:read": ("6ffc664c84fca7c9",),
    "sign:look_self": ("e6869ba0b55b9190",),
}

PACKAGE = Package(
    "notes",
    VERSION,
    "The generic note, which anyone can read and add to, and the generic sign, which only its owner changes.",
    (NOTE, SIGN),
    KINDS,
    VERSIONS,
    SHIPPED,
)
