"""Which US session a moment belongs to.

**The bug these were written after**: the archive ran on a Sydney machine and
stamped rows with the local date. The US close falls the next morning here, so
every row named a session it did not come from. The cases below are the real
ones -- a Sydney morning run, on both sides of both countries' daylight-saving
changeovers, which is where an hours-offset constant would quietly fail.
"""

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from market_lab.data.us_sessions import EASTERN, last_session, session_of

SYDNEY = ZoneInfo("Australia/Sydney")


def _sydney(y, m, d, hh=9, mm=0) -> dt.datetime:
    return dt.datetime(y, m, d, hh, mm, tzinfo=SYDNEY)


# ------------------------------------------------ the case that caused this
def test_a_sydney_morning_run_names_the_previous_new_york_day():
    """09:00 Thursday in Sydney is 19:00 Wednesday in New York -- after the
    close, so the quotes are Wednesday's. Naming them Thursday, which is what
    `date.today()` did, dates every price in the archive a day early."""
    assert last_session(_sydney(2026, 9, 24)) == dt.date(2026, 9, 23)


@pytest.mark.parametrize("when,expected", [
    # Sydney on standard time, New York on daylight time: 14 hours apart.
    (_sydney(2026, 9, 29), dt.date(2026, 9, 28)),
    # Sydney has gone to daylight time (Oct 4), New York has not: 15 hours.
    (_sydney(2026, 10, 6), dt.date(2026, 10, 5)),
    # New York has left daylight time (Nov 1) and Sydney is still on it: 16.
    (_sydney(2026, 11, 10), dt.date(2026, 11, 9)),
])
def test_the_answer_holds_across_both_countries_changeovers(when, expected):
    """The Sydney-to-New-York offset moves between 14 and 16 hours over the
    year. A constant offset -- the obvious shortcut -- is wrong for months at
    a time, and wrong in a way nobody would notice until the archive was
    being read back."""
    assert last_session(when) == expected


# ------------------------------------------------------------------ weekends
def test_a_saturday_morning_run_names_friday():
    """The Saturday slot exists precisely to catch the US Friday close."""
    assert last_session(_sydney(2026, 9, 26)) == dt.date(2026, 9, 25)


def test_a_weekend_in_new_york_rolls_back_to_friday():
    for day in (dt.date(2026, 9, 26), dt.date(2026, 9, 27)):    # Sat, Sun
        moment = dt.datetime.combine(day, dt.time(12, 0), tzinfo=EASTERN)
        assert last_session(moment) == dt.date(2026, 9, 25)


def test_a_monday_morning_in_sydney_still_names_friday():
    """Nothing has closed since -- Monday 09:00 Sydney is Sunday evening in
    New York."""
    assert last_session(_sydney(2026, 9, 28)) == dt.date(2026, 9, 25)


# --------------------------------------------------------------- the close
def test_before_the_close_the_last_completed_session_is_yesterday():
    """Deliberately the last *completed* session. A run at 09:00 New York is
    looking at yesterday's closing prices, and dating them today would be the
    same error this module exists to fix, only smaller."""
    morning = dt.datetime(2026, 9, 23, 9, 30, tzinfo=EASTERN)

    assert last_session(morning) == dt.date(2026, 9, 22)


def test_after_the_close_it_is_today():
    evening = dt.datetime(2026, 9, 23, 16, 30, tzinfo=EASTERN)

    assert last_session(evening) == dt.date(2026, 9, 23)


def test_the_boundary_is_the_close_itself():
    assert last_session(dt.datetime(2026, 9, 23, 15, 59, tzinfo=EASTERN)) == dt.date(2026, 9, 22)
    assert last_session(dt.datetime(2026, 9, 23, 16, 0, tzinfo=EASTERN)) == dt.date(2026, 9, 23)


# ----------------------------------------------------------------- lateness
def test_a_late_run_names_the_same_session_as_a_prompt_one():
    """A launchd job fires on wake after a slept-through schedule, so this is
    reachable in normal use. Both of these are looking at Wednesday's close."""
    prompt = dt.datetime(2026, 9, 23, 19, 0, tzinfo=EASTERN)
    late = dt.datetime(2026, 9, 24, 9, 0, tzinfo=EASTERN)

    assert last_session(prompt) == last_session(late) == dt.date(2026, 9, 23)


def test_a_naive_or_explicit_instant_both_work():
    """`session_of` is the form the migration uses, reading a stored
    timestamp rather than the clock."""
    assert session_of(dt.datetime(2026, 9, 23, 20, 0, tzinfo=dt.timezone.utc)) == dt.date(2026, 9, 23)
