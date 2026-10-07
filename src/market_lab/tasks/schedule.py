"""When a task runs.

**Two shapes, and no cron.** cs_alerts schedules by fixed interval only,
which cannot say "09:00 Sydney on the mornings after a US session" -- the
option archive's actual need. Cron could, but it is not installed here and
every v1 schedule fits one of two rules:

- `interval` -- every N minutes, optionally only inside a daily window
  ("every 30 minutes while the US market is open").
- `weekly_at` -- a local time on chosen weekdays, in a named timezone.

Both are computed with `zoneinfo`, which knows both countries' daylight-saving
changeovers. That is the whole difficulty: Sydney sits 14, 15 or 16 hours
from New York depending on which has changed clocks, and a fixed UTC offset
is wrong for weeks at a time twice a year. `data/us_sessions.py` handles the
same problem the same way and is tested across those boundaries.

Everything is stored and compared in UTC; a timezone only ever enters to
turn a local rule into an instant.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _parse_hhmm(value: str) -> dt.time:
    try:
        hour, minute = (int(part) for part in value.split(":"))
        return dt.time(hour, minute)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"time must be HH:MM, not {value!r}") from exc


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone {name!r}") from exc


class Window(BaseModel):
    """A daily local-time window, on chosen weekdays (0 = Monday)."""

    tz: str
    start: str
    end: str
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])

    @field_validator("tz")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        _zone(v)
        return v

    @field_validator("start", "end")
    @classmethod
    def _check_time(cls, v: str) -> str:
        _parse_hhmm(v)
        return v

    @field_validator("weekdays")
    @classmethod
    def _check_days(cls, v: list[int]) -> list[int]:
        if not v or any(d < 0 or d > 6 for d in v):
            raise ValueError("weekdays must be 0 (Mon) .. 6 (Sun), at least one")
        return sorted(set(v))

    @model_validator(mode="after")
    def _ordered(self) -> "Window":
        if _parse_hhmm(self.start) >= _parse_hhmm(self.end):
            raise ValueError("window start must be before its end (overnight windows are not supported)")
        return self

    def contains(self, moment: dt.datetime) -> bool:
        local = moment.astimezone(_zone(self.tz))
        return (local.weekday() in self.weekdays
                and _parse_hhmm(self.start) <= local.time() < _parse_hhmm(self.end))

    def next_open(self, after: dt.datetime) -> dt.datetime:
        """The next window start strictly after `after`."""
        return _next_local(after, _parse_hhmm(self.start), self.weekdays, _zone(self.tz))


class IntervalSchedule(BaseModel):
    type: Literal["interval"] = "interval"
    minutes: int = Field(ge=15, le=10080)
    window: Window | None = None


class WeeklySchedule(BaseModel):
    type: Literal["weekly_at"] = "weekly_at"
    time: str
    tz: str
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])

    @field_validator("time")
    @classmethod
    def _check_time(cls, v: str) -> str:
        _parse_hhmm(v)
        return v

    @field_validator("tz")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        _zone(v)
        return v

    @field_validator("weekdays")
    @classmethod
    def _check_days(cls, v: list[int]) -> list[int]:
        if not v or any(d < 0 or d > 6 for d in v):
            raise ValueError("weekdays must be 0 (Mon) .. 6 (Sun), at least one")
        return sorted(set(v))


Schedule = Annotated[Union[IntervalSchedule, WeeklySchedule], Field(discriminator="type")]


class _ScheduleBox(BaseModel):
    schedule: Schedule


def parse_schedule(raw: dict) -> IntervalSchedule | WeeklySchedule:
    return _ScheduleBox(schedule=raw).schedule


def _utc(moment: dt.datetime) -> dt.datetime:
    if moment.tzinfo is None:
        raise ValueError("schedule arithmetic needs an aware datetime")
    return moment.astimezone(dt.timezone.utc)


def _next_local(after: dt.datetime, at: dt.time, weekdays: list[int], zone: ZoneInfo) -> dt.datetime:
    """The first `at` on one of `weekdays`, local to `zone`, strictly after `after`.

    Built from the local *date* and then localised, rather than by adding
    hours to an instant -- adding 24h across a changeover lands an hour off
    the wall-clock time the user asked for.
    """
    local_after = after.astimezone(zone)
    for offset in range(0, 9):
        day = local_after.date() + dt.timedelta(days=offset)
        if day.weekday() not in weekdays:
            continue
        candidate = dt.datetime.combine(day, at).replace(tzinfo=zone)
        # A wall-clock time inside a spring-forward gap does not exist; the
        # round trip through UTC moves it to the first real instant after.
        candidate = candidate.astimezone(dt.timezone.utc)
        if candidate > _utc(after):
            return candidate
    raise ValueError("no matching weekday in the next week")   # unreachable with >=1 weekday


def next_run_after(schedule: IntervalSchedule | WeeklySchedule, after: dt.datetime) -> dt.datetime:
    """The next instant this schedule fires, strictly after `after`, in UTC."""
    after = _utc(after)
    if isinstance(schedule, WeeklySchedule):
        return _next_local(after, _parse_hhmm(schedule.time), schedule.weekdays, _zone(schedule.tz))

    step = dt.timedelta(minutes=schedule.minutes)
    candidate = after + step
    window = schedule.window
    if window is None or window.contains(candidate):
        return candidate
    # Outside the window: the next slot is the window's next opening, not
    # "after + step" repeatedly until one lands inside -- that would fire at
    # an arbitrary minute past the open depending on where the grid fell.
    return window.next_open(after)


def describe(schedule: IntervalSchedule | WeeklySchedule) -> str:
    """The schedule in words, for the task list."""
    def days(ds: list[int]) -> str:
        if ds == [0, 1, 2, 3, 4]:
            return "weekdays"
        if ds == [1, 2, 3, 4, 5]:
            return "Tue–Sat"
        if len(ds) == 7:
            return "every day"
        return ", ".join(WEEKDAY_NAMES[d] for d in ds)

    if isinstance(schedule, WeeklySchedule):
        return f"{schedule.time} {schedule.tz}, {days(schedule.weekdays)}"
    every = (f"every {schedule.minutes // 60}h" if schedule.minutes % 60 == 0
             else f"every {schedule.minutes} min")
    if schedule.window:
        w = schedule.window
        return f"{every}, {w.start}–{w.end} {w.tz}, {days(w.weekdays)}"
    return every
