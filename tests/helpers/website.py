"""End-to-end test harness for API tests: a real WorldService backed by SQLite, plus simulated browsers.

Runs the full stack (initialized world, Monty pools, runtime, threaded WorldService, and Starlette
gateway) tested through Starlette's TestClient. Shared fixtures (``site``, ``alice``, ``bob``,
``wizard``) live in ``conftest.py``.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import anyio
from starlette.applications import Starlette
from starlette.testclient import TestClient

from moot import __main__ as cli
from moot.gateway import create_app
from moot.gateway.app import LEAVING
from moot.runtime import Runtime, make_check_pool, objref
from moot.world import Store, WorldService
from moot.world.server import DEFAULT_QUOTA, Quotas

PASSWORD = "correct horse battery staple"
WAIT = 10.0
LOST = 1006  # Close code for an abnormal disconnect (dropped network, sleeping device).
SYS, ROOT, WIZARD = 0, 1, 2
_PAGES = itertools.count(1)  # Monotonic page ID generator matching browser tab IDs.


@dataclass
class Site:
    app: Starlette
    service: WorldService
    path: object

    def world(self, fn):
        """Run ``fn(server)`` synchronously on the world thread."""
        return self.service.call(fn).result(WAIT)

    def sys(self, key: str) -> int:
        return self.world(lambda server: server.db.get_value(SYS, key)["__obj__"])

    def thing(self, owner: int, name: str) -> int:
        """Create a thing owned and held by ``owner``."""

        def make(server) -> int:
            db = server.db
            oid = db.create(db.get_value(SYS, "thing")["__obj__"], owner=owner)
            db.set_value(oid, "name", name)
            server.created(oid)
            return oid

        oid = self.world(make)
        self.put(oid, owner)
        return oid

    def room(self, owner: int, name: str, *, home: bool = False) -> int:
        """Create an unlinked room owned by ``owner``, optionally setting it as their home."""

        def make(server) -> int:
            db = server.db
            oid = db.create(db.get_value(SYS, "room")["__obj__"], owner=owner)
            db.set_value(oid, "name", name)
            server.created(oid)
            if home:
                db.set_value(owner, "home", objref(oid))
            return oid

        return self.world(make)

    def put(self, oid: int, where: int) -> None:
        """Move ``oid`` into ``where`` directly without firing move hooks or events."""

        def move(server) -> None:
            db, ref = server.db, objref(oid)
            here = db.get_value(oid, "location")
            if here is not None:
                db.set_value(
                    here["__obj__"],
                    "contents",
                    [c for c in db.get_value(here["__obj__"], "contents") if c != ref],
                )
            db.set_value(where, "contents", [*db.get_value(where, "contents"), ref])
            db.set_value(oid, "location", objref(where))

        self.world(move)


@contextlib.contextmanager
def running(
    path,
    pool,
    quotas: Quotas | None = None,
    *,
    check_pool: Any = None,
    default_quota: int | None = 100,
    **app: Any,
) -> Iterator[Site]:
    """Start a full test site backed by a freshly initialized SQLite world at ``path``.

    Uses ``pool`` for verb execution and ``check_pool`` (or a temporary check pool) for type
    checking. Sets ``default_quota`` unless ``None`` and forwards ``**app`` to ``create_app``.
    """
    checks = make_check_pool() if check_pool is None else contextlib.nullcontext(check_pool)
    with checks as check_pool:
        cli.init(path, "Merlin", PASSWORD)
        store = Store(path)
        if default_quota is not None:
            db = store.load()
            db.set_meta(DEFAULT_QUOTA, default_quota)
            store.apply(db.drain_changes())
        service = WorldService(store, Runtime(pool, check_pool=check_pool), quotas=quotas)
        service.start()
        try:
            yield Site(create_app(service, store, secret="a secret for tests", **app), service, path)
        finally:
            service.stop()
            store.close()


class Browser:
    """Authenticated test client representing a browser tab with a unique ``page`` ID."""

    def __init__(self, site: Site, login: str, *, sign_up: bool = True):
        self.client = TestClient(site.app)
        route = "/api/signup" if sign_up else "/api/login"
        reply = self.client.post(route, json={"login": login, "password": PASSWORD})
        assert reply.status_code in (200, 201), reply.text
        self.player = reply.json()["player"]
        self.ws = None
        self.page = self.new_page()

    def new_page(self) -> str:
        """Simulate a page reload by generating and returning a new ``page`` ID."""
        self.page = f"page-{next(_PAGES)}"
        return self.page

    def get(self, path, **kwargs):
        return self.client.get(path, **kwargs)

    def put(self, path, body):
        return self.client.put(path, json=body)

    def post(self, path, body):
        return self.client.post(path, json=body)

    def patch(self, path, body):
        return self.client.patch(path, json=body)

    def delete(self, path):
        return self.client.delete(path)

    @contextlib.contextmanager
    def connected(self, welcome: bool = True, *, leave: bool = True) -> Iterator[Browser]:
        """Open a fresh WebSocket (``/ws?page=...&fresh=1``) and consume initial handshake events.

        Reads the initial ``system`` event and, when ``welcome`` is true, collects welcome events
        into ``self.welcome`` through the first room card. Closes according to ``leave``.
        """
        with self.socket(leave=leave, path=f"/ws?page={self.page}&fresh=1"):
            self.welcome = []
            assert self.event()["type"] == "system"  # Connected as ...
            while welcome:
                event = self.event()
                self.welcome.append(event)
                welcome = not is_card(event)
            yield self

    @contextlib.contextmanager
    def socket(self, *, leave: bool = True, path: str | None = None) -> Iterator[Browser]:
        """Open a raw console WebSocket at ``path`` (default ``/ws?page=...``) without reading events.

        On exit, closes with ``LEAVING`` when ``leave`` is true (immediate departure) or ``LOST``
        when false (leaving the player in their disconnect grace period).
        """
        with self.client.websocket_connect(path or f"/ws?page={self.page}") as ws:
            self.ws = ws
            try:
                yield self
            finally:
                self.ws = None
                close(ws, LEAVING if leave else LOST, self.client.app.state.gateway)

    def type(self, line: str) -> None:
        self.ws.send_json({"type": "command", "line": line})

    def event(self, timeout: float = WAIT) -> dict:
        async def receive():
            with anyio.fail_after(timeout):
                return await self.ws._send_rx.receive()

        message = self.ws.portal.call(receive)
        assert message["type"] == "websocket.send", message
        return json.loads(message["text"])

    def heard(self, quiet: float = 0.2) -> list[str]:
        """Collect event ``text`` fields until no event arrives for ``quiet`` seconds."""
        texts = []
        while True:
            try:
                event = self.event(quiet)
            except TimeoutError:
                return texts
            if "text" in event:
                texts.append(event["text"])


def closing(browser: Browser, timeout: float = WAIT) -> tuple[list[dict], int]:
    """Read events from ``browser``'s socket until server close; return ``(events, close_code)``."""
    events = []

    async def receive():
        with anyio.fail_after(timeout):
            return await browser.ws._send_rx.receive()

    while True:
        message = browser.ws.portal.call(receive)
        if message["type"] == "websocket.close":
            return events, message["code"]
        events.append(json.loads(message["text"]))


def ref(oid: int, name: str) -> dict:
    return {"id": oid, "name": name}


def is_card(event: dict) -> bool:
    """Return whether ``event`` is a room card (a ``room``-kind text event)."""
    return event.get("type") == "text" and event.get("kind") == "room"


def close(ws, code: int, gateway: Any) -> None:
    """Close ``ws`` with ``code`` and wait until the gateway finishes tearing down the connection.

    Needed because exiting ``websocket_connect`` cancels the server task before it may read the code.
    """
    ws.close(code)
    deadline = time.monotonic() + WAIT

    def open() -> bool:
        return any(
            c.websocket.scope is ws.scope for conns in list(gateway.connections.values()) for c in list(conns)
        )

    while open():
        assert time.monotonic() < deadline, "the gateway did not finish with the connection"
        time.sleep(0.005)
