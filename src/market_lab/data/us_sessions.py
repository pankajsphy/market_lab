"""Which US trading session a moment in time belongs to.

**Written because the archive was dating every row one day ahead.** The
archiver runs on a Sydney machine and stamped rows with `dt.date.today()` --
the local date. The US close is 16:00 New York, which lands the *next*
morning in Sydney, so a Tuesday-morning run recorded Monday's closing quotes
under Tuesday's date. Every row in the archive named a session it did not come
from, which is exactly the question the archive exists to answer later.

**Stdlib `zoneinfo`, not `pytz`.** Parts of this repo use pytz, but pytz is
not a declared dependency -- it arrives transitively -- and relying on it is
the same latent break that keeps scipy out of the options package. `zoneinfo`
ships with Python and knows the same tz database, including both countries'
daylight-saving changeovers, which is the whole difficulty here: the Sydney
offset from New York moves between 14, 15 and 16 hours over the year.

**No holiday calendar, and that is a real limitation.** This repo has none --
it tolerates holidays everywhere rather than enumerating them. So a run on
the evening of a US holiday will name that holiday as the session, when the
quotes actually came from the previous trading day. Weekends are handled
because they are arithmetic; holidays are not, and the archive's gap report
already says plainly that a missing weekday and a holiday cannot be told
apart without a calendar.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")

# Regular-hours close. Quotes fetched after this reflect today's session;
# before it, the last completed session is the previous trading day. The
# half-day closes around Thanksgiving and Christmas are ignored for the same
# reason holidays are -- there is no calendar to know them from.
CLOSE = dt.time(16, 0)


def _previous_weekday(day: dt.date) -> dt.date:
    day -= dt.timedelta(days=1)
    while day.weekday() >= 5:
        day -= dt.timedelta(days=1)
    return day


def last_session(at: dt.datetime | None = None) -> dt.date:
    """The most recent US session whose close has already happened.

    This is the date option quotes fetched *now* belong to. It is deliberately
    the last **completed** session rather than "today in New York": a run
    before the close is looking at yesterday's closing prices, and dating them
    today would be the same class of error this module exists to fix, just
    smaller.

    Robust to a late run, which matters because a launchd job fires on wake
    after a slept-through schedule. Whether the archiver runs at 19:00 New
    York or at 09:00 the following morning, the answer is the same session --
    the one whose close is most recently behind us.
    """
    moment = (at or dt.datetime.now(dt.timezone.utc)).astimezone(EASTERN)
    day = moment.date()

    if day.weekday() >= 5:                       # Saturday or Sunday
        return _previous_weekday(day + dt.timedelta(days=1))
    if moment.time() < CLOSE:
        return _previous_weekday(day)
    return day


def session_of(at: dt.datetime) -> dt.date:
    """`last_session` for an explicit instant -- the form a migration wants,
    where the moment comes from a stored timestamp rather than the clock."""
    return last_session(at)
