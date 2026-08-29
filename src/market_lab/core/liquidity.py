"""Resting buyside/sellside liquidity -- the swing levels price hasn't
taken yet, and when it took the ones it did.

Per BigBeluga's "Market Concepts" Lesson 12: resting liquidity is the
pending orders sitting at predictable prices, "usually at recent swing
highs and swing lows that haven't been reclaimed yet". A sweep is when
price "pushes into one of these unswept zones, triggers the stops, and
often reverses shortly after".

**Naming follows standard ICT/LuxAlgo, which is inverted relative to the
lesson's own wording.** Here a level is named for the orders resting at it:

- **buyside** liquidity sits *above* a swing high (the buy stops of shorts,
  plus breakout buy orders),
- **sellside** sits *below* a swing low (the sell stops of longs).

Lesson 12 instead names the level for who is positioned there, so it calls
an unswept swing *low* a "buyside zone" -- the exact opposite. This module
follows ICT because `core.smc_luxalgo` (a LuxAlgo port) is already in the
same app using the ICT sense, and one word cannot mean two opposite things
in one sidebar. See `docs/bigbeluga_market_concepts_lessons.md`.

Distinct from the two detectors it sits closest to:

- `structure.find_swing_failure_patterns` reports a *completed* sweep --
  wick past the level **and** close back inside. It emits sweep events and
  never exposes the standing levels. An SFP is the subset of the sweeps
  here that got rejected.
- `smc_luxalgo.find_equal_highs_lows` marks a pair of near-equal pivots
  with no sweep state and no forward scan at all.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .indicators import atr as compute_atr
from .structure import SwingPoint


@dataclass(kw_only=True)
class LiquidityLevel:
    price: float
    side: str  # "buyside" (above a swing high) | "sellside" (below a swing low)
    start_date: object  # the earliest swing forming this level
    end_date: object  # the sweep bar, or the chart's last bar while still resting
    swept: bool
    swept_date: object | None
    # "wick" = reached in, took the stops, closed back off the level (the
    # reversal setup); "close" = closed through, so the pool is spent.
    swept_kind: str | None
    pool_size: int  # near-equal swings stacked here; 1 is a lone swing


def _find_sweep(df: pd.DataFrame, price: float, side: str, after) -> tuple[object, str] | None:
    """`(sweep_date, kind)` for the first bar after `after` that trades
    strictly beyond `price`, or None if the level is still resting.

    Strictly beyond, wick included: the lesson's sweep is price pushing into
    the zone and triggering the stops, which a wick does -- no close beyond
    is required (that stricter rule is what makes an SFP an SFP).

    `kind` separates the two outcomes the lesson treats very differently:
    `"wick"` means price reached in, took the stops and closed back off the
    level -- the reversal setup; `"close"` means it closed through, so the
    pool is consumed and the level is spent rather than defended.

    The comparison must be strict. `structure.find_swings` picks pivots with
    `df["high"] == rolling max`, so two bars can tie on the same high, and a
    tie is not a sweep -- nothing traded past the resting orders. Strictness
    also makes a level immune to its own fractal confirmation window: a
    symmetric-window high is by construction the maximum across the bars
    either side of it, so none of them can exceed it.
    """
    later = df.loc[df.index > after]
    if later.empty:
        return None
    beyond = later["high"] > price if side == "buyside" else later["low"] < price
    if not beyond.any():
        return None
    # First sweep wins. Levels are usually revisited many times over (27 of
    # 28 swept levels on a real 380-day chart), so "first" is what makes the
    # date mean anything at all.
    date = beyond.idxmax()
    close = float(later["close"].loc[date])
    closed_through = close > price if side == "buyside" else close < price
    return date, ("close" if closed_through else "wick")


def _price_tolerance(df: pd.DataFrame, tolerance_atr: float) -> float:
    """How close two swings must be to count as one pool, in price terms.

    A single scalar off the median ATR rather than the per-bar series:
    `atr` is NaN for its first `window` bars, and "are these two swings
    basically the same price" is a whole-chart question anyway.
    """
    scale = compute_atr(df).median()
    if scale != scale or scale <= 0:  # NaN on very short series
        scale = float(df["high"].max() - df["low"].min()) or 1.0
    return float(scale) * tolerance_atr


def find_liquidity_levels(
    df: pd.DataFrame,
    swings: list[SwingPoint],
    *,
    tolerance_atr: float = 0.1,
    max_swept_per_side: int = 6,
) -> list[LiquidityLevel]:
    """Liquidity levels from `swings`, each marked resting or swept.

    Near-equal same-side swings collapse into one level with `pool_size >
    1` -- stops stack at an obvious double top, so it is one pool, not two.
    They only pool if they actually rested together: a pair split by a bar
    that already traded beyond them becomes two levels, the earlier already
    swept (see `_split_on_intervening_sweep`).

    Only the most recent `max_swept_per_side` swept levels are returned.
    Resting levels are never capped: they self-limit to a handful in
    practice and they are the point of the indicator, whereas nearly every
    old swing eventually gets taken.
    """
    if df.empty or not swings:
        return []

    tolerance = _price_tolerance(df, tolerance_atr)
    last_bar = df.index[-1]

    levels: list[LiquidityLevel] = []
    for side, kind in (("buyside", "H"), ("sellside", "L")):
        members = [s for s in swings if s.type == kind]
        # Cluster *before* looking for sweeps. A double top at 110.0/110.2
        # is one pool, but the marginally higher swing trades 0.2 beyond the
        # lower one -- so sweeping first would record the pair as taken by
        # each other and they could never pool.
        price_clusters = _cluster_by_price(members, tolerance, side)
        for cluster in _split_on_intervening_sweep(df, price_clusters, side):
            prices = [s.price for s in cluster]
            # The extreme of the pool: stops rest beyond the furthest of the
            # near-equal swings, not at their average, which is a price no
            # order is actually sitting at.
            price = max(prices) if side == "buyside" else min(prices)
            # Scanned from the pool's last member, since that is when the
            # pool is complete and the level starts standing as one.
            sweep = _find_sweep(df, price, side, max(s.date for s in cluster))
            levels.append(
                LiquidityLevel(
                    price=price,
                    side=side,
                    start_date=min(s.date for s in cluster),
                    end_date=sweep[0] if sweep else last_bar,
                    swept=sweep is not None,
                    swept_date=sweep[0] if sweep else None,
                    swept_kind=sweep[1] if sweep else None,
                    pool_size=len(cluster),
                )
            )

    resting = [lv for lv in levels if not lv.swept]
    swept = sorted((lv for lv in levels if lv.swept), key=lambda lv: lv.swept_date)
    capped: list[LiquidityLevel] = []
    for side in ("buyside", "sellside"):
        capped.extend([lv for lv in swept if lv.side == side][-max_swept_per_side:])

    return sorted(resting + capped, key=lambda lv: lv.start_date)


def _cluster_by_price(swings: list[SwingPoint], tolerance: float, side: str) -> list[list[SwingPoint]]:
    """Split same-side swings into pools no wider than `tolerance`.

    Each candidate is measured against the pool's *anchor* rather than its
    most recently added member. Chaining off the last member lets a run of
    swings each just inside the tolerance merge into one pool spanning many
    times it -- on a trending symbol that collapses the whole chart into a
    single absurd level.
    """
    clusters: list[list[SwingPoint]] = []
    for swing in sorted(swings, key=lambda s: s.price):
        if clusters and swing.price - clusters[-1][0].price <= tolerance:
            clusters[-1].append(swing)
        else:
            clusters.append([swing])

    if side == "sellside":
        # Sorted ascending, so a sellside pool's extreme (its lowest low) is
        # the anchor -- reverse each so `[0]` is consistently the extreme.
        clusters = [list(reversed(c)) for c in clusters]
    return clusters


def _split_on_intervening_sweep(
    df: pd.DataFrame, clusters: list[list[SwingPoint]], side: str
) -> list[list[SwingPoint]]:
    """Break a price cluster wherever price already took it mid-way.

    Two near-equal highs are one pool only if they actually rested together.
    If a bar between them traded above both, the earlier high's stops were
    cleared long before the later high formed, and calling them one pool
    would overstate what is still sitting there -- so they become separate
    levels, the earlier already swept.
    """
    out: list[list[SwingPoint]] = []
    for cluster in clusters:
        by_date = sorted(cluster, key=lambda s: s.date)
        run = [by_date[0]]
        extreme = by_date[0].price
        for member in by_date[1:]:
            between = df.loc[(df.index > run[-1].date) & (df.index < member.date)]
            taken = (
                (between["high"] > extreme).any() if side == "buyside"
                else (between["low"] < extreme).any()
            )
            if taken:
                out.append(run)
                run, extreme = [member], member.price
                continue
            run.append(member)
            extreme = max(extreme, member.price) if side == "buyside" else min(extreme, member.price)
        out.append(run)
    return out
