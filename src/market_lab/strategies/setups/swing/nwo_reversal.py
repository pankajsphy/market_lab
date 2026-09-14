"""The Neural Weight Oscillator's signal dots, with each of their conditions
exposed so the sweep can tell which one is doing the work.

Zeiierman's script fires a dot on three conditions ANDed together:

    ta.crossover(osc, signalLine) and osc < 30 and bullSweep

The author's published description mentions **neither** the zone gate nor the
sweep -- it talks only about crossovers and 0-100 zones. So the parameters
here are not tuning knobs, they are the experiment: `require_zone` and
`sweep_mode` turn the two undocumented conditions off, and `use_training`
turns off the adaptive layer, letting the probability sweep attribute whatever
edge exists to a specific condition rather than to the indicator as a whole.

Two things worth knowing before reading any result off this:

**The oscillator is two-thirds trend at the shipped defaults** (BWM weights
0.635 / 0.259 / 0.106), so `osc < 30` is rare in an uptrend and bull dots are
correspondingly scarce -- on AAPL daily over 500 bars the script produces
seven bear signals and none at all bullish. An asymmetric hit count here is
the indicator's construction, not a market fact.

**`use_training=True` is not reproducible.** The learned weights carry from
the frame's first bar, so the same date measured from two lookbacks gives two
different signals. That is a property of the source, documented in
`core.neural_weight_oscillator`; it means a training-on measurement is
conditional on the exact frame it was run over.

Causality: a dot is a crossover confirmed on the bar's close, so the level is
timestamped at that bar and priced at that close -- the trade the dot is
telling you to take.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.neural_weight_oscillator import compute_nwo
from market_lab.strategies.trade_level import TradeLevel

from ..common import bar_atr_at, positions


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    require_zone: bool = True,
    sweep_mode: str = "literal",
    use_training: bool = True,
    fast: int = 20,
    slow: int = 100,
) -> list[TradeLevel]:
    """Detect Neural Weight Oscillator reversal signals.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        require_zone: whether a signal needs `osc < 30` / `osc > 70`. The
            source always requires it; its description never mentions it.
        sweep_mode: "literal" reproduces the source's `low[10]` comparison,
            "rolling" uses the ten-bar extreme that phrasing usually means,
            "off" removes the gate entirely.
        use_training: the adaptive layer. False is the reproducible setting.

    Returns:
        One TradeLevel per dot, at the signal bar's close.
    """
    if df is None or df.empty or len(df) < slow + 40:
        return []

    result = compute_nwo(
        df,
        fast=fast,
        slow=slow,
        use_training=use_training,
        sweep_mode=sweep_mode,
        require_zone=require_zone,
    )
    if result is None:
        return []

    index_of = positions(df)
    out: list[TradeLevel] = []

    for direction, flags in (("long", result.bull_signal), ("short", result.bear_signal)):
        for stamp in flags[flags].index:
            i = index_of.get(stamp)
            if i is None or bar_atr_at(atr, i) is None:
                continue
            out.append(TradeLevel(
                timestamp=stamp,
                price=float(df["close"].iloc[i]),
                direction=direction,
                setup_kind="nwo_reversal",
                window_end=stamp,
                metadata={
                    "oscillator": float(result.oscillator.iloc[i]),
                    "signal_line": float(result.signal_line.iloc[i]),
                    "histogram": float(result.histogram.iloc[i]),
                    "require_zone": require_zone,
                    "sweep_mode": sweep_mode,
                    "use_training": use_training,
                    # Carried so a reader can see the oscillator is mostly
                    # trend-weighted without going to the docs for it.
                    "weight_trend": result.weights.trend,
                    "weight_mean_reversion": result.weights.mean_reversion,
                    "weight_momentum": result.weights.momentum,
                },
            ))

    out.sort(key=lambda lv: lv.timestamp)
    return out
