"""Contract between the sandboxed runtime (``moot.runtime``) and the world host (``moot.world``).

Defines the ``Host`` protocol, ``HostError``, ``VerbError``, ``SuspendTask``,
``FailTask``, and ``FAILURE`` (the ``SystemExit`` alias used by ``fail()``).
Keeps ``moot.runtime`` decoupled from world permissions, storage, and networking.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from moot.runtime.engine import Frame, Task

# Sandbox exception type raised by fail() (aliased as Failure in the prelude).
FAILURE = "SystemExit"


class HostError(Exception):
    """Error raised inside the calling verb as ``exc_type(message)``.

    ``exc_type`` must match one of Monty's built-in exception types
    (``pydantic_monty.ExcType``); unrecognized names fall back to ``RuntimeError``.
    """

    def __init__(self, exc_type: str, message: str):
        super().__init__(message)
        self.exc_type = exc_type
        self.message = message


class VerbError(HostError):
    """Exception thrown into a host-call generator when a verb it invoked fails.

    Attributes:
    - ``traceback``: formatted traceback report for the host to deliver.
    - ``frame``: originating frame where the error first occurred (``Task.error_frame``).
    - ``line``: source line number in ``frame``, if known (``Task.error_line``).
    - ``trace``: per-frame ``(frame, traceback_text)`` list for
      ``moot.runtime.engine.trace_report``.

    If the generator lets ``VerbError`` propagate, it is raised in the calling verb
    like any other ``HostError``.
    """

    def __init__(
        self,
        exc_type: str,
        message: str,
        traceback: str,
        frame: Frame | None = None,
        line: int | None = None,
        trace: list[tuple[Frame, str]] | None = None,
    ):
        super().__init__(exc_type, message)
        self.traceback = traceback
        self.frame = frame
        self.line = line
        self.trace = trace


class SuspendTask(Exception):
    """Raised by ``Host.call`` to suspend the current task for ``seconds``."""

    def __init__(self, seconds: float):
        super().__init__(seconds)
        self.seconds = seconds


class FailTask(Exception):
    """Raised by ``Host.call`` to abort the current task with ``message``."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class Host(Protocol):
    def call(self, fn: str, frame: Frame, args: list) -> Any:
        """Handle host function ``fn`` called by ``frame`` with decoded ``args``.

        ``args`` are untrusted and must be validated for arity and types. Returns
        either a direct result value or a generator that yields nested verb calls
        before returning.
        """
        ...

    def start_verb(self, task: Task, frame: Frame, oid: Any, verb: Any, args: list, kwargs: dict) -> Frame:
        """Resolve, permission-check, and start ``verb`` on ``oid`` via ``Runtime.start_frame``.

        ``oid`` and ``verb`` are untrusted. Raise ``HostError`` to refuse the call.
        """
        ...

    def start_inherited(self, task: Task, frame: Frame, args: list, kwargs: dict) -> Frame:
        """Start the parent verb overridden by ``frame`` for ``inherited()``, like ``start_verb``."""
        ...

    def output(self, task: Task, frame: Frame, text: str) -> None:
        """Deliver printed ``text`` from ``frame`` (may span multiple lines). Must not raise."""
        ...
