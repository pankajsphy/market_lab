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
    # A Yahoo export carries both Close and Adj Close. Labels and returns must
    # come from the adjusted series, or every split and dividend is a fake
    # down-move (the lower-cased "adj close" was previously never read). The
    # whole bar is scaled by the same factor so the OHLC relationships hold.
    if "adj close" in frame:
        factor = pd.to_numeric(frame["adj close"], errors="coerce") / pd.to_numeric(frame["close"], errors="coerce")
        if not factor.notna().all() or (factor <= 0).any():
            raise ValueError(f"{path}: Adj Close is missing or non-positive on some rows")
        for col in ("open", "high", "low", "close"):
            frame[col] = frame[col] * factor
        frame = frame.drop(columns=["adj close"])
    return symbol.strip().upper(), frame
