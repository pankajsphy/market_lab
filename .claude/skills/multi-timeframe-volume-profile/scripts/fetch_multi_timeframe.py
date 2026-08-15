"""Fetch OHLCV bars for any ticker across 5 timeframes via Yahoo Finance
(yfinance), one CSV per (timeframe, lookback) pair.

Rewritten (Phase 6 consolidation) to call `market_lab.data.yfinance_source`
instead of its own from-scratch yfinance wrapper -- that duplication existed
only because `market_lab` wasn't installable from this skill's environment
before the consolidation.

Default timeframe/lookback ladder (each finer timeframe gets a shorter
lookback, matching yfinance's own intraday retention limits -- 60m keeps
~730 days, everything finer than that keeps ~60 days):

    4h  / 2 months   (built by resampling 60m bars -- yfinance has no native 4h)
    1h  / 1 month
    30m / 2 weeks
    15m / 1 week
    5m  / 2 days

Works for any yfinance-recognized symbol: bare US tickers ("AAPL"), ASX
(".AX"), or any other Yahoo-supported suffix -- pass --tz explicitly for
exchanges other than US/ASX since intraday timestamps are converted from
UTC into the exchange's local time for readability.

Usage:
    python fetch_multi_timeframe.py AAPL
    python fetch_multi_timeframe.py KCN.AX --out-dir outputs/multi_timeframe_analysis
    python fetch_multi_timeframe.py 7203.T --tz Asia/Tokyo
"""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

import pandas as pd
import pytz

from market_lab.data.yfinance_source import default_timezone, fetch_ohlcv, resample_ohlcv

# (label, yfinance interval, lookback, resample_to) -- resample_to is None
# unless the requested timeframe has no native yfinance interval.
DEFAULT_REQUESTS = [
    ("4h_2mo", "60m", dt.timedelta(days=61), "4h"),
    ("1h_1mo", "60m", dt.timedelta(days=31), None),
    ("30min_2wk", "30m", dt.timedelta(weeks=2), None),
    ("15min_1wk", "15m", dt.timedelta(weeks=1), None),
    ("5min_2d", "5m", dt.timedelta(days=2), None),
]


def _fetch_raw(symbol: str, interval: str, lookback: dt.timedelta, tz: pytz.BaseTzInfo) -> pd.DataFrame:
    end = dt.date.today() + dt.timedelta(days=1)  # yfinance's `end` is exclusive
    start = end - lookback
    return fetch_ohlcv(symbol, start=start.isoformat(), end=end.isoformat(), interval=interval, tz=tz)


def _is_cached_today(out_path: Path) -> bool:
    if not out_path.exists():
        return False
    mtime_date = dt.date.fromtimestamp(out_path.stat().st_mtime)
    return mtime_date == dt.date.today()


def fetch_one(
    symbol: str, out_dir: Path, label: str, interval: str, lookback: dt.timedelta, resample_to: str | None,
    tz: pytz.BaseTzInfo, *, force: bool = False,
) -> Path:
    out_path = out_dir / f"{label}.csv"

    if not force and _is_cached_today(out_path):
        cached = pd.read_csv(out_path, index_col=0)
        print(f"{label:<12} {len(cached):>5} bars (cached from earlier today) -> {out_path}")
        return out_path

    df = _fetch_raw(symbol, interval, lookback, tz)
    if df.empty:
        raise RuntimeError(f"no bars returned for {symbol} {label} (interval={interval}, lookback={lookback})")
    if resample_to:
        df = resample_ohlcv(df, resample_to)

    df.to_csv(out_path)
    print(f"{label:<12} {len(df):>5} bars ({df.index[0]} -> {df.index[-1]}) -> {out_path}")
    return out_path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Fetch a ticker's OHLCV bars across 5 timeframes via yfinance.")
    parser.add_argument("symbol", help="e.g. AAPL, KCN.AX, 7203.T")
    parser.add_argument("--tz", default=None, help="IANA timezone name; auto-detected for bare/US and .AX tickers if omitted")
    parser.add_argument(
        "--out-dir", default=None,
        help="output directory for CSVs (default: outputs/multi_timeframe_analysis/<SYMBOL>/data, relative to repo root)",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="refetch even if a CSV already exists from earlier today (default: reuse it, since intraday bars for finer timeframes don't change once written and this avoids hammering yfinance on repeat runs)",
    )
    args = parser.parse_args(argv)

    tz = pytz.timezone(args.tz) if args.tz else default_timezone(args.symbol)
    repo_root = Path(__file__).resolve().parents[4]  # .claude/skills/<name>/scripts/ -> repo root
    out_dir = Path(args.out_dir) if args.out_dir else repo_root / "outputs" / "multi_timeframe_analysis" / args.symbol.replace(".", "_") / "data"
    out_dir.mkdir(parents=True, exist_ok=True)

    for label, interval, lookback, resample_to in DEFAULT_REQUESTS:
        fetch_one(args.symbol, out_dir, label, interval, lookback, resample_to, tz, force=args.force)


if __name__ == "__main__":
    main()
