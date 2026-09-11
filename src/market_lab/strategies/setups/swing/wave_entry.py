"""Wave entries: the two timings BigBeluga's Lesson 13 names, measured apart.

The lesson gives one zone and two ways to take it. *"Aggressive traders enter
while wave two is forming; conservative traders wait for price to reclaim the
wave one high before treating the count as confirmed."* Which is better is an
empirical question the lesson does not answer, so `style` is a parameter and
the probability sweep answers it.

**Causality is what makes this measurable at all.** A finished five-wave count
knows how wave 5 ended, so reading a wave-2 entry off one prices a trade with
knowledge of the future. `core.wave_entries` never uses a count: it projects
the retracement zone from wave 1, which is confirmed before price can reach
it. Both styles below are dated at a bar where the information existed --
`knowable_at` for aggressive, the change-of-character bar for confirmed.

**The aggressive variant is deliberately unfiltered.** Every projected zone is
emitted, including the ones that later invalidate, because whether a zone
holds is the *outcome* being measured. Keeping only the ones that worked would
be the purest form of the lookahead this module exists to avoid.

**No wave-5 entry, by instruction.** The lesson refuses late fifth waves --
"the move is maturing, the risk is asymmetric against you" -- and refuses
anything inside a correction's overlapping legs. `find_wave_entries` emits
neither, so there is nothing here to filter out.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.wave_entries import find_wave_entries
from market_lab.strategies.trade_level import TradeLevel

from ..common import bar_atr_at, positions


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    style: str = "confirmed",
    kinds: tuple[str, ...] = ("wave_two", "wave_four", "correction_c"),
    swing_lookback: int = 3,
) -> list[TradeLevel]:
    """Detect wave entries.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        style: "aggressive" takes the zone as a resting order the moment it is
            computable; "confirmed" waits for the lower-degree change of
            character the lesson asks for ("the zone says where, structure
            says when").
        kinds: which of the three setups to emit.
        swing_lookback: the degree the waves are read at.

    Returns:
        One TradeLevel per entry, priced at the zone edge price meets first.
    """
    if df is None or df.empty or len(df) < 40:
        return []

    entries = find_wave_entries(df, swing_lookback=swing_lookback, kinds=kinds)
    if not entries:
        return []

    index_of = positions(df)
    out: list[TradeLevel] = []

    for entry in entries:
        if style == "confirmed":
            if entry.confirmed_at is None:
                continue
            stamp = entry.confirmed_at
        else:
            stamp = entry.knowable_at

        i = index_of.get(stamp)
        if i is None or bar_atr_at(atr, i) is None:
            continue

        # The edge price meets first coming back into the zone: a long
        # retraces down to the zone's top, a short rallies to its bottom.
        price = entry.zone_high if entry.direction == "long" else entry.zone_low

        out.append(TradeLevel(
            timestamp=stamp,
            price=float(price),
            direction=entry.direction,
            setup_kind="wave_entry",
            window_start=entry.origin_date,
            window_end=stamp,
            metadata={
                "wave": entry.kind,
                "style": style,
                "zone_low": entry.zone_low,
                "zone_high": entry.zone_high,
                # As the rules give it. The lesson is explicit that a far
                # invalidation means a smaller position, not a nearer stop.
                "invalidation": entry.invalidation,
                "deep_edge": entry.deep_edge,
                "target": entry.target,
                "target_basis": entry.target_basis,
                "rule": entry.detail.get("rule", ""),
            },
        ))

    out.sort(key=lambda lv: lv.timestamp)
    return out
