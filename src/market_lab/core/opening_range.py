"""Opening range breakouts: the first minutes of a session, and what breaks them.

BigBeluga's "Market Concepts" Lesson 17. An opening range is *"the price range
created during the first 15 to 60 minutes of a major trading session"*, and
the premise is that *"whoever wins the opening range battle often sets the
tone for the rest of the session."*

Four rules from the lesson, and each is a line of code rather than a note:

* **Let the range form fully.** "Entering the break too early" is the first
  mistake named, so no break is reported before `formed_at`, which is the
  close of the last bar inside the range window.
* **"A drifting break is a fake-out" -- measured, and it is not.**
  `momentum_atr` is how far past the edge the bar closed and `decisive` is
  that against a threshold, but **neither predicts anything tradeable**, and
  the naive measurement that says otherwise is an artifact. Judge a break by
  whether price closes back inside the range and drifting breaks look far
  worse (87% against 62%) -- but that comparison is close to arithmetic, since
  a bar that closed just past the edge is nearer the range and needs a smaller
  move to re-enter it. Judge adversity as a *fixed distance from the entry*
  instead and the gradient disappears: at 1.0 ATR against the break, every
  momentum band sits at 56-57% and the strongest breaks are worst at 65%.
  They are kept because they describe the break honestly, not because they
  grade it. See `docs/opening_range.md`.
* **The stop goes beyond the range, never inside it.** "Placing stops inside
  the range instead of beyond it" is another of the four named mistakes, so
  `stop` is the *opposite* edge and there is no parameter to tighten it.
* **A failed break is a signal, not a non-event.** "Failed breakouts
  (reversals back inside the range) become powerful reversal signals
  themselves", so a break that closes back inside is recorded with the
  reversal it implies rather than discarded.

**On session context, which this cannot fully honour.** The lesson
distinguishes Tokyo, London and New York -- "Tokyo isn't New York" -- and that
distinction belongs to a 24-hour market. The frames here are equities, one
session a day, so there is nothing to choose between. What survives is the
part that is measurable on any market: `width_atr` says whether *this*
session opened narrow or wide, which is the property the lesson is really
pointing at when it calls Tokyo ranges "narrower... less ideal for aggressive
breakouts".

Distinct from `core.sessions`, which only slices a frame into days, and from
`session_volume_profile`, which describes a whole session rather than its
first minutes. See `docs/bigbeluga_market_concepts_lessons.md`.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .sessions import split_into_sessions

# The lesson's own window: "the first 15 to 60 minutes", and step 1 of its
# workflow narrows that to "first 15-30 minutes". 30 is the midpoint of the
# range it actually recommends waiting for.
_DEFAULT_MINUTES = 30

# How far beyond the edge a bar must close, in ATR, to count as decisive
# rather than drifting. Set by measurement -- see docs.
_MIN_MOMENTUM_ATR = 0.10

# A session needs enough bars after the range for a break to mean anything.
# Two bars of range and one bar left is not a session anyone traded.
_MIN_BARS_AFTER = 4


@dataclass(kw_only=True)
class OpeningRange:
    """One session's opening range."""

    date: object
    high: float
    low: float
    # The close of the last bar inside the window. Nothing before this is a
    # break, because the range was still forming.
    formed_at: object
    bars: int
    session_bars: int
    # Range width in ATR. The measurable half of "Tokyo isn't New York": a
    # narrow open is the lesson's less-ideal case whatever the venue.
    width_atr: float | None = None


@dataclass(kw_only=True)
class OpeningRangeBreak:
    """A break of an opening range, and what became of it."""

    date: object  # the session
    direction: str  # "long" | "short" -- the direction of the break itself
    level: float  # the edge that broke
    # The opposite edge. The lesson names stops inside the range as a mistake,
    # so this is always the far side and there is no way to tighten it.
    stop: float
    break_at: object
    # How far beyond the edge the breaking bar closed, in ATR. The lesson's
    # "real momentum behind them" made into a number. **None when ATR is not
    # yet computable** -- during a frame's warm-up bars -- rather than 0.0,
    # which would read as "drifted through" and is a different claim.
    momentum_atr: float | None
    decisive: bool
    opening_range: OpeningRange

    # A break that closed back inside the range. "Powerful reversal signals
    # themselves" -- so this is recorded, not discarded.
    failed_at: object | None = None
    # Where the session actually went after the break, in ATR from the edge.
    excursion_atr: float | None = None

    @property
    def failed(self) -> bool:
        return self.failed_at is not None

    @property
    def reversal_direction(self) -> str:
        """The trade a failed break implies -- the opposite of the break."""
        return "short" if self.direction == "long" else "long"


