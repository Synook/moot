"""Private player-to-player messaging engine backed directly by SQLite (`Store`).

Messages live outside the object database so no verb (including wizard verbs) can
read or spoof them. Enforces rate limits, inbox caps (evicting oldest read
messages first), gag filtering, and per-inbox sequential numbering.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from moot.runtime.prelude import one_line, pronoun_words
from moot.world import editing, moderation, names, permissions
from moot.world.errors import InvalidObject, InvalidValue, PermissionDenied, QuotaExceeded

if TYPE_CHECKING:
    from moot.world.server import Server

INBOX_EVENT = "inbox"  # WebSocket event type carrying a player's unread message count
HOUR = 3600.0  # rate-limit window in seconds
READ_MOST = 20  # max messages displayed by @read at once
READ_CHARACTERS = 12000  # character budget for @read output (fits inside tell's 16,000 limit)
LISTED_MOST = 20  # max conversations listed by @inbox
LATEST_MOST = 80  # max preview characters for each conversation's latest message
PAGE_MOST = 100  # max messages returned per API page
ACTIONS = ("page", "list", "read", "delete", "report")  # supported manage_inbox() actions
INBOX_SINCE = 27  # minimum core version whose players have built-in inbox commands
# Server-intercepted commands handled before verb dispatch, with patterns in priority order.
# Slot types match the core verbs' parameter annotations.
SEND, REPLY = "@send", "@reply"
OWN: dict[str, tuple[str, ...]] = {
    SEND: ("@send <person> <text...>", "@send <person>"),
    REPLY: ("@reply <text...>", "@reply"),
}
OWN_TYPES = {"person": "Player", "text": "str"}
# Card kinds emitted as structured server-only text events.
INBOX_CARD, LETTERS_CARD, COMPOSE_CARD = "inbox", "letters", "compose"
CARDS = (INBOX_CARD, LETTERS_CARD, COMPOSE_CARD)
ME, THEM = "me", "them"  # sender labels used in message cards


# -- helpers and rules -----------------------------------------------------------------------------------


def check_words(value: Any, most: int) -> str:
    """Normalize and validate message body text (1..``most`` chars, single-line sanitized per line)."""
    if not isinstance(value, str):
        raise InvalidValue("A message is text.")
    words = "\n".join(one_line(line) for line in value.splitlines()).strip()
    if not words:
        raise InvalidValue("Write something to send.")
    if len(words) > most:
        raise InvalidValue(f"A message is {most:,} characters at most, not {len(words):,}.")
    return words


def is_player(db: Any, oid: Any) -> bool:
    """Return whether ``oid`` is a player (see ``moot.world.names.is_player``)."""
    return names.is_player(db, oid)


def party(db: Any, oid: int) -> dict:
    """Format the other party of a conversation as ``{"id", "name", "player"}``."""
    return {"id": oid, "name": db.name(oid), "player": is_player(db, oid)}


def view(player: int, message: dict) -> dict:
    """Format a stored inbox message for the API as ``{"number", "mine", "sent_at", "text", "new"}``.

    ``new`` is only ``True`` for unread received messages; read receipts for sent messages are omitted.
    """
    mine = message["sender"] == player
    return {
        "number": message["number"],
        "mine": mine,
        "sent_at": message["sent_at"],
        "text": message["text"],
        "new": not mine and message["read_at"] is None,
    }


def _store(server: Server) -> Any:
    if server.store is None:
        raise PermissionDenied("This world keeps no messages.")
    return server.store


def _ago(seconds: float) -> str:
    """Format an elapsed duration in seconds as relative time (e.g. ``3 days ago`` or ``just now``)."""
    s = max(0, int(seconds))
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= size:
            n = s // size
            return f"{n} {unit}{'' if n == 1 else 's'} ago"
    return "just now"


def _wait(seconds: float) -> str:
    """Format a cooldown wait time rounded up to whole minutes or seconds."""
    if seconds > 60:
        n = math.ceil(seconds / 60)
        return f"{n} minute{'' if n == 1 else 's'}"
    n = max(1, math.ceil(seconds))
    return f"{n} second{'' if n == 1 else 's'}"


def _make_room(store: Any, player: int, most: int) -> bool:
    """Ensure ``player``'s inbox has fewer than ``most`` messages by evicting the oldest read one if full."""
    if store.inbox_size(player) < most:
        return True
    oldest = store.oldest_read(player)
    if oldest is None:
        return False
    store.take_out(player, [oldest])
    return True


