"""Trade the break of a channel or wedge, not the pattern itself.

BigBeluga Market Concepts Lesson 18's own execution rule -- *"Trade the break,
not the pattern itself"* -- with the pattern type exposed so the sweep can say
which shapes, if any, are worth it.

**What the measurement found, and why `kinds` is a parameter.** The lesson
singles out wedges: a rising wedge is "often bearish (usually breaks down)", a
falling one "often bullish". Walk-forward over 63 tickers that holds -- 65.9%
of 179 rising wedges broke down, 74.1% of 112 falling wedges broke up, both
many standard errors from a coin flip. But the patterns the lesson gives *no*
bias to do it harder: an ascending channel broke down 69.5% of 308 times and a
descending channel broke up 83.8% of 117. And a symmetrical triangle --
converging with no net slope -- is 53.2%/46.8%, which is nothing.

So the direction is predicted by the **slope**, not by the convergence the
lesson attributes it to, and a rising boundary being overtaken from below is
close to mechanical. `kinds` exists so that reading can be re-measured rather
than taken on trust.

**Causality.** A fitted trendline rests on pivots including the pattern's most
recent one, so a channel found on the whole frame "predicts" breaks inside its
own span. The detector walks forward, fitting only on bars up to each point,
and every level is dated at a break strictly after the pattern was drawable
(`Channel.knowable_at`, the last defining pivot plus `find_swings`' lag).
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.channels import find_channel, find_channel_break
from market_lab.strategies.trade_level import TradeLevel

from ..common import bar_atr_at, positions

# How often the pattern is re-fitted as the walk advances. Ten bars is well
# inside the time a channel takes to form, and fitting every bar multiplies
# the cost for patterns that barely move between refits.
_REFIT_EVERY = 10
_WARMUP_BARS = 200


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    kinds: tuple[str, ...] = ("rising_wedge", "falling_wedge"),
    min_touches: int = 3,
    require_bias: bool = False,
) -> list[TradeLevel]:
    """Detect channel and wedge breaks.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        kinds: which pattern types to trade. The default is the two the lesson
            names; pass the channel kinds to measure those instead.
        min_touches: per line. The lesson says three; measured, two and four
            behave the same, so this is the knob that tests it.
        require_bias: only take breaks that went the way the pattern's stated
            bias said. Off by default -- turning it on measures the direction
            with hindsight and is only meaningful as a diagnostic.

    Returns:
        One TradeLevel per break, at the breaking bar's close.
    """
    if df is None or df.empty or len(df) < _WARMUP_BARS + 20:
        return []

    index_of = positions(df)
    out: list[TradeLevel] = []
    seen: set = set()

    for t in range(_WARMUP_BARS, len(df), _REFIT_EVERY):
        window = df.iloc[:t]
        try:
            channel = find_channel(window, min_touches=min_touches)
        except Exception:
            continue
        if channel is None or channel.kind not in kinds:
            continue

        key = (channel.kind, channel.start_date, round(channel.support.slope, 6))
        if key in seen:
            continue
        seen.add(key)

        brk = find_channel_break(df, channel, after=df.index[t - 1])
        if brk is None:
            continue
        if require_bias and channel.bias is not None:
            wanted = "down" if channel.bias == "bearish" else "up"
            if brk.direction != wanted:
                continue

        i = index_of.get(brk.date)
        if i is None or bar_atr_at(atr, i) is None:
            continue

        out.append(TradeLevel(
            timestamp=brk.date,
            price=float(brk.price),
            direction="long" if brk.direction == "up" else "short",
            setup_kind="channel_break",
            window_start=channel.start_date,
            window_end=brk.date,
            metadata={
                "pattern": channel.kind,
                "stated_bias": channel.bias,
                "touches": channel.touches,
                "convergence": channel.convergence,
                "height_atr": channel.height_atr,
                # The lesson's own target. Measured, only 40.5% of breaks
                # reach it, so it travels as information rather than as the
                # exit the sweep applies.
                "measured_move_target": brk.target,
                "line_price": brk.line_price,
            },
        ))

    out.sort(key=lambda lv: lv.timestamp)
    return out
