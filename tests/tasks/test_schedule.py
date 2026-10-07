"""`next_run_after` across DST changeovers, weekday rules and windows."""

import datetime as dt
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from market_lab.tasks.schedule import describe, next_run_after, parse_schedule

UTC = dt.timezone.utc
SYD = ZoneInfo("Australia/Sydney")
NY = ZoneInfo("America/New_York")


def weekly(time="09:00", tz="Australia/Sydney", weekdays=(1, 2, 3, 4, 5)):
    return parse_schedule({"type": "weekly_at", "time": time, "tz": tz, "weekdays": list(weekdays)})


def test_weekly_fires_at_local_wall_clock_time():
    # Monday 2026-10-05 08:00 Sydney -> Tuesday 09:00 (Mon is not in Tue-Sat).
    after = dt.datetime(2026, 10, 5, 8, 0, tzinfo=SYD)
    got = next_run_after(weekly(), after).astimezone(SYD)
    assert (got.date(), got.hour, got.minute) == (dt.date(2026, 10, 6), 9, 0)


def test_weekly_is_strictly_after():
    at = dt.datetime(2026, 10, 6, 9, 0, tzinfo=SYD)
    got = next_run_after(weekly(), at).astimezone(SYD)
    assert got.date() == dt.date(2026, 10, 7)


def test_weekly_keeps_wall_clock_across_sydney_spring_forward():
    # Sydney moves from +10 to +11 on 2026-10-04 (first Sunday of October).
    before = next_run_after(weekly(weekdays=range(7)), dt.datetime(2026, 10, 2, 10, 0, tzinfo=SYD))
    after = next_run_after(weekly(weekdays=range(7)), before)
    after2 = next_run_after(weekly(weekdays=range(7)), after)
    for moment in (before, after, after2):
        assert moment.astimezone(SYD).hour == 9
    assert before.utcoffset() == dt.timedelta(0)            # stored in UTC
    assert (after2 - after) == dt.timedelta(hours=24)
    assert (after - before) == dt.timedelta(hours=23)       # the short day


def test_weekly_keeps_wall_clock_across_new_york_fall_back():
    # New York leaves EDT on 2026-11-01.
    s = weekly(time="16:15", tz="America/New_York", weekdays=range(7))
    first = next_run_after(s, dt.datetime(2026, 10, 30, 17, 0, tzinfo=NY))
    second = next_run_after(s, first)
    assert first.astimezone(NY).hour == second.astimezone(NY).hour == 16
    assert second - first == dt.timedelta(hours=25)


def test_interval_without_window_is_plain_step():
    s = parse_schedule({"type": "interval", "minutes": 30})
    start = dt.datetime(2026, 10, 7, 1, 0, tzinfo=UTC)
    assert next_run_after(s, start) == start + dt.timedelta(minutes=30)


def test_interval_window_jumps_to_next_open_not_off_grid():
    s = parse_schedule({"type": "interval", "minutes": 30,
                        "window": {"tz": "America/New_York", "start": "09:30", "end": "16:30"}})
    # Friday 16:15 NY: +30 is 16:45, outside -> Monday 09:30.
    got = next_run_after(s, dt.datetime(2026, 10, 9, 16, 15, tzinfo=NY)).astimezone(NY)
    assert (got.date(), got.hour, got.minute) == (dt.date(2026, 10, 12), 9, 30)
    # Inside the window it steps normally.
    got = next_run_after(s, dt.datetime(2026, 10, 12, 10, 0, tzinfo=NY)).astimezone(NY)
    assert (got.hour, got.minute) == (10, 30)


def test_naive_datetime_refused():
    with pytest.raises(ValueError):
        next_run_after(weekly(), dt.datetime(2026, 10, 7, 9, 0))


@pytest.mark.parametrize("raw", [
    {"type": "interval", "minutes": 5},
    {"type": "weekly_at", "time": "25:00", "tz": "Australia/Sydney"},
    {"type": "weekly_at", "time": "09:00", "tz": "Mars/Olympus"},
    {"type": "weekly_at", "time": "09:00", "tz": "UTC", "weekdays": []},
    {"type": "interval", "minutes": 60, "window": {"tz": "UTC", "start": "17:00", "end": "09:00"}},
    {"type": "cron", "expr": "* * * * *"},
])
def test_invalid_schedules_refused(raw):
    with pytest.raises((ValidationError, ValueError)):
        parse_schedule(raw)


def test_describe():
    assert describe(weekly()) == "09:00 Australia/Sydney, Tue–Sat"
    s = parse_schedule({"type": "interval", "minutes": 30,
                        "window": {"tz": "America/New_York", "start": "09:30", "end": "16:30"}})
    assert describe(s) == "every 30 min, 09:30–16:30 America/New_York, weekdays"
    assert describe(parse_schedule({"type": "interval", "minutes": 120})) == "every 2h"