def gagged(db: Any, recipient: int, sender: int) -> bool:
    """Return whether ``recipient`` has gagged ``sender`` (ignored when ``sender`` holds ``admin``)."""
    held = db.get_value(recipient, "gagged") if db.valid(recipient) else None
    held = held if isinstance(held, list) else []
    return {"__obj__": sender} in held and not permissions.has_grant(db, sender, permissions.ADMIN)


def send(server: Server, sender: int, recipient: Any, words: Any) -> dict:
    """Send a private message from ``sender`` to ``recipient`` and return the sender's inbox record.

    Enforces rate limits and inbox caps atomically. Delivers live notification if ``recipient``
    is online and has not gagged ``sender``; gagged sends succeed silently for the sender.
    """
    db, store, sizes = server.db, _store(server), server.sizes
    if not is_player(db, sender):
        raise PermissionDenied(f"#{sender} is not a player, so it can't send a message.")
    if not is_player(db, recipient):
        raise InvalidObject(f"#{recipient} is not a player.")
    if recipient == sender:
        raise InvalidValue("You can't send yourself a message.")
    words = check_words(words, sizes.max_message)
    now = store.clock()
    sent = store.sends_since(sender, now - HOUR)
    if len(sent) >= sizes.messages_per_hour:
        wait = _wait(sent[len(sent) - sizes.messages_per_hour] + HOUR - now)
        raise QuotaExceeded(f"You can send {sizes.messages_per_hour} messages an hour. Try again in {wait}.")
    full = store.inbox_size(recipient) >= sizes.max_inbox and store.oldest_read(recipient) is None
    if full:  # check capacity even when gagged so gags remain invisible to the sender
        raise QuotaExceeded(f"{db.name(recipient)}'s inbox is full of new messages. Try again later.")
    with store.transaction():  # evict and insert atomically
        if not _make_room(store, sender, sizes.max_inbox):
            raise QuotaExceeded("Your inbox is full of new messages. Read or delete some first.")
        delivered = not gagged(db, recipient, sender)  # evaluate gag only after visible checks succeed
        if delivered:
            _make_room(store, recipient, sizes.max_inbox)
        message = store.add_message(sender, recipient, words, now, delivered=delivered)
    if delivered and server.present(recipient):
        server.tell_parts(recipient, [sender, " sends you a message: ", one_line(words)], via=sender)
        server.tell_unread(recipient)
    return message


def unread(server: Server, player: int) -> int:
    """Return the number of unread messages in ``player``'s inbox."""
    return 0 if server.store is None else server.store.unread(player)


def inbox(server: Server, player: int) -> dict:
    """Return ``player``'s unread count and conversations sorted newest-first for ``GET /api/inbox``."""
    db, store = server.db, _store(server)
    return {
        "unread": store.unread(player),
        "conversations": [
            {**held, "with": party(db, held["with"]), "latest": view(player, held["latest"])}
            for held in store.inbox(player)
        ],
    }


def conversation(server: Server, player: int, other: int, before: int | None = None, most: int = 50) -> dict:
    """Return a page of ``player``'s conversation with ``other`` (oldest-first) without marking them read.

    Returns ``{"with", "messages", "more"}``, fetching at most ``most`` messages (capped at ``PAGE_MOST``)
    numbered before ``before`` when given.
    """
    db, store = server.db, _store(server)
    most = max(1, min(most, PAGE_MOST))
    found = store.conversation(player, other, before=before, most=most + 1)
    more = len(found) > most
    held = found[1:] if more else found
    return {"with": party(db, other), "messages": [view(player, m) for m in held], "more": more}


def mark_read(server: Server, player: int, other: int, through: int | None = None) -> int:
    """Mark received messages from ``other`` as read (up to ``through`` if given) and return unread count.

    Pushes an updated unread count to ``player`` if any messages changed state.
    """
    store = _store(server)
    if store.mark_read(player, other, store.clock(), through=through):
        server.tell_unread(player)
    return store.unread(player)


def delete(server: Server, player: int, other: int, number: int | None = None) -> int:
    """Delete message ``number`` (or all messages with ``other`` when ``None``) from ``player``'s inbox.

    Returns the count deleted, or raises ``InvalidObject`` if ``number`` is not in that conversation.
    """
    store = _store(server)
    if number is not None:
        found = store.message(player, number)
        if found is None or other not in (found["sender"], found["recipient"]):
            raise InvalidObject(f"There is no message {number} in your inbox.")
        numbers = [number]
    else:
        numbers = [m["number"] for m in store.conversation(player, other, most=server.sizes.max_inbox)]
    new = store.unread(player)
    taken = store.take_out(player, numbers)
    if store.unread(player) != new:
        server.tell_unread(player)
    return taken


