"""Synthetic OHLCV builders for deterministic detector tests."""

from __future__ import annotations

import pandas as pd


def make_bars(rows: list[tuple], *, start: str = "2026-01-01", freq: str = "D") -> pd.DataFrame:
    """Build an OHLCV DataFrame from a list of (open, high, low, close[, volume])
    tuples -- volume defaults to 1000 when omitted.
    """
    idx = pd.date_range(start, periods=len(rows), freq=freq)
    data = []
    for r in rows:
        o, h, l, c = r[0], r[1], r[2], r[3]
        v = r[4] if len(r) > 4 else 1000.0
        data.append({"open": o, "high": h, "low": l, "close": c, "volume": v})
    return pd.DataFrame(data, index=idx)


def make_profile_window(bin_volumes: list[float], low: float, high: float) -> pd.DataFrame:
    """Build an OHLCV DataFrame whose Volume Profile (computed with
    `num_bins=len(bin_volumes)` over [low, high]) has exactly the given
    per-bin volume: one doji bar (open=high=low=close) sits at each
    non-zero bin's center so its typical price falls squarely in that bin,
    plus two zero-volume anchor bars at exactly `low` and `high` so the
    window's range is deterministic regardless of which interior bins are
    empty.
    """
    num_bins = len(bin_volumes)
    bin_size = (high - low) / num_bins

    rows = [
        {"open": low, "high": low, "low": low, "close": low, "volume": 0.0},
        {"open": high, "high": high, "low": high, "close": high, "volume": 0.0},
    ]
    for i, vol in enumerate(bin_volumes):
        if vol <= 0:
            continue
        center = low + (i + 0.5) * bin_size
        rows.append({"open": center, "high": center, "low": center, "close": center, "volume": float(vol)})

    idx = pd.date_range("2026-01-01", periods=len(rows), freq="h")
    return pd.DataFrame(rows, index=idx)
