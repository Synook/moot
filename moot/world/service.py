"""Single-threaded world service (`WorldService`) bridging the async gateway and `Server`.

Owns the dedicated world thread, serializes commands and API calls, drives due
suspended/scheduled tasks on a tick loop, manages WebSocket subscribers and
presence-grace event buffers, and commits transactions to `Store`.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import math
import queue
import threading
import time
from collections import Counter, OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from moot.runtime import Outcome, Runtime, Task
from moot.world.server import DISCONNECT, LAST_CONNECT, LAST_DISCONNECT, Quotas, Server
from moot.world.store import Store

T = TypeVar("T")
Callback = Callable[[dict], None]

log = logging.getLogger(__name__)

BUFFER_LINES = 200  # max output events buffered for a connected player before subscribing
BUFFERED_PLAYERS = 1000  # max players buffered simultaneously (LRU-evicted)
PRESENCE_GRACE = 90.0  # seconds a dropped player stays present before going offline
GRACE_EVENTS = 500  # max events buffered per player during presence grace
GRACE_BYTES = 256 * 1024  # max JSON bytes buffered per player during presence grace
MAX_GRACES = 1000  # max concurrent presence-grace sessions (oldest evicted first)

_WAKE = object()  # queue sentinel waking the world thread on stop()
_AWAY = object()  # connection key sentinel representing a player in presence grace


class _Connection:
    """Active player connection tracking socket key, page ID, connect time, and last activity.

    During presence grace, ``key`` is ``_AWAY`` while ``page`` retains the dropped page ID.
    """

    __slots__ = ("key", "page", "since", "active")

    def __init__(self, key: Any, page: Any, now: float):
        self.key, self.page, self.since, self.active = key, page, now, now


class _Grace:
    """Presence-grace buffer storing expiration time and bounded queued events for a dropped player."""

    __slots__ = ("until", "events", "sizes", "size", "dropped")

    def __init__(self, until: float):
        self.until = until
        self.events: deque[dict] = deque()
        self.sizes: deque[int] = deque()  # JSON byte size of each queued event
        self.size = 0
        self.dropped = 0

    def keep(self, event: dict) -> None:
        size = len(json.dumps(event, ensure_ascii=False, default=str).encode())
        self.events.append(event)
        self.sizes.append(size)
        self.size += size
        while self.events and (len(self.events) > GRACE_EVENTS or self.size > GRACE_BYTES):
            self.events.popleft()
            self.size -= self.sizes.popleft()
            self.dropped += 1


@dataclass(frozen=True)
class Resumption:
    """Queued events replayed to a socket resuming a presence-grace session (or empty if seamless)."""

    events: list[dict]
    dropped: int


@dataclass(frozen=True)
class Attachment:
    """Result of ``WorldService.attach`` indicating whether the player joined and any resumed grace state."""

    joined: bool
    resumed: Resumption | None


class _Subscriber:
    """Output listener holding a callback, optional socket key, and pre-catch-up event backlog."""

    __slots__ = ("callback", "key", "backlog")

    def __init__(self, callback: Callback, key: Any = None):
        self.callback = callback
        self.key = key
        self.backlog: list[dict] | None = []  # set to None once catch-up completes


class WorldService:
    def __init__(
        self,
        store: Store,
        runtime: Runtime,
        *,
        clock: Callable[[], float] = time.time,
        tick_secs: float = 0.25,
        quotas: Quotas | None = None,
        buffer_lines: int = BUFFER_LINES,
        presence_grace: float = PRESENCE_GRACE,
        max_graces: int = MAX_GRACES,
    ):
        seconds = isinstance(presence_grace, int | float) and math.isfinite(presence_grace)
        if not (seconds and presence_grace >= 0):
            raise ValueError(f"a presence grace is a number of seconds, 0 or more, not {presence_grace!r}")
        if isinstance(max_graces, bool) or not isinstance(max_graces, int) or max_graces < 1:
            raise ValueError(f"the most graces at once is a whole number, 1 or more, not {max_graces!r}")
        self.store = store
        self.runtime = runtime
        self.clock = clock
        self.tick_secs = tick_secs
        self.quotas = quotas
        self.buffer_lines = buffer_lines
        self.presence_grace = float(presence_grace)
        self.max_graces = max_graces
        self.server: Server | None = None  # created on start(); owned by the world thread
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()
        self._closed = False  # True once the world thread stops; further items are rejected
        self._lock = threading.Lock()  # guards subscriber, buffer, connection, and grace state
        self._subscribers: dict[int, list[_Subscriber]] = {}
        self._buffers: OrderedDict[int, deque] = OrderedDict()
        self._lost: Counter[int] = Counter()  # dropped pre-subscribe output events per player
        self._connections: dict[int, _Connection] = {}  # active connection or grace placeholder per player
        # Players currently in presence grace (insertion-ordered by grace start time).
        self._graces: dict[int, _Grace] = {}
        # Players who have fully disconnected and need went_offline/last_disconnect_time run.
        self._gone: list[int] = []

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Load the world from the store and start the world thread."""
        if self._thread is not None:
            raise RuntimeError("the world service has been started already")
        self.server = Server.load(self.store, self.runtime, self.clock, quotas=self.quotas)
        try:  # record disconnect times for players who were online before an unclean shutdown
            self.server.note_lost(self.store.last_write())
        except Exception:
            log.exception("the world failed noting when its players went before it stopped")
        self.server.after_task = self._flush
        self.server.online = self.online  # queried by report() and boot_player()
        self.server.presence = self.presence  # queried by connected_seconds() and idle_seconds()
        self.server.graced = self.graced  # queried by status()
        self._thread = threading.Thread(target=self._loop, name="moot-world", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Signal the world thread to finish its current item, persist state, and exit.

        Waits up to ``timeout`` seconds for the thread to join.
        """
        thread = self._thread
        if thread is None:
            return
        self._stopping.set()
        self._queue.put(_WAKE)
        if threading.current_thread() is not thread:
            thread.join(timeout)
            if thread.is_alive():
                log.warning("the world thread is still finishing its work after %gs", timeout)

    # -- public thread-safe entrypoints ------------------------------------

    def submit(self, player: int, line: str, key: Any = None) -> None:
        """Queue a command line from ``player`` on connection ``key``."""
        if isinstance(player, bool) or not isinstance(player, int):
            raise TypeError(f"a player is an object number, not {type(player).__name__}")
        if not isinstance(line, str):
            raise TypeError(f"a command line is a str, not {type(line).__name__}")
        self._put(("command", player, line, key))

    def call(self, fn: Callable[[Server], T]) -> concurrent.futures.Future[T]:
        """Run ``fn(server)`` on the world thread between tasks and persist any changes.

        Executes synchronously if already called on the world thread to avoid deadlock.
        """
        future: concurrent.futures.Future[T] = concurrent.futures.Future()
        if self._on_world_thread():
            self._run_call(fn, future)
        else:
            self._put(("call", fn, future))
        return future

    def subscribe(self, player: int, callback: Callback, key: Any = None) -> None:
        """Register ``callback`` for ``player``'s output (scoped to ``key`` if given) and replay buffer."""
        sub = _Subscriber(callback, key)
        with self._lock:
            self._subscribers.setdefault(player, []).append(sub)
        self._put(("catch up", player, sub))

    def unsubscribe(self, player: int, callback: Callback) -> None:
        with self._lock:
            subs = self._subscribers.get(player, [])
            for i, sub in enumerate(subs):
                if sub.callback == callback:
                    del subs[i]
                    break
            if not subs:
                self._subscribers.pop(player, None)

    def connect(self, player: int, key: Any = None, page: Any = None) -> None:
        """Queue a connection attach for ``player`` on socket ``key`` of ``page``."""
        self._put(("connect", player, key, page))

    def disconnect(self, player: int, key: Any = None, *, lost: bool = False) -> None:
        """Queue a disconnect for ``player``'s socket ``key`` (entering presence grace when ``lost=True``)."""
        self._put(("disconnect", player, key, lost))

    def leave(self, player: int) -> None:
        """Immediately end ``player``'s presence grace if active (no-op if actively connected)."""
        self._put(("leave", player))

    def online(self) -> list[int]:
        """Return sorted IDs of all currently connected players (including those in presence grace)."""
        with self._lock:
            return sorted(self._connections)

    def presence(self, player: int) -> tuple[float, float] | None:
        """Return ``(connected_at, last_active_at)`` for ``player``, or ``None`` if offline."""
        with self._lock:
            conn = self._connections.get(player)
            return None if conn is None else (conn.since, conn.active)

    def holds(self, player: int, key: Any) -> bool:
        """Return whether ``key`` is still ``player``'s active connection."""
        with self._lock:
            conn = self._connections.get(player)
            return conn is not None and conn.key == key

    def graced(self, player: int) -> bool:
        """Return whether ``player`` is currently in presence grace (away)."""
        with self._lock:
            return player in self._graces

    # -- world thread loop and operations ----------------------------------

    @property
    def _server(self) -> Server:
        if self.server is None:
            raise RuntimeError("world service has not started")
        return self.server

    def run_due(self, now: float | None = None) -> list[tuple[Task, Outcome]]:
        """Expire finished presence graces and run due suspended tasks and schedules as of ``now``.

        Must be called on the world thread (use ``call()`` from other threads).
        """
        if not self._on_world_thread():
            raise RuntimeError("run_due runs on the world thread: use call()")
        server = self._server
        now = self.clock() if now is None else now
        try:
            self._end_graces(now)
            return server.run_pending(now) + server.run_schedules(now)
        finally:
            self._flush()
            self._farewell()

    def attach(self, player: int, key: Any, page: Any = None, *, take: bool = False) -> Attachment | None:
        """Attach socket ``key`` (from ``page``) as ``player``'s active connection.

        Returns an ``Attachment``, or ``None`` if another page owns the connection and ``take`` is
        ``False``. Newly connected players receive ``Server.welcome``; sockets taking over from
        another page or resuming after dropped grace events receive ``Server.look``. Must run on
        the world thread (use ``call()`` from other threads).
        """
        if not self._on_world_thread():
            raise RuntimeError("attach runs on the world thread: use call()")
        attached = self._attach(player, key, page, take)
        if attached is not None:
            self._arrive(player, attached, take)
        return attached

    def _attach(self, player: int, key: Any, page: Any, take: bool) -> Attachment | None:
        """Update connection and grace state for ``attach`` without running welcome or look."""
        server = self._server
        now = self.clock()
        with self._lock:
            held = self._connections.get(player)
            if held is not None and held.page != page and not take:
                return None  # another page holds the player and take=False
            grace = self._graces.pop(player, None)
            conn = self._connections[player] = _Connection(key, page, now)
            if held is not None:  # preserve original connect and activity timestamps
                conn.since, conn.active = held.since, held.active
        if held is None:  # fresh login: record last_connect_time and account last_seen
            server.note_times([player], LAST_CONNECT, now)
            return Attachment(joined=True, resumed=None)
        self.store.seen(player, now)  # refresh account last_seen
        if grace is not None:
            return Attachment(joined=False, resumed=Resumption(list(grace.events), grace.dropped))
        return Attachment(joined=False, resumed=None if take else Resumption([], 0))

    def _arrive(self, player: int, attached: Attachment, take: bool) -> None:
        """Run ``welcome`` for a newly joined player, or ``look`` after takeover or dropped grace events."""
        server = self._server
        if attached.joined:
            fn, doing = server.welcome, "welcoming"
        elif take or (attached.resumed is not None and attached.resumed.dropped):
            fn, doing = server.look, "showing where they are to"
        else:
            return
        try:
            fn(player)
            # Notify unread message count: on fresh connect/takeover only when non-zero (with a text
            # line), and always after dropped grace events so the badge resyncs.
            server.tell_unread(player, connecting=attached.joined or take)
        except Exception:
            log.exception("the world failed %s #%s", doing, player)
        self._flush()

    def _loop(self) -> None:
        last_due = time.monotonic()
        while True:
            self._warm_up()
            wait = max(0.0, last_due + self.tick_secs - time.monotonic())
            try:
                item = self._queue.get(timeout=wait)
            except queue.Empty:
                item = None
            if self._stopping.is_set():
                self._reject(item)
                break
            command = isinstance(item, tuple) and item[0] == "command"
            if isinstance(item, tuple):
                try:
                    self._handle(item)
                except Exception:
                    log.exception("the world failed handling %r", item[0])
            if self._stopping.is_set():
                break  # current item finished; stop() does not wait for queued work
            if command or time.monotonic() - last_due >= self.tick_secs:
                try:
                    self.run_due()
                except Exception:
                    log.exception("the world failed running its due work")
                last_due = time.monotonic()
        self._close()

    def _warm_up(self) -> None:
        """Replenish the runtime's warm session pool while the queue is idle."""
        try:
            self.runtime.warm_up(until=self._busy)
        except Exception:
            log.exception("the world failed warming sessions")

    def _busy(self) -> bool:
        """Return whether work is queued or shutdown has been requested."""
        return not self._queue.empty() or self._stopping.is_set()

    def _handle(self, item: tuple) -> None:
        server = self._server
        kind = item[0]
        if kind == "command":
            _, player, line, key = item
            self._active(player, key)
            try:
                server.run_command(player, line)
            except Exception:
                log.exception("the world failed running %r for #%s", line, player)
                server.notify_raw(player, "Something went wrong running that. It has been logged.", "system")
            self._flush()
        elif kind == "call":
            _, fn, future = item
            self._run_call(fn, future)
        elif kind == "catch up":
            _, player, sub = item
            self._catch_up(player, sub)
        # Future connect/disconnect world events will be emitted from these branches.
        elif kind == "connect":  # attach and replay any grace events inline
            _, player, key, page = item
            attached = self._attach(player, key, page, take=True)
            resumed = attached.resumed if attached is not None else None
            if resumed is not None and resumed.dropped:
                text = f"{resumed.dropped} earlier lines of output were lost while no one was listening."
                self._deliver(player, {"type": "system", "text": text})
            for event in resumed.events if resumed is not None else ():
                self._deliver(player, event)
            if attached is not None:
                self._arrive(player, attached, take=True)
        elif kind == "disconnect":
            _, player, key, lost = item
            self._disconnected(player, key, lost)
        elif kind == "leave":
            _, player = item
            with self._lock:
                self._end_grace(player)
        self._farewell()  # process players who fully disconnected during this item

    def _disconnected(self, player: int, key: Any, lost: bool) -> None:
        """Handle closing of ``player``'s socket ``key``, starting presence grace when ``lost=True``."""
        now = self.clock()
        with self._lock:
            gone = self._connections.get(player)
            if gone is None or gone.key != key:
                return  # stale or replaced socket
            graced = lost and self.presence_grace > 0
            if graced:
                away = self._connections[player] = _Connection(_AWAY, gone.page, gone.since)
                away.active = gone.active
                grace = self._graces[player] = _Grace(now + self.presence_grace)
                for event in self._buffers.pop(player, ()):
                    grace.keep(event)
                grace.dropped += self._lost.pop(player, 0)
                while len(self._graces) > self.max_graces:  # evict oldest grace session
                    self._end_grace(next(iter(self._graces)))
            else:
                del self._connections[player]
                self._forget_output(player)  # drop buffered output on clean disconnect
                self._gone.append(player)
        if graced:  # record last_seen on grace entry; full disconnects update it in _farewell
            self.store.seen(player, now)

    def _end_graces(self, now: float) -> None:
        """Expire all presence graces whose deadline is at or before ``now``."""
        with self._lock:
            for player in [p for p, grace in self._graces.items() if grace.until <= now]:
                self._end_grace(player)

    def _end_grace(self, player: int) -> None:
        """End ``player``'s grace period and queue disconnect cleanup. Caller must hold ``_lock``."""
        grace = self._graces.pop(player, None)
        if grace is None:
            return
        away = self._connections.get(player)
        if away is not None and away.key is _AWAY:
            del self._connections[player]
            self._forget_output(player)
            self._gone.append(player)

    def _forget_output(self, player: int) -> None:
        """Discard buffered pre-subscribe output for ``player``. Caller must hold ``_lock``."""
        self._buffers.pop(player, None)
        self._lost.pop(player, None)

    def _farewell(self) -> None:
        """Record ``last_disconnect_time`` and run ``went_offline`` for players who fully disconnected.

        Skips any player who reconnected before cleanup ran. Executed on the world thread between
        queue items so disconnect hooks never nest inside another task.
        """
        while True:
            with self._lock:
                if not self._gone:
                    return
                player = self._gone.pop(0)
                back = player in self._connections
            if back:
                continue
            server = self._server
            try:
                server.note_times([player], LAST_DISCONNECT, self.clock())
            except Exception:
                log.exception("the world failed noting when #%s went", player)
            try:
                server.disconnected(player)
            except Exception:
                log.exception("the world failed saying farewell to #%s", player)
            self._flush()

    def _active(self, player: int, key: Any) -> None:
        """Update ``player``'s last-activity timestamp when a command arrives."""
        with self._lock:
            conn = self._connections.get(player)
            if conn is not None:
                conn.active = self.clock()

    def _run_call(self, fn: Callable[[Server], Any], future: concurrent.futures.Future) -> None:
        if not future.set_running_or_notify_cancel():
            return
        server = self._server
        error: BaseException | None = None
        result: Any = None
        try:
            result = fn(server)
        except BaseException as e:
            error = e
        try:
            server.persist()
        except Exception as e:
            log.exception("the world failed to write what a call changed")
            error = error or e
        self._flush()
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)

    def _close(self) -> None:
        server = self._server
        with self._lock:
            present = sorted(self._connections)
        try:  # record disconnect times for online players on shutdown (without running went_offline)
            server.note_times(present, LAST_DISCONNECT, self.clock())
        except Exception:
            log.exception("the world failed noting when its players went")
        try:
            server.persist()
        except Exception:
            log.exception("the world failed to write its last changes")
        self._flush()
        try:
            self.runtime.close()  # return warm sessions to the runtime pool
        except Exception:
            log.exception("the world failed to give back its warm sessions")
        with self._lock:
            self._closed = True
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            self._reject(item)

    def _put(self, item: tuple) -> None:
        with self._lock:
            if not self._closed:
                self._queue.put(item)
                return
        self._reject(item)

    def _reject(self, item: Any) -> None:
        """Discard an unexecuted queue item during shutdown, failing any pending ``call`` future."""
        if isinstance(item, tuple) and item[0] == "call":
            future = item[2]
            if future.set_running_or_notify_cancel():
                future.set_exception(RuntimeError("the world service stopped before running it"))
        elif isinstance(item, tuple) and item[0] == "command":
            log.info("the world stopped before running %r for #%s", item[2], item[1])

    def _on_world_thread(self) -> bool:
        return self._thread is not None and threading.current_thread() is self._thread

    # -- output ------------------------------------------------------------

    def _flush(self) -> None:
        for player, event in self._server.drain_events():
            self._deliver(player, event)

    def _deliver(self, player: int, event: dict) -> None:
        with self._lock:
            subs = [s for s in self._subscribers.get(player, ()) if self._current(player, s)]
            if not subs:
                grace = self._graces.get(player)
                if event.get("type") == DISCONNECT:  # force-disconnect (e.g. boot/delete) ends grace now
                    self._end_grace(player)
                elif grace is not None:  # buffer events while player is in presence grace
                    grace.keep(event)
                elif player in self._connections:  # buffer events between attach and subscribe
                    self._keep(player, event)
                # Offline players drop output (matching LambdaMOO behavior).
                return
            ready = []
            for sub in subs:
                if sub.backlog is None:
                    ready.append(sub.callback)
                else:
                    sub.backlog.append(event)
        for callback in ready:
            self._send(callback, event)

    def _keep(self, player: int, event: dict) -> None:
        """Buffer ``event`` for a connected player with no subscriber yet. Caller must hold ``_lock``."""
        buffer = self._buffers.get(player)
        if buffer is None:
            buffer = self._buffers[player] = deque(maxlen=self.buffer_lines)
            while len(self._buffers) > BUFFERED_PLAYERS:
                forgotten, _ = self._buffers.popitem(last=False)
                self._lost.pop(forgotten, None)
        else:
            self._buffers.move_to_end(player)
        if len(buffer) == buffer.maxlen:
            self._lost[player] += 1
        buffer.append(event)

    def _current(self, player: int, sub: _Subscriber) -> bool:
        """Return whether ``sub`` matches ``player``'s active connection. Caller must hold ``_lock``."""
        if sub.key is None:
            return True
        conn = self._connections.get(player)
        return conn is not None and conn.key == sub.key

    def _catch_up(self, player: int, sub: _Subscriber) -> None:
        """Deliver buffered events and backlog to a new subscriber if its socket is still active."""
        with self._lock:
            if not any(s is sub for s in self._subscribers.get(player, ())):
                return  # already unsubscribed
            if not self._current(player, sub):
                sub.backlog = None
                return
            events: list[dict] = list(self._buffers.pop(player, ()))
            lost = self._lost.pop(player, 0)
            if sub.backlog is not None:
                events += sub.backlog
            sub.backlog = None
        if lost:
            text = f"{lost} earlier lines of output were lost while no one was listening."
            events.insert(0, {"type": "system", "text": text})
        for event in events:
            self._send(sub.callback, event)

    def _send(self, callback: Callback, event: dict) -> None:
        try:
            callback(event)
        except Exception:
            log.exception("an output callback failed")