def report(server: Server, player: int, number: int, why: Any = None) -> dict:
    """File a moderation report with a snapshot of received message ``number`` from ``player``'s inbox."""
    db, store = server.db, _store(server)
    found = store.message(player, number)
    if found is None:
        raise InvalidObject(f"There is no message {number} in your inbox.")
    if found["sender"] == player:
        raise InvalidValue(f"Message {number} is yours. You can report a message someone sent you.")
    copy = {
        "sender": found["sender"],
        "name": db.name(found["sender"]),
        "sent_at": found["sent_at"],
        "text": found["text"],
    }
    record = moderation.report(server, player, "" if why is None else why, message=copy)
    server.reported(player, record)
    return record


def last_sender(server: Server, player: int) -> int:
    """Return the sender ID of ``player``'s most recent received message, or raise ``InvalidValue``."""
    db, found = server.db, _store(server).latest_received(player)
    if found is None:
        raise InvalidValue("No one has sent you a message yet.")
    if not is_player(db, found["sender"]):
        raise InvalidValue(f"{db.name(found['sender'])} is not a player now, so you can't reply.")
    return found["sender"]


def named(server: Server, player: int, words: str) -> int:
    """Resolve ``words`` to a conversation partner ID for ``player``, or raise ``InvalidValue``.

    Accepts ``#N`` (for any current player or existing conversation partner) or a full
    case-insensitive player name.
    """
    db, store = server.db, _store(server)
    words = " ".join(words.split())
    if words.startswith("#") and words[1:].isdigit():
        oid = int(words[1:])
        if is_player(db, oid) or store.conversation(player, oid, most=1):
            return oid
    key = words.lower()
    for oid in editing.players(db):
        name = db.get_value(oid, "name")
        if isinstance(name, str) and " ".join(name.split()).lower() == key:
            return oid
    raise InvalidValue(f"There is no player called {words}.")


# -- server-intercepted @send and @reply -----------------------------------------------------------------


def served(db: Any) -> bool:
    """Return whether the world's core version supports built-in inbox commands (>= ``INBOX_SINCE``).

    Reads ``meta["core_version"]`` (which verbs cannot modify) so pre-inbox worlds keep
    routing ``@send`` and ``@reply`` to verbs until upgraded.
    """
    recorded = db.meta.get("core_version")
    if not isinstance(recorded, dict):
        return False
    line, version = recorded.get("line"), recorded.get("version")
    return isinstance(line, int) and isinstance(version, int) and (line, version) >= (1, INBOX_SINCE)


def own(server: Server, player: int, word: str, slots: dict) -> None:
    """Handle server-intercepted ``@send`` and ``@reply`` commands using parsed ``slots``.

    Sends the message when ``text`` is provided, or emits a compose card otherwise.
    """
    who = slots["person"]["__obj__"] if word == SEND else last_sender(server, player)
    words = slots.get("text")
    if words is None:
        compose(server, player, who, word)
    else:
        send_and_tell(server, player, who, words)


def compose(server: Server, player: int, who: int, word: str) -> None:
    """Send a compose card prompting ``player`` to write a message to ``who``.

    Refuses self-messages and worlds without persistent message storage.
    """
    _store(server)
    if who == player:
        raise InvalidValue("You can't send yourself a message.")
    if word == SEND:
        parts = ["Type your message after the name: @send ", who, " <text...>"]
    else:
        parts = ["Your reply goes to ", who, ". Type @reply and your message."]
    server.tell_parts(player, parts, kind=COMPOSE_CARD, card={"to": server.card_part(who)})


def send_and_tell(server: Server, sender: int, recipient: Any, words: Any) -> dict:
    """Send a message from ``sender`` to ``recipient`` and emit confirmation lines to ``sender``.

    Runs inside ``server.own_run()`` so output groups cleanly and recipient notifications
    carry ``via``. Tells ``sender`` if ``recipient`` is offline (regardless of gag status).
    """
    with server.own_run():
        sent = send(server, sender, recipient, words)
        server.tell_parts(sender, ["You send ", recipient, " a message: ", one_line(sent["text"])])
        if not server.present(recipient):
            waits = f" is not connected. Your message waits in {_their(server.db, recipient)} inbox."
            server.tell_parts(sender, [recipient, waits])
    return sent


