"""Shared helpers and fixtures for core-world tests."""

from __future__ import annotations

from unittest.mock import ANY

from game import Game

SYS, ROOT, WIZARD = 0, 1, 2

FIRST_ROOM = ["The First Room", "A bare room. Anyone can @dig an exit from it."]
DESCRIBE_THE_WAY_OUT = (
    "Look does not list exits. Name them in each room's description with @describe here as ..."
)
# Hint shown after "It isn't yours." when @dig is refused in someone else's room.
ASK_THE_OWNER = "Ask its owner to let you, or dig from a room of yours."


def room_events(game: Game, name: str) -> list[dict]:
    """Drain and return raw client events sent to ``name``."""
    return [event for who, event in game.server.drain_events() if who == game.players[name]]


def card_of(events: list[dict]) -> dict:
    """Return the single ``room``-kind text event (room card) from ``events``."""
    [card] = [e for e in events if e["type"] == "text" and e.get("kind") == "room"]
    return card


def card_lines(events: list[dict]) -> list[str]:
    """Return the room card text split into lines (name, description, contents, players)."""
    return card_of(events)["text"].split("\n")


def part(oid: int, name: str, kind: str = "thing") -> dict:
    """Build a serialized ``Text`` object part dict."""
    return {"id": oid, "name": name, "kind": kind}


def on_card(game: Game, oid: int, name: str, owner: str) -> dict:
    """Build a serialized ``Text`` thing part with owner metadata for a room card."""
    return {**part(oid, name), "owner": {"id": game.players[owner], "name": owner}}


def exits_of(game: Game, room: int) -> dict[str, int]:
    """Return ``room``'s exits mapped by direction name."""
    ways = [ref["__obj__"] for ref in game.db.get_value(room, "exits")]
    return {game.db.get_value(way, "direction"): way for way in ways}


def lamp(game: Game, owner: str = "Alice", lit: bool = True) -> int:
    """Create a brass lamp held by ``owner`` with a ``lit`` property."""
    assert game.do(owner, "@create a brass lamp") == ("done", None)
    made = game.named("a brass lamp")
    game.db.add_prop(made, "lit", lit, owner=game.players[owner], perms="rc")
    game.heard()
    return made


EXAMINED = {"type": "text", "kind": "examine", "run": ANY}
# Examine event tagged as part="description" so clients can distinguish object-authored text.
DESCRIBED = {**EXAMINED, "part": "description"}


def said(text: str) -> str:
    return f'A green parrot says, "{text}"'


def present(game, **players: tuple[float, float]) -> None:
    """Stub ``server.online`` and ``server.presence`` with ``(connected_at, active_at)`` times."""
    online = {game.players[name]: times for name, times in players.items()}
    game.server.online = lambda: list(online)
    game.server.presence = online.get


# Decoy verb placed on a thing named after players to test whether <this> can hijack player commands.
DECOY = """
def decoy(text: str = '', thing=None):
    \"\"\"Catch a line meant for a player.\"\"\"
    player.tell('The decoy catches it: ' + text)
"""
DECOY_COMMANDS = [
    "page <this> <text...>",
    "whisper <text> to <this>",
    "@gag <this>",
    "@report <this> <text...>",
    "@examine <this>",
]
REPORTED = (
    "Your report is recorded for the admins. No admin is connected now, so it waits for them. Thank you."
)

# Trap hook that blocks non-owners from leaving the room or moving objects out of it.
TRAP = """
def before_move(event):
    if event.source == this and caller_perms() != owner(this):
        fail('A sticky enchantment holds you in ' + this.name + '.')
"""