def _bars_for(df: pd.DataFrame, minutes: int) -> int:
    """How many bars cover `minutes`, from the frame's own spacing.

    Derived rather than assumed: the same 30-minute range is two bars on a
    15-min frame and six on a 5-min one, and hardcoding either would silently
    measure a different range on the other.
    """
    if len(df) < 2:
        return 0
    spacing = pd.Series(df.index).diff().median()
    if pd.isna(spacing) or spacing <= pd.Timedelta(0):
        return 0
    per_bar = spacing.total_seconds() / 60.0
    return max(1, round(minutes / per_bar)) if per_bar > 0 else 0


def find_opening_ranges(
    df: pd.DataFrame, *, minutes: int = _DEFAULT_MINUTES, atr: pd.Series | None = None
) -> list[OpeningRange]:
    """One opening range per session in `df`, oldest first.

    Requires an intraday frame: on daily bars a "first 30 minutes" is the
    whole session and the answer would be the day's own range, which is not
    an opening range and would quietly look like one.
    """
    if df is None or df.empty:
        return []

    span = _bars_for(df, minutes)
    if span <= 0:
        return []

    out: list[OpeningRange] = []
    for session in split_into_sessions(df):
        frame = session.df
        # A range that is the whole session is not an opening range.
        if len(frame) < span + _MIN_BARS_AFTER:
            continue

        window = frame.iloc[:span]
        high, low = float(window["high"].max()), float(window["low"].min())

        width_atr = None
        if atr is not None:
            try:
                bar_atr = float(atr.loc[window.index[-1]])
                if bar_atr == bar_atr and bar_atr > 0:
                    width_atr = (high - low) / bar_atr
            except (KeyError, TypeError, ValueError):
                width_atr = None

        out.append(
            OpeningRange(
                date=session.date, high=high, low=low,
                formed_at=window.index[-1], bars=span,
                session_bars=len(frame), width_atr=width_atr,
            )
        )
    return out


def find_opening_range_breaks(
    df: pd.DataFrame,
    *,
    minutes: int = _DEFAULT_MINUTES,
    atr: pd.Series | None = None,
    min_momentum_atr: float = _MIN_MOMENTUM_ATR,
) -> list[OpeningRangeBreak]:
    """The first break of each session's opening range, oldest first.

    The *first* break only. A session that breaks up, fails, then breaks down
    has one opening-range story and several later ones, and reporting each
    reversal as a fresh breakout would turn a choppy day into a run of
    signals.

    A break is a **close** beyond the edge, never a wick: the lesson's whole
    complaint about fake-outs is about moves that do not hold, and a wick
    through the edge is that by definition.
    """
    if df is None or df.empty:
        return []

    if atr is None:
        from .indicators import atr as compute_atr

        atr = compute_atr(df)

    ranges = {r.date: r for r in find_opening_ranges(df, minutes=minutes, atr=atr)}
    if not ranges:
        return []

    out: list[OpeningRangeBreak] = []
    for session in split_into_sessions(df):
        opening = ranges.get(session.date)
        if opening is None:
            continue

        after = session.df.loc[session.df.index > opening.formed_at]
        if after.empty:
            continue

        found: OpeningRangeBreak | None = None
        for stamp, close in zip(after.index, after["close"]):
            close = float(close)
            if close > opening.high:
                direction, level, stop = "long", opening.high, opening.low
            elif close < opening.low:
                direction, level, stop = "short", opening.low, opening.high
            else:
                continue

            try:
                bar_atr = float(atr.loc[stamp])
            except (KeyError, TypeError, ValueError):
                bar_atr = float("nan")
            gradeable = bar_atr == bar_atr and bar_atr > 0
            momentum = abs(close - level) / bar_atr if gradeable else None

            found = OpeningRangeBreak(
                date=session.date, direction=direction, level=level, stop=stop,
                break_at=stamp, momentum_atr=momentum,
                # An ungradeable break is not excluded by a threshold it
                # cannot be judged against. Calling it non-decisive would drop
                # every break in a frame's ATR warm-up, which biases a
                # momentum-filtered sample toward later sessions for a reason
                # that has nothing to do with the market.
                decisive=momentum is None or momentum >= min_momentum_atr,
                opening_range=opening,
            )
            break

        if found is None:
            continue

        # What became of it: a close back inside is the failure the lesson
        # calls a reversal signal, and the excursion is how far it ran first.
        rest = session.df.loc[session.df.index > found.break_at]
        if not rest.empty:
            beyond = (
                (rest["high"].max() - found.level)
                if found.direction == "long"
                else (found.level - rest["low"].min())
            )
            try:
                bar_atr = float(atr.loc[found.break_at])
                if bar_atr == bar_atr and bar_atr > 0:
                    found.excursion_atr = float(beyond) / bar_atr
            except (KeyError, TypeError, ValueError):
                pass

            inside = rest[
                (rest["close"] < opening.high)
                if found.direction == "long"
                else (rest["close"] > opening.low)
            ]
            if not inside.empty:
                found.failed_at = inside.index[0]

        out.append(found)

    return out
