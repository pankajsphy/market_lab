"""Strong/weak swing-point scoring and Failed Auction detection --
mechanizing the book's "Strong or weak highs/lows" and "Failed auction"
chapters on top of `market_lab.core.structure`'s swing points.

Both functions here take the same `swings: list[SwingPoint]` that
`structure.find_swings` (optionally piped through `structure.label_swings`)
already produces -- this module doesn't replace swing detection, it scores
swings that are already there.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
from market_lab.core.structure import SwingPoint


@dataclass(kw_only=True)
class SwingStrength:
    swing: SwingPoint
    label: str  # "strong" | "weak"
    wick_ratio: float  # rejecting wick / that bar's own high-low range, 0..1
    reversal_bars: int | None  # bars until price moved away by >= reversal_atr_mult * ATR (None = not within max_lookahead)
    cluster_count: int  # other nearby bars sharing (within tolerance) the same extreme price


def classify_swing_strength(
    df: pd.DataFrame,
    swings: list[SwingPoint],
    atr: pd.Series,
    *,
    min_wick_ratio: float = 0.5,
    reversal_atr_mult: float = 1.0,
    max_lookahead: int = 10,
    cluster_window: int = 3,
    cluster_tolerance_atr_mult: float = 0.25,
    max_cluster_for_strong: int = 1,
) -> list[SwingStrength]:
    """Score each swing point "strong" (an aggressive, decisive rejection --
    a long wick followed by a fast move away) or "weak" (several bars
    testing the same area with no single dominant wick), per the book's
    "long tail + fast change of direction" heuristic. Deliberately looks at
    aggression, not candle-pattern names (pin bar etc.), matching the
    book's own framing.

    Args:
        df: the DataFrame the swings were found on.
        swings: output of `structure.find_swings` (labels optional).
        atr: `market_lab.core.indicators.atr(df)` -- normalizes both the
            "moved away fast enough" and "shares the same extreme" checks
            to the instrument's own volatility.
        min_wick_ratio: minimum rejecting-wick / bar-range ratio at the
            pivot bar required to call it strong.
        reversal_atr_mult: how many ATRs price must move away from the
            extreme (measured by close) to count as a fast reversal.
        max_lookahead: bars to search forward for that reversal before
            giving up (reversal_bars stays None).
        cluster_window: bars on each side of the pivot checked for other
            bars sharing its extreme.
        cluster_tolerance_atr_mult: how close (in ATR) another bar's
            high/low must be to the pivot's extreme to count as sharing it.
        max_cluster_for_strong: a swing with more sharing bars than this is
            always "weak", regardless of its own wick/reversal.

    Returns:
        One SwingStrength per input swing, in the same order.
    """
    results: list[SwingStrength] = []
    n = len(df)
    positions = {date: i for i, date in enumerate(df.index)}

    for swing in swings:
        i = positions[swing.date]
        bar = df.iloc[i]
        bar_range = bar["high"] - bar["low"]
        bar_atr = atr.iloc[i]
        is_high = swing.type == "H"

        wick = (bar["high"] - max(bar["open"], bar["close"])) if is_high else (min(bar["open"], bar["close"]) - bar["low"])
        wick_ratio = (wick / bar_range) if bar_range > 0 else 0.0

        reversal_bars = None
        cluster_count = 0
        if pd.notna(bar_atr) and bar_atr > 0:
            threshold = reversal_atr_mult * bar_atr
            for j in range(i + 1, min(i + 1 + max_lookahead, n)):
                moved = (bar["high"] - df["close"].iloc[j]) if is_high else (df["close"].iloc[j] - bar["low"])
                if moved >= threshold:
                    reversal_bars = j - i
                    break

            tolerance = cluster_tolerance_atr_mult * bar_atr
            pivot_extreme = bar["high"] if is_high else bar["low"]
            lo, hi = max(0, i - cluster_window), min(n, i + cluster_window + 1)
            for j in range(lo, hi):
                if j == i:
                    continue
                other_extreme = df["high"].iloc[j] if is_high else df["low"].iloc[j]
                if abs(other_extreme - pivot_extreme) <= tolerance:
                    cluster_count += 1

        is_strong = wick_ratio >= min_wick_ratio and reversal_bars is not None and cluster_count <= max_cluster_for_strong
        results.append(
            SwingStrength(
                swing=swing,
                label="strong" if is_strong else "weak",
                wick_ratio=wick_ratio,
                reversal_bars=reversal_bars,
                cluster_count=cluster_count,
            )
        )

    return results


@dataclass(kw_only=True)
class FailedAuction:
    date: object  # the pivot swing's date
    type: str  # "H" | "L"
    price: float  # the shared extreme price
    bar_count: int  # how many bars (including the pivot) share this extreme


def find_failed_auctions(
    df: pd.DataFrame,
    swings: list[SwingPoint],
    atr: pd.Series,
    *,
    window: int = 3,
    tolerance_atr_mult: float = 0.1,
    min_bar_count: int = 2,
) -> list[FailedAuction]:
    """Find swing points where the auction failed to complete: 2+ bars
    (within `window` bars of the pivot) share -- within `tolerance_atr_mult`
    * ATR -- the same high/low, per the book's literal definition ("2 or
    more candles have their lows at the same price level"). Failed
    auctions work as magnets: price tends to return and trade through them
    later to "complete" the auction.

    Returns one FailedAuction per qualifying swing (skips swings with
    fewer than `min_bar_count` bars sharing the extreme, and swings where
    ATR isn't available yet).
    """
    failed: list[FailedAuction] = []
    n = len(df)
    positions = {date: i for i, date in enumerate(df.index)}

    for swing in swings:
        i = positions[swing.date]
        bar_atr = atr.iloc[i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue

        is_high = swing.type == "H"
        tolerance = tolerance_atr_mult * bar_atr
        pivot_extreme = df["high"].iloc[i] if is_high else df["low"].iloc[i]
        lo, hi = max(0, i - window), min(n, i + window + 1)

        sharing = sum(
            1
            for j in range(lo, hi)
            if abs((df["high"].iloc[j] if is_high else df["low"].iloc[j]) - pivot_extreme) <= tolerance
        )
        if sharing >= min_bar_count:
            failed.append(FailedAuction(date=swing.date, type=swing.type, price=pivot_extreme, bar_count=sharing))

    return failed
