"""SFP at a resting liquidity pool, confirmed and trend-aligned.

BigBeluga Market Concepts Lesson 13. `core.sfp_liquidity` finds where a Swing
Failure Pattern and an unswept liquidity pool coincide; this trades the ones
that pass the rest of the lesson's own rules.

**Why the extra rules are the setup rather than a refinement of it.** Measured
across the watchlist, the bare combo is ~90% the same trades as the already
registered `liquidity_sweep_reversal` (daily: 317 combos against 351
wick-swept pools; intraday 255 against 291). Registering that as its own key
would put a duplicate column in the probability table rather than a second
piece of evidence -- the objection
`setups/intraday/initial_balance_failure.py` raises about its own naming. So
this setup is the lesson's *full* rule: the next-candle confirmation it names
as the entry trigger, and the higher-timeframe agreement it names as a
critical mistake to skip. `liquidity_sweep_reversal` is the baseline it has
to beat.

**Causality.** The lesson enters "on the next candle showing rejection", and
`SFPLiquidityCombo.confirmed` reads exactly that bar -- so a confirmed combo
is dated at the **confirming** bar, not the sweep. Dating it at the sweep
would let the backtester fill an entry from before the setup was knowable and
quietly inflate every rate it produces. The higher-timeframe bias is read the
same way, from events strictly before the level's own bar.

**What is measured is the lesson's entry, not its exit.** The lesson puts the
stop "beyond the extreme of the sweep wick" and the target at opposing
structure, but `TradeLevel` carries no stop or target -- the backtest engine
derives both as ATR multiples off the fill. The wick extreme travels in
`metadata` so the number is there when a stop/target seam exists, and so the
gap is visible rather than silently dropped.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.sfp_liquidity import find_sfp_liquidity_combos
from market_lab.core.structure import analyze_structure, current_bias, find_swings
from market_lab.strategies.trade_level import TradeLevel

from ..common import bar_atr_at, positions

# One rung up from the frame the detector was handed. A detector cannot
# fetch, so the higher timeframe is resampled from its own bars -- the same
# device `core.sr_map` uses. Verified on real data: a 15min frame resampled
# to 4h gives ~120 bars and a real bias, a daily frame to weekly ~105.
_HTF_RULE_FOR_INTRADAY = "4h"
_HTF_RULE_FOR_DAILY = "W"

# `current_bias` returns "up"/"down"; a TradeLevel is "long"/"short".
_DIRECTION_OF_BIAS = {"up": "long", "down": "short"}


def _htf_events(df: pd.DataFrame, rule: str | None, swing_lookback: int):
    """Structure events on the resampled higher timeframe, or None."""
    from market_lab.data.yfinance_source import resample_ohlcv

    if rule is None:
        # More than one bar inside a calendar day means intraday bars.
        intraday = df.index.normalize().duplicated().any()
        rule = _HTF_RULE_FOR_INTRADAY if intraday else _HTF_RULE_FOR_DAILY
    try:
        htf = resample_ohlcv(df, rule)
    except Exception:
        return None
    if htf.empty:
        return None
    _, events = analyze_structure(htf, lookback=swing_lookback)
    return events or None


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 3,
    tolerance_atr: float = 0.1,
    max_swept_per_side: int = 6,
    min_pool_size: int = 1,
    require_confirmed: bool = True,
    require_htf_agreement: bool = True,
    htf_rule: str | None = None,
) -> list[TradeLevel]:
    """Detect confirmed SFP-at-liquidity combos.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        swing_lookback: passed to `structure.find_swings`.
        tolerance_atr/max_swept_per_side: passed to `find_liquidity_levels`.
        min_pool_size: require this many near-equal swings stacked at the
            level. 2 keeps only equal-highs/equal-lows pools.
        require_confirmed: the lesson's entry trigger -- the bar after the
            sweep must also fail to re-break the level. Turning it off
            measures the bare combo, which is largely
            `liquidity_sweep_reversal`.
        require_htf_agreement: drop levels fighting the trend one timeframe
            up, which the lesson names as a critical mistake.
        htf_rule: pandas resample rule for that timeframe; inferred from the
            frame's own bar size when None.

    Returns:
        One TradeLevel per surviving combo, priced at the swept level and
        directed against the sweep.
    """
    if df.empty:
        return []

    swings = find_swings(df, lookback=swing_lookback)
    if not swings:
        return []

    zones = _zones(df, swings, swing_lookback)
    combos = find_sfp_liquidity_combos(
        df,
        swings,
        zones=zones,
        tolerance_atr=tolerance_atr,
        max_swept_per_side=max_swept_per_side,
    )
    if not combos:
        return []

    events = _htf_events(df, htf_rule, swing_lookback) if require_htf_agreement else None
    if require_htf_agreement and events is None:
        return []

    index_of = positions(df)

    levels: list[TradeLevel] = []
    for combo in combos:
        if combo.pool_size < min_pool_size:
            continue
        if require_confirmed and not combo.confirmed:
            continue

        sweep_i = index_of.get(combo.date)
        if sweep_i is None:
            continue
        # Confirmation is a property of the *next* bar, so that is the bar
        # the setup became knowable and the one it must be dated at.
        known_i = sweep_i + 1 if require_confirmed else sweep_i
        if known_i >= len(df):
            continue
        timestamp = df.index[known_i]

        if bar_atr_at(atr, known_i) is None:
            continue

        if events is not None:
            # Only higher-timeframe events that had already happened -- a
            # bias set by a bar that hadn't closed cannot justify the trade.
            bias = current_bias([e for e in events if e.date < timestamp])
            if bias is None or _DIRECTION_OF_BIAS[bias] != combo.direction:
                continue

        levels.append(
            TradeLevel(
                timestamp=timestamp,
                price=float(combo.level),
                direction=combo.direction,
                setup_kind="sfp_liquidity_combo",
                window_end=combo.date,
                metadata={
                    "side": combo.side,
                    "pool_size": combo.pool_size,
                    "sweep_date": str(combo.date),
                    # Where the lesson would put the stop, carried for when
                    # a stop/target seam exists (see the module docstring).
                    "wick_extreme": combo.wick_extreme,
                    "close_back_ratio": combo.close_back_ratio,
                    "conviction": combo.conviction,
                    "confluence_kind": combo.confluence_kind,
                },
            )
        )

    levels.sort(key=lambda lv: lv.timestamp)
    return levels


def _zones(df: pd.DataFrame, swings, swing_lookback: int):
    """Order blocks and FVGs for the conviction tier, best-effort.

    The tier is a label on the result, never a gate, so failing to build it
    must not cost the combos themselves.
    """
    from market_lab.core import pd_array

    try:
        _, events = analyze_structure(df, lookback=swing_lookback)
        return list(pd_array.find_order_blocks(df, events)) + list(
            pd_array.find_fair_value_gaps(df, max_gaps_per_side=len(df))
        )
    except Exception:
        return []
