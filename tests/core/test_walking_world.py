"""End-to-end test exercising the full stack: SQLite world, Monty pool, world service, and gateway.

Two players sign up, chat, receive quotas from a wizard, dig and set a home, walk between rooms, and verify
state survives a restart using Starlette's HTTP and WebSocket test client.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator

import anyio
from starlette.applications import Starlette
from starlette.testclient import TestClient

from moot import __main__ as cli
from moot.gateway import create_app
from moot.gateway.app import SESSION_COOKIE
from moot.runtime import Runtime
from moot.world import Store, WorldService

WAIT = 10.0  # max wait for a line before failing
QUIET = 0.2  # quiet window to confirm no extra output
PASSWORD = "correct horse battery staple"

FIRST_ROOM = ["The First Room", "A bare room. Anyone can @dig an exit from it."]
GARDEN = ["Garden", "A room like any other."]
NOWHERE = ["Nowhere", "There is nothing here."]
# Default worlds start new players with zero quota, so welcome omits @dig.
NO_HOME = "You have no home yet. To make one, type @sethome in a room that allows you in."
NO_QUOTA = "You can't own objects yet. A wizard can give you a quota."


def welcome(name: str) -> str:
    return f"Welcome, {name}. Type help to see what you can do here, and look to look around."


@contextlib.contextmanager
def running(path, pool, secret: str) -> Iterator[Starlette]:
    """Start the world service and gateway for the SQLite world at ``path``, then shut down cleanly."""
    store = Store(path)
    service = WorldService(store, Runtime(pool))
    service.start()
    try:
        yield create_app(service, store, secret=secret)
    finally:
        service.stop()
        store.close()


class Player:
    """Simulated browser client with its own session cookie, WebSocket, and captured event queues."""

    def __init__(self, app: Starlette, name: str, number: int | None = None, cookie: str | None = None):
        self.name = name
        self.number = number  # player object ID after signup
        self.client = TestClient(app)
        if cookie is not None:
            self.client.cookies[SESSION_COOKIE] = cookie
        self.ws = None
        self.rooms: list[dict] = []  # received room card payloads
        self.lines: list[str] = []  # buffered lines from room cards
        self.quotas: list[dict] = []  # received quota events
        self.locations: list[dict] = []  # received location events
        self.changed: list[dict] = []  # received changed events

    def sign_up(self) -> None:
        reply = self.client.post("/api/signup", json={"login": self.name, "password": PASSWORD})
        assert reply.status_code == 201, reply.text
        self.number = reply.json()["player"]

    def log_in(self) -> None:
        reply = self.client.post("/api/login", json={"login": self.name, "password": PASSWORD})
        assert reply.status_code == 200, reply.text
        self.number = reply.json()["player"]

    @property
    def cookie(self) -> str:
        return self.client.cookies[SESSION_COOKIE]

    @contextlib.contextmanager
    def connected(self) -> Iterator[str]:
        """Open the console WebSocket and yield the initial welcome/status line."""
        with self.client.websocket_connect("/ws") as ws:
            self.ws = ws
            try:
                yield self.read()
            finally:
                self.ws = None

    def type(self, line: str) -> None:
        self.ws.send_json({"type": "command", "line": line})

    def read(self, timeout: float = WAIT) -> str:
        """Return the next text line from the WebSocket or raise ``TimeoutError`` after ``timeout`` seconds.

        Room cards are recorded in ``self.rooms`` and yielded line by line. Uses a worker thread because
        Starlette's ``receive_json`` has no timeout.
        """

        async def receive():
            with anyio.fail_after(timeout):
                return await self.ws._send_rx.receive()

        if self.lines:
            return self.lines.pop(0)
        while True:
            message = self.ws.portal.call(receive)
            assert message["type"] == "websocket.send", f"{self.name}'s connection closed: {message}"
            event = json.loads(message["text"])
            if event.get("kind") == "room":  # buffer room card lines and record card
                heading, *rest = event["parts"]
                people = [p for p in rest if isinstance(p, dict) and p["kind"] == "player"]
                players = [{k: p[k] for k in ("id", "name", "status")} for p in people]
                self.rooms.append({"id": heading["id"], "name": heading["name"], "players": players})
                first, *self.lines = event["text"].split("\n")
                return first
            if "text" in event:
                return event["text"]
            if event["type"] == "quota":  # quota update after task
                self.quotas.append(event["quota"])
            elif event["type"] == "location":  # current room and exits
                self.locations.append(event)
            elif event["type"] == "changed":  # owned object mutated
                self.changed.append(event)
            else:
                raise AssertionError(f"{self.name} read {event!r}, which no core of this Moot sends")

    def reads(self, n: int) -> list[str]:
        return [self.read() for _ in range(n)]

    def hears_nothing_more(self) -> bool:
        try:
            line = self.read(QUIET)
        except TimeoutError:
            return True
        raise AssertionError(f"{self.name} also read {line!r}")


def test_two_players_walk_and_talk_and_the_world_survives_a_restart(tmp_path, pool):
    path = tmp_path / "world.sqlite"
    assert cli.main(["init", "--db", str(path), "--wizard", "Merlin", "--password", PASSWORD]) == 0
    secret = cli.load_secret(path)
    with Store(path) as store:
        first = store.load().get_value(0, "start_room")["__obj__"]  # start room ID

    with running(path, pool, secret) as app:
        # 1. Alice and Bob sign up and connect; each receives welcome text and the start room card.
        alice, bob = Player(app, "Alice"), Player(app, "Bob")
        alice.sign_up()
        bob.sign_up()
        with alice.connected() as alice_hi, bob.connected() as bob_hi:
            assert alice_hi == f"Connected as Alice (#{alice.number})."
            assert bob_hi == f"Connected as Bob (#{bob.number})."
            assert alice.reads(5) == [welcome("Alice"), NO_HOME, *FIRST_ROOM, "Bob is here."]
            # came_online notifies connected players in the room: Alice hears Bob arrive, while Bob does
            # not receive Alice's earlier connect event.
            assert bob.reads(5) == [welcome("Bob"), NO_HOME, *FIRST_ROOM, "Alice is here."]
            assert alice.reads(1) == ["Bob has connected."]

            # 2. Alice speaks; both players receive the say output.
            alice.type("say hello")
            assert alice.reads(1) == ['You say, "hello"']
            assert bob.reads(1) == ['Alice says, "hello"']
            bob_then = {"id": bob.number, "name": "Bob", "status": "offline"}  # offline when Alice looked
            assert alice.rooms[0]["players"] == [bob_then]

            # 3. New players start with zero quota until a wizard grants them one.
            alice.type("@dig north to Garden")
            assert alice.reads(1) == [NO_QUOTA]
            merlin = Player(app, "Merlin")
            merlin.log_in()
            with merlin.connected():
                assert merlin.reads(3) == [welcome("Wizard"), *NOWHERE]  # wizard starts with home set
                merlin.type("@quota alice is 10")
                assert merlin.reads(1) == ["Alice's quota is 10 objects. Alice owns 0."]

            # 4. Alice digs The Garden, walks north, and sets it as her home; Bob sees her leave.
            alice.type("@dig north to Garden")
            [dug, _describe_the_way_out] = alice.reads(2)
            assert dug.startswith("You dig north to Garden (#")
            assert dug.endswith("), with an exit back south.")
            alice.type("north")
            assert alice.reads(3) == ["You go north.", *GARDEN]
            # After @dig completes, Alice receives a quota event counting the room and both exits.
            assert [q["objects"] for q in alice.quotas] == [{"used": 3, "limit": 10}]
            assert bob.reads(1) == ["Alice goes north."]
            alice.type("@sethome")
            assert alice.reads(1) == ["Garden is your home now."]
            alice.type("@exits")
            assert alice.reads(1) == [f"Obvious exits:\n    south to The First Room (#{first})"]  # one block
            assert alice.hears_nothing_more() and bob.hears_nothing_more()
            assert [room["name"] for room in alice.rooms] == ["The First Room", "Garden"]
            # Location events track initial room, updated exits after @dig, and arrival in The Garden.
            assert [(at["id"], [way["direction"] for way in at["exits"]]) for at in alice.locations] == [
                (first, []),
                (first, ["north"]),
                (alice.rooms[1]["id"], ["south"]),
            ]

    # 5. Restart the world from the same SQLite file and signing key.
    with running(path, pool, secret) as app:
        alice = Player(app, "Alice", alice.number, cookie=alice.cookie)
        bob = Player(app, "Bob", bob.number, cookie=bob.cookie)
        with alice.connected() as alice_hi:
            assert alice_hi == f"Connected as Alice (#{alice.number})."
            assert alice.reads(3) == [welcome("Alice"), *GARDEN]  # omits no-home tip now
            with bob.connected() as bob_hi:
                assert bob_hi == f"Connected as Bob (#{bob.number})."
                assert bob.reads(4) == [welcome("Bob"), NO_HOME, *FIRST_ROOM]
                alice.type("south")
                assert alice.reads(4) == ["You go south.", *FIRST_ROOM, "Bob is here."]
                assert bob.reads(1) == ["Alice arrives."]
                alice.type("home")
                assert alice.reads(2) == GARDEN
                assert bob.reads(1) == ["Alice leaves."]
                assert alice.hears_nothing_more() and bob.hears_nothing_more()
