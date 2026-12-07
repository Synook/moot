"""Five-field UTC cron expression parser and matcher using only the standard library.

Format::

    minute  hour  day-of-month  month  day-of-week
    0-59    0-23  1-31          1-12   0-7 (0 and 7 are Sunday)

Each field is ``*`` or a comma-separated list of numbers (``n``), ranges
(``a-b``), or stepped items (``*/s``, ``a-b/s``, ``n/s``). Named months/days
(e.g. ``mon``) and macros (e.g. ``@daily``) are not supported.

Matching follows standard cron semantics: if both day-of-month and day-of-week
are restricted (neither starts with ``*``), a date matches when either matches;
otherwise both fields must match.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_NUMBER = re.compile(r"[0-9]+")

# Maximum lookahead for next_after. Any valid expression matches well within
# this bound: the longest wait is Feb 29 on a specific weekday (28 or 40 years).
_HORIZON_YEARS = 100

# Field metadata as (name, min, max), in field order.
_FIELDS = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day of month", 1, 31),
    ("month", 1, 12),
    ("day of week", 0, 7),
)

# Maximum days in each month (including Feb 29 for leap years).
_MONTH_DAYS = {1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}


class CronError(ValueError):
    """Raised when a cron expression is invalid or can never match."""


@dataclass(frozen=True)
class Cron:
    """Parsed five-field cron expression storing allowed values per field."""

    text: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 is Sunday
    any_day: bool  # True if day-of-month field starts with '*'
    any_weekday: bool  # True if day-of-week field starts with '*'

    def _day_matches(self, dt: datetime) -> bool:
        day = dt.day in self.days
        weekday = (dt.weekday() + 1) % 7 in self.weekdays  # datetime is Mon=0; cron is Sun=0
        if self.any_day or self.any_weekday:
            return day and weekday
        return day or weekday

    def matches(self, t: float) -> bool:
        """Return whether the UTC minute containing ``t`` (epoch seconds) matches."""
        dt = datetime.fromtimestamp(t, UTC)
        return (
            dt.minute in self.minutes
            and dt.hour in self.hours
            and dt.month in self.months
            and self._day_matches(dt)
        )

    def next_after(self, t: float) -> float:
        """Return the next matching UTC minute strictly after ``t`` (epoch seconds)."""
        dt = datetime.fromtimestamp(t, UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)
        last_year = dt.year + _HORIZON_YEARS
        while dt.year <= last_year:
            if dt.month not in self.months:
                dt = (dt.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
            elif not self._day_matches(dt):
                dt = dt.replace(hour=0, minute=0) + timedelta(days=1)
            elif dt.hour not in self.hours:
                dt = dt.replace(minute=0) + timedelta(hours=1)
            else:
                minute = min((m for m in self.minutes if m >= dt.minute), default=None)
                if minute is not None:
                    return dt.replace(minute=minute).timestamp()
                dt = dt.replace(minute=0) + timedelta(hours=1)
        raise CronError(f"{self.text!r} does not match within {_HORIZON_YEARS} years")

    def min_gap_secs(self) -> float:
        """Return the minimum possible interval in seconds between consecutive matches."""
        times = sorted(h * 60 + m for h in self.hours for m in self.minutes)
        gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
        gaps.append(times[0] + 24 * 60 - times[-1])  # overnight wrap-around gap
        return min(gaps) * 60.0


def _number(text: str, name: str, lo: int, hi: int) -> int:
    if not _NUMBER.fullmatch(text):
        raise CronError(f"{text!r} is not a number, in the {name} field")
    n = int(text)
    if not lo <= n <= hi:
        raise CronError(f"{n} is out of range for the {name} field ({lo}-{hi})")
    return n


def _field(text: str, name: str, lo: int, hi: int) -> frozenset[int]:
    values: set[int] = set()
    for item in text.split(","):
        span, slash, step_text = item.partition("/")
        step = 1
        if slash:
            if not _NUMBER.fullmatch(step_text) or int(step_text) == 0:
                raise CronError(f"{step_text!r} is not a step, in the {name} field")
            step = int(step_text)
        if span == "*":
            start, end = lo, hi
        elif "-" in span:
            a, _, b = span.partition("-")
            start, end = _number(a, name, lo, hi), _number(b, name, lo, hi)
            if start > end:
                raise CronError(f"{span!r} is a backwards range, in the {name} field")
        else:
            start = _number(span, name, lo, hi)
            end = hi if slash else start
        values.update(range(start, end + 1, step))
    return frozenset(values)


@functools.lru_cache(maxsize=256)
def parse(text: str) -> Cron:
    """Parse a five-field cron expression, raising ``CronError`` if invalid."""
    if not isinstance(text, str):
        raise CronError(f"a cron expression is a str, not {type(text).__name__}")
    fields = text.split()
    if len(fields) != len(_FIELDS):
        raise CronError(f"{text!r} has {len(fields)} fields, not five: minute hour day month weekday")
    minutes, hours, days, months, weekdays = (
        _field(f, name, lo, hi) for f, (name, lo, hi) in zip(fields, _FIELDS, strict=True)
    )
    weekdays = frozenset(d % 7 for d in weekdays)  # normalize Sunday (7 -> 0)
    cron = Cron(text, minutes, hours, days, months, weekdays, fields[2][0] == "*", fields[4][0] == "*")
    if cron.any_weekday and not any(min(days) <= _MONTH_DAYS[m] for m in months):
        raise CronError(f"{text!r} names no day that its months have")
    return cron
