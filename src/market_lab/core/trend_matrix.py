"""Faithful port of BigBeluga's "Market Structure Trend Matrix" Pine Script
indicator (© BigBeluga, CC BY-NC-SA 4.0 --
https://creativecommons.org/licenses/by-nc-sa/4.0/).

This is a deliberately *different* market-structure model from
`core.structure`'s BOS/ChoCH detector, not a replacement for it:

- Pivot highs/lows are tracked independently and are NOT forced to
  alternate H/L/H/L the way `structure.find_swings` does -- the script
  just always remembers the *latest* confirmed pivot high and the latest
  confirmed pivot low, whichever came in either order.
- There is a single persistent bullish/bearish `direction` state and
  exactly two events, both always labeled "ChoCh": a bullish flip fires
  only when `close` crosses above the latest pivot high while currently
  *not* bullish, and a bearish flip fires only when `close` crosses below
  the latest pivot low while currently bullish. There's no BOS/continuation
  concept here at all -- unlike `structure.detect_structure_events`, this
  model never re-fires while the trend simply continues.
- It also carries an ATR "chandelier" trailing stop and an "infinite
  target" ladder (each hit target's percentage gain/loss is logged, and
  the next target level projects forward) that `core.structure` has no
  equivalent of.

Ported mechanically from the Pine source's own bar-by-bar `var` state
machine -- see the docstring of `compute_trend_matrix` for the line-by-line
mapping. The `bar_index + 10` forward-projection Pine uses for the still-
open target line is simplified here to "the chart's last bar", since this
is a static historical chart, not a live-updating one.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from market_lab.core.indicators import atr as compute_atr


@dataclass(kw_only=True)
class TrendMatrixFlip:
    date: object  # the bar where the crossover/crossunder confirmed
    price: float  # the pivot level that got crossed (phVal or plVal)
    direction: str  # "bullish" | "bearish"
    level_date: object  # the date of the pivot bar that set this level


@dataclass(kw_only=True)
class TrendMatrixTargetHit:
    trend_start: object
    price: float
    direction: str
    hit_date: object
    percent: float  # (price - entryPrice) / entryPrice * 100


@dataclass(kw_only=True)
class TrendMatrixActiveTarget:
    trend_start: object
    price: float
    direction: str
    is_first_since_flip: bool  # first target after a flip renders solid/opaque; later ones render faded


@dataclass(kw_only=True)
class TrendMatrixResult:
    flips: list[TrendMatrixFlip]
    hit_targets: list[TrendMatrixTargetHit]
    active_target: TrendMatrixActiveTarget | None
    trailing_stop: pd.Series  # aligned to df.index; NaN before the first flip and on each flip bar itself
    direction: pd.Series  # aligned to df.index; bool, the state as of that bar's close


def _confirmed_pivots(df: pd.DataFrame, lookback: int) -> tuple[pd.Series, pd.Series]:
    """Boolean Series aligned to df.index, True on the bar that *confirms*
    a pivot high/low `lookback` bars earlier -- matches
    `ta.pivothigh(lookback, lookback)`/`ta.pivotlow(...)`'s own
    confirmation-bar timing (a pivot at bar c is only knowable once
    `lookback` bars have passed, so it "appears" at bar c + lookback).
    Same symmetric-window fractal test `structure.find_swings` uses, minus
    that function's alternation-collapsing step -- this script tracks the
    latest pivot high and latest pivot low fully independently.
    """
    window = 2 * lookback + 1
    roll_max = df["high"].rolling(window=window, center=True).max()
    roll_min = df["low"].rolling(window=window, center=True).min()
    is_high = df["high"] == roll_max
    is_low = df["low"] == roll_min
    return (
        is_high.shift(lookback).fillna(False).astype(bool),
        is_low.shift(lookback).fillna(False).astype(bool),
    )


def compute_trend_matrix(
    df: pd.DataFrame,
    *,
    ms_len: int = 10,
    atr_length: int = 14,
    atr_mult: float = 4.0,
    target_step_mult: float = 2.0,
) -> TrendMatrixResult:
    """Bar-by-bar port of the script's own `var`-state execution.

    Per-bar sequence (mirrors the script's statement order exactly, since
    that order is semantically load-bearing -- e.g. a pivot confirming on
    the same bar as a crossover check uses the *just-updated* level, not
    last bar's):
      1. If a pivot high/low confirms this bar, overwrite phVal/plVal (and
         their pivot-bar dates) -- independently, no alternation.
      2. Bullish flip: `prev_close < prev_phVal and close > phVal` (Pine's
         own `crossover` definition) while not currently bullish. Resets
         the trailing stop, entry price, first target level, and trend
         start to this bar.
      3. Bearish flip: mirror, `crossunder` against plVal, while currently
         bullish.
      4. If no flip this bar: ratchet the trailing stop (max of itself and
         `close - atr*mult` while bullish; min of itself and
         `close + atr*mult` while bearish -- it only ever tightens toward
         price, never loosens), then check the active target: if price
         reached it, log the hit (with its %, from `trend_start` to this
         bar) and open the next target level one `atr*target_step_mult`
         step further out.

    Args:
        df: OHLC(V) DataFrame.
        ms_len: pivot lookback/lookahead (Pine's `msLen`, default 10).
        atr_length: ATR smoothing period (Pine's `atrLength`, default 14).
        atr_mult: trailing-stop distance in ATRs (Pine's `atrMult`, default 4.0).
        target_step_mult: spacing between target ladder rungs in ATRs
            (Pine's `targetStepMult`, default 2.0).

    Returns:
        TrendMatrixResult. Empty/all-NaN if `df` has fewer than
        `2*ms_len+1` bars (never enough data to confirm a single pivot).
    """
    n = len(df)
    empty_stop = pd.Series(np.nan, index=df.index, dtype=float)
    empty_direction = pd.Series(False, index=df.index, dtype=bool)
    if n < 2 * ms_len + 1:
        return TrendMatrixResult(
            flips=[], hit_targets=[], active_target=None,
            trailing_stop=empty_stop, direction=empty_direction,
        )

    is_high_confirmed, is_low_confirmed = _confirmed_pivots(df, ms_len)
    atr_series = compute_atr(df, window=atr_length)

    dates = df.index
    closes = df["close"].to_numpy()
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    atr_vals = atr_series.to_numpy()

    ph_val, pl_val = np.nan, np.nan
    ph_date, pl_date = None, None
    direction = False  # matches Pine's `var bool direction = false`
    atr_ts = np.nan
    entry_price = np.nan
    trend_start = None
    active_target: dict | None = None  # {"price": float, "is_first": bool}

    flips: list[TrendMatrixFlip] = []
    hit_targets: list[TrendMatrixTargetHit] = []
    trailing_stop_out = np.full(n, np.nan)
    direction_out = np.zeros(n, dtype=bool)

    prev_close = np.nan

    for i in range(n):
        date = dates[i]
        close_i, high_i, low_i, atr_i = closes[i], highs[i], lows[i], atr_vals[i]

        prev_ph_val, prev_pl_val = ph_val, pl_val

        if is_high_confirmed.iloc[i]:
            ph_val = highs[i - ms_len]
            ph_date = dates[i - ms_len]
        if is_low_confirmed.iloc[i]:
            pl_val = lows[i - ms_len]
            pl_date = dates[i - ms_len]

        prev_direction = direction
        flipped = False

        if (
            not direction and not np.isnan(prev_ph_val) and not np.isnan(prev_close)
            and prev_close < prev_ph_val and close_i > ph_val
        ):
            direction = True
            atr_ts = close_i - atr_i * atr_mult
            entry_price = ph_val
            trend_start = date
            flips.append(TrendMatrixFlip(date=date, price=ph_val, direction="bullish", level_date=ph_date))
            active_target = {"price": entry_price + atr_i * target_step_mult, "is_first": True}
            flipped = True

        if (
            direction and not np.isnan(prev_pl_val) and not np.isnan(prev_close)
            and prev_close > prev_pl_val and close_i < pl_val
        ):
            direction = False
            atr_ts = close_i + atr_i * atr_mult
            entry_price = pl_val
            trend_start = date
            flips.append(TrendMatrixFlip(date=date, price=pl_val, direction="bearish", level_date=pl_date))
            active_target = {"price": entry_price - atr_i * target_step_mult, "is_first": True}
            flipped = True

        if not flipped and not np.isnan(atr_i):
            if direction:
                atr_ts = max(atr_ts, close_i - atr_i * atr_mult) if not np.isnan(atr_ts) else close_i - atr_i * atr_mult
            else:
                atr_ts = min(atr_ts, close_i + atr_i * atr_mult) if not np.isnan(atr_ts) else close_i + atr_i * atr_mult

            if active_target is not None:
                target_price = active_target["price"]
                if direction and high_i >= target_price:
                    percent = (target_price - entry_price) / entry_price * 100
                    hit_targets.append(TrendMatrixTargetHit(
                        trend_start=trend_start, price=target_price, direction="bullish",
                        hit_date=date, percent=percent,
                    ))
                    active_target = {"price": target_price + atr_i * target_step_mult, "is_first": False}
                elif not direction and low_i <= target_price:
                    percent = (target_price - entry_price) / entry_price * 100
                    hit_targets.append(TrendMatrixTargetHit(
                        trend_start=trend_start, price=target_price, direction="bearish",
                        hit_date=date, percent=percent,
                    ))
                    active_target = {"price": target_price - atr_i * target_step_mult, "is_first": False}

        direction_change = direction != prev_direction
        trailing_stop_out[i] = np.nan if direction_change else atr_ts
        direction_out[i] = direction
        prev_close = close_i

    active_target_out = (
        TrendMatrixActiveTarget(
            trend_start=trend_start, price=active_target["price"], direction="bullish" if direction else "bearish",
            is_first_since_flip=active_target["is_first"],
        )
        if active_target is not None
        else None
    )

    return TrendMatrixResult(
        flips=flips,
        hit_targets=hit_targets,
        active_target=active_target_out,
        trailing_stop=pd.Series(trailing_stop_out, index=df.index),
        direction=pd.Series(direction_out, index=df.index),
    )
