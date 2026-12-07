"""World Server combining command dispatch, sandbox host calls, events, and scheduling."""

from __future__ import annotations

import itertools
import time
from collections import OrderedDict
from collections.abc import Callable, Collection
from typing import Any

from moot.runtime import Runtime, Task
from moot.world import events, typecheck
from moot.world.db import DB
from moot.world.server.admin_ops import AdminOpsMixin
from moot.world.server.console import ConsoleMixin
from moot.world.server.dispatch import DispatchMixin
from moot.world.server.editing import EditingMixin
from moot.world.server.events import EventsMixin
from moot.world.server.host_ops import HostOpsMixin
from moot.world.server.output import OutputMixin
from moot.world.server.scheduling import SchedulingMixin
from moot.world.server.text import TextMixin
from moot.world.server.tree_ops import TreeOpsMixin
from moot.world.server.types import HOST_CALLS, Quotas, Recall, Sizes, _arity, _Handling
from moot.world.store import Store


class Server(
    OutputMixin,
    DispatchMixin,
    ConsoleMixin,
    EditingMixin,
    HostOpsMixin,
    TreeOpsMixin,
    TextMixin,
    EventsMixin,
    AdminOpsMixin,
    SchedulingMixin,
):
    """The world server: dispatches player commands, hosts sandboxed verb calls,
    delivers events, and persists state transitions."""

    _subscriptions: events.Subscriptions | None = None  # Built lazily in _subscription_index().

    def __init__(
        self,
        db: DB,
        runtime: Runtime,
        store: Store | None = None,
        clock: Callable[[], float] = time.time,
        *,
        quotas: Quotas | None = None,
        sizes: Sizes | None = None,
    ):
        self.db = db
        self.runtime = runtime
        self.store = store
        self.clock = clock
        self.quotas = quotas or Quotas()
        self.sizes = sizes or Sizes()
        self.schedules: dict[tuple[int, str], dict] = {}  # Keyed by (obj_id, verb_name).
        self.outbox: dict[int, list[tuple[str, str | None, dict | None]]] = {}  # (kind, text, origin)
        self._queued: dict[int, int] = {}  # Queued characters per player, or -1 after hitting max_output.
        self.after_task: Callable[[], None] | None = None  # Invoked after each task finishes persisting.
        # Callbacks injected by the gateway/service layer (defaults assume no connected sessions).
        self.online: Callable[[], Collection[int]] = tuple
        self.presence: Callable[[int], tuple[float, float] | None] = lambda oid: None
        self.graced: Callable[[int], bool] = lambda oid: False
        # Optional pre-dispatch gate (e.g. consent check) returning a refusal event dict or None.
        self.gate: Callable[[int], dict | None] = lambda oid: None
        self._asking: dict | None = None  # Pending ask()/which() prompt captured when a task suspends.
        self._task: Task | None = None  # Currently executing task.
        self._runs = itertools.count(1)  # Monotonic run ID generator for grouping text events.
        self._run_id: int | None = None  # Active run ID stamped onto outgoing text events.
        self._writes: list[Callable[[Store], Any]] = []  # Store callbacks committed with DB changes.
        self._quotas_changed: set[int] = set()  # Owners to notify of quota updates on persist.
        self._handling: list[_Handling] = []  # Stack of active event handlers, innermost last.
        self._stubs: OrderedDict[int, tuple[DB, int, typecheck.Stub]] = OrderedDict()
        # Per-player LRU cache of dynamic display names returned by get_display_name().
        self._shown: dict[int, OrderedDict[int, str]] = {}
        # Per-run cache of resolved display names: oid -> {player_id: (name, shown_or_None)}.
        self._named: dict[int, dict[int, tuple[str, str | None]]] = {}
        self._named_at = 0  # DB version corresponding to `_named`.
        # Version-keyed caches of prototype IDs, object kinds, display-name flags, and stored names.
        self._protos: tuple[int, tuple[int | None, int | None, int | None]] | None = None
        self._facts_at = -1
        self._kinds: dict[int, str] = {}
        self._self_named: dict[int, bool] = {}
        self._written: dict[int, str] = {}
        self._calling_as: int | None = None  # Target player passed to the next get_display_name() call.
        self._failed: dict[str, list] = {}  # Text parts from fail(Text(...)), keyed by plain message.
        self._recall: dict[int, Recall] = {}  # Per-player pronouns, last line, question, and oops state.
        self._where: dict[int, dict] = {}  # Last location event sent per player (for deduplication).
        self._calls = {name: getattr(self, name) for name in HOST_CALLS}
        self._arity = {name: _arity(fn) for name, fn in self._calls.items()}

    @classmethod
    def load(
        cls,
        store: Store,
        runtime: Runtime,
        clock: Callable[[], float] = time.time,
        *,
        quotas: Quotas | None = None,
        sizes: Sizes | None = None,
    ) -> Server:
        """Load a ``Server`` from ``store``, including all waiting tasks and recurring schedules."""
        db = store.load()
        db.tasks = store.all_tasks()  # store.load() loads only suspended tasks, not scheduled forks.
        server = cls(db, runtime, store, clock, quotas=quotas, sizes=sizes)
        server.schedules = {(s["obj"], s["verb"]): s for s in store.all_schedules()}
        return server
