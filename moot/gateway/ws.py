"""WebSocket connection lifecycle, outbound event queuing, and command rate limiting."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import anyio
from anyio.abc import TaskGroup
from starlette.responses import JSONResponse
from starlette.websockets import WebSocket

from moot.gateway.middleware import _Bucket
from moot.world.server import DISCONNECT

if TYPE_CHECKING:
    from moot.gateway.app import Gateway, Refusal

log = logging.getLogger(__name__)

# WebSocket close codes agreed with the browser client.
TRY_LATER = 1013
LOGGED_OUT = 4000
LEAVING = 4001
BOOTED = 4002
TOO_SLOW = 4003
REPLACED = 4004
DELIBERATE = (LOGGED_OUT, BOOTED)
ELSEWHERE = "You are playing in another window."


async def _replaced(websocket: WebSocket) -> None:
    """Reject a superseded WebSocket with ``ELSEWHERE`` and close code ``REPLACED``.

    ``REPLACED`` tells the browser client not to reconnect automatically.
    """
    try:
        await websocket.accept()
        await websocket.send_text(json.dumps({"type": "system", "text": ELSEWHERE}))
        await websocket.close(REPLACED)
    except Exception:  # Client already disconnected.
        log.debug("a socket refused as replaced went first", exc_info=True)


async def _deny(websocket: WebSocket, refusal: Refusal) -> None:
    """Reject a WebSocket handshake with an HTTP JSON response matching ``refusal``.

    Falls back to closing with ``TRY_LATER`` if the ASGI server lacks the
    ``websocket.http.response`` extension.
    """
    response = JSONResponse(
        {"error": refusal.text},
        status_code=refusal.status,
        headers={"Cache-Control": "no-store", **refusal.headers},
    )
    try:
        await websocket.send_denial_response(response)
    except RuntimeError:
        await websocket.close(TRY_LATER)


@dataclass(frozen=True)
class _Close:
    code: int


_KEYS = itertools.count(1)  # Monotonic connection tokens tracked by the world service.


class Connection:
    """Active WebSocket session for an authenticated, already-attached player.

    Serializes outbound events from both the world thread (``deliver``) and gateway
    through ``queue``. On close, notifies the world whether the disconnect was intentional
    (close code in ``DELIBERATE`` or client ``LEAVING``) or unexpected (starting a grace
    period). Superseded connections are ignored by the world service on disconnect.
    """

    def __init__(
        self,
        gateway: Gateway,
        websocket: WebSocket,
        account: dict,
        greeting: Sequence[dict] = (),
        *,
        key: Any = None,
        resumed: bool = False,
        sid: str = "",
    ):
        self.gateway = gateway
        self.key = next(_KEYS) if key is None else key
        self.greeting = list(greeting)  # Initial events from Gateway._greeting().
        self.resumed = resumed  # Suppresses the "Connected as ..." banner on seamless reconnects.
        self.world = gateway.world
        self.limits = gateway.limits
        self.websocket = websocket
        self.account = account
        self.player: int = account["obj"]
        self.sid = sid  # Session ID used to target connections on logout.
        self.loop = asyncio.get_running_loop()
        self.queue: asyncio.Queue[dict | _Close] = asyncio.Queue()
        self.closing = False
        self.leaving = False  # True on deliberate disconnect (skips grace period).
        self.bucket = _Bucket(self.limits.commands_per_second, self.limits.burst, gateway.clock)
        self._callback = self.deliver  # Cached bound method so unsubscribe() matches subscribe().

    async def run(self) -> None:
        if not self.resumed:
            name = self.account["name"]
            self.put({"type": "system", "text": f"Connected as {name} (#{self.player})."})
        for event in self.greeting:
            self.put(event)
        self.world.subscribe(self.player, self._callback, self.key)
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(self._send_events, tasks)
                await self._receive_commands()
                tasks.cancel_scope.cancel()
        finally:
            self.world.unsubscribe(self.player, self._callback)
            self.world.disconnect(self.player, self.key, lost=not self.leaving)

    # -- events out --------------------------------------------------------

    def deliver(self, event: dict) -> None:
        """Thread-safe world subscription callback; forwards events onto the event loop."""
        try:
            self.loop.call_soon_threadsafe(self.put, event)
        except RuntimeError:  # Event loop already closed.
            pass

    def put(self, event: dict) -> None:
        """Enqueue ``event`` on the event loop, closing on ``disconnect`` events or queue overflow."""
        if self.closing:
            return
        if event.get("type") == DISCONNECT:
            ended = event.get("ended") or event.get("quit")  # Account deleted/disabled or voluntary quit.
            self._close(str(event.get("text", "")), LOGGED_OUT if ended else BOOTED)
            return
        if self.queue.qsize() >= self.limits.max_queued:
            self._close("You are disconnected because too much output was waiting.", TOO_SLOW)
            return
        self.queue.put_nowait(event)

    def close(self, text: str, code: int) -> None:
        """Send a final system notice ``text`` and close the socket (thread-safe)."""
        try:
            self.loop.call_soon_threadsafe(self._close, text, code)
        except RuntimeError:
            pass

    def _close(self, text: str, code: int) -> None:
        if self.closing:
            return
        self.closing = True
        self.leaving = self.leaving or code in DELIBERATE
        self.queue.put_nowait({"type": "system", "text": text})
        self.queue.put_nowait(_Close(code))

    async def _send_events(self, tasks: TaskGroup) -> None:
        try:
            while True:
                event = await self.queue.get()
                if isinstance(event, _Close):
                    await self.websocket.close(event.code)
                    return
                try:
                    text = json.dumps(event, ensure_ascii=False)
                except (TypeError, ValueError):
                    log.exception("dropped an event for #%s that is not JSON: %r", self.player, event)
                    continue
                await self.websocket.send_text(text)
        except Exception:  # Client disconnected mid-send; cancel_scope tears down receiver too.
            log.debug("connection for #%s lost while sending", self.player, exc_info=True)
        finally:
            tasks.cancel_scope.cancel()

    # -- commands in -------------------------------------------------------

    async def _receive_commands(self) -> None:
        while True:
            message = await self.websocket.receive()
            if message["type"] == "websocket.disconnect":
                if message.get("code") == LEAVING:  # Browser tab explicitly closed; skip grace period.
                    self.leaving = True
                return
            problem = self._command(message.get("text"))
            if problem is not None:
                self.put({"type": "error", "text": problem})

    def _command(self, text: str | None) -> str | None:
        """Validate and submit an incoming WebSocket command message, returning an error text or ``None``."""
        if text is None:
            return "Send commands as text messages."
        try:
            message = json.loads(text)
        except ValueError:
            return "That message is not JSON."
        if not isinstance(message, dict) or message.get("type") != "command":
            return 'Send commands as {"type": "command", "line": "..."}.'
        line = message.get("line")
        if not isinstance(line, str):
            return "A command's line is a string."
        if len(line) > self.limits.max_line:
            return f"That line is too long. The most is {self.limits.max_line} characters."
        if "\n" in line or "\r" in line:
            return "Send one line at a time."
        if not self.bucket.take():
            rate = self.limits.commands_per_second
            return f"That command was dropped. You can send {rate:g} a second."
        self.world.submit(self.player, line, self.key)
        return None
