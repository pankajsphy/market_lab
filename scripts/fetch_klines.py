"""One-off data-fetch script: pull real OHLCV history for one or more
symbols via the Moomoo OpenD gateway (the same connection
`market_lab.core.data.moomoo.MoomooClient` already wraps), writing CSVs in
the exact shape `data/US_AAPL_daily.csv` already uses -- so
`market_lab.scanning.io.load_ohlcv_csv` reads them unmodified.

This lives outside the `vp_playbook` package on purpose: per the README,
"this project never fetches live data itself" -- this script has the same
one-off status as how the existing sample AAPL CSV was produced.

Requires Moomoo OpenD running and logged in locally (default 127.0.0.1:11111).

Usage:
    python scripts/fetch_klines.py US.AAPL US.NVDA --ktype daily 1h 30min 15min
    python scripts/fetch_klines.py US.AAPL --ktype 1h --lookback 1h=6mo
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from market_lab.core.data.moomoo import MoomooClient
from market_lab.core.ktypes import resolve_ktype

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Default lookback per native KLType, chosen so coarser bars get a longer
# window and finer intraday bars stay short (less noisy, faster to pull).
DEFAULT_LOOKBACK = {
    "K_DAY": "1y",
    "K_60M": "3mo",
    "K_30M": "1mo",
    "K_15M": "2w",
}

_LOOKBACK_RE = re.compile(r"^(\d+)(y|mo|w|d)$")


def parse_lookback(spec: str) -> pd.DateOffset:
    """Parse '1y' / '3mo' / '2w' / '10d' into a `pd.DateOffset`."""
    m = _LOOKBACK_RE.match(spec.strip().lower())
    if not m:
        raise ValueError(f"bad lookback {spec!r}; expected e.g. '1y', '3mo', '2w', '10d'")
    n, unit = int(m.group(1)), m.group(2)
    if unit == "y":
        return pd.DateOffset(years=n)
    if unit == "mo":
        return pd.DateOffset(months=n)
    if unit == "w":
        return pd.DateOffset(weeks=n)
    return pd.DateOffset(days=n)


def fetch_one(client: MoomooClient, code: str, ktype_alias: str, lookback_overrides: dict[str, str]) -> Path:
    ktype = resolve_ktype(ktype_alias)
    lookback_spec = lookback_overrides.get(ktype) or DEFAULT_LOOKBACK.get(ktype, "1y")
    offset = parse_lookback(lookback_spec)

    end_date = pd.Timestamp.today().normalize().date()
    start_date = (pd.Timestamp(end_date) - offset).date()

    df = client.get_historical_klines(
        code, ktype=ktype, start=start_date.isoformat(), end=end_date.isoformat(), max_count=100_000
    )
    if df.empty:
        raise RuntimeError(f"no bars returned for {code} {ktype_alias} (start={start_date})")

    symbol = code.split(".")[-1]
    out_path = DATA_DIR / f"US_{symbol}_{ktype_alias}.csv"
    df.to_csv(out_path)
    print(f"{code:<10} {ktype_alias:<8} {lookback_spec:>5} back to {start_date}: {len(df):>5} bars -> {out_path}")
    return out_path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("symbols", nargs="+", help="e.g. US.AAPL US.NVDA")
    parser.add_argument(
        "--ktype", nargs="+", default=["daily"], help="one or more of: daily, 1h, 30min, 15min (or any native K_* name)"
    )
    parser.add_argument(
        "--lookback",
        nargs="*",
        default=[],
        metavar="KTYPE=SPEC",
        help="override the default lookback for a ktype, e.g. --lookback 1h=6mo daily=2y",
    )
    args = parser.parse_args(argv)

    overrides: dict[str, str] = {}
    for item in args.lookback:
        ktype_alias, _, spec = item.partition("=")
        if not spec:
            raise SystemExit(f"--lookback entries must look like 'ktype=spec', got {item!r}")
        overrides[resolve_ktype(ktype_alias)] = spec

    DATA_DIR.mkdir(exist_ok=True)
    with MoomooClient() as client:
        for symbol in args.symbols:
            for ktype_alias in args.ktype:
                fetch_one(client, symbol, ktype_alias, overrides)


if __name__ == "__main__":
    main()
