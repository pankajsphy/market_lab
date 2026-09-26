"""Offline OHLCV CSV input for forecast training and outcome reconciliation."""
from __future__ import annotations

from pathlib import Path

import pandas as pd


def load_bar_csv(spec: str) -> tuple[str, pd.DataFrame]:
    symbol, sep, path = spec.partition("=")
    if not sep or not symbol.strip() or not path:
        raise ValueError("--bars requires SYMBOL=/path/to/ohlcv.csv")
    raw = pd.read_csv(Path(path), parse_dates=["Date"])
    needed = {"Open", "High", "Low", "Close", "Volume"}
    if not needed.issubset(raw):
        raise ValueError(f"{path}: missing {sorted(needed.difference(raw.columns))}")
    frame = raw.set_index("Date").rename(columns=str.lower)
    return symbol.strip().upper(), frame
