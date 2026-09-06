"""Aggregate a list of simulated Trades into win rate/expectancy/drawdown
stats, in R-multiples (multiples of each trade's own initial risk) so
trades with different Stop-loss distances stay comparable -- the same
"how much of the plan actually panned out" question the book keeps coming
back to across its trading-journal and backtesting-phases chapters.
"""

from __future__ import annotations

from dataclasses import dataclass

from .engine import Trade


@dataclass(kw_only=True)
class BacktestReport:
    total_levels: int
    entered_trades: int
    no_entry: int
    wins: int
    losses: int
    timeouts: int
    win_rate: float | None
    avg_r_multiple: float | None
    total_r_multiple: float
    max_drawdown_r: float
    planned_rrr_avg: float | None
    # Only non-zero when simulate_trades ran with flat_at_session_close=True.
    # Counted apart from `timeouts` because a trade closed at the bell is the
    # intraday rule working, while a timeout is a trade the rules never
    # resolved -- a setup that mostly ends at the bell is a real finding.
    session_closes: int = 0


def _max_drawdown_from_r_curve(r_values: list[float]) -> float:
    """Max peak-to-trough decline of the cumulative-R equity curve,
    starting from a baseline of 0 (so an immediate losing streak is
    counted as a drawdown from the start, not just from its own first
    trade). Returned as a non-positive number of R.
    """
    peak = 0.0
    cumulative = 0.0
    max_dd = 0.0
    for r in r_values:
        cumulative += r
        peak = max(peak, cumulative)
        max_dd = min(max_dd, cumulative - peak)
    return max_dd


def summarize(trades: list[Trade]) -> BacktestReport:
    entered = [t for t in trades if t.entry_price is not None]
    r_values = [t.r_multiple for t in entered if t.r_multiple is not None]
    wins = [r for r in r_values if r > 0]
    losses = [r for r in r_values if r <= 0]

    planned_rrr = [
        abs(t.target_price - t.entry_price) / abs(t.entry_price - t.initial_stop_price)
        for t in entered
        if t.entry_price != t.initial_stop_price
    ]

    return BacktestReport(
        total_levels=len(trades),
        entered_trades=len(entered),
        no_entry=len(trades) - len(entered),
        wins=len(wins),
        losses=len(losses),
        timeouts=len([t for t in entered if t.exit_reason == "timeout"]),
        win_rate=(len(wins) / len(r_values)) if r_values else None,
        avg_r_multiple=(sum(r_values) / len(r_values)) if r_values else None,
        total_r_multiple=sum(r_values),
        max_drawdown_r=_max_drawdown_from_r_curve(r_values),
        planned_rrr_avg=(sum(planned_rrr) / len(planned_rrr)) if planned_rrr else None,
        session_closes=len([t for t in entered if t.exit_reason == "session_close"]),
    )
