"""Server-side Python formatting for verb source using Ruff (`POST /api/format`).

Formats single verb bodies on demand and reports exact syntax-error line numbers
back to the browser editor.
"""

from __future__ import annotations

import functools
import re
import subprocess

from ruff import find_ruff_bin

LINE_LENGTH = 88
TARGET = "py312"
TIME_LIMIT = 5.0  # seconds before terminating the Ruff subprocess
FILENAME = "verb.py"  # virtual filename reported in Ruff diagnostics

# Matches syntax-error locations such as "Failed to parse verb.py:3:5: ...".
_SYNTAX = re.compile(r"Failed to parse " + re.escape(FILENAME) + r":(\d+):\d+:")


class FormatError(Exception):
    """Base exception raised when Ruff fails to format verb source."""


class SyntaxProblem(FormatError):
    """Raised when Ruff rejects unparseable source; ``line`` is the 1-based error line, if reported."""

    def __init__(self, line: int | None):
        super().__init__(f"syntax error on line {line}")
        self.line = line


class TookTooLong(FormatError):
    """Raised when Ruff exceeds the formatting timeout."""


class Unformattable(FormatError):
    """Raised when Ruff fails for non-syntax reasons (e.g., invalid UTF-8 or excessive nesting)."""


class NotRunnable(FormatError):
    """Raised when the Ruff binary cannot be executed."""


@functools.cache
def ruff_binary() -> str:
    """Return the path to the bundled Ruff executable."""
    return find_ruff_bin()


def command(binary: str) -> list[str]:
    """Build the Ruff command line for formatting verb source from stdin."""
    return [
        binary,
        "format",
        "--isolated",
        "--line-length",
        str(LINE_LENGTH),
        "--target-version",
        TARGET,
        "--stdin-filename",
        FILENAME,
        "-",
    ]


def format_source(source: str, *, time_limit: float = TIME_LIMIT) -> str:
    """Format ``source`` with Ruff while preserving its trailing-newline style.

    Raises ``SyntaxProblem`` on syntax errors, ``TookTooLong`` on timeout,
    ``Unformattable`` on other Ruff errors, or ``NotRunnable`` if Ruff cannot start.
    Blocks while Ruff runs, so callers should run it in a worker thread.
    """
    try:
        given = source.encode("utf-8")
    except UnicodeEncodeError:  # e.g. lone surrogates, which JSON allows but UTF-8 rejects
        raise Unformattable("the source is not valid UTF-8") from None
    try:
        binary = ruff_binary()
        done = subprocess.run(
            command(binary), input=given, capture_output=True, timeout=time_limit, env={}, check=False
        )
    except subprocess.TimeoutExpired:
        raise TookTooLong(f"Ruff took more than {time_limit:g} seconds") from None
    except OSError as e:  # find_ruff_bin's RuffNotFound subclasses FileNotFoundError
        raise NotRunnable(str(e)) from None
    if done.returncode == 0:
        try:
            return _ending(source, done.stdout.decode("utf-8"))
        except UnicodeDecodeError:
            raise Unformattable("Ruff wrote something that is not UTF-8") from None
    said = done.stderr.decode("utf-8", "replace")
    found = _SYNTAX.search(said)
    if found:
        raise SyntaxProblem(int(found.group(1)))
    if "Failed to parse" in said:
        raise SyntaxProblem(None)
    raise Unformattable(f"Ruff ended with status {done.returncode}")


def _ending(source: str, formatted: str) -> str:
    """Match ``formatted``'s trailing newline to ``source``.

    Ruff always appends a trailing newline; stripping it when ``source`` had none
    avoids spurious trailing diffs.
    """
    if source.endswith("\n") or not formatted:
        return formatted
    return formatted.rstrip("\r\n")
