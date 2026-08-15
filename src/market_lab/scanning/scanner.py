"""Live/replay level scanner: run every setup detector on a DataFrame and
report which TradeLevels are still relevant as of the most recent bar --
the same "daily trading levels" concept the book's members area publishes,
just generated locally. Reuses the exact same detector functions the
backtester (`backtest.engine.simulate_trades`) calls, so a level behaves
identically whether you're backtesting it historically or watching it on
the latest data.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
from market_lab.core.indicators import atr as compute_atr

from market_lab.strategies.vp_playbook.setups import rejection, reversal, trend, volume_accumulation
from market_lab.strategies.vp_playbook.setups.base import TradeLevel

DEFAULT_SETUPS = ("volume_accumulation", "trend", "rejection")

_DETECTORS = {
    "volume_accumulation": volume_accumulation.detect,
    "trend": trend.detect,
    "rejection": rejection.detect,
}


@dataclass(kw_only=True)
class ActiveLevel:
    level: TradeLevel
    status: str  # "untouched" | "touched"
    bars_since_created: int
    distance_from_price: float  # current close - level.price (signed)


def run_setups(
    df: pd.DataFrame, atr: pd.Series, *, setups: tuple[str, ...] = DEFAULT_SETUPS, **setup_kwargs
) -> list[TradeLevel]:
    """Run each named core setup detector and concatenate their levels.
    Pass per-setup keyword args via e.g. `setup_kwargs={"rejection": {"swing_lookback": 5}}`.
    """
    levels: list[TradeLevel] = []
    for name in setups:
        levels.extend(_DETECTORS[name](df, atr, **setup_kwargs.get(name, {})))
    return levels


def scan(
    df: pd.DataFrame,
    *,
    setups: tuple[str, ...] = DEFAULT_SETUPS,
    include_reversals: bool = True,
    setup_kwargs: dict | None = None,
    atr_window: int = 14,
) -> list[ActiveLevel]:
    """Detect levels and report which are still relevant as of the last bar.

    A level is "untouched" if price never traded through it after its
    timestamp; "touched" if it has (whether or not it would have gone on
    to hit a Stop-loss/Profit Target -- this scanner doesn't simulate
    exits, only whether the level has been reached at least once, since
    that's what determines whether it's still a live entry opportunity vs.
    already played out).

    `atr_window` is exposed (rather than hardcoding `indicators.atr`'s own
    default of 14) since every detector needs at least that many bars of
    warm-up before ATR stops being NaN -- shrink it for short history.
    """
    atr = compute_atr(df, window=atr_window)
    levels = run_setups(df, atr, setups=setups, **(setup_kwargs or {}))
    if include_reversals:
        levels = levels + reversal.apply_reversals(df, levels, atr)

    positions = {date: i for i, date in enumerate(df.index)}
    last_index = len(df) - 1
    active: list[ActiveLevel] = []

    for level in levels:
        start = positions.get(level.timestamp)
        if start is None:
            continue
        touched = any(df["low"].iloc[j] <= level.price <= df["high"].iloc[j] for j in range(start + 1, len(df)))
        active.append(
            ActiveLevel(
                level=level,
                status="touched" if touched else "untouched",
                bars_since_created=last_index - start,
                distance_from_price=float(df["close"].iloc[-1] - level.price),
            )
        )

    return active


def format_report(active_levels: list[ActiveLevel], *, code: str = "") -> str:
    """Plain-text report, one line per level, most recently created first."""
    header = f"Active levels{f' for {code}' if code else ''}:"
    lines = [header]
    for a in sorted(active_levels, key=lambda x: x.bars_since_created):
        confluence = f" [{'+'.join(a.level.confluences)}]" if a.level.confluences else ""
        lines.append(
            f"  [{a.level.setup_kind:<18}]{confluence} {a.level.direction:<5} @ {a.level.price:.4f}  "
            f"({a.status}, {a.bars_since_created} bars ago, {a.distance_from_price:+.4f} from current close)"
        )
    if len(lines) == 1:
        lines.append("  (none)")
    return "\n".join(lines)
