"""Price Action confirmation strategies.

The book frames every strategy in this module as a *confirmation* for the
core Volume Profile setups, not a standalone trade trigger ("I use all of
those strategies as a confirmation of my main strategies... the more
confirmations I find, the better") -- so each `detect_*` function still
returns `TradeLevel`s (for direct backtesting/inspection like any other
setup), but `add_confluences` is the intended way to combine them with a
core setup's levels: it tags a core level's `confluences` list whenever a
Price Action level agrees with it on price and direction.
"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
from market_lab.core.sessions import split_into_sessions
from market_lab.core.structure import find_swings, label_swings

from market_lab.scanning.structure_ext import classify_swing_strength
from .base import TradeLevel

# ---------------------------------------------------------------------------
# Shared break -> confirm -> flip helper (Support<->Resistance and
# Daily/Weekly High-Low both reduce to this same shape).
# ---------------------------------------------------------------------------


def _find_confirmed_flip(
    df: pd.DataFrame, level_price: float, from_index: int, *, role: str, confirm_bars: int
) -> tuple[str, object] | None:
    """From `from_index` onward, find the first bar whose close breaks
    `level_price` (below it for a "support" role, above it for
    "resistance") and stays broken for `confirm_bars` bars after that --
    the book's "I need to see some price action above/below the
    high...After that, I consider it proper support/resistance" rule.

    Returns (new_direction, confirm_date), or None if never confirmed
    within the data. A confirmed support-break flips it into resistance
    (future trades there are "short"); a confirmed resistance-break flips
    it into support ("long").
    """
    n = len(df)
    for i in range(from_index, n):
        close_i = df["close"].iloc[i]
        margin = (level_price - close_i) if role == "support" else (close_i - level_price)
        if margin <= 0:
            continue

        end = i + 1 + confirm_bars
        if end > n:
            return None
        still_broken = all(
            ((level_price - df["close"].iloc[j]) if role == "support" else (df["close"].iloc[j] - level_price)) > 0
            for j in range(i + 1, end)
        )
        if still_broken:
            direction = "short" if role == "support" else "long"
            return direction, df.index[end - 1]

    return None


# ---------------------------------------------------------------------------
# Strategy 1: Support becoming resistance (and vice versa)
# ---------------------------------------------------------------------------


def sr_flip(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 3,
    confirm_bars: int = 2,
    **strength_kwargs,
) -> list[TradeLevel]:
    """Strategy 1. Only "strong" swings (`structure_ext.classify_swing_strength`)
    are used as candidate levels -- the book's own examples are always
    swings with one or more sharp rejections, not arbitrary pivots.
    """
    swings = find_swings(df, lookback=swing_lookback)
    if not swings:
        return []

    strengths = classify_swing_strength(df, swings, atr, **strength_kwargs)
    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for result in strengths:
        if result.label != "strong":
            continue
        swing = result.swing
        role = "support" if swing.type == "L" else "resistance"
        i = positions[swing.date]

        flip = _find_confirmed_flip(df, swing.price, i + 1, role=role, confirm_bars=confirm_bars)
        if flip is None:
            continue
        direction, confirm_date = flip

        levels.append(
            TradeLevel(
                timestamp=confirm_date,
                price=swing.price,
                direction=direction,
                setup_kind="sr_flip",
                window_start=swing.date,
                window_end=confirm_date,
                metadata={"original_role": role},
            )
        )

    return levels


# ---------------------------------------------------------------------------
# Strategy 6: Daily/weekly high and low
# ---------------------------------------------------------------------------


def daily_weekly_high_low_flip(
    df: pd.DataFrame, atr: pd.Series, *, period: str = "D", confirm_bars: int = 2
) -> list[TradeLevel]:
    """Strategy 6, generalized to any resample period ("D" for the prior
    day's high/low, "W" for the prior week's -- the book treats both the
    same way). Every completed period's high and low is a candidate level;
    each is checked independently for a confirmed break-and-flip using the
    same rule as `sr_flip`, scanning forward from the first bar of the
    *next* period onward (so a level is never checked against bars that
    were used to form it).

    Note: unlike `sr_flip`, this doesn't filter for "strong" -- any
    period's high/low counts, matching the book's own "it doesn't matter
    if it breaches yesterday's high/low or a high/low that is a few days
    old" framing. This can surface several overlapping levels when many
    nearby days share a similar high/low; that's intentional (the book
    treats each as an independent confirmation), not deduplicated here.
    """
    period_high = df["high"].resample(period).max()
    period_low = df["low"].resample(period).min()
    label = "daily" if period == "D" else "weekly"

    levels: list[TradeLevel] = []
    for p in range(len(period_high) - 1):
        period_end = period_high.index[p]
        next_period_start = period_high.index[p + 1]
        from_pos = df.index.searchsorted(next_period_start, side="left")
        if from_pos >= len(df):
            continue

        candidates = ((float(period_high.iloc[p]), "resistance"), (float(period_low.iloc[p]), "support"))
        for level_price, role in candidates:
            flip = _find_confirmed_flip(df, level_price, from_pos, role=role, confirm_bars=confirm_bars)
            if flip is None:
                continue
            direction, confirm_date = flip

            levels.append(
                TradeLevel(
                    timestamp=confirm_date,
                    price=level_price,
                    direction=direction,
                    setup_kind=f"{label}_high_low_flip",
                    window_start=period_end,
                    window_end=confirm_date,
                    metadata={"original_role": role, "period": period},
                )
            )

    return levels


# ---------------------------------------------------------------------------
# Strategy 2: Open-drive
# ---------------------------------------------------------------------------


def open_drive(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    drive_bars: int = 3,
    drive_atr_mult: float = 1.5,
) -> list[TradeLevel]:
    """Strategy 2, the session-open case: a one-sided push right at the
    start of a calendar-day session (via `sessions.split_into_sessions`),
    with every one of its first `drive_bars` bars closing in the same
    direction as the overall move (no early pullback) and a combined move
    of at least `drive_atr_mult` * ATR. The origin (the session's opening
    price) becomes the level -- support if the drive was up, resistance if
    down.

    The book's other Open-Drive trigger ("after a sideways price action")
    is intentionally not duplicated here: it's the same rotation+breakout
    shape `consolidation.find_consolidation_breakouts` already detects for
    Setup #1, just read off a different price (the breakout candle's open
    rather than the rotation's POC) -- Setup #1's level already captures
    that signal.

    Only fires on genuinely intraday data with more than one session; on
    daily-or-coarser bars (one bar per "session") it returns [].
    """
    sessions = split_into_sessions(df)
    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for session in sessions:
        sdf = session.df
        if len(sdf) < drive_bars:
            continue

        drive = sdf.iloc[:drive_bars]
        origin_open = float(drive["open"].iloc[0])
        move = float(drive["close"].iloc[-1] - origin_open)

        last_pos = positions[drive.index[-1]]
        bar_atr = atr.iloc[last_pos]
        if pd.isna(bar_atr) or bar_atr <= 0 or abs(move) < drive_atr_mult * bar_atr:
            continue

        same_direction = all((drive["close"].iloc[k] - drive["open"].iloc[k]) * move >= 0 for k in range(len(drive)))
        if not same_direction:
            continue

        direction = "long" if move > 0 else "short"
        levels.append(
            TradeLevel(
                timestamp=drive.index[-1],
                price=origin_open,
                direction=direction,
                setup_kind="open_drive",
                window_start=drive.index[0],
                window_end=drive.index[-1],
                metadata={"session_date": session.date},
            )
        )

    return levels


# ---------------------------------------------------------------------------
# Strategy 4/5: Session Open / Daily Open
# ---------------------------------------------------------------------------

# (hour, name) pairs, UTC -- the book's Tokyo/London/New York session opens.
# Only meaningful for forex-style around-the-clock intraday data; a
# convenience default, not a hard requirement (pass your own via
# `session_hours_utc` for a different market's hours).
DEFAULT_SESSION_HOURS_UTC = ((0, "asian"), (8, "london"), (13, "new_york"))


def session_open(
    df: pd.DataFrame,
    *,
    session_hours_utc: tuple[tuple[int, str], ...] = DEFAULT_SESSION_HOURS_UTC,
    confirm_bars: int = 3,
) -> list[TradeLevel]:
    """Strategy 4: mark the open of each configured session-start hour as a
    level. Direction comes from the next `confirm_bars` bars' net move
    (support if price goes up from the open, resistance if down) --
    per the book, this is treated purely as confirmation, never traded
    standalone.
    """
    hour_to_name = dict(session_hours_utc)
    levels: list[TradeLevel] = []
    n = len(df)
    last_key = None

    for i, ts in enumerate(df.index):
        key = (ts.date(), ts.hour)
        if ts.hour not in hour_to_name or key == last_key:
            continue
        last_key = key

        end = i + 1 + confirm_bars
        if end > n:
            continue
        origin_open = float(df["open"].iloc[i])
        move = float(df["close"].iloc[end - 1] - origin_open)
        if move == 0:
            continue

        levels.append(
            TradeLevel(
                timestamp=df.index[end - 1],
                price=origin_open,
                direction="long" if move > 0 else "short",
                setup_kind="session_open",
                window_start=ts,
                window_end=df.index[end - 1],
                metadata={"session_name": hour_to_name[ts.hour]},
            )
        )

    return levels


def daily_open(df: pd.DataFrame, *, confirm_bars: int = 3) -> list[TradeLevel]:
    """Strategy 5: the same idea as `session_open`, but anchored to each
    calendar day's first bar (via `sessions.split_into_sessions`) rather
    than a specific hour -- the book calls the daily open "the strongest
    support/resistance, as far as the Session Open goes."
    """
    sessions = split_into_sessions(df)

    levels: list[TradeLevel] = []
    for session in sessions:
        sdf = session.df
        if len(sdf) <= confirm_bars:
            continue

        origin_open = float(sdf["open"].iloc[0])
        move = float(sdf["close"].iloc[confirm_bars] - origin_open)
        if move == 0:
            continue

        levels.append(
            TradeLevel(
                timestamp=sdf.index[confirm_bars],
                price=origin_open,
                direction="long" if move > 0 else "short",
                setup_kind="daily_open",
                window_start=sdf.index[0],
                window_end=sdf.index[confirm_bars],
                metadata={"session_date": session.date},
            )
        )

    return levels


# ---------------------------------------------------------------------------
# Strategy 3: AB = CD
# ---------------------------------------------------------------------------


def ab_cd(df: pd.DataFrame, *, swing_lookback: int = 3, min_retracement: float = 0.5) -> list[TradeLevel]:
    """Strategy 3: for every three consecutive swing points A, B, C (from
    `structure.find_swings`), if C retraces at least `min_retracement` of
    the A->B leg without exceeding A, project D the same distance from C
    as A is from B, and emit a level at D in the direction that continues
    the original A->B move (bullish A-high/B-low/C-high -> long at D;
    bearish A-low/B-high/C-low -> short at D).

    `timestamp` is the bar C became **knowable**, not C itself.
    `find_swings` uses a centred rolling window, so a pivot at bar t is only
    identifiable once bar t + `swing_lookback` has printed -- and the
    backtester treats `timestamp` as "tradeable strictly after this", so
    dating the level at C let it fill in the three bars *before* C could have
    been recognised. That is lookahead, not a convention: it made the level
    available on exactly the retrace toward D that the setup is about.

    This previously claimed to follow a convention shared by the package.
    It did not -- `three_drives` and `head_and_shoulders` in this same file
    both stamp `confirm_date`, `volume_accumulation` and `trend` stamp
    `breakout_date`, `fair_value_gap` stamps `formed_at`, and
    `rsi_divergence_reversal` computes `pivot_i + swing_lookback` under a
    comment calling it "the whole causality of the setup". `ab_cd` was the
    outlier. C's own date is kept in `metadata["c_date"]` for drawing.
    """
    swings = label_swings(find_swings(df, lookback=swing_lookback))
    if len(swings) < 3:
        return []

    position_of = {stamp: i for i, stamp in enumerate(df.index)}
    levels: list[TradeLevel] = []
    for k in range(len(swings) - 2):
        a, b, c = swings[k], swings[k + 1], swings[k + 2]

        if a.type == "H" and b.type == "L" and c.type == "H":
            leg = a.price - b.price
            if leg <= 0 or c.price >= a.price or c.price <= b.price:
                continue
            if (c.price - b.price) / leg < min_retracement:
                continue
            d_price = c.price - leg
            direction = "long"
        elif a.type == "L" and b.type == "H" and c.type == "L":
            leg = b.price - a.price
            if leg <= 0 or c.price <= a.price or c.price >= b.price:
                continue
            if (b.price - c.price) / leg < min_retracement:
                continue
            d_price = c.price + leg
            direction = "short"
        else:
            continue

        # C is confirmed `swing_lookback` bars after it prints; a level whose
        # confirmation bar falls outside the frame was never tradeable at all.
        c_position = position_of.get(c.date)
        if c_position is None:
            continue
        known_position = c_position + swing_lookback
        if known_position >= len(df):
            continue

        levels.append(
            TradeLevel(
                timestamp=df.index[known_position],
                price=d_price,
                direction=direction,
                setup_kind="ab_cd",
                window_start=a.date,
                window_end=c.date,
                metadata={"a_price": a.price, "b_price": b.price, "c_price": c.price,
                          "c_date": c.date},
            )
        )

    return levels


# ---------------------------------------------------------------------------
# Combining Price Action levels with a core setup's levels as confluence
# ---------------------------------------------------------------------------


def add_confluences(
    levels: list[TradeLevel],
    confirmation_levels: list[TradeLevel],
    *,
    price_tolerance: float,
) -> list[TradeLevel]:
    """Return copies of `levels` with `confluences` extended by the
    `setup_kind` of every confirmation level that agrees in direction and
    sits within `price_tolerance` of its price -- "the more confirmations
    I find, the better," per the book.
    """
    result = []
    for level in levels:
        matches = [
            c.setup_kind
            for c in confirmation_levels
            if c.direction == level.direction and abs(c.price - level.price) <= price_tolerance
        ]
        result.append(replace(level, confluences=[*level.confluences, *matches]) if matches else level)
    return result
