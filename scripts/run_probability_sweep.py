"""Batch entrypoint: measure every setup on every watchlist ticker, per horizon,
and persist the results to probabilities.db.

    uv run python scripts/run_probability_sweep.py --limit 3
    uv run python scripts/run_probability_sweep.py --horizons swing,intraday
    uv run python scripts/run_probability_sweep.py --variants raw,pd_zone,trend_matrix
    uv run python scripts/run_probability_sweep.py --include-strategies --markdown outputs/

Shaped like `run_screener.py`: this script is the only thing that fetches and
measures, and everything else (the matrices, the skill, any UI) reads the DB.

Bars are fetched once per (ticker, horizon) and reused across every setup and
every variant measured on them -- 63 tickers over 2 horizons is 126 fetches,
not 126 x however many setups. A ticker that fails is recorded and the sweep
carries on; one dead symbol should not cost the other 62.
"""

from __future__ import annotations

import argparse
import sys
import warnings
from functools import partial

import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.data.moomoo_extras import kline_quota_or_none
from market_lab.data.router import OPEND_SUPPORTED_MARKETS, get_ohlcv_with_timeout, market_of
from market_lab.horizons import HORIZONS, resolve
from market_lab.probabilities.adapters import measure_strategy
from market_lab.probabilities.db import ProbabilityDB
from market_lab.probabilities.matrix import to_markdown, rank_setups
from market_lab.probabilities.measure import measure_setup
from market_lab.strategies.registry import SETUP_REGISTRY, STRATEGY_REGISTRY, build_strategy
from market_lab.strategies.setups import filters
from market_lab.watchlist import load_watchlist

DEFAULT_HORIZONS = ("swing", "intraday")
DEFAULT_VARIANTS = ("raw",)


def _csv(value: str) -> tuple[str, ...]:
    return tuple(v.strip() for v in value.split(",") if v.strip())


def _level_filter(variant: str, *, atr: pd.Series):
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
    if variant == "volume_node":
        return partial(fn, atr=atr)
    return fn