def _their(db: Any, who: int) -> str:
    """Return ``who``'s possessive pronoun from ``who.pronouns``, defaulting to ``'their'``."""
    words = pronoun_words(db.get_value(who, "pronouns"))
    return words[2] if words is not None else "their"


# -- core inbox commands ---------------------------------------------------------------------------------


def command(server: Server, player: int, action: Any, who: int | None, words: Any, number: Any) -> int | None:
    """Dispatch a ``manage_inbox()`` action (in ``ACTIONS``) for ``player`` and emit output.

    Returns the created report ID for ``"report"``, or ``None`` for other actions.
    For ``"read"``, ``number`` acts as the ``before`` cursor.
    """
    if action not in ACTIONS:
        raise InvalidValue(f"manage_inbox() has no action {action!r}")
    if number is not None and (not isinstance(number, int) or isinstance(number, bool)):
        raise InvalidValue(f"manage_inbox({action!r}) takes the number of a message, or None")
    db, store = server.db, _store(server)
    if action == "page":
        if not isinstance(words, str):
            raise InvalidValue("manage_inbox('page') takes the words to send")
        if who is None:
            raise InvalidValue("manage_inbox('page') takes the player to send to")
        send(server, player, who, words)
        server.tell_parts(player, [who, f" is not connected. Your page waits in {_their(db, who)} messages."])
        return None
    if action == "list":
        _inbox_card(server, player)
        return None
    if action == "read":
        if isinstance(words, str) and words.strip():
            _letters(server, player, named(server, player, words), number)
        else:
            _new_letters(server, player)
        return None
    if action == "delete":
        if number is not None:
            found = store.message(player, number)
            if found is None:
                raise InvalidObject(f"There is no message {number} in your inbox.")
            other = found["recipient"] if found["sender"] == player else found["sender"]
            delete(server, player, other, number)
            server.tell_parts(player, [f"You delete message {number}."])
            return None
        other = named(server, player, words if isinstance(words, str) else "")
        taken = delete(server, player, other)
        if not taken:
            raise InvalidValue(f"You have no messages with {db.name(other)}.")
        plural = "message" if taken == 1 else "messages"
        server.tell_parts(player, [f"You delete your {taken} {plural} with ", other, "."])
        return None
    if number is None:
        raise InvalidValue("manage_inbox('report') takes the number of a message")
    return report(server, player, number, words)["id"]


# -- message cards ---------------------------------------------------------------------------------------


def _inbox_card(server: Server, player: int) -> None:
    """Emit the ``@inbox`` conversation list card (up to ``LISTED_MOST`` conversations, newest-first)."""
    store = _store(server)
    held = store.inbox(player)
    if not held:
        server.tell_parts(player, ["Your inbox is empty."])
        return
    now = store.clock()
    parts: list = ["Your conversations, the newest first:"]
    rows = []
    for each in held[:LISTED_MOST]:
        other, latest, unread = each["with"], each["latest"], int(each["unread"] or 0)
        count = f"{each['count']} message" + ("" if each["count"] == 1 else "s")
        new = f", {unread} new." if unread else "."
        words = one_line(latest["text"])
        if len(words) > LATEST_MOST:
            words = words[: LATEST_MOST - 3] + "..."
        mine = latest["sender"] == player
        who = "You" if mine else other
        parts += ["\n", other, f", {count}{new}\n  ", who, f", {_ago(now - latest['sent_at'])}: " + words]
        said = {"from": ME if mine else THEM, "sent_at": latest["sent_at"], "text": words}
        rows.append({"with": server.card_part(other), "unread": unread, "latest": said})
    if len(held) > LISTED_MOST:
        parts.append(f"\nAnd {len(held) - LISTED_MOST} more.")
    parts.append("\nType @read and a name to read a conversation.")
    server.tell_parts(player, parts, kind=INBOX_CARD, card={"conversations": rows})


