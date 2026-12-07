"""Subprocess Monty worker pool configuration (``make_pool``, ``make_check_pool``).

Configures default worker counts, checkout timeouts, and warm-session sizing so
verb execution avoids cold process startup while keeping worker memory bounded.
"""

import importlib.util
import os
import sys
from typing import Any

from pydantic_monty import Monty

from moot.runtime.engine import DEFAULT_WARM_SESSIONS, DEFAULT_WARM_TEXT_SESSIONS


def _skip_absent(name: str) -> bool:
    """Cache a missing module as ``None`` in ``sys.modules`` so future imports fail immediately.

    Returns ``True`` if ``name`` was absent and cached. Modules already imported or
    discoverable via ``find_spec`` are left untouched.
    """
    if name in sys.modules:
        return False
    try:
        found = importlib.util.find_spec(name) is not None
    except ImportError:  # parent package is also missing
        found = False
    if not found:
        sys.modules[name] = None  # type: ignore[assignment]  # negative import cache sentinel
    return not found


_skip_absent("opentelemetry.context")

# Workers a single task can hold simultaneously (active callee plus held caller).
TASK_WORKERS = 2

POOL_DEFAULTS: dict[str, Any] = {
    "min_processes": 1,
    "max_processes": max(8, os.cpu_count() or 1) + DEFAULT_WARM_SESSIONS + DEFAULT_WARM_TEXT_SESSIONS,
    "checkout_timeout": 30.0,
}

# Sessions served by a type-check worker before Monty recycles it to reclaim checker memory.
CHECKS_PER_WORKER = 32
CHECK_POOL: dict[str, Any] = {"max_processes": 2, "max_checkouts_per_worker": CHECKS_PER_WORKER}


def make_pool(**overrides: Any) -> Monty:
    """Create a ``Monty`` worker pool using ``POOL_DEFAULTS`` plus any ``overrides``.

    If a ``Runtime`` uses non-default ``warm_sessions`` or ``warm_text_sessions``,
    adjust ``max_processes`` accordingly (or size ``warm_text_sessions`` with
    ``warm_text_room``). Workers start when entering the pool's context manager.
    """
    return Monty(**{**POOL_DEFAULTS, **overrides})


def warm_text_room(max_processes: int | None = None) -> int:
    """Return how many warm ``Text`` sessions fit in a pool of ``max_processes`` workers.

    Defaults to ``POOL_DEFAULTS["max_processes"]``. Reserves slots for
    ``DEFAULT_WARM_SESSIONS`` and ``TASK_WORKERS`` so warm sessions never starve a task.
    """
    most = POOL_DEFAULTS["max_processes"] if max_processes is None else max_processes
    return max(0, min(DEFAULT_WARM_TEXT_SESSIONS, most - DEFAULT_WARM_SESSIONS - TASK_WORKERS))


def make_check_pool(**overrides: Any) -> Monty:
    """Create the dedicated ``Monty`` pool for verb type-checking (``CHECK_POOL`` plus ``overrides``).

    In Monty 1.3.0, type-checking leaves memory retained inside the worker across
    subsequent sessions. Isolating checks on a small, frequently recycled pool keeps
    verb execution workers clean.
    """
    return make_pool(**{**CHECK_POOL, **overrides})
