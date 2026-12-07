"""World errors raised inside sandboxed verbs as Python exceptions."""

from moot.runtime.host import HostError


def counted(n: int, noun: str) -> str:
    """Format ``n`` with a singular or plural ``noun`` (e.g., ``1 object``, ``2 objects``)."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


class WorldError(HostError):
    exc_type = "RuntimeError"

    def __init__(self, message: str):
        super().__init__(type(self).exc_type, message)


class PermissionDenied(WorldError):
    exc_type = "PermissionError"


class CoreLocked(PermissionDenied):
    """Raised when attempting to modify a core object while the core is locked."""


class PropertyNotFound(WorldError):
    exc_type = "AttributeError"


class ReadOnlyProperty(WorldError):
    exc_type = "AttributeError"


class VerbNotFound(WorldError):
    exc_type = "AttributeError"


class InvalidObject(WorldError):
    exc_type = "ValueError"


class InvalidArgument(WorldError):
    exc_type = "TypeError"


class RecursiveMove(WorldError):
    exc_type = "ValueError"


class InvalidValue(WorldError):
    """Raised when an argument has a valid type but an unacceptable value."""

    exc_type = "ValueError"


class TaskNotFound(WorldError):
    """Raised when no waiting task or schedule matches the given ID."""

    exc_type = "ValueError"


class QuotaExceeded(WorldError):
    """Raised when an owner reaches their limit on objects, tasks, schedules, or messages."""

    exc_type = "PermissionError"


class AlreadyDefined(WorldError):
    """Raised when a property or verb name already exists on an object, ancestor, or descendant."""

    exc_type = "ValueError"


class InUse(WorldError):
    """Raised when an operation is blocked because an object is still referenced (e.g., has children)."""

    exc_type = "ValueError"


class Vetoed(WorldError):
    """Raised when an external mutation is rejected by a ``before_*`` event handler via ``fail()``."""

    exc_type = "PermissionError"
