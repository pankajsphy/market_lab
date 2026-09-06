"""Trade the reaction at a qualified S/R zone.

BigBeluga Market Concepts Lesson 14 gives the map, not an entry: levels are
"decision points, not entry triggers". The one execution rule it does give
is *"trade the reactions, not the touches"* -- so this setup fires on a
decisive rejection at a zone that had already earned its place, never on the
touch alone. Whether that is an edge is what
`scripts/run_probability_sweep.py` is for.

**Causality.** `sr_map.find_sr_levels` scores a level over the whole frame,
including visits that happen after any given one -- fine for a chart, fatal
for a backtest. So this detector never uses the finished level's `score`.
It walks the visits in order and emits a level only once `min_prior_tests`
respecting visits have *already* happened, using nothing from the future of
that bar. The timestamp is the reaction bar's own close, which is the first
moment the reaction is knowable.

Higher timeframes come from resampling the frame itself
(`sr_map.frames_from_single`) rather than a second fetch, because a setup
detector is handed one frame and cannot fetch. On a daily frame that yields
the Daily rung alone -- which is the lesson's own step 1.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.sr_map import build_sr_map, frames_from_single
from market_lab.strategies.trade_level import TradeLevel

from ..common import bar_atr_at, positions


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    min_prior_tests: int = 2,
    min_reaction_atr: float = 1.0,
    max_levels: int = 8,
) -> list[TradeLevel]:
    if df is None or df.empty or len(df) < 30:
        return []

    frames = frames_from_single(df)
    if not frames:
        return []
    levels = build_sr_map(frames, max_levels=max_levels)
    if not levels:
        return []

    index_of = positions(df)
    out: list[TradeLevel] = []

    for level in levels:
        prior = 0
        for visit in level.tests:
            if visit.kind == "break":
                # A break ends this level's run as it stood; anything after
                # it is a different (flipped) level's evidence.
                prior = 0
                continue

            decisive = visit.decisive or visit.reaction_atr >= min_reaction_atr
            if prior >= min_prior_tests and decisive:
                # Approached from above -> price fell into support and bounced
                # (long). From below -> rose into resistance and was rejected.
                direction = "long" if visit.side == "above" else "short"
                entry = level.high if direction == "long" else level.low

                # The reaction is knowable at the visit's last bar. Levels
                # found on a resampled tier carry that tier's timestamps, so
                # snap to the first chart bar at or after it -- a level dated
                # off-index would break `default_stop_fn`'s `atr.loc[...]`.
                stamp = min(
                    (d for d in df.index if d >= visit.end_date), default=None
                )
                if stamp is None or bar_atr_at(atr, index_of[stamp]) is None:
                    prior += 1
                    continue

                out.append(TradeLevel(
                    timestamp=stamp,
                    price=float(entry),
                    direction=direction,
                    setup_kind="sr_map_reaction",
                    window_start=level.first_date,
                    window_end=stamp,
                    metadata={
                        "zone_low": level.low,
                        "zone_high": level.high,
                        "timeframe": level.timeframe,
                        "tests_before": prior,
                        "reaction_atr": visit.reaction_atr,
                    },
                ))
            prior += 1

    out.sort(key=lambda lv: lv.timestamp)
    return out
