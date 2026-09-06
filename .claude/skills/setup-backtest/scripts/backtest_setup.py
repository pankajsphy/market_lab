"""Backtest one setup on one ticker at one horizon, and price the trades that
are still live.

    uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py AAPL unicorn
    uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py AAPL vwap_band_fade --horizon intraday
    uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py KCN.AX rejection --compare-horizons

Every number comes from `market_lab.probabilities.measure`, the same code the
watchlist sweep and the ticker-analysis skill call -- so the same question
asked three ways gives one answer. Nothing here is estimated.

stdout carries the report (or JSON with --json); diagnostics go to stderr, so
it pipes safely.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import sys
import warnings
from dataclasses import asdict, dataclass

import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.data.router import get_ohlcv_with_timeout, market_of
from market_lab.horizons import HORIZONS, resolve
from market_lab.probabilities.measure import (
    EXIT_RULES,
    MIN_MEANINGFUL_SAMPLE,
    measure_setup,
    pending_levels,
)
from market_lab.scanning.risk import (
    catastrophic_stop,
    position_size,
    risk_reward_ratio,
)
from market_lab.strategies.registry import SETUP_REGISTRY
from market_lab.strategies.setups import filters

# Wider than the sweep's default grid; --optimize is a sensitivity check, so it
# needs enough spread to show whether the edge is robust or balanced on a knife.
OPTIMIZE_STOPS = (0.5, 1.0, 1.5, 2.0)
OPTIMIZE_TARGETS = (1.0, 1.5, 2.0, 3.0)


@dataclass(frozen=True)
class Plan:
    direction: str
    entry: float
    stop: float | None
    target: float | None
    catastrophic: float | None
    rrr: float | None
    shares: float | None
    detected: str
    distance_pct: float


def _route_sdk_logging_to_stderr() -> None:
    """Permanently point the Moomoo SDK's console log at stderr.

    `_quiet_stdout` below covers writes that happen while work is in progress,
    but the SDK's network thread logs its disconnect *after* the client is
    closed -- sometimes after the fd has been restored -- and that line lands
    in the middle of --json output. Rebinding the handler catches it whenever
    it fires, which the fd swap cannot. Both are needed: this one for the
    async logging, the fd swap for everything written directly to stdout.
    """
    for handler in logging.getLogger("FTConsoleLog").handlers:
        if isinstance(handler, logging.StreamHandler):
            handler.setStream(sys.stderr)


@contextlib.contextmanager
def _quiet_stdout():
    """Send everything written to stdout to stderr instead, at the file
    descriptor level. Same helper, and same reasoning, as `ticker-analysis`.

    The Moomoo SDK installs a logging handler bound to the real `sys.stdout`
    when it is imported, so `contextlib.redirect_stdout` -- which only rebinds
    the Python-level name -- does not reach it. Moving fd 1 itself catches that
    handler and any C-level write besides, which is what keeps `--json`
    pipeable and the plain report free of connection chatter.
    """
    sys.stdout.flush()
    saved = os.dup(1)
    try:
        os.dup2(2, 1)
        yield
    finally:
        sys.stdout.flush()
        os.dup2(saved, 1)
        os.close(saved)


def _fetch(ticker: str, horizon, timeout: float) -> pd.DataFrame:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with _quiet_stdout():
            return get_ohlcv_with_timeout(
                ticker, ktype=horizon.ktype, lookback_days=horizon.lookback_days, timeout_seconds=timeout
            )


def _level_filter(variant: str, df: pd.DataFrame, atr: pd.Series, ticker: str, horizon, timeout: float):
    """The filter for `variant`. `htf_bias` needs a coarser frame, fetched here
    rather than in the sweep because one ticker can afford the extra call."""
    if variant == "raw":
        return None
    if variant == "htf_bias":
        coarser = {"5min": "1h", "15min": "1h", "1h": "daily", "daily": "1w"}.get(horizon.ktype, "daily")
        htf = _fetch_htf(ticker, coarser, horizon, timeout)
        return lambda frame, levels: filters.htf_bias(frame, levels, htf_df=htf)
    if variant == "volume_node":
        return lambda frame, levels: filters.volume_node(frame, levels, atr=atr)
    if variant not in filters.FILTERS:
        raise SystemExit(f"unknown variant '{variant}'. Available: raw, {', '.join(filters.FILTER_NAMES)}")
    return filters.FILTERS[variant]


def _fetch_htf(ticker: str, ktype: str, horizon, timeout: float) -> pd.DataFrame:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with _quiet_stdout():
            return get_ohlcv_with_timeout(
                ticker, ktype=ktype, lookback_days=horizon.lookback_days * 2, timeout_seconds=timeout
            )


def _plans(live, account_balance: float | None, risk_pct: float) -> list[Plan]:
    plans = []
    for level in live:
        stop, target = level.stop, level.target
        catastrophic = round(catastrophic_stop(level.entry, stop), 4) if stop is not None else None
        rrr = round(risk_reward_ratio(level.entry, stop, target), 2) if stop is not None and target else None
        shares = None
        if account_balance and stop is not None:
            shares = round(position_size(account_balance, risk_pct, level.entry, stop), 2)
        plans.append(Plan(
            direction=level.direction, entry=level.entry, stop=stop, target=target,
            catastrophic=catastrophic, rrr=rrr, shares=shares,
            detected=level.detected, distance_pct=level.distance_pct,
        ))
    return plans


def _sentiment(ticker: str) -> dict | None:
    """News/community tone, if the sentiment layer is available.

    Context only: it is fetched now and the hit rate was measured over years of
    bars, so the two are not the same kind of evidence and this never touches
    the statistics. Any failure degrades to None rather than breaking the run.
    """
    try:
        from market_lab.data.sentiment import sentiment_snapshot
    except ImportError:
        return None

    try:
        with _quiet_stdout():
            snapshot = sentiment_snapshot(ticker)
    except Exception as exc:  # never let a news endpoint break a backtest
        sys.stderr.write(f"sentiment unavailable: {exc}\n")
        return None

    return asdict(snapshot) if snapshot.available else None


def _measure(df, atr, setup_key, horizon, args, level_filter, *, exit_rule=None, stop=None, target=None):
    return measure_setup(
        df, atr, setup_key, SETUP_REGISTRY[setup_key].detect_fn, horizon,
        variant=args.variant, level_filter=level_filter,
        exit_rule=exit_rule or args.exit_rule,
        stop_atr_mult=stop if stop is not None else args.stop_atr,
        target_atr_mult=target if target is not None else args.target_atr,
    )


def _optimize(df, atr, setup_key, horizon, args, level_filter) -> pd.DataFrame:
    rows = []
    for exit_rule in EXIT_RULES:
        for stop in OPTIMIZE_STOPS:
            for target in OPTIMIZE_TARGETS:
                m, _, _ = _measure(df, atr, setup_key, horizon, args, level_filter,
                                   exit_rule=exit_rule, stop=stop, target=target)
                if m.entered == 0:
                    continue
                rows.append({
                    "exit_rule": exit_rule, "stop_atr": stop, "target_atr": target,
                    "trades": m.entered, "win_rate": m.win_rate,
                    "win_rate_lb": m.win_rate_lb, "avg_r": m.avg_r, "total_r": m.total_r,
                })
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values("avg_r", ascending=False).reset_index(drop=True)


def _pct(value) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def _num(value, digits=2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _print_report(ticker, setup_key, horizon, df, measurement, plans, grid, comparison, sentiment) -> None:
    definition = SETUP_REGISTRY[setup_key]
    print(f"{ticker}  {definition.name}  [{horizon.key} / {horizon.ktype} / variant={measurement.variant}]")
    print(f"{len(df)} bars, {measurement.sessions} sessions, "
          f"{str(df.index[0])[:16]} .. {str(df.index[-1])[:16]}")
    if horizon.note:
        print(f"!! {horizon.note}")
    print()

    print("MEASURED PERFORMANCE")
    print(f"  levels found       {measurement.levels}")
    print(f"  filled             {measurement.entered}   (never filled: {measurement.no_entry})")
    print(f"  win rate           {_pct(measurement.win_rate)}  "
          f"(Wilson 95% lower bound {_pct(measurement.win_rate_lb)}, n={measurement.entered})")
    print(f"  expectancy         {_num(measurement.avg_r)}R per trade")
    print(f"  total              {_num(measurement.total_r)}R,  max drawdown {_num(measurement.max_dd_r)}R")
    print(f"  planned R:R        {'n/a' if measurement.planned_rrr is None else f'1:{measurement.planned_rrr:.2f}'}")
    print(f"  exits              stop {measurement.stop_atr_mult}x ATR, target "
          f"{measurement.target_atr_mult}x ATR, rule '{measurement.exit_rule}'")
    if horizon.flat_at_session_close:
        print(f"  ended at the bell  {measurement.session_closes} of {measurement.entered}")
    else:
        print(f"  timed out          {measurement.timeouts} of {measurement.entered}")
    if measurement.note:
        print(f"  !! {measurement.note}")
    if 0 < measurement.entered < MIN_MEANINGFUL_SAMPLE:
        print(f"  !! fewer than {MIN_MEANINGFUL_SAMPLE} filled trades -- quote the count, not the rate")
    print()

    if comparison is not None and not comparison.empty:
        print("THE SAME SETUP ACROSS HORIZONS  (different questions -- read side by side, do not rank)")
        print(comparison.to_string(index=False))
        print()

    print(f"PENDING LEVELS  ({len(plans)} not yet reached)")
    if not plans:
        print("  none -- every recent level has already filled")
    else:
        header = f"  {'dir':<6}{'entry':>10}{'stop':>10}{'target':>10}{'catastr':>10}{'R:R':>7}{'size':>10}{'away':>8}  detected"
        print(header)
        for plan in plans:
            print(f"  {plan.direction:<6}{plan.entry:>10.4f}{_num(plan.stop, 4):>10}{_num(plan.target, 4):>10}"
                  f"{_num(plan.catastrophic, 4):>10}{_num(plan.rrr):>7}"
                  f"{'n/a' if plan.shares is None else f'{plan.shares:g}':>10}"
                  f"{plan.distance_pct:>7.2f}%  {plan.detected}")
        if horizon.flat_at_session_close:
            print("  (intraday: these must be flat by the session close -- the hit rate was measured that way)")
    print()

    if grid is not None and not grid.empty:
        print("EXIT SENSITIVITY  (in-sample: the best row here is fitted to this history, not a recommendation)")
        print(grid.head(12).round(3).to_string(index=False))
        print()

    if sentiment:
        print("CONTEXT -- not part of any number above")
        print(f"  sentiment  {sentiment['label']}: bullish {sentiment['bull_pct']:.0f}% / "
              f"bearish {sentiment['bear_pct']:.0f}% / neutral {sentiment['neutral_pct']:.0f}% "
              f"({sentiment['post_count']} posts, {sentiment['news_count']} articles)")
        for headline in sentiment.get("top_headlines", [])[:3]:
            print(f"    - {headline}")
        print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ticker")
    parser.add_argument("setup", help=f"registry key; one of: {', '.join(sorted(SETUP_REGISTRY))}")
    parser.add_argument("--horizon", default="swing", choices=sorted(HORIZONS))
    parser.add_argument("--ktype", default=None, help="override the horizon's ktype")
    parser.add_argument("--lookback-days", type=int, default=None, help="override the horizon's lookback")
    parser.add_argument("--variant", default="raw",
                        help=f"raw, or a filter: {', '.join(filters.FILTERS)}")
    parser.add_argument("--exit-rule", default="fixed", choices=sorted(EXIT_RULES))
    parser.add_argument("--stop-atr", type=float, default=1.0)
    parser.add_argument("--target-atr", type=float, default=1.0)
    parser.add_argument("--account-balance", type=float, default=None, help="enables position sizing")
    parser.add_argument("--risk-pct", type=float, default=1.0, help="percent of balance risked per trade")
    parser.add_argument("--optimize", action="store_true", help="sweep exit rules and SL/PT multiples")
    parser.add_argument("--compare-horizons", action="store_true",
                        help="measure this setup on every horizon it declares")
    parser.add_argument("--no-sentiment", action="store_true")
    parser.add_argument("--json", action="store_true", help="machine-readable output on stdout")
    parser.add_argument("--timeout", type=float, default=30.0)
    args = parser.parse_args(argv)
    _route_sdk_logging_to_stderr()

    if args.setup not in SETUP_REGISTRY:
        parser.error(f"unknown setup '{args.setup}'. Available: {', '.join(sorted(SETUP_REGISTRY))}")

    definition = SETUP_REGISTRY[args.setup]
    market = market_of(args.ticker)
    horizon = resolve(args.horizon, market)
    if args.ktype or args.lookback_days:
        from dataclasses import replace

        horizon = replace(
            horizon,
            ktype=args.ktype or horizon.ktype,
            lookback_days=args.lookback_days or horizon.lookback_days,
        )

    if args.horizon not in definition.horizons:
        sys.stderr.write(
            f"!! {args.setup} declares horizons {definition.horizons}; measuring it on "
            f"'{args.horizon}' anyway, but expect few or no levels.\n"
        )

    df = _fetch(args.ticker, horizon, args.timeout)
    if df.empty:
        sys.stderr.write(f"no data for {args.ticker} at {horizon.ktype}\n")
        return 1

    atr = compute_atr(df, window=horizon.atr_window)
    level_filter = _level_filter(args.variant, df, atr, args.ticker, horizon, args.timeout)
    measurement, trades, _ = _measure(df, atr, args.setup, horizon, args, level_filter)
    live = pending_levels(df, atr, trades, horizon,
                          stop_atr_mult=args.stop_atr, target_atr_mult=args.target_atr)
    plans = _plans(live, args.account_balance, args.risk_pct)

    grid = _optimize(df, atr, args.setup, horizon, args, level_filter) if args.optimize else None

    comparison = None
    if args.compare_horizons:
        rows = []
        for key in definition.horizons:
            other = resolve(key, market)
            other_df = _fetch(args.ticker, other, args.timeout)
            if other_df.empty:
                rows.append({"horizon": key, "ktype": other.ktype, "note": "no data"})
                continue
            other_atr = compute_atr(other_df, window=other.atr_window)
            other_filter = _level_filter(args.variant, other_df, other_atr, args.ticker, other, args.timeout)
            m, _, _ = _measure(other_df, other_atr, args.setup, other, args, other_filter)
            rows.append({
                "horizon": key, "ktype": other.ktype, "sessions": m.sessions,
                "levels": m.levels, "filled": m.entered,
                "win_rate": None if m.win_rate is None else round(m.win_rate, 3),
                "win_rate_lb": None if m.win_rate_lb is None else round(m.win_rate_lb, 3),
                "avg_r": None if m.avg_r is None else round(m.avg_r, 3),
                "note": m.note[:48],
            })
        comparison = pd.DataFrame(rows)

    sentiment = None if args.no_sentiment else _sentiment(args.ticker)

    if args.json:
        print(json.dumps({
            "ticker": args.ticker,
            "setup": args.setup,
            "horizon": {"key": horizon.key, "ktype": horizon.ktype,
                        "lookback_days": horizon.lookback_days, "note": horizon.note},
            "measurement": asdict(measurement),
            "pending": [asdict(p) for p in plans],
            "optimize": [] if grid is None or grid.empty else grid.to_dict(orient="records"),
            "compare_horizons": [] if comparison is None else comparison.to_dict(orient="records"),
            "sentiment": sentiment,
        }, indent=2, default=str))
    else:
        _print_report(args.ticker, args.setup, horizon, df, measurement, plans, grid, comparison, sentiment)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
