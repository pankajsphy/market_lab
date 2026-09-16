"""Channels, wedges and the trendlines that bound them.

BigBeluga's "Market Concepts" Lesson 18. A trendline "connects two or more
swing points moving in the same direction"; a channel is two of them, one on
the lows and one on the highs; a wedge is the same pair converging. The
lesson's qualification rule is a count -- *"Wait for at least 3 touches before
treating a line as reliable"* -- and its execution rule is a single sentence:
*"Trade the break, not the pattern itself."*

**Why this does not reuse `trendlines.find_swing_trendlines`.** That module
solves a deliberately narrower problem: it takes the convex hull of the lows
and highs and then constrains support to be non-descending and resistance to
be non-ascending. Those constraints are right for what it does -- they
guarantee a line no bar has ever closed through, extended safely to the last
bar -- but together they mean it can only ever express a *converging* pair.
An ascending channel (both lines sloping up) and a descending channel (both
down) are structurally unrepresentable there. Since two of the lesson's three
channel types are exactly those, the lines here are fitted through swing
pivots instead, with any slope allowed.

The two approaches also answer different questions. A hull edge is the most
extreme line that is never violated; a fitted line is the one the most pivots
actually *touch*, which is what "three or more clean touches" is asking for
and what the hull cannot count.

Classification follows the lesson exactly:

    ascending      both lines slope up, roughly parallel
    descending     both slope down, roughly parallel
    horizontal     both roughly flat -- "a classic range"
    rising wedge   both slope up, converging ("upper line rises slower than
                   lower") -- the lesson calls this "often bearish"
    falling wedge  both slope down, converging ("lower line falls slower than
                   upper") -- "often bullish"

Those last two directional claims are the most falsifiable thing in the
lesson, and `docs/channels.md` reports what they measured.

Distinct from `core.consolidation`, which finds a flat box by trailing
high/low and has no sloped case, and from `core.trendlines`, above.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.structure import SwingPoint, find_swings

# How near a pivot must sit to count as touching the line, in ATR. A line the
# eye reads as touched is not one price hit to the tick -- the lesson's own
# test is "clean touches" spotted "in three seconds".
_TOUCH_ATR = 0.35

# How far a pivot may sit on the wrong side before the line is rejected. A
# trendline with pivots well through it is the "lines that require force to
# fit" the lesson names as a mistake.
_VIOLATION_ATR = 0.75
_MAX_VIOLATIONS = 1

# The lesson's qualification rule, and the reason it is a named constant: it
# is the thing the measurement tests rather than assumes.
_MIN_TOUCHES = 3

# Fitting only considers this many recent pivots a side. Every pair is tried,
# so the cost is quadratic; twelve gives 66 candidate lines, which is enough
# for a pattern anyone would draw and cheap enough to run per bar.
_MAX_PIVOTS = 12

# A pattern whose height shrinks by more than this over its own span is a
# wedge; inside it, the pair is "roughly parallel" and the shape is a channel.
_WEDGE_CONVERGENCE = 0.30

# Below this slope, in ATR per bar, a line counts as flat.
_FLAT_SLOPE_ATR = 0.02

# A break that closes back inside within this many bars failed. Beyond it,
# price re-entering an extended line is just the move ending -- an ascending
# channel's resistance keeps rising, so "still outside" gets harder forever
# and an unbounded test would call almost every break a failure.
_FAIL_WINDOW = 10


@dataclass(kw_only=True)
class FittedLine:
    """One trendline, and the evidence for it."""

    kind: str  # "support" | "resistance"
    slope: float  # price per bar
    intercept: float  # price at bar 0
    touches: int  # pivots within `_TOUCH_ATR`
    touch_dates: list = field(default_factory=list)
    # Touches followed by a reaction of at least 1 ATR away from the line.
    # The lesson wants "reactions that are decisive, not slow drifts".
    decisive_touches: int = 0
    first_date: object = None
    last_date: object = None

    def price_at(self, i: int) -> float:
        return self.intercept + self.slope * i


@dataclass(kw_only=True)
class Channel:
    """A pair of trendlines, classified the way the lesson classifies them."""

    kind: str  # ascending | descending | horizontal | rising_wedge | falling_wedge
    support: FittedLine
    resistance: FittedLine
    start_date: object
    end_date: object
    height: float  # at `end_date`, in price
    height_atr: float
    # 0 = parallel, 1 = fully converged. "The tighter the pattern gets, the
    # more explosive the resolution usually is" -- reported so that can be
    # checked rather than repeated.
    convergence: float
    # The lesson's directional read, for wedges only. None for channels,
    # which it gives no bias to.
    bias: str | None
    touches: int  # both lines together
    # The bar the pattern became drawable: its last defining pivot plus the
    # confirmation lag `find_swings` imposes. **Nothing before this is a
    # tradeable break** -- the lines are fitted through pivots, so a "break"
    # inside the pattern's own span is one identified with hindsight.
    knowable_at: object = None

    @property
    def is_wedge(self) -> bool:
        return self.kind in ("rising_wedge", "falling_wedge")


@dataclass(kw_only=True)
class ChannelBreak:
    channel: Channel
    direction: str  # "up" | "down"
    date: object
    price: float
    line_price: float
    # "Breakouts typically produce a full measured move equal to the
    # channel's height."
    target: float
    target_hit: bool = False
    target_date: object = None
    # "Failed breaks ... are often powerful reversal signals in themselves."
    failed_at: object = None
    max_excursion_atr: float = 0.0

    @property
    def failed(self) -> bool:
        return self.failed_at is not None


def _fit_side(
    df: pd.DataFrame,
    pivots: list[SwingPoint],
    kind: str,
    atr_value: float,
    *,
    touch_atr: float,
    violation_atr: float,
) -> FittedLine | None:
    """The best-supported line through `pivots`, or None.

    "Best" is the most touches, ties broken by the later start -- a line
    resting on recent pivots describes the market now, and an older line with
    the same evidence describes one that has already had its say.
    """
    if len(pivots) < 2 or atr_value <= 0:
        return None

    positions = {stamp: i for i, stamp in enumerate(df.index)}
    pts = [(positions[p.date], float(p.price)) for p in pivots if p.date in positions]
    if len(pts) < 2:
        return None

    column = "low" if kind == "support" else "high"
    below_is_violation = kind == "support"
    best: FittedLine | None = None

    for a in range(len(pts) - 1):
        for b in range(a + 1, len(pts)):
            (xa, ya), (xb, yb) = pts[a], pts[b]
            if xb == xa:
                continue
            slope = (yb - ya) / (xb - xa)
            intercept = ya - slope * xa

            touches, touch_dates, violations = 0, [], 0
            for x, y in pts:
                line_y = intercept + slope * x
                gap = y - line_y
                if abs(gap) <= touch_atr * atr_value:
                    touches += 1
                    touch_dates.append(df.index[x])
                elif (gap < 0) if below_is_violation else (gap > 0):
                    if abs(gap) > violation_atr * atr_value:
                        violations += 1
            if violations > _MAX_VIOLATIONS or touches < 2:
                continue

            candidate = FittedLine(
                kind=kind, slope=slope, intercept=intercept,
                touches=touches, touch_dates=touch_dates,
                first_date=touch_dates[0], last_date=touch_dates[-1],
            )
            if best is None or (candidate.touches, xa) > (best.touches, positions[best.first_date]):
                best = candidate

    if best is None:
        return None

    # Decisiveness: how far price travelled away from the line within five
    # bars of each touch. A drift back along the line is not a reaction.
    decisive = 0
    for stamp in best.touch_dates:
        i = positions[stamp]
        window = df.iloc[i : i + 6]
        if window.empty:
            continue
        line_y = best.price_at(i)
        away = (window["high"].max() - line_y) if kind == "support" else (line_y - window["low"].min())
        if away >= atr_value:
            decisive += 1
    best.decisive_touches = decisive
    return best


def find_channel(
    df: pd.DataFrame,
    *,
    swings: list[SwingPoint] | None = None,
    swing_lookback: int = 3,
    min_touches: int = _MIN_TOUCHES,
    touch_atr: float = _TOUCH_ATR,
    violation_atr: float = _VIOLATION_ATR,
    max_pivots: int = _MAX_PIVOTS,
) -> Channel | None:
    """The channel or wedge the chart's recent pivots describe, or None.

    One pattern, not a list: the lesson's own advice is that "the cleanest
    patterns are the ones you can spot in three seconds", and a detector
    returning every line that fits something is the "lines that require force"
    mistake in another form.

    `min_touches` applies to **each line**. Lowering it to 2 is how the
    lesson's "wait for at least 3 touches" gets measured rather than assumed.
    """
    if df is None or df.empty or len(df) < 40:
        return None

    if swings is None:
        swings = find_swings(df, lookback=swing_lookback)
    if len(swings) < 4:
        return None

    atr_series = compute_atr(df)
    atr_value = float(atr_series.iloc[-1])
    if not np.isfinite(atr_value) or atr_value <= 0:
        return None

    lows = [s for s in swings if s.type == "L"][-max_pivots:]
    highs = [s for s in swings if s.type == "H"][-max_pivots:]

    support = _fit_side(df, lows, "support", atr_value, touch_atr=touch_atr, violation_atr=violation_atr)
    resistance = _fit_side(df, highs, "resistance", atr_value, touch_atr=touch_atr, violation_atr=violation_atr)
    if support is None or resistance is None:
        return None
    if support.touches < min_touches or resistance.touches < min_touches:
        return None

    positions = {stamp: i for i, stamp in enumerate(df.index)}
    start_i = min(positions[support.first_date], positions[resistance.first_date])
    end_i = len(df) - 1

    height_start = resistance.price_at(start_i) - support.price_at(start_i)
    height_end = resistance.price_at(end_i) - support.price_at(end_i)
    if height_end <= 0 or height_start <= 0:
        # The lines have already crossed; the pattern resolved before now.
        return None

    convergence = 1.0 - (height_end / height_start)
    flat = _FLAT_SLOPE_ATR * atr_value

    if convergence > _WEDGE_CONVERGENCE:
        # Converging. Which wedge depends on which way the pair travels.
        if support.slope > 0 and resistance.slope > 0:
            kind, bias = "rising_wedge", "bearish"
        elif support.slope < 0 and resistance.slope < 0:
            kind, bias = "falling_wedge", "bullish"
        else:
            # A symmetrical triangle: converging but not travelling. The
            # lesson gives it no bias, so neither does this.
            kind, bias = "symmetrical", None
    elif abs(support.slope) < flat and abs(resistance.slope) < flat:
        kind, bias = "horizontal", None
    elif support.slope > 0 and resistance.slope > 0:
        kind, bias = "ascending", None
    elif support.slope < 0 and resistance.slope < 0:
        kind, bias = "descending", None
    else:
        kind, bias = "broadening", None

    # The last pivot either line rests on, plus the lag before that pivot was
    # identifiable. `find_swings` centres its window, so a pivot at bar i is
    # not knowable until i + swing_lookback.
    last_touch_i = max(positions[support.last_date], positions[resistance.last_date])
    knowable_i = min(last_touch_i + swing_lookback, end_i)

    return Channel(
        kind=kind,
        support=support,
        resistance=resistance,
        start_date=df.index[start_i],
        end_date=df.index[end_i],
        knowable_at=df.index[knowable_i],
        height=height_end,
        height_atr=height_end / atr_value,
        convergence=convergence,
        bias=bias,
        touches=support.touches + resistance.touches,
    )


def find_channel_break(
    df: pd.DataFrame,
    channel: Channel,
    *,
    after=None,
    max_bars: int = 60,
) -> ChannelBreak | None:
    """The first close through either line, with the measured-move target.

    A **close**, never a wick -- the same rule `trendlines.find_trendline_break`
    applies, and for the same reason: a wick back inside is a rejection of the
    line, which is the opposite of breaking it.

    The target is the channel's height projected from the break, which is the
    lesson's own "full measured move equal to the channel's height". Whether
    price gets there is recorded rather than assumed.
    """
    if df is None or df.empty:
        return None

    positions = {stamp: i for i, stamp in enumerate(df.index)}
    # From when the pattern was drawable, never from its start: the lines are
    # fitted through pivots that include its last one, so a break earlier in
    # its own span is hindsight, not a signal.
    start = positions.get(channel.knowable_at, positions.get(channel.start_date, 0))
    atr_value = float(compute_atr(df).iloc[-1])

    for i in range(start, len(df)):
        stamp = df.index[i]
        if after is not None and stamp <= after:
            continue
        close = float(df["close"].iloc[i])
        upper = channel.resistance.price_at(i)
        lower = channel.support.price_at(i)

        if close > upper:
            direction, line_price = "up", upper
        elif close < lower:
            direction, line_price = "down", lower
        else:
            continue

        target = close + channel.height if direction == "up" else close - channel.height
        forward = df.iloc[i + 1 : i + 1 + max_bars]

        hit, hit_date, failed_at, excursion = False, None, None, 0.0
        for j_stamp, high, low, j_close in zip(
            forward.index, forward["high"], forward["low"], forward["close"]
        ):
            if direction == "up":
                excursion = max(excursion, (float(high) - close) / atr_value if atr_value else 0.0)
                if not hit and float(high) >= target:
                    hit, hit_date = True, j_stamp
                if (
                    failed_at is None
                    and positions[j_stamp] - i <= _FAIL_WINDOW
                    and float(j_close) < channel.resistance.price_at(positions[j_stamp])
                ):
                    failed_at = j_stamp
            else:
                excursion = max(excursion, (close - float(low)) / atr_value if atr_value else 0.0)
                if not hit and float(low) <= target:
                    hit, hit_date = True, j_stamp
                if (
                    failed_at is None
                    and positions[j_stamp] - i <= _FAIL_WINDOW
                    and float(j_close) > channel.support.price_at(positions[j_stamp])
                ):
                    failed_at = j_stamp

        return ChannelBreak(
            channel=channel, direction=direction, date=stamp, price=close,
            line_price=line_price, target=target, target_hit=hit,
            target_date=hit_date, failed_at=failed_at, max_excursion_atr=excursion,
        )

    return None