def _letters(server: Server, player: int, other: int, before: int | None) -> None:
    """Emit a conversation card for ``@read <person>`` and mark displayed unread messages as read.

    Starts from the oldest unread message (or shows the newest messages if all are read, or
    messages before ``before`` if specified), capped at ``READ_MOST`` and ``READ_CHARACTERS``.
    """
    db, store = server.db, _store(server)
    if before is not None:
        shown = _fitted(store.conversation(player, other, before=before, most=READ_MOST), newest=True)
        if not shown:
            raise InvalidValue(f"You have no messages with {db.name(other)} before message {before}.")
    else:
        first = store.oldest_new(player, other)
        start = None if first is None else first["number"] - 1
        held = store.conversation(player, other, after=start, most=READ_MOST)
        shown = _fitted(held, newest=first is None)
        if not shown:
            raise InvalidValue(f"You have no messages with {db.name(other)}.")
    first_number, last_number = shown[0]["number"], shown[-1]["number"]
    earlier = bool(store.conversation(player, other, before=first_number, most=1))
    later = 0 if before is not None else len(_after(server, player, other, last_number))
    now = store.clock()
    typed = db.name(other) if is_player(db, other) else f"#{other}"
    parts: list = ["Your messages with ", other, ":"]
    letters = []
    for message in shown:
        letter = _letter(player, message)
        who = "You" if letter["from"] == ME else other
        when = _ago(now - message["sent_at"])
        parts += [f"\n{message['number']}. ", who, f", {when}: " + one_line(message["text"])]
        letters.append(letter)
    if later:
        more = "There is 1 more." if later == 1 else f"There are {later} more."
        parts.append(f"\n{more} Type @read {typed} again.")
    if earlier:
        parts.append(f"\nType @read {typed} before {first_number} for earlier messages.")
    card = {"with": server.card_part(other), "messages": letters, "earlier": earlier}
    server.tell_parts(player, parts, kind=LETTERS_CARD, card=card)
    _mark(server, player, {other: [m["number"] for m in letters if m["new"]]})


def _after(server: Server, player: int, other: int, number: int) -> list[dict]:
    """Return ``player``'s messages with ``other`` numbered after ``number``, oldest-first."""
    return _store(server).conversation(player, other, after=number, most=server.sizes.max_inbox)


def _new_letters(server: Server, player: int) -> None:
    """Emit a card of ``player``'s unread messages across all senders (oldest-first) and mark them read.

    Capped at ``READ_MOST`` messages and ``READ_CHARACTERS`` characters.
    """
    store = _store(server)
    held = store.inbox(player)
    if not held:
        server.tell_parts(player, ["Your inbox is empty."])
        return
    new: list[dict] = []
    for each in held:
        first = store.oldest_new(player, each["with"]) if each["unread"] else None
        if first is not None:
            found = _after(server, player, each["with"], first["number"] - 1)
            new += [m for m in found if m["sender"] != player and m["read_at"] is None]
    if not new:
        server.tell_parts(player, ["You have no new messages. Type @inbox to list your conversations."])
        return
    new.sort(key=lambda m: m["number"])
    shown = _fitted(new[:READ_MOST], newest=False)
    now = store.clock()
    parts: list = ["Your new messages:"]
    letters, numbers = [], {}
    for message in shown:
        other, when = message["sender"], _ago(now - message["sent_at"])
        parts += [f"\n{message['number']}. ", other, f", {when}: " + one_line(message["text"])]
        letters.append({**_letter(player, message), "other": server.card_part(other)})
        numbers.setdefault(other, []).append(message["number"])
    rest = len(new) - len(shown)
    if rest:
        more = "There is 1 more." if rest == 1 else f"There are {rest} more."
        parts.append(f"\n{more} Type @read again.")
    card = {"with": None, "messages": letters, "earlier": False}
    server.tell_parts(player, parts, kind=LETTERS_CARD, card=card)
    _mark(server, player, numbers)


def _letter(player: int, message: dict) -> dict:
    """Format an inbox message as a letters-card entry preserving line breaks and unread status."""
    mine = message["sender"] == player
    return {
        "number": message["number"],
        "from": ME if mine else THEM,
        "sent_at": message["sent_at"],
        "text": message["text"],
        "new": not mine and message["read_at"] is None,
    }


def _fitted(found: list[dict], *, newest: bool) -> list[dict]:
    """Trim oldest-first message list ``found`` to fit within ``READ_CHARACTERS`` (keeping at least one).

    Keeps the newest messages when ``newest=True``, or the oldest otherwise.
    """
    ordered = found[::-1] if newest else found
    kept: list[dict] = []
    length = 0
    for message in ordered:
        if kept and length + len(message["text"]) > READ_CHARACTERS:
            break
        kept.append(message)
        length += len(message["text"])
    return kept[::-1] if newest else kept


def _mark(server: Server, player: int, shown: dict[int, list[int]]) -> None:
    """Mark shown message ranges per sender as read and push an updated unread count if changed."""
    store, marked = _store(server), 0
    at = store.clock()
    for other, numbers in shown.items():
        if numbers:
            marked += store.mark_read(player, other, at, since=min(numbers), through=max(numbers))
    if marked:
        server.tell_unread(player)
