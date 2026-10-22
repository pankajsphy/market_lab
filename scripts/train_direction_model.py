"""Train a daily baseline from supplied historical OHLCV CSVs and score latest bars.

Example (dry-run, no database write):
    uv run python scripts/train_direction_model.py --bars BHP.AX=/path/BHP.csv --bars CBA.AX=/path/CBA.csv

CSV columns: Date, Open, High, Low, Close, Volume. Bars must be final,
exchange-local daily bars on a consistent corporate-action adjustment basis.
This is experimental research; it is not a trading signal.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from market_lab.data.router import get_ohlcv_with_timeout
from market_lab.forecasting.direction.csv_io import load_bar_csv
from market_lab.forecasting.direction.dataset import build_daily_dataset
from market_lab.forecasting.direction.train import fit_daily_model, predict_latest


def _eligible_for_publication(forecast: dict, now: datetime | None = None) -> bool:
    tz = ZoneInfo("Australia/Sydney" if forecast["market"] == "AU" else "America/New_York")
    local = (now or datetime.now(tz)).astimezone(tz)
    origin = pd.Timestamp(forecast["as_of"]).date()
    # With daily vendor bars and no final-bar flag, require a 30-minute
    # post-close buffer and an origin dated *today* in the exchange's zone.
    return origin == local.date() and (local.hour, local.minute) >= (16, 30)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bars", action="append", metavar="SYMBOL=CSV", help="offline reproducible CSV input")
    source.add_argument("--symbol", action="append", help="fetch daily bars via market_lab's OHLCV router")
    parser.add_argument("--lookback-days", type=int, default=730)
    parser.add_argument("--db", default=None, help="reserved ledger path (publication is disabled pending validation)")
    parser.add_argument("--publish", action="store_true", help="request issuance; currently fails closed without calibration and final-bar proof")
    args = parser.parse_args(argv)
    if not 90 <= args.lookback_days <= 3650:
        raise ValueError("lookback-days must be 90..3650")
    if args.bars:
        frames = dict(load_bar_csv(spec) for spec in args.bars)
        count = len(args.bars)
    else:
        names = [symbol.strip().upper() for symbol in args.symbol]
        frames = {symbol: get_ohlcv_with_timeout(symbol, ktype="daily", lookback_days=args.lookback_days, timeout_seconds=30) for symbol in names}
        count = len(names)
    if len(frames) != count:
        raise ValueError("duplicate symbol in input")
    dataset = build_daily_dataset(frames)
    model = fit_daily_model(dataset)
    forecasts = predict_latest(model, frames)
    if args.publish:
        if not forecasts or not all(_eligible_for_publication(f) for f in forecasts):
            raise ValueError("stale historical or unconfirmed daily bar: cannot publish")
        if model.metrics["model_brier_delta"] <= 0:
            raise ValueError("baseline was not beaten on untouched holdout: cannot publish")
        if not model.metrics["calibrated"]:
            raise ValueError("uncalibrated probabilities cannot be published")
        # A date and 16:30 wall clock do not certify the vendor's bar is final.
        # CSVs and the current OHLCV router provide no authoritative finality
        # receipt, so publication is deliberately disabled in this MVP. Add a
        # verified source contract before opening this gate.
        raise ValueError("final-bar provenance is unavailable: publication disabled")
    print(json.dumps({
        "model_version": model.version, "metrics": model.metrics,
        "train_end": model.train_end.isoformat(), "test_start": model.test_start.isoformat(),
        "forecasts": forecasts, "published": bool(args.publish),
        "note": "Experimental, uncalibrated close-to-close direction baseline; not a trading signal."
    }, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
