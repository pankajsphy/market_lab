"""One setup, one ticker, one horizon -> one measured row.

Lifted out of `.claude/skills/ticker-analysis/scripts/analyze_ticker.py`, where
this logic previously lived as a private `_setup_stats()`. It is here so the
sweep, the backtest skill and the ticker write-up all report the same number
for the same question instead of three near-identical implementations drifting
apart.

Everything is computed by the existing engine -- `simulate_trades` for the
walk-forward and `summarize` for the R-multiple accounting. What this module
adds is the honesty layer around them: the Wilson lower bound, the sample-size
note, and the horizon's own hold rules being applied rather than defaulted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import partial
from typing import Callable

import pandas as pd

from market_lab.horizons import Horizon
from market_lab.strategies.trade_level import TradeLevel
from market_lab.strategies.vp_playbook.backtest.engine import (
    Trade,
    default_stop_fn,
    default_target_fn,
    simulate_trades,
)
from market_lab.strategies.vp_playbook.backtest.exit_rules import (
    AlternativeStopRule,
    BreakevenAtProgressRule,
    FixedExitRule,
    LockInProfitAtProgressRule,
)
from market_lab.strategies.vp_playbook.backtest.report import summarize

# Below this many filled trades a win rate is a curiosity, not a rate. Carried
# over from the ticker-analysis skill, which used the same threshold.
MIN_MEANINGFUL_SAMPLE = 10

# Levels detected within this many bars of the frame's end are treated as
# still-live rather than as never-filled history.
PENDING_WINDOW_BARS = 20

EXIT_RULES: dict[str, Callable[[], object]] = {
    "fixed": FixedExitRule,
    "alternative": AlternativeStopRule,
    "breakeven": BreakevenAtProgressRule,
    "lockin": LockInProfitAtProgressRule,
}


@dataclass(frozen=True)
class SetupMeasurement:
    setup: str
    horizon: str
    variant: str
    levels: int
    entered: int
    no_entry: int
    wins: int
    losses: int
    timeouts: int
    session_closes: int
    win_rate: float | None       # fraction, matching BacktestReport
    win_rate_lb: float | None    # Wilson 95% lower bound -- what the matrix ranks on
    avg_r: float | None          # expectancy, in multiples of each trade's own risk
    total_r: float
    max_dd_r: float
    planned_rrr: float | None
    bars: int
    sessions: int
    exit_rule: str
    stop_atr_mult: float
    target_atr_mult: float
    note: str
    # Round-trip cost assumed, in basis points per side. Zero means the row is
    # gross, which is what every figure measured before costs existed is.
    cost_bps: float = 0.0
    # Win rate and expectancy after paying that cost. **None when `cost_bps`
    # is 0**, deliberately: an absent net figure cannot be mistaken for one
    # that happened to equal its gross, and every stored row predates costs.
    win_rate_net: float | None = None
    avg_r_net: float | None = None


@dataclass(frozen=True)
class LiveLevel:
    setup: str
    horizon: str
    direction: str
    entry: float
    stop: float | None
    target: float | None
    detected: str
    distance_pct: float


def wilson_lower_bound(wins: int, trials: int, z: float = 1.96) -> float | None:
    """Lower end of the Wilson score interval for `wins`/`trials`.

    The point of ranking on this rather than on the raw rate: 1 win from 1
    trade is 100% and 40 wins from 60 is 67%, and only one of those is worth
    acting on. The Wilson bound puts the first at ~21% and the second at ~54%,
    so a thin sample cannot top the table simply by being thin.
    """
    if trials <= 0:
        return None

    phat = wins / trials
    denominator = 1 + z**2 / trials
    centre = phat + z**2 / (2 * trials)
    margin = z * math.sqrt((phat * (1 - phat) + z**2 / (4 * trials)) / trials)
    return max(0.0, (centre - margin) / denominator)


def _note(report, levels: int, horizon: Horizon) -> str:
    """The caveats that have to travel with the numbers.

    The horizon's own note is appended in every branch, including the empty
    ones. A shortened window is the likeliest *reason* a setup found nothing,
    so dropping the explanation exactly there would leave the emptiest cells
    the least explained.
    """
    parts: list[str] = []

    if levels == 0:
        parts.append("no levels in this window")
    elif report.entered_trades == 0:
        parts.append("never filled in this window")
    else:
        if report.entered_trades < MIN_MEANINGFUL_SAMPLE:
            plural = "trade" if report.entered_trades == 1 else "trades"
            parts.append(f"only {report.entered_trades} {plural} -- too few to read as a rate")
        if report.session_closes / report.entered_trades > 0.5:
            parts.append("most trades ended at the bell rather than at stop or target")

    if horizon.note:
        parts.append(horizon.note)
    return "; ".join(parts)


def _net_stats(trades: list[Trade], cost_bps: float) -> dict:
    """Win rate and expectancy after costs, or nothing when there are none.

    Returns empty at `cost_bps == 0` so the fields stay `None` -- a net figure
    that merely equalled its gross would be indistinguishable from a row taken
    before costs existed, and every stored row is one of those.
    """
    if cost_bps <= 0:
        return {}
    net = [t.r_multiple_net for t in trades if t.r_multiple_net is not None]
    if not net:
        return {"win_rate_net": None, "avg_r_net": None}
    return {
        "win_rate_net": sum(1 for r in net if r > 0) / len(net),
        "avg_r_net": sum(net) / len(net),
    }


def measure_setup(
    df: pd.DataFrame,
    atr: pd.Series,
    setup_id: str,
    detect_fn: Callable[..., list[TradeLevel]],
    horizon: Horizon,
    *,
    variant: str = "raw",
    level_filter: Callable[[pd.DataFrame, list[TradeLevel]], list[TradeLevel]] | None = None,
    detect_kwargs: dict | None = None,
    exit_rule: str = "fixed",
    stop_atr_mult: float = 1.0,
    target_atr_mult: float = 1.0,
    stop_fn=None,
    target_fn=None,
    cost_bps: float = 0.0,
) -> tuple[SetupMeasurement, list[Trade], list[TradeLevel]]:
    """Backtest one setup on one frame and summarise what it did.

    Args:
        df: OHLCV bars at the horizon's own ktype.
        atr: `core.indicators.atr(df, window=horizon.atr_window)`.
        setup_id/detect_fn: a `SETUP_REGISTRY` key and its detector.
        horizon: supplies `max_wait_bars`, `max_hold_bars` and
            `flat_at_session_close` -- what makes an intraday measurement
            intraday rather than a swing measurement on faster bars.
        variant: label for the filter applied, "raw" when none is.
        level_filter: `(df, levels) -> levels`, e.g. one of
            `strategies.setups.filters`. Applied after detection so the
            filtered and unfiltered runs see identical levels going in.
        exit_rule: an `EXIT_RULES` key.
        stop_atr_mult/target_atr_mult: SL/PT distance in ATR at the entry bar.
            These *are* the rules the resulting rate describes; quote a
            different stop and the rate no longer applies to it.

    Returns:
        `(measurement, trades, levels)` -- the trades and levels come back so a
        caller can render the plan for pending levels without re-running the
        detector and risking a different answer.
    """
    sessions = int(df.index.normalize().nunique()) if len(df) else 0
    empty = partial(
        SetupMeasurement,
        setup=setup_id, horizon=horizon.key, variant=variant,
        entered=0, no_entry=0, wins=0, losses=0, timeouts=0, session_closes=0,
        win_rate=None, win_rate_lb=None, avg_r=None, total_r=0.0, max_dd_r=0.0,
        planned_rrr=None, bars=len(df), sessions=sessions, exit_rule=exit_rule,
        stop_atr_mult=stop_atr_mult, target_atr_mult=target_atr_mult,
        cost_bps=cost_bps,
    )

    if df.empty:
        return empty(levels=0, note="no data"), [], []

    try:
        levels = detect_fn(df, atr, **(detect_kwargs or {}))
    except Exception as exc:  # a detector failing is a result, not a crash
        return empty(levels=0, note=f"detector failed: {exc}"), [], []

    if level_filter is not None and levels:
        try:
            levels = level_filter(df, levels)
        except Exception as exc:
            return empty(levels=0, note=f"filter failed: {exc}"), [], []

    if not levels:
        return empty(levels=0, note=_note(None, 0, horizon)), [], []

    try:
        trades = simulate_trades(
            df, levels, atr,
            exit_rule=EXIT_RULES[exit_rule](),
            # `stop_fn`/`target_fn` let a caller express a stop in percent or a
            # target as a multiple of the stop. Omitted, the ATR multiples
            # below are used -- which is what every stored measurement was
            # taken with.
            stop_fn=stop_fn or partial(default_stop_fn, atr_mult=stop_atr_mult),
            target_fn=target_fn or partial(default_target_fn, atr_mult=target_atr_mult),
            max_wait_bars=horizon.max_wait_bars,
            max_hold_bars=horizon.max_hold_bars,
            flat_at_session_close=horizon.flat_at_session_close,
            cost_bps=cost_bps,
        )
        report = summarize(trades)
    except Exception as exc:
        return empty(levels=len(levels), note=f"backtest failed: {exc}"), [], levels

    measurement = SetupMeasurement(
        setup=setup_id,
        horizon=horizon.key,
        variant=variant,
        levels=len(levels),
        entered=report.entered_trades,
        no_entry=report.no_entry,
        wins=report.wins,
        losses=report.losses,
        timeouts=report.timeouts,
        session_closes=report.session_closes,
        win_rate=report.win_rate,
        win_rate_lb=wilson_lower_bound(report.wins, report.wins + report.losses),
        avg_r=report.avg_r_multiple,
        total_r=report.total_r_multiple,
        max_dd_r=report.max_drawdown_r,
        planned_rrr=report.planned_rrr_avg,
        bars=len(df),
        sessions=sessions,
        exit_rule=exit_rule,
        stop_atr_mult=stop_atr_mult,
        target_atr_mult=target_atr_mult,
        note=_note(report, len(levels), horizon),
        cost_bps=cost_bps,
        **_net_stats(trades, cost_bps),
    )
    return measurement, trades, levels


def pending_levels(
    df: pd.DataFrame,
    atr: pd.Series,
    trades: list[Trade],
    horizon: Horizon,
    *,
    window_bars: int = PENDING_WINDOW_BARS,
    stop_atr_mult: float = 1.0,
    target_atr_mult: float = 1.0,
) -> list[LiveLevel]:
    """The levels price hasn't reached yet, closest to triggering first.

    Taken from the backtester's own `no_entry` verdict rather than guessed at:
    a recent level it could not fill is precisely one price has not traded to.
    Stops and targets are projected with the same functions the hit rate was
    measured under, so the plan and the statistic describe the same trade.
    """
    if df.empty or not trades:
        return []

    last_price = float(df["close"].iloc[-1])
    cutoff = df.index[max(0, len(df) - window_bars)]
    stop_fn = partial(default_stop_fn, atr_mult=stop_atr_mult)
    target_fn = partial(default_target_fn, atr_mult=target_atr_mult)

    live: list[LiveLevel] = []
    for trade in trades:
        level = trade.level
        if trade.exit_reason != "no_entry" or level.timestamp < cutoff:
            continue

        try:
            stop = round(stop_fn(df, atr, level, level.price), 4)
            target = round(target_fn(df, atr, level, level.price), 4)
        except Exception:
            stop = target = None

        live.append(
            LiveLevel(
                setup=level.setup_kind,
                horizon=horizon.key,
                direction=level.direction,
                entry=round(level.price, 4),
                stop=stop,
                target=target,
                detected=str(level.timestamp)[:16],
                distance_pct=round(100.0 * (level.price - last_price) / last_price, 2),
            )
        )

    live.sort(key=lambda lv: abs(lv.distance_pct))
    return live
