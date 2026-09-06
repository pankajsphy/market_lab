"""Trade the retest of a level that has flipped role.

BigBeluga Market Concepts Lesson 14: broken resistance "commonly flips to
become support on the next retest", and vice versa -- because "traders who
were positioned at the original level" are looking to exit at breakeven when
price comes back. This setup takes only that case: a zone that was tested,
decisively broken, and is now being retested from its new side.

Distinct from `vp_playbook.setups.price_action.sr_flip`, which is the same
idea off a *single strong swing* with no clustering, no multi-touch
requirement and no ranking. That setup is registered alongside this one
deliberately, as the baseline: if the lesson's extra machinery does not beat
it in the sweep, the machinery is not earning its keep.

Causality is handled the same way as `sr_map_reaction` -- the finished
level's whole-frame score is never used as a gate; only visits at or before
the retest bar inform it.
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
    min_tests_before_break: int = 1,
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
        tests_before = 0
        broke_from: str | None = None
        for visit in level.tests:
            if visit.kind == "break":
                if tests_before >= min_tests_before_break:
                    broke_from = visit.side
                continue

            if broke_from is not None and visit.side != broke_from:
                # Retested from the other side: the flip the lesson describes.
                direction = "long" if visit.side == "above" else "short"
                entry = level.high if direction == "long" else level.low
                stamp = min((d for d in df.index if d >= visit.end_date), default=None)
                if stamp is not None and bar_atr_at(atr, index_of[stamp]) is not None:
                    out.append(TradeLevel(
                        timestamp=stamp,
                        price=float(entry),
                        direction=direction,
                        setup_kind="sr_map_flip_retest",
                        window_start=level.first_date,
                        window_end=stamp,
                        metadata={
                            "zone_low": level.low,
                            "zone_high": level.high,
                            "timeframe": level.timeframe,
                            "broke_from": broke_from,
                            "tests_before_break": tests_before,
                        },
                    ))
                broke_from = None   # one retest per break
            tests_before += 1

    out.sort(key=lambda lv: lv.timestamp)
    return out
