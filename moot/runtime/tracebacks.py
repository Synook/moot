"""Traceback trimming, line-number remapping, and formatting for Monty verb frames."""

from __future__ import annotations

import re
import traceback
from collections.abc import Callable, Sequence
from typing import Any, cast

from pydantic_monty import MontyCrashedError, MontyError

from moot.runtime.host import HostError
from moot.runtime.models import (
    _FRAME,
    _HEADER,
    _LIMIT_ERRORS,
    _ON_DEMAND_LINE,
    _PRELUDE_FILE,
    _PRELUDE_INPUT,
    _SUSPENSION_LIMIT,
    _VERB_FILE,
    _VERB_INPUT,
    _VERB_LINE,
    EXC_TYPES,
    Fault,
    Frame,
)
from moot.runtime.prelude import ENTRY, syntax_hint, with_hint


def _line_map(line_map: Sequence[int], code: str, source: str, entry: str) -> list[int]:
    """Extend ``line_map`` for ``code`` to cover the appended ``entry`` call.

    Assigns ``entry`` lines consecutive numbers after the last line of ``source``,
    matching unrewritten source layout.
    """
    lines = code.count("\n") + 1
    end = source.rstrip("\n").count("\n") + 1
    line_map = list(line_map[:lines])
    line_map += [end] * (lines - len(line_map))
    return line_map + list(range(end + 1, end + 1 + entry.count("\n")))


def _on_demand_line(n: int, line_map: list[int] | None) -> bool:
    """Return ``True`` if 1-based line ``n`` of the verb feed belongs to on-demand prelude code."""
    return line_map is not None and 0 < n <= len(line_map) and line_map[n - 1] == _ON_DEMAND_LINE


def _trim(text: str, line_map: list[int] | None = None) -> str:
    """Strip internal runtime frames from a Monty traceback.

    Removes prelude frames, on-demand definitions prepended to the verb feed (identified
    via ``line_map``), and the synthetic ``ENTRY`` call frame, plus any orphaned header.
    """
    lines = text.split("\n")
    kept: list[str] = []
    i = 0
    while i < len(lines):
        found = _FRAME.match(lines[i])
        end = i + 1
        while found and end < len(lines) and lines[end].startswith("    "):
            end += 1  # include indented source and caret lines belonging to this frame
        block = lines[i:end]
        entry = found is not None and found.group(3) == "<module>" and block[1:2] == [f"    {ENTRY}"]
        prelude = found is not None and (
            found.group(1) == _PRELUDE_INPUT
            or (found.group(1) == _VERB_INPUT and _on_demand_line(int(found.group(2)), line_map))
        )
        if not (prelude or entry):
            kept.extend(block)
        i = end
    return "\n".join(
        line
        for n, line in enumerate(kept)
        if line != _HEADER or (n + 1 < len(kept) and _FRAME.match(kept[n + 1]))
    )


def _relabel(
    text: str, label: str, line_map: list[int] | None = None, written: dict[int, str] | None = None
) -> str:
    """Replace synthetic Monty filenames with ``label`` and remap rewritten lines to source.

    When ``written`` provides the author's original line text for a rewritten line,
    substitutes it for the generated code and drops caret markers that pointed into the
    rewritten expression. Leaves the final exception line unchanged.
    """
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        m = _VERB_LINE.match(lines[i])
        if m is None:
            out.append(lines[i])
            i += 1
            continue
        n = int(m.group(2))
        if line_map is not None and 0 < n <= len(line_map):
            n = line_map[n - 1]
        out.append(f'{m.group(1)}File "{label}", line {n}' + lines[i][m.end() :])
        i += 1
        quoted = i < len(lines) and lines[i].startswith("    ") and not _FRAME.match(lines[i])
        own = (written or {}).get(n)
        if quoted and own is not None and lines[i].strip() != own:
            out.append(lines[i][: len(lines[i]) - len(lines[i].lstrip())] + own)
            i += 1
            while i < len(lines) and lines[i].strip() and not lines[i].strip().strip("~^"):
                i += 1  # drop caret/tilde underline markers pointing into the rewritten line
    text = "\n".join(out)
    return text.replace(_VERB_FILE, f'File "{label}"').replace(_PRELUDE_FILE, 'File "<prelude>"')


def _written(code: str, line_map: list[int], listing: list[str], offset: int) -> dict[int, str]:
    """Build a map of original stripped source lines that differ from the fed ``code``.

    Keys are traceback line numbers from ``line_map``; line ``n`` maps to
    ``listing[n - 1 + offset]``. Used by ``_relabel()`` to quote original source.
    """
    fed = code.split("\n")
    out: dict[int, str] = {}
    for i, n in enumerate(line_map[: len(fed)]):
        at = n - 1 + offset
        if 0 <= at < len(listing) and fed[i].strip() != listing[at].strip() and listing[at].strip():
            out[n] = listing[at].strip()
    return out


