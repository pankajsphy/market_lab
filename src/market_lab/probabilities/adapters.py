"""Reading the `generic` strategy family into the same measurement shape.

Six of the nine registered strategies are intraday (`opening_box`,
`quick_flip_scalper`, `fvg_scalping`, `fvg_day_trade`,
`fvg_opening_box_confluence`, `price_action_reversal_breakout`) and three are
daily. None of them appears in the probability table on its own, because
`core.backtest.BacktestEngine` reports a win-rate percentage and a raw P&L
with no R-multiples -- so a strategy's 58% and a setup's 0.58 are not the same
measurement and cannot be ranked against each other.

This converts a strategy's `TradeRecord`s into the same `SetupMeasurement` the
setups produce, by deriving each trade's R from its own recorded risk:

    R = (exit - entry) / (entry - stop_loss)      [sign-corrected for shorts]

Two deliberate choices:

- **The strategy is fed bars, not left to fetch them.** `BacktestEngine.run`
  calls `generic_data_legacy.utils.fetch_ohlcv` internally -- yfinance directly,
  capitalised columns, no way to point it elsewhere. Driving
  `generate_signals_full` directly means a strategy is measured on exactly the
  same router-sourced frame as every setup it is being compared against.
- **Trades with no recorded stop are excluded and counted**, never silently
  dropped or given an invented risk. Without a stop there is no R, and an
  invented one would be a number the strategy never actually risked.
"""

from __future__ import annotations

import pandas as pd

from market_lab.horizons import Horizon
from market_lab.probabilities.measure import SetupMeasurement, wilson_lower_bound
from market_lab.strategies.core.base import Strategy, TradeRecord
from market_lab.strategies.vp_playbook.backtest.report import _max_drawdown_from_r_curve

# BacktestEngine's own convention: strategies read capitalised OHLCV columns,
# while data.router returns lowercase ones.
_CAPITALISED = {"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"}


def _r_multiple(record: TradeRecord) -> float | None:
    if record.stop_loss is None:
        return None
    risk = abs(record.entry_price - record.stop_loss)
    if risk <= 0:
        return None
    signed = (record.exit_price - record.entry_price) if record.direction == "long" else (
        record.entry_price - record.exit_price
    )
    return signed / risk


def to_strategy_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Router-shaped bars in the capitalised form the strategy family expects."""
    return df.rename(columns=_CAPITALISED)


def measure_strategy(
    df: pd.DataFrame,
    symbol: str,
    strategy_id: str,
    strategy: Strategy,
    horizon: Horizon,
    *,
    variant: str = "raw",
) -> tuple[SetupMeasurement, list[TradeRecord]]:
    """Run one strategy over `df` and summarise it the way setups are summarised.

    `exit_rule`/`stop_atr_mult`/`target_atr_mult` are reported as "strategy"
    and 0.0: a strategy sets its own stops and targets internally, so the
    setups' ATR-multiple exit parameters do not describe it and reporting a
    default here would misstate what was measured.
    """
    sessions = int(df.index.normalize().nunique()) if len(df) else 0
    base = dict(
        setup=strategy_id, horizon=horizon.key, variant=variant,
        bars=len(df), sessions=sessions,
        exit_rule="strategy", stop_atr_mult=0.0, target_atr_mult=0.0,
    )
    empty = dict(
        levels=0, entered=0, no_entry=0, wins=0, losses=0, timeouts=0, session_closes=0,
        win_rate=None, win_rate_lb=None, avg_r=None, total_r=0.0, max_dd_r=0.0, planned_rrr=None,
    )

    if df.empty:
        return SetupMeasurement(**base, **empty, note="no data"), []

    try:
        records = strategy.generate_signals_full(symbol, to_strategy_frame(df).sort_index())
    except Exception as exc:
        return SetupMeasurement(**base, **empty, note=f"strategy failed: {exc}"), []

    if not records:
        return SetupMeasurement(**base, **empty, note="no trades in this window"), []

    r_values = [r for r in (_r_multiple(rec) for rec in records) if r is not None]
    no_risk = len(records) - len(r_values)
    if not r_values:
        return SetupMeasurement(
            **base, **{**empty, "levels": len(records)},
            note=f"{no_risk} trades carried no stop-loss, so none has an R multiple",
        ), records

    wins = [r for r in r_values if r > 0]
    losses = [r for r in r_values if r <= 0]
    planned = [
        abs(rec.target_price - rec.entry_price) / abs(rec.entry_price - rec.stop_loss)
        for rec in records
        if rec.stop_loss is not None and rec.target_price is not None and rec.entry_price != rec.stop_loss
    ]

    notes = []
    if len(r_values) < 10:
        notes.append(f"only {len(r_values)} trades -- too few to read as a rate")
    if no_risk:
        notes.append(f"{no_risk} trades excluded: no stop-loss recorded, so no R multiple")
    if horizon.note:
        notes.append(horizon.note)

    measurement = SetupMeasurement(
        **base,
        levels=len(records),
        entered=len(r_values),
        no_entry=no_risk,
        wins=len(wins),
        losses=len(losses),
        timeouts=len([rec for rec in records if rec.reason == "window_close"]),
        session_closes=0,
        win_rate=len(wins) / len(r_values),
        win_rate_lb=wilson_lower_bound(len(wins), len(r_values)),
        avg_r=sum(r_values) / len(r_values),
        total_r=sum(r_values),
        max_dd_r=_max_drawdown_from_r_curve(r_values),
        planned_rrr=(sum(planned) / len(planned)) if planned else None,
        note="; ".join(notes),
    )
    return measurement, records
