"""Trade the reaction where several independent kinds of level agree.

BigBeluga Market Concepts Lesson 16's central claim: *"When multiple reference
levels stack near each other … the combined level becomes extremely strong"*,
and *"a PDH that aligns with an order block or FVG is much stronger than the
PDH alone"*. This is that sentence as a measurement.

**The baseline is the point.** `sr_map_reaction` already trades a reaction at
a single qualified zone. If stacking is worth anything, this must beat it --
and `min_independence` is a parameter precisely so the sweep can compare 1, 2
and 3 families rather than assume. The last time this repo measured a
"more confirmation is better" claim, on `rsi_divergence_reversal`, it was
false: 48.8% at one oscillator against 50.6% at five. A null result here is a
live possibility and is reported as one.

**Why the floor is three.** Measured across 62 watchlist tickers, clusters of
two families cover 44% of a chart's price range -- half the chart, which
cannot be a signal. Three cover 19%. The census is recorded in
`core/key_levels.py`.

**Causality**, in four places, because this composes six detectors and each
brings its own way of leaking the future:

* every `KeyLevel` carries `known_from`, the bar it became knowable, and
  `build_key_levels` drops anything not yet knowable at the bar being judged;
* zone liveness is tested by date, never by `filled` -- `filled` is true if a
  zone was *ever* filled, including after this bar;
* `SRLevel.score` is computed over the whole frame and is never read here;
* the emitted level is timestamped at the reaction bar's own close.

**What is measured is the entry, not the exit.** Like every setup here, the
sweep applies a generic ATR stop and target. The lesson's own invalidation --
a close beyond the far edge of the stack -- travels in `metadata` for a
caller that wants it.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.key_levels import (
    build_key_levels,
    from_dealing_range,
    from_liquidity,
    from_period_pocs,
    from_prior_period,
    from_profile,
    from_sr_levels,
    from_volume_nodes,
    from_zones,
)
from market_lab.core.liquidity import find_liquidity_levels
from market_lab.core.pd_array import compute_dealing_range, find_fair_value_gaps, find_order_blocks
from market_lab.core.sr_map import build_sr_map, frames_from_single
from market_lab.core.structure import analyze_structure
from market_lab.core.volume_nodes import NODE_BINS, compute_period_pocs, find_volume_nodes
from market_lab.core.volume_profile import compute_volume_profile
from market_lab.strategies.trade_level import TradeLevel

from ..common import bar_atr_at, positions

# The profile and node ladder are built once over the whole frame rather than
# per bar: rebuilding a 48-bin profile on every bar makes the detector
# quadratic for no gain, since a level's *knowability* is already gated by
# `known_from`. The window's own last bar is therefore not a valid
# `known_from` for these -- they are dated at the frame's start instead, which
# is conservative in the only direction that matters.
_WARMUP_BARS = 60


def _collect(df: pd.DataFrame) -> list:
    """Every level type this setup can see, as `KeyLevel`s."""
    swings, events = analyze_structure(df, lookback=3)
    if not swings:
        return []

    profile = compute_volume_profile(df, num_bins=NODE_BINS)
    # Profile-derived levels are dated at the warm-up boundary: they describe
    # the whole frame, so no single bar "discovers" them and pretending one
    # did would be the lookahead this module is built to avoid.
    profile_known = df.index[min(_WARMUP_BARS, len(df) - 1)]

    levels: list = []
    levels += from_prior_period(df)
    levels += from_period_pocs(compute_period_pocs(df, num_bins=NODE_BINS))
    levels += from_volume_nodes(
        find_volume_nodes(profile) if profile is not None else [], known_from=profile_known
    )
    levels += from_profile(profile, known_from=profile_known)
    # The pruned lesson-14 map, not raw `find_sr_levels` -- see
    # `build_key_levels`' docstring.
    frames = frames_from_single(df)
    if frames:
        levels += from_sr_levels(build_sr_map(frames))
    levels += from_liquidity(find_liquidity_levels(df, swings), index=df.index)
    levels += from_zones(
        list(find_order_blocks(df, events))
        + list(find_fair_value_gaps(df, max_gaps_per_side=len(df))),
        as_of=df.index[-1],
    )
    levels += from_dealing_range(compute_dealing_range(swings), known_from=profile_known)
    return levels


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    min_independence: int = 3,
    merge_atr: float = 0.25,
    max_tests: int = 2,
    rebuild_every: int = 5,
) -> list[TradeLevel]:
    """Detect reactions at multi-family level stacks.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        min_independence: how many distinct level *families* must agree. 1
            measures the no-confluence baseline; 3 is the measured floor.
        merge_atr: how far each level's band is widened before overlap.
        max_tests: how many prior *visits* a stack may already have taken;
            consecutive bars inside it count once. 0 is the lesson's strict
            reading ("the cleanest reactions happen on the first test") and
            yields only 64 levels across the whole watchlist in two years --
            too thin to read as a rate, which is why the default is 2 (302
            levels). Sweeping this parameter is how the first-test claim
            itself gets measured.
        rebuild_every: bars between cluster rebuilds. The clusters move only
            as levels expire, so rebuilding per bar costs time and changes
            nothing.

    Returns:
        One TradeLevel per reaction, timestamped at the reaction bar's close.
    """
    if df is None or df.empty or len(df) < _WARMUP_BARS + 10:
        return []

    levels = _collect(df)
    if not levels:
        return []

    index_of = positions(df)
    out: list[TradeLevel] = []
    clusters: list = []
    # Separate visits per cluster, and whether price is currently inside it.
    # Counting every bar whose range intersects the stack would burn all of a
    # level's allowed tests on the consecutive bars of a single visit -- price
    # loitering in a zone for a week is one test, not five.
    touched: dict[int, int] = {}
    inside: dict[int, bool] = {}

    for i in range(_WARMUP_BARS, len(df)):
        stamp = df.index[i]
        bar_atr = bar_atr_at(atr, i)
        if bar_atr is None:
            continue

        if i % rebuild_every == 0 or not clusters:
            clusters = build_key_levels(
                levels, atr=bar_atr, as_of=stamp, index=df.index,
                merge_atr=merge_atr, min_independence=min_independence,
            )

        low, high = float(df["low"].iloc[i]), float(df["high"].iloc[i])
        close, open_ = float(df["close"].iloc[i]), float(df["open"].iloc[i])

        for key, cluster in enumerate(clusters):
            if low > cluster.high or high < cluster.low:
                inside[key] = False
                continue

            seen = touched.get(key, 0)
            if not inside.get(key, False):
                touched[key] = seen + 1
                inside[key] = True
            if seen > max_tests:
                continue

            # Rejected from above -> fell into the stack and closed back out
            # over it: support held, so long. From below -> short.
            if close > cluster.high and open_ >= cluster.low:
                direction, entry = "long", cluster.high
            elif close < cluster.low and open_ <= cluster.high:
                direction, entry = "short", cluster.low
            else:
                continue

            out.append(TradeLevel(
                timestamp=stamp,
                price=float(entry),
                direction=direction,
                setup_kind="stacked_level_reaction",
                window_start=cluster.known_from,
                window_end=stamp,
                metadata={
                    "independence": cluster.independence,
                    "families": ",".join(cluster.families),
                    "sources": ",".join(cluster.sources),
                    "coarsest_period": cluster.coarsest_period,
                    "strength": cluster.strength,
                    "stack_low": cluster.low,
                    "stack_high": cluster.high,
                    "tests_before": seen,
                    # The lesson's own invalidation, carried for a caller that
                    # wants it -- the sweep applies its own generic exit.
                    "invalidated_if": (
                        f"close below {cluster.low - 0.25 * bar_atr:.4f}"
                        if direction == "long"
                        else f"close above {cluster.high + 0.25 * bar_atr:.4f}"
                    ),
                },
            ))

    out.sort(key=lambda lv: lv.timestamp)
    return out
