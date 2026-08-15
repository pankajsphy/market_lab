"""Shared "sideways range -> aggressive breakout" finder, powering both
Volume Setup #1 (`setups/volume_accumulation.py` -- a breakout out of a
fresh rotation with no surrounding-trend requirement) and Volume Setup #2
(`setups/trend.py` -- the same shape, but required to occur *inside* an
ongoing trend). Mechanizes the book's "sideways price action area" +
"aggressive initiation activity" pair of Price Action signs.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(kw_only=True)
class ConsolidationBreakout:
    range_start: object  # first bar of the tight rotation
    range_end: object  # last bar of the tight rotation (the bar before the breakout)
    breakout_date: object  # the bar that broke out of the rotation
    direction: str  # "long" | "short"
    range_high: float
    range_low: float


def find_consolidation_breakouts(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    min_bars: int = 5,
    max_range_atr_mult: float = 1.5,
    breakout_atr_mult: float = 1.0,
) -> list[ConsolidationBreakout]:
    """Find rotations immediately followed by an aggressive breakout.

    A stretch of `min_bars` consecutive bars counts as a "rotation" when
    its combined high-low range is tight: no more than `max_range_atr_mult`
    * ATR (measured at the rotation's last bar). The very next bar is a
    "breakout" if it closes beyond the rotation's high/low by more than
    `breakout_atr_mult` * ATR.

    This is a single-bar breakout model (one decisive candle, matching the
    book's own chart examples) rather than a multi-bar acceleration
    detector -- a reasonable first approximation, consistent with how
    `market_lab.core.structure`/`pd_array` document their own simplified
    rules.

    Scans left to right and skips ahead by `min_bars` after each detection
    to avoid re-reporting overlapping windows around the same event.

    Returns events in chronological order.
    """
    events: list[ConsolidationBreakout] = []
    n = len(df)
    i = min_bars

    while i < n:
        window = df.iloc[i - min_bars : i]
        range_high = float(window["high"].max())
        range_low = float(window["low"].min())
        bar_atr = atr.iloc[i - 1]

        if pd.isna(bar_atr) or bar_atr <= 0 or (range_high - range_low) > max_range_atr_mult * bar_atr:
            i += 1
            continue

        breakout_bar = df.iloc[i]
        threshold = breakout_atr_mult * bar_atr
        if breakout_bar["close"] >= range_high + threshold:
            direction = "long"
        elif breakout_bar["close"] <= range_low - threshold:
            direction = "short"
        else:
            i += 1
            continue

        events.append(
            ConsolidationBreakout(
                range_start=window.index[0],
                range_end=window.index[-1],
                breakout_date=df.index[i],
                direction=direction,
                range_high=range_high,
                range_low=range_low,
            )
        )
        i += min_bars

    return events