def _source_fault(e: Exception, label: str, source: str = "") -> Fault:
    """Build a ``Fault`` for verb ``source`` rejected during rewriting before execution.

    For syntax errors, appends a ``syntax_hint()`` when the source contains an object-ID
    comment such as ``look(#23)``.
    """
    if isinstance(e, SyntaxError):
        e.filename = label
        text = "".join(traceback.format_exception_only(e)).rstrip("\n")
        return Fault(with_hint(text, syntax_hint(source)), "SyntaxError", str(e), line=e.lineno)
    if isinstance(e, RecursionError):
        message = f"{label} is nested too deeply to run"
        return Fault(f"RecursionError: {message}", "RecursionError", message)
    message = f"{label}, {e}"
    where = _REWRITE_LINE.match(str(e))  # extract line number from rewriter NotImplementedError
    line = int(where.group(1)) if where else None
    return Fault(f"{type(e).__name__}: {message}", type(e).__name__, message, line=line)


_REWRITE_LINE = re.compile(r"line (\d+):")


def _verb_line(e: MontyError, frame: Frame) -> int | None:
    """Return the innermost source line number in ``e``'s traceback belonging to the verb itself."""
    tb_fn = getattr(e, "traceback", None)
    if tb_fn is None:
        return None
    lines = [
        f.line
        for f in tb_fn()
        if f.filename == _VERB_INPUT
        and not _on_demand_line(f.line, frame.line_map)
        and not (f.function_name == "<module>" and (f.source_line or "").strip() == ENTRY)
    ]
    if not lines:
        return None
    n = lines[-1]
    if frame.line_map is not None and 0 < n <= len(frame.line_map):
        n = frame.line_map[n - 1]
    return n


def _fault(e: MontyError, frame: Frame) -> Fault:
    label = frame.label
    if isinstance(e, MontyCrashedError):
        # Worker crashes (limit overrun, OOM, or stack overflow) are always fatal
        # so callers cannot catch them and spawn repeated crashes.
        message = f"the worker running {label} crashed: {e}"
        return Fault(f"RuntimeError: {message}", "RuntimeError", message, fatal=True)
    exc = e.exception()
    exc_type, message = type(exc).__name__, str(exc)
    fatal = exc_type in _LIMIT_ERRORS or (
        exc_type == "RuntimeError" and _SUSPENSION_LIMIT.fullmatch(message) is not None
    )
    displayed = cast(Any, e).display("traceback")
    text = _relabel(_trim(displayed, frame.line_map), label, frame.line_map, frame.written)
    return Fault(text, exc_type, message, fatal, line=_verb_line(e, frame))


def _stack(frames: list[Frame]) -> str:
    """Format the call stack from top frame outward, collapsing consecutive recursive frames."""
    *callers, top = [f.label for f in frames]
    runs: list[list] = []
    for label in reversed(callers):
        if runs and runs[-1][0] == label:
            runs[-1][1] += 1
        else:
            runs.append([label, 1])
    if not runs:
        return top
    return f"{top} (called from {', '.join(label if n == 1 else f'{label} x{n}' for label, n in runs)})"


def _join(traces: list[str]) -> str:
    """Join per-frame tracebacks (innermost first) into one propagation report.

    Consecutive identical frames (from recursive verb calls) are collapsed with a repeat
    count so the report still ends with the exception line.
    """
    runs: list[list] = []
    for text in traces:
        if runs and runs[-1][0] == text:
            runs[-1][1] += 1
        else:
            runs.append([text, 1])
    return "\n\nThe above exception propagated to the calling verb:\n\n".join(
        text if n == 1 else f"[{n} nested verb frames, each with this traceback:]\n\n{text}"
        for text, n in runs
    )


def trace_report(trace: Sequence[tuple[Frame, str]], shown: Callable[[Frame], bool]) -> str:
    """Join ``trace`` frames like ``_join()``, redacting frames where ``shown(frame)`` is false."""
    return _join(
        [text if shown(frame) else f"{frame.label}, whose source you may not read" for frame, text in trace]
    )


def _exception(exc_type: str, message: str) -> dict:
    """Build a Monty resume payload that raises ``exc_type(message)`` in the paused frame."""
    return {"exc_type": exc_type if exc_type in EXC_TYPES else "RuntimeError", "message": str(message)}


def _expect(fn: str, args: list, n: int) -> list:
    if len(args) != n:
        raise HostError("TypeError", f"{fn}() takes {n} arguments ({len(args)} given)")
    return args


def _check_verb_args(args: Any, kwargs: Any) -> None:
    if not isinstance(args, list) or not isinstance(kwargs, dict):
        raise HostError("TypeError", "verb arguments must be a list and a dict")


def _verb_request(fn: str, request: Any) -> tuple:
    """Validate and unpack a host-call generator yield as ``(oid, verb, args, kwargs)``."""
    if not (isinstance(request, tuple) and len(request) == 5 and request[0] == "call"):
        raise TypeError(f"{fn}() yielded {request!r}, not ('call', oid, verb, args, kwargs)")
    return request[1:]
