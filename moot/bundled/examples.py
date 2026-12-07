"""Bundled `examples` package: `sys.chatterbox`, `sys.donation_box`, and `sys.echoing_hall`.

Provides copyable builder patterns:
- `sys.chatterbox`: replies to keywords via `on_say` and greets arrivals via `on_move`.
- `sys.donation_box`: accepts given objects via a custom `before_move` hook.
- `sys.echoing_hall`: intercepts unmatched room input via a custom `huh` hook.
"""

from moot.core.prototype import ASKER, Package, Prototype, command, declare, message, rc, verb
from moot.core.system import SET_MESSAGE

VERSION = 7  # Increment whenever this package changes.

# -- Chatterbox: replies to keywords in speech and greets arriving players ----------------------

SPEAK = """
    def _speak(this, here, text, who):
        # Announce text to the room, filling {name} with who and truncating to 300 characters.
        # Flatten to one line so embedded newlines cannot spoof separate system output lines.
        # Keep text as a plain str so it can be sliced, then join it onto the marked Text prefix.
        text = one_line(fill(text, {}, who))
        if len(text) > 300:
            text = text[:297] + '...'
        here.announce(make_text('{Box} says, "', box=this) + text + '"')
"""

CHATTERBOX_ON_SAY = verb(
    '''
    def on_say(event):
        """Reply when someone in the room says or emotes a keyword from this.replies.

        Checks up to the first 50 entries in this.replies and speaks only the first match.
        """
        who = event.subject
        here = this.location
        replies = this.replies
        if who == this or here is None or not isinstance(replies, dict) or not valid(who):
            return
        if who.location != here:
            return
        said = _words(event.text)
        for keyword in list(replies)[:50]:
            words = _words(keyword)
            reply = replies[keyword]
            if words and isinstance(reply, str) and reply and _within(words, said):
                _speak(this, here, reply, who)
                return

    def _words(text):
        # Split text (up to 1,000 chars) into lowercase alphanumeric words.
        text = str(text)[:1000].lower()
        return ''.join([c if c.isalnum() else ' ' for c in text]).split()

    def _within(words, said):
        # Return True if words appear consecutively in said.
        for i in range(len(said) - len(words) + 1):
            if said[i:i + len(words)] == words:
                return True
        return False
    '''
    + SPEAK
)

CHATTERBOX_ON_MOVE = verb(
    '''
    def on_move(event):
        """Speak this.greeting when a player enters this chatterbox's room."""
        who = event.subject
        here = this.location
        greeting = this.greeting
        if not isinstance(greeting, str) or not greeting or who == this or here is None:
            return
        if event.destination == here and isa(who, sys.player):
            _speak(this, here, greeting, who)
    '''
    + SPEAK
)

CHATTERBOX = Prototype(
    "chatterbox",
    "generic chatterbox",
    "Something that talks back.",
    parent="thing",
    props={"replies": rc({}), "greeting": rc("")},
    verbs=(CHATTERBOX_ON_SAY, CHATTERBOX_ON_MOVE),
    declarations={
        "replies": declare(
            "dict",
            "The words it listens for in its room, each with the reply it says.",
            default={},
        ),
        "greeting": declare(
            "str",
            "What it says to each player who walks into its room.",
            default="",
        ),
    },
    gallery=True,
)

# -- Donation box: accepts items given to it instead of refusing them ---------------------------

DONATION_BEFORE_MOVE = verb(
    '''
    def before_move(event):
        """Accept objects moved into this box and thank the giver.

        Plain things reject incoming moves, so this hook overrides before_move to allow them (like
        LambdaCore's accept).

        A move calls before_move on the moved object (event.subject), its source (event.source), and
        its destination (event.destination). Always check which role this object is playing. When
        this box is the destination, returning normally allows the move and sends thanks_msg. Call
        fail() to reject an item, or inherited(event) for all other roles.
        """
        if this != event.destination or this == event.subject:
            inherited(event)
            return
        text = this.message('thanks_msg', {'thing': event.subject}, player)
        if text:
            player.tell(text)
    '''
)

DONATION_BOX = Prototype(
    "donation_box",
    "generic donation box",
    "A box with a slot in its lid. Give it something and it says thank you. What you give stays in it.",
    parent="thing",
    props={"thanks_msg": rc("Thank you for {thing}, {name}!")},
    verbs=(DONATION_BEFORE_MOVE,),
    declarations={
        "thanks_msg": message(
            "Thank you for {thing}, {name}!",
            "What it says to someone who gives it something.",
        ),
    },
    gallery=True,
)

# -- Echoing hall: echoes unmatched input back to the room --------------------------------------

ECHO_HUH = command(
    '''
    def huh(line):
        """Echo unmatched input back to everyone in the room (e.g., "The hall echoes: hello").

        A room's huh(line) hook receives any input that didn't match a command, including exit names.
        Call fail() to refuse input, just like in a normal command.

        Because huh intercepts exits too, this verb first handles exit traversal and "@<message>
        <thing> is <text...>" assignments (matching sys.room:huh and sys.huh). Only a wizard-owned
        verb can call way.use(player) directly, so a custom room's huh should call inherited(line)
        to handle exits instead.

        Any remaining input is announced to the room using echo_msg with {line} filled in.
        """
        way = this.find_exit(line)
        if way is not None:
            way.use(player)
            return
        text = line.strip()
        if text[:1] == '@' and _set_message(player, text, _asker(player)):
            return
        # Pass player as an object for {name} so message() returns a Text with the player marked.
        said = this.message('echo_msg', {'line': text, 'name': player}, player)
        if said:
            this.announce(said)
    '''
    + SET_MESSAGE
    + ASKER
)

ECHOING_HALL = Prototype(
    "echoing_hall",
    "generic echoing hall",
    "A hall of bare stone that echoes any line no command fits. Its exits still work.",
    parent="room",
    props={"echo_msg": rc("The hall echoes: {line}")},
    verbs=(ECHO_HUH,),
    declarations={
        "echo_msg": declare(
            "str",
            "What everyone here hears when a line fits no command.",
            default="The hall echoes: {line}",
        ),
    },
    gallery=True,
)

KINDS = ("chatterbox",)

# Package and verb fingerprints for the current baseline version.
VERSIONS: dict[int, str] = {
    7: "79ade2e2de34ba89",
}
SHIPPED: dict[str, tuple[str, ...]] = {
    "chatterbox:on_say": ("491dcdee6ef18859",),
    "chatterbox:on_move": ("30ce4e2f9ed9bc07",),
    "donation_box:before_move": ("f2cac5ed15e96360",),
    "echoing_hall:huh": ("132465afa09b7226",),
}

PACKAGE = Package(
    "examples",
    VERSION,
    "Patterns to copy: a chatterbox that answers, a donation box that takes gifts, and a hall that echoes.",
    (CHATTERBOX, DONATION_BOX, ECHOING_HALL),
    KINDS,
    VERSIONS,
    SHIPPED,
)
