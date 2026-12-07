"""In-memory stand-in for ``WorldService`` used to test the gateway without running verbs.

Runs ``call``, ``attach``, and subscriber ``push`` callbacks on a dedicated world thread and
records all other calls. Tracks per-player page ownership, lost-connection grace slots (``AWAY``),
and queued ``Resumption`` states in ``graces``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from moot.world.service import Attachment, Resumption

AWAY = object()  # Sentinel key for a disconnected player whose page still holds their grace slot.


class FakeWorld:
    def __init__(self, make_server: Callable[[], Any]):
        """Run ``make_server`` on the world thread so its SQLite store stays thread-affine."""
        self._thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fake-world")
        self.server = self._thread.submit(make_server).result()
        self._changed = threading.Condition()
        self.submits: list[tuple[int, str]] = []
        self.subscribers: dict[int, list[Callable[[dict], None]]] = {}
        # Ordered ("connect" | "disconnect", player) log for admitted attaches and disconnects.
        self.log: list[tuple[str, int]] = []
        self.lost: list[bool] = []  # Parallel to disconnect calls: whether each had lost=True.
        self.left: list[int] = []  # Players passed to leave(), in order.
        self.graces: dict[int, Resumption] = {}  # Queued Resumption returned to next admitted attach.
        self.attached: list[tuple[int, Any, Any, bool]] = []  # (player, key, page, take) per attach.
        self.holding: dict[int, tuple[Any, Any]] = {}  # player -> (key or AWAY, page)
        self.started = False

    # -- WorldService interface ----------------------------------------------------

    def start(self) -> None:
        self.started = True

    def stop(self, timeout: float = 5.0) -> None:
        self._thread.shutdown(wait=True)

    def call(self, fn: Callable[[Any], Any]) -> Future:
        return self._thread.submit(fn, self.server)

    def submit(self, player: int, line: str, key: Any = None) -> None:
        with self._changed:
            self.submits.append((player, line))
            self._changed.notify_all()

    def subscribe(self, player: int, callback: Callable[[dict], None], key: Any = None) -> None:
        with self._changed:
            self.subscribers.setdefault(player, []).append(callback)
            self._changed.notify_all()

    def unsubscribe(self, player: int, callback: Callable[[dict], None]) -> None:
        with self._changed:
            callbacks = self.subscribers[player]
            callbacks.remove(callback)
            if not callbacks:
                del self.subscribers[player]
            self._changed.notify_all()

    def disconnect(self, player: int, key: Any = None, *, lost: bool = False) -> None:
        with self._changed:
            self.log.append(("disconnect", player))
            self.lost.append(lost)
            held = self.holding.get(player)
            if held is not None and held[0] == key:
                if lost:
                    self.holding[player] = (AWAY, held[1])
                else:
                    del self.holding[player]
            self._changed.notify_all()

    def leave(self, player: int) -> None:
        with self._changed:
            self.left.append(player)
            if self.holding.get(player, (None,))[0] is AWAY:
                del self.holding[player]
            self._changed.notify_all()

    def attach(self, player: int, key: Any, page: Any = None, *, take: bool = False) -> Attachment | None:
        assert threading.current_thread().name.startswith("fake-world"), "attach runs on the world thread"
        with self._changed:
            self.attached.append((player, key, page, take))
            held = self.holding.get(player)
            if held is not None and held[1] != page and not take:
                return None
            self.holding[player] = (key, page)
            self.log.append(("connect", player))
            grace = self.graces.pop(player, None)
            self._changed.notify_all()
        if grace is not None:
            return Attachment(joined=False, resumed=grace)
        if held is None:
            return Attachment(joined=True, resumed=None)
        return Attachment(joined=False, resumed=None if take else Resumption([], 0))

    def holds(self, player: int, key: Any) -> bool:
        with self._changed:
            return self.holding.get(player, (None,))[0] == key

    # -- Test helpers --------------------------------------------------------------

    def push(self, player: int, event: dict) -> int:
        """Deliver ``event`` to ``player``'s subscribers on the world thread; return subscriber count."""

        def deliver(server: Any) -> int:
            with self._changed:
                callbacks = list(self.subscribers.get(player, ()))
            for callback in callbacks:
                callback(event)
            return len(callbacks)

        return self.call(deliver).result()

    def wait_for(self, predicate: Callable[[], bool], timeout: float = 5.0) -> None:
        """Block until ``predicate()`` returns true or ``timeout`` expires."""
        with self._changed:
            assert self._changed.wait_for(predicate, timeout), "timed out waiting for the world"