def _setups_for(horizon_key: str, requested: tuple[str, ...] | None) -> list[str]:
    keys = requested or tuple(SETUP_REGISTRY)
    return [k for k in keys if horizon_key in SETUP_REGISTRY[k].horizons]


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--horizons", type=_csv, default=DEFAULT_HORIZONS,
                        help=f"comma-separated; available: {', '.join(HORIZONS)}")
    parser.add_argument("--tickers", type=_csv, default=None, help="override the watchlist")
    parser.add_argument("--limit", type=int, default=None, help="only the first N tickers (smoke-test run)")
    parser.add_argument("--setups", type=_csv, default=None,
                        help="comma-separated registry keys (default: every setup valid for the horizon)")
    parser.add_argument("--variants", type=_csv, default=DEFAULT_VARIANTS,
                        help=f"raw plus any of: {', '.join(filters.FILTER_NAMES)}")
    parser.add_argument("--include-strategies", action="store_true",
                        help="also measure the 9 registered generic strategies, via probabilities.adapters")
    parser.add_argument("--exit-rule", default="fixed", help="fixed | alternative | breakeven | lockin")
    parser.add_argument("--stop-atr", type=float, default=1.0)
    parser.add_argument("--target-atr", type=float, default=1.0)
    parser.add_argument("--run-date", default=None, help="label to store this run under (default: today, UTC)")
    parser.add_argument("--db", default=None, help="probabilities.db path")
    parser.add_argument("--markdown", default=None, help="directory to write one matrix per horizon into")
    parser.add_argument("--timeout", type=float, default=30.0, help="per-fetch timeout, seconds")
    parser.add_argument("--ignore-quota", action="store_true",
                        help="run even when OpenD's remaining K-line quota looks too small")
    args = parser.parse_args(argv)

    for horizon_key in args.horizons:
        if horizon_key not in HORIZONS:
            parser.error(f"unknown horizon '{horizon_key}'. Available: {', '.join(HORIZONS)}")

    if args.tickers:
        entries = [(t, "") for t in args.tickers]
    else:
        entries = [(w.ticker, w.market) for w in load_watchlist()]
    if args.limit:
        entries = entries[: args.limit]

    run_date = args.run_date or pd.Timestamp.now(tz="UTC").date().isoformat()
    created_at = pd.Timestamp.now(tz="UTC").isoformat()
    db = ProbabilityDB(args.db)

    print(f"Sweep {run_date}: {len(entries)} tickers x {len(args.horizons)} horizons "
          f"x variants {', '.join(args.variants)}")

    # Pre-flight: one historical-K-line request per (OpenD ticker, horizon), and
    # running dry halfway leaves a half-measured table whose gaps read as setups
    # that found nothing. ASX names go through yfinance and need no quota, so a
    # missing gateway is a reason to skip this check, not to stop.
    opend_fetches = sum(
        len(args.horizons) for ticker, market in entries
        if (market or market_of(ticker)) in OPEND_SUPPORTED_MARKETS
    )
    if opend_fetches:
        quota = kline_quota_or_none()
        if quota is None:
            print("  (OpenD not reachable -- skipping the K-line quota check)")
        else:
            print(f"  OpenD K-line quota: {quota.remaining} remaining of {quota.total}; "
                  f"this run needs about {opend_fetches}")
            if quota.remaining < opend_fetches and not args.ignore_quota:
                print("  Not enough quota for a complete run. Narrow it with --limit/--horizons, "
                      "or pass --ignore-quota to start anyway.")
                return 1

    failures: list[str] = []
    measured = 0

    for ticker, market in entries:
        for horizon_key in args.horizons:
            horizon = resolve(horizon_key, market or "US")
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    df = get_ohlcv_with_timeout(
                        ticker, ktype=horizon.ktype, lookback_days=horizon.lookback_days,
                        timeout_seconds=args.timeout,
                    )
            except Exception as exc:  # includes OhlcvTimeoutError -- record it and carry on
                failures.append(f"{ticker}/{horizon_key}: fetch failed ({type(exc).__name__}: {exc})")
                continue

            if df.empty:
                failures.append(f"{ticker}/{horizon_key}: no data")
                continue

            atr = compute_atr(df, window=horizon.atr_window)
            setup_keys = _setups_for(horizon_key, args.setups)
            print(f"  {ticker:10} {horizon_key:9} {len(df):5} bars, {df.index.normalize().nunique():4} sessions, "
                  f"{len(setup_keys)} setups", flush=True)

            for variant in args.variants:
                try:
                    level_filter = _level_filter(variant, atr=atr)
                except ValueError as exc:
                    parser.error(str(exc))

                for setup_key in setup_keys:
                    definition = SETUP_REGISTRY[setup_key]
                    measurement, _, _ = measure_setup(
                        df, atr, setup_key, definition.detect_fn, horizon,
                        variant=variant, level_filter=level_filter,
                        exit_rule=args.exit_rule,
                        stop_atr_mult=args.stop_atr, target_atr_mult=args.target_atr,
                    )
                    db.save(run_date, ticker, market or "", definition.family,
                            horizon.ktype, horizon.lookback_days, measurement, created_at)
                    measured += 1

            if args.include_strategies:
                for key, definition in STRATEGY_REGISTRY.items():
                    measurement, _ = measure_strategy(
                        df, ticker, key, build_strategy(key), horizon,
                    )
                    db.save(run_date, ticker, market or "", definition.family,
                            horizon.ktype, horizon.lookback_days, measurement, created_at)
                    measured += 1

    print(f"\n{measured} measurements saved to {db.db_path}")
    if failures:
        print(f"{len(failures)} fetches failed:")
        for failure in failures:
            print(f"  - {failure}")

    rows = db.load_run(run_date)
    for horizon_key in args.horizons:
        for variant in args.variants:
            print()
            print(to_markdown(rows, horizon=horizon_key, variant=variant))

        ranked = rank_setups(rows, horizon=horizon_key)
        if not ranked.empty:
            print(f"\nPooled across tickers -- {horizon_key}:")
            print(ranked[["tickers", "entered", "win_rate", "win_rate_lb", "avg_r", "thin_sample"]]
                  .round(3).to_string())

    if args.markdown:
        from pathlib import Path

        out_dir = Path(args.markdown)
        out_dir.mkdir(parents=True, exist_ok=True)
        for horizon_key in args.horizons:
            for variant in args.variants:
                path = out_dir / f"probabilities_{horizon_key}_{variant}_{run_date}.md"
                path.write_text(to_markdown(rows, horizon=horizon_key, variant=variant) + "\n")
                print(f"wrote {path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
