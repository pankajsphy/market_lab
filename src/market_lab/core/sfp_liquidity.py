"""SFP at a resting liquidity pool -- the two-signal confluence.

Per BigBeluga's "Market Concepts" Lesson 13: a Swing Failure Pattern
(Lesson 11) that happens *at* an unswept liquidity pool (Lesson 12) is worth
more than either alone, because "reactions tend to be faster and more
decisive" when both line up on the same price. The lesson is equally clear
about the exclusion: "a wick that closes back inside a candle doesn't count
as an SFP+liquidity setup if there's no liquidity zone at that level."

Three stages, in the lesson's own order: an unswept pool sits on the chart;
price drifts into it; a wick sweeps through it and closes back inside.

**Naming follows ICT, as `core.liquidity` does** -- buyside sits *above* a
swing high, sellside *below* a swing low. Lesson 13 uses the series' own
inverted wording ("buyside (below)"), the same inversion Lesson 12 uses; see
the warning box in `docs/bigbeluga_market_concepts_lessons.md`.

**Why this doesn't call `pd_array.find_zone_confluence`**, though that helper
exists for exactly the phrase "two signals overlapping in the same place":
it keys on `.bottom`/`.top` and rejects zero-width bands, but a
`SwingFailurePattern` and a `LiquidityLevel` are each a *single price*, not a
zone. It also compares `.type` across two vocabularies that are opposite
words here (see `_SFP_TYPE_OF_SIDE`), and dates its result at the earlier of
the two inputs -- the wrong bar for anything a backtest will read.
`strategies/setups/swing/unicorn.py` already documents that dating problem
and re-implements its overlap rather than calling the helper; this follows
that precedent.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .liquidity import find_liquidity_levels
from .structure import SwingPoint, find_swing_failure_patterns

# Three vocabularies meet in this module and two of them are opposite words
# for the same event, so both maps are written out rather than inlined. A
# *bearish* SFP (it swept a swing high, trapping buyers) pairs with a
# *buyside* level (the stops resting above that high) and trades *short*.
_SFP_TYPE_OF_SIDE = {"buyside": "bearish", "sellside": "bullish"}
_DIRECTION_OF_SIDE = {"buyside": "short", "sellside": "long"}


@dataclass(kw_only=True)
class SFPLiquidityCombo:
    date: object  # the sweep bar -- when the combo became knowable
    level: float  # the swept price
    side: str  # "buyside" | "sellside", ICT sense
    direction: str  # "long" | "short" -- traded against the sweep
    pool_size: int  # near-equal swings stacked at the level; 1 is a lone swing
    # The sweep wick's extreme. The lesson puts the stop beyond this, and
    # names "stops too tight inside the wick itself" as a critical mistake --
    # so it is carried even though this module doesn't place stops.
    wick_extreme: float
    close_back_ratio: float  # how much of the sweep bar closed back inside, 0..1
    confirmed: bool  # the next bar also failed to re-break the level
    conviction: str  # "pair" | "triple"
    confluence_kind: str | None  # the zone kind that made it a triple, if any


def _confluent_zone(zones, low: float, high: float, sfp_type: str, sweep_date) -> str | None:
    """The kind of the first live same-direction zone the sweep probed into.

    Lesson 13's "highest conviction" tier: sweep + SFP + an order block or
    FVG. `low`/`high` bound the **wick band** -- from the swept level out to
    the wick's extreme -- which is the territory the sweep actually traded
    through, so a zone overlapping it is a zone that took part in the
    rejection.

    Two further conditions, both load-bearing. The zone must **already
    exist** at the sweep, or this credits a zone the sweep itself created.
    And it must **still be live**: `end_date` is when
    `pd_array._mark_mitigation` recorded price trading back through it, so a
    zone mitigated earlier is spent. Comparing that date rather than reading
    `filled` keeps the test causal -- `filled` is true if the zone was *ever*
    filled, including after the bar being judged.

    The three conditions were chosen on measurement, not taste. Across the
    watchlist's 311 daily combos: dropping liveness makes 71% of combos
    "triple" (`find_fair_value_gaps` yields 157-230 gaps on a 506-bar frame,
    so nearly any price sits inside one); requiring the zone to contain the
    *level* rather than overlap the wick band leaves 0.6%, because a zone at
    a swing extreme has almost always been mitigated by the time price
    returns to sweep it. The band test leaves 10.6% -- a real minority tier,
    which is what "highest conviction" has to be to mean anything.
    """
    for zone in zones:
        if zone.type != sfp_type:
            continue
        if zone.start_date >= sweep_date:
            continue
        if zone.end_date is not None and zone.end_date < sweep_date:
            continue
        if zone.bottom <= high and zone.top >= low:
            return zone.kind
    return None


def find_sfp_liquidity_combos(
    df: pd.DataFrame,
    swings: list[SwingPoint],
    *,
    zones=None,
    tolerance_atr: float = 0.1,
    max_swept_per_side: int = 6,
) -> list[SFPLiquidityCombo]:
    """Sweeps where an SFP and a resting liquidity pool coincide.

    Takes `swings` rather than re-detecting them, matching
    `find_liquidity_levels` and `find_swing_failure_patterns` -- callers
    already have them.

    Args:
        df: OHLCV DataFrame.
        swings: from `structure.find_swings`.
        zones: optional `pd_array.PDArrayZone` list (order blocks, FVGs).
            Supplying them enables the "triple" conviction tier; without
            them every combo is a "pair".
        tolerance_atr/max_swept_per_side: passed to `find_liquidity_levels`.

    Returns:
        One combo per pool taken by a rejected sweep, chronological.
    """
    if df.empty or not swings:
        return []

    levels = find_liquidity_levels(
        df, swings, tolerance_atr=tolerance_atr, max_swept_per_side=max_swept_per_side
    )
    sfps = find_swing_failure_patterns(df, swings)
    if not levels or not sfps:
        return []

    # The join key. `find_liquidity_levels` records only a pool's *first*
    # sweep, which is exactly the lesson's "unswept" requirement -- the first
    # sweep is the moment the pool is taken. Keyed by (date, type) because
    # the SFP detector emits one entry per swept level and a single bar can
    # sweep several.
    by_key: dict[tuple, list] = {}
    for sfp in sfps:
        by_key.setdefault((sfp.date, sfp.type), []).append(sfp)

    index_of = {date: i for i, date in enumerate(df.index)}

    combos: list[SFPLiquidityCombo] = []
    for level in levels:
        # "wick" is the sweep that closed back inside -- the reversal. A
        # "close" sweep went through, so the pool is spent and there is
        # nothing to fade.
        if not level.swept or level.swept_kind != "wick":
            continue

        matches = by_key.get((level.swept_date, _SFP_TYPE_OF_SIDE[level.side]), [])
        # Same bar, same side, and the SFP must have swept *this* price --
        # one bar can take two pools at different prices.
        sfp = next((s for s in matches if s.swept_level == level.price), None)
        if sfp is None:
            continue

        # Positional rather than `.loc`, which returns a frame instead of a
        # row when an intraday index repeats a timestamp -- and `float()` on
        # a Series raises, which `measure_setup` would swallow into a note.
        sweep_i = index_of.get(level.swept_date)
        if sweep_i is None:
            continue
        column = "high" if level.side == "buyside" else "low"
        wick_extreme = float(df[column].iloc[sweep_i])
        kind = _confluent_zone(
            zones or [],
            min(wick_extreme, level.price),
            max(wick_extreme, level.price),
            sfp.type,
            level.swept_date,
        )

        combos.append(
            SFPLiquidityCombo(
                date=level.swept_date,
                level=float(level.price),
                side=level.side,
                direction=_DIRECTION_OF_SIDE[level.side],
                pool_size=level.pool_size,
                wick_extreme=wick_extreme,
                close_back_ratio=sfp.close_back_ratio,
                confirmed=sfp.confirmed,
                conviction="triple" if kind else "pair",
                confluence_kind=kind,
            )
        )

    combos.sort(key=lambda c: c.date)
    return combos
