"""Unit tests for the five-field cron expression parser and matcher behind ``schedule(cron=...)``."""

from datetime import UTC, datetime

import pytest

from moot.world.cron import CronError, parse


def at(*args) -> float:
    return datetime(*args, tzinfo=UTC).timestamp()


def when(t: float) -> datetime:
    return datetime.fromtimestamp(t, UTC)


def test_star_and_steps():
    c = parse("*/5 * * * *")
    assert c.minutes == frozenset(range(0, 60, 5))
    assert c.hours == frozenset(range(24)) and c.months == frozenset(range(1, 13))
    assert parse("10-20/5 * * * *").minutes == {10, 15, 20}
    assert parse("50/4 * * * *").minutes == {50, 54, 58}  # start/step runs through max field value
    assert parse("0 */6 * * *").hours == {0, 6, 12, 18}


def test_lists_and_ranges():
    c = parse("0,30 9-11,14 1,15 1-3,12 *")
    assert c.minutes == {0, 30}
    assert c.hours == {9, 10, 11, 14}
    assert c.days == {1, 15}
    assert c.months == {1, 2, 3, 12}
    assert parse(" 5   4 * *  * ").minutes == {5}  # any whitespace separates fields


def test_day_of_week_counts_from_sunday_and_seven_is_sunday_too():
    assert parse("0 0 * * 0").weekdays == parse("0 0 * * 7").weekdays == {0}
    assert parse("0 0 * * 5-7").weekdays == {5, 6, 0}
    # 2026-10-25 is a Sunday, the 26th a Monday.
    assert parse("0 12 * * 0").matches(at(2026, 10, 25, 12, 0))
    assert not parse("0 12 * * 0").matches(at(2026, 10, 26, 12, 0))
    assert parse("0 12 * * 1-5").matches(at(2026, 10, 26, 12, 0, 59))  # seconds are ignored


def test_restricted_day_fields_match_either_and_a_star_defers_to_the_other():
    # When both day-of-month and day-of-week are restricted, either matches (standard cron OR).
    either = parse("0 0 1 * 1")
    assert either.matches(at(2026, 10, 1)) and either.matches(at(2026, 10, 26))  # Thu 1st and Mon 26th
    assert not either.matches(at(2026, 10, 27))
    # A wildcard-step field ('*/7') is unrestricted, so both fields must match (AND).
    both = parse("0 0 1-7 * */7")  # first Sunday of the month (Vixie cron semantics)
    assert both.matches(at(2026, 11, 1)) and not both.matches(at(2026, 11, 8))
    assert not both.matches(at(2026, 10, 1))  # 1st, but Thursday (not Sunday)


def test_next_run_is_the_first_matching_minute_strictly_after():
    every5 = parse("*/5 * * * *")
    assert when(every5.next_after(at(2026, 10, 25, 9, 2, 30))) == datetime(2026, 10, 25, 9, 5, tzinfo=UTC)
    assert when(every5.next_after(at(2026, 10, 25, 9, 5))) == datetime(2026, 10, 25, 9, 10, tzinfo=UTC)
    assert when(every5.next_after(at(2026, 10, 25, 23, 58))) == datetime(2026, 10, 26, 0, 0, tzinfo=UTC)

    weekdays = parse("30 9 * * 1-5")
    friday_evening = at(2026, 10, 30, 18, 0)
    assert when(weekdays.next_after(friday_evening)) == datetime(2026, 11, 2, 9, 30, tzinfo=UTC)

    new_year = parse("0 0 1 1 *")
    assert when(new_year.next_after(at(2026, 10, 25))) == datetime(2027, 1, 1, tzinfo=UTC)
    leap = parse("0 12 29 2 *")
    assert when(leap.next_after(at(2026, 10, 25))) == datetime(2028, 2, 29, 12, tzinfo=UTC)
    month_end = parse("0 0 31 * *")  # skips shorter months
    assert when(month_end.next_after(at(2026, 11, 1))) == datetime(2026, 12, 31, tzinfo=UTC)


def test_next_run_follows_every_match_in_order():
    c = parse("15,45 8-9 * * *")
    t, seen = at(2026, 10, 25, 0, 0), []
    for _ in range(5):
        t = c.next_after(t)
        seen.append(when(t).strftime("%d %H:%M"))
    assert seen == ["25 08:15", "25 08:45", "25 09:15", "25 09:45", "26 08:15"]


def test_the_least_gap_between_matches():
    assert parse("*/5 * * * *").min_gap_secs() == 300
    assert parse("* * * * *").min_gap_secs() == 60
    assert parse("0 9,17 * * *").min_gap_secs() == 8 * 3600  # 09:00 to 17:00
    assert parse("0 1,23 * * *").min_gap_secs() == 2 * 3600  # 23:00 to 01:00 the next day
    assert parse("0 0 1 * *").min_gap_secs() == 24 * 3600  # lower bound: at least 24 hours apart


@pytest.mark.parametrize(
    "text",
    [
        "* * * *",  # four fields
        "* * * * * *",  # six fields
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * * 13 *",
        "* * * * 8",
        "5-1 * * * *",  # reversed range
        "*/0 * * * *",
        "*/x * * * *",
        "a * * * *",
        "-1 * * * *",
        "1,,2 * * * *",
        "mon * * * *",
        "１ * * * *",  # non-ASCII full-width digit
        "0 0 30 2 *",  # February never has a 30th
        "0 0 31 4,6,9,11 *",
    ],
)
def test_bad_expressions_are_refused(text):
    with pytest.raises(CronError):
        parse(text)


def test_a_cron_error_is_a_value_error():
    with pytest.raises(ValueError, match="five"):
        parse("every minute")
    with pytest.raises(CronError):
        parse(None)
