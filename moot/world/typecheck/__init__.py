"""Verb type checking using Monty's bundled ty checker and world-derived stubs.

Submodules:
- ``stubs`` — per-object type stub generation and verb-source annotation.
- ``shadowing`` — static detection of bindings that shadow prelude or Python builtins.
- ``checker`` — ty execution, diagnostic translation, and frame-global / slot checks.
"""

from moot.world.typecheck.checker import (
    _person_message,
    check,
)
from moot.world.typecheck.shadowing import (
    BUILTIN_NAMES,
    CLASS,
    FUNCTION,
    GLOBAL,
    IMPORT,
    LOCAL,
    LOOP,
    PARAMETER,
    PYTHON_BUILTINS,
    VERB,
    _hidden_message,
)
from moot.world.typecheck.stubs import (
    FRAME_GLOBAL,
    GUARD,
    HIDDEN,
    OVERRIDE_SLOT,
    SHADOWED,
    STRICT,
    Stub,
    _contained,
    annotate,
    guarded,
    make_stub,
    plain,
    unquoted,
)

__all__ = [
    "BUILTIN_NAMES",
    "CLASS",
    "FRAME_GLOBAL",
    "FUNCTION",
    "GLOBAL",
    "GUARD",
    "HIDDEN",
    "IMPORT",
    "LOCAL",
    "LOOP",
    "OVERRIDE_SLOT",
    "PARAMETER",
    "PYTHON_BUILTINS",
    "SHADOWED",
    "STRICT",
    "VERB",
    "Stub",
    "_contained",
    "_hidden_message",
    "_person_message",
    "annotate",
    "check",
    "guarded",
    "make_stub",
    "plain",
    "unquoted",
]
