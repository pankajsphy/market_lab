"""Entry/exit price recommendations for a ticker's active long setups.

Turns each ScoreBreakdown.active_long_levels entry (already found by
scoring.py's confluence scan) into a concrete trade plan -- this doesn't
invent new price logic, it wires those setup levels into scanning.risk's
existing SL/PT placement (volume-profile-based where possible, a fixed ATR
multiple otherwise).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.volume_profile import compute_volume_profile
from market_lab.scanning.risk import fixed_distance, risk_reward_ratio, volume_based_stop, volume_based_target
from market_lab.strategies.vp_playbook.setups.base import TradeLevel


@dataclass
class TradePlanRow:
    setup_kind: str
    entry: float
    stop: float
    target: float
    risk_pct: float
    reward_pct: float
    risk_reward: float
    distance_to_entry_pct: float
    confluences: list[str] = field(default_factory=list)


def build_trade_plan(
    df: pd.DataFrame,
    active_long_levels: list[TradeLevel],
    *,
    atr_stop_mult: float = 1.0,
    atr_target_mult: float = 2.0,
) -> list[TradePlanRow]:
    """One row per active long level, nearest-to-current-price first.

    Stop/target come from the Volume Profile when there's enough history
    to build one (`volume_based_stop`/`_target` place them behind/ahead of
    the nearest low/high-volume zone); otherwise falls back to a fixed ATR
    multiple. A level is dropped (not degenerate-guarded into a nonsense
    plan) if neither is available, or if the computed stop doesn't sit
    below entry.
    """
    if not active_long_levels:
        return []

    last_close = float(df["close"].iloc[-1])
    profile = compute_volume_profile(df)
    atr_series = compute_atr(df, window=min(14, max(2, len(df) // 5)))
    last_atr = atr_series.iloc[-1] if not atr_series.empty else float("nan")

    rows = []
    for level in active_long_levels:
        entry = level.price
        if profile is not None:
            stop = volume_based_stop(profile, entry, "long")
            target = volume_based_target(profile, entry, "long")
        elif pd.notna(last_atr) and last_atr > 0:
            stop = entry - fixed_distance(last_atr, atr_stop_mult)
            target = entry + fixed_distance(last_atr, atr_target_mult)
        else:
            continue

        if stop >= entry or target <= entry:
            continue

        rows.append(
            TradePlanRow(
                setup_kind=level.setup_kind,
                entry=entry,
                stop=stop,
                target=target,
                risk_pct=(entry - stop) / entry * 100,
                reward_pct=(target - entry) / entry * 100,
                risk_reward=risk_reward_ratio(entry, stop, target),
                distance_to_entry_pct=(entry - last_close) / last_close * 100,
                confluences=level.confluences,
            )
        )

    rows.sort(key=lambda r: abs(r.distance_to_entry_pct))
    return rows
