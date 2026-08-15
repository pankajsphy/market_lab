"""Command-line entry points: `vp-backtest` and `vp-scan`."""

from __future__ import annotations

import argparse

from market_lab.core.indicators import atr as compute_atr
from market_lab.scanning.io import load_ohlcv_csv
from market_lab.scanning.scanner import DEFAULT_SETUPS, format_report, run_setups, scan
from market_lab.strategies.vp_playbook.backtest.engine import simulate_trades
from market_lab.strategies.vp_playbook.backtest.report import summarize
from market_lab.strategies.vp_playbook.setups import reversal


def _parse_setups(value: str) -> tuple[str, ...]:
    return tuple(s.strip() for s in value.split(",") if s.strip())


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("csv_path", help="OHLCV CSV file (see market_lab.scanning.io.load_ohlcv_csv)")
    parser.add_argument(
        "--setups", type=_parse_setups, default=DEFAULT_SETUPS, help="comma-separated: volume_accumulation,trend,rejection"
    )
    parser.add_argument("--resample", default=None, help="e.g. 30min, 4h, 1D -- downsample the CSV before analysis")
    parser.add_argument("--atr-window", type=int, default=14, help="ATR lookback (default 14; shrink for short history)")


def backtest_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Backtest the Volume Profile playbook against an OHLCV CSV.")
    _add_common_args(parser)
    parser.add_argument("--include-reversals", action="store_true", help="also backtest the Reversal-on-fail wrapper")
    args = parser.parse_args(argv)

    df = load_ohlcv_csv(args.csv_path, resample=args.resample)
    atr = compute_atr(df, window=args.atr_window)
    levels = run_setups(df, atr, setups=args.setups)
    if args.include_reversals:
        levels = levels + reversal.apply_reversals(df, levels, atr)

    trades = simulate_trades(df, levels, atr)
    report = summarize(trades)

    print(f"{len(df)} bars, {len(levels)} levels detected ({', '.join(args.setups)})")
    print(f"Entered: {report.entered_trades}/{report.total_levels}  (no entry: {report.no_entry})")
    print(f"Win rate: {report.win_rate:.1%}" if report.win_rate is not None else "Win rate: n/a")
    print(f"Avg R: {report.avg_r_multiple:.3f}" if report.avg_r_multiple is not None else "Avg R: n/a")
    print(f"Total R: {report.total_r_multiple:.2f}")
    print(f"Max drawdown: {report.max_drawdown_r:.2f}R")
    if report.planned_rrr_avg is not None:
        print(f"Planned RRR (avg): 1:{report.planned_rrr_avg:.2f}")


def scan_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Scan an OHLCV CSV for currently active Volume Profile playbook levels.")
    _add_common_args(parser)
    parser.add_argument("--no-reversals", action="store_true", help="skip the Reversal-on-fail wrapper")
    args = parser.parse_args(argv)

    df = load_ohlcv_csv(args.csv_path, resample=args.resample)
    active = scan(df, setups=args.setups, include_reversals=not args.no_reversals, atr_window=args.atr_window)
    print(format_report(active, code=args.csv_path))


if __name__ == "__main__":
    backtest_main()
