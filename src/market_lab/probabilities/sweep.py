"""Measure every setup on every watchlist ticker, per horizon, into the DB.

The engine behind both `scripts/run_probability_sweep.py` and the
`probability_sweep` task kind. Lifted out of the script for the same reason
`options/archive.py` was: two doors onto one implementation, so a scheduled
sweep and a hand-run one write rows that can be compared, and nothing has to
import a script to get at the logic.

Fetches once per (ticker, horizon) and reuses those bars across every setup
and variant. A ticker that fails is recorded and the sweep carries on -- one
dead symbol should not cost the other sixty-two.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from functools import partial
from typing import Callable

import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.data.moomoo_extras import kline_quota_or_none
from market_lab.data.router import OPEND_SUPPORTED_MARKETS, get_ohlcv_with_timeout, market_of
from market_lab.horizons import HORIZONS, resolve
from market_lab.probabilities.adapters import measure_strategy
from market_lab.probabilities.db import ProbabilityDB
from market_lab.probabilities.measure import measure_setup
from market_lab.strategies.registry import SETUP_REGISTRY, STRATEGY_REGISTRY, build_strategy
from market_lab.strategies.setups import filters
from market_lab.watchlist import load_watchlist

DEFAULT_HORIZONS = ("swing", "intraday")
DEFAULT_VARIANTS = ("raw",)


@dataclass
class SweepResult:
    run_date: str
    measured: int = 0
    tickers: int = 0
    failures: list[str] = field(default_factory=list)
    # Set when the sweep refused to start, with the reason. A refusal is not
    # a failure of any one ticker and must not be read as "measured nothing".
    refused: str | None = None


class SweepQuotaError(RuntimeError):
    """OpenD's remaining K-line quota is smaller than the run needs."""


def level_filter_for(variant: str, *, atr: pd.Series):
    """The filter callable for `variant`, or None for the unfiltered run."""
    if variant == "raw":
        return None
    if variant == "htf_bias":
        # Needs a second, coarser frame the sweep doesn't fetch. Available
        # through the backtest skill, which fetches one on demand.
        raise ValueError("the htf_bias variant needs a higher-timeframe frame; not available in the sweep")
    if variant not in filters.FILTERS:
        raise ValueError(f"unknown variant '{variant}'. Available: raw, {', '.join(filters.FILTER_NAMES)}")
    fn = filters.FILTERS[variant]
    return partial(fn, atr=atr) if variant == "volume_node" else fn


def setups_for(horizon_key: str, requested: tuple[str, ...] | None) -> list[str]:
    keys = requested or tuple(SETUP_REGISTRY)
    return [k for k in keys if horizon_key in SETUP_REGISTRY[k].horizons]


def run_sweep(
    *,
    horizons: tuple[str, ...] = DEFAULT_HORIZONS,
    variants: tuple[str, ...] = DEFAULT_VARIANTS,
    tickers: tuple[str, ...] | None = None,
    limit: int | None = None,
    setups: tuple[str, ...] | None = None,
    include_strategies: bool = False,
    exit_rule: str = "fixed",
    stop_atr: float = 1.0,
    target_atr: float = 1.0,
    run_date: str | None = None,
    db: ProbabilityDB | None = None,
    timeout: float = 30.0,
    ignore_quota: bool = False,
    on_progress: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> SweepResult:
    """Run the sweep and store every measurement.

    `should_stop` is polled between tickers so a caller -- the task scheduler
    shutting down -- can end a run cleanly at a ticker boundary rather than
    mid-measurement, where it would leave a half-written ticker behind.
    """
    for key in horizons:
        if key not in HORIZONS:
            raise ValueError(f"unknown horizon '{key}'. Available: {', '.join(HORIZONS)}")
    for variant in variants:
        level_filter_for(variant, atr=pd.Series(dtype=float))   # validate before fetching

    entries = ([(t, "") for t in tickers] if tickers
               else [(w.ticker, w.market) for w in load_watchlist()])
    if limit:
        entries = entries[:limit]

    run_date = run_date or pd.Timestamp.now(tz="UTC").date().isoformat()
    created_at = pd.Timestamp.now(tz="UTC").isoformat()
    db = db or ProbabilityDB()
    result = SweepResult(run_date=run_date, tickers=len(entries))
    say = on_progress or (lambda _msg: None)

    # Pre-flight: one historical-K-line request per (OpenD ticker, horizon).
    # Running dry halfway leaves a half-measured table whose gaps read as
    # setups that found nothing. ASX goes through yfinance and needs no quota.
    opend_fetches = sum(
        len(horizons) for ticker, market in entries
        if (market or market_of(ticker)) in OPEND_SUPPORTED_MARKETS
    )
    if opend_fetches:
        quota = kline_quota_or_none()
        if quota is None:
            say("OpenD not reachable -- skipping the K-line quota check")
        else:
            say(f"OpenD K-line quota: {quota.remaining} of {quota.total}; this run needs ~{opend_fetches}")
            if quota.remaining < opend_fetches and not ignore_quota:
                result.refused = (f"K-line quota {quota.remaining} is below the ~{opend_fetches}"
                                  " this run needs; narrow it or ignore the quota")
                return result

    for ticker, market in entries:
        if should_stop and should_stop():
            result.failures.append("stopped before finishing -- remaining tickers not measured")
            break
        for horizon_key in horizons:
            horizon = resolve(horizon_key, market or "US")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    df = get_ohlcv_with_timeout(
                        ticker, ktype=horizon.ktype, lookback_days=horizon.lookback_days,
                        timeout_seconds=timeout,
                    )
            except Exception as exc:
                result.failures.append(f"{ticker}/{horizon_key}: fetch failed ({type(exc).__name__}: {exc})")
                continue
            if df.empty:
                result.failures.append(f"{ticker}/{horizon_key}: no data")
                continue

            atr = compute_atr(df, window=horizon.atr_window)
            keys = setups_for(horizon_key, setups)
            say(f"{ticker:10} {horizon_key:9} {len(df):5} bars, {len(keys)} setups")

            for variant in variants:
                level_filter = level_filter_for(variant, atr=atr)
                for setup_key in keys:
                    definition = SETUP_REGISTRY[setup_key]
                    measurement, _, _ = measure_setup(
                        df, atr, setup_key, definition.detect_fn, horizon,
                        variant=variant, level_filter=level_filter, exit_rule=exit_rule,
                        stop_atr_mult=stop_atr, target_atr_mult=target_atr,
                    )
                    db.save(run_date, ticker, market or "", definition.family,
                            horizon.ktype, horizon.lookback_days, measurement, created_at)
                    result.measured += 1

            if include_strategies:
                for key, definition in STRATEGY_REGISTRY.items():
                    measurement, _ = measure_strategy(df, ticker, key, build_strategy(key), horizon)
                    db.save(run_date, ticker, market or "", definition.family,
                            horizon.ktype, horizon.lookback_days, measurement, created_at)
                    result.measured += 1

    return result
