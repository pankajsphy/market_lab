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


def make_intraday_bars(
    sessions: list[list[tuple]],
    *,
    start_date: str = "2026-01-01",
    session_start: str = "09:30",
    freq: str = "15min",
) -> pd.DataFrame:
    """Build an intraday OHLCV frame spanning several calendar-day sessions.

    `make_bars(freq="15min")` runs one unbroken series straight through
    midnight, so anything session-aware (`core.sessions.split_into_sessions`,
    session VWAP, `flat_at_session_close`) sees a single session and is never
    actually exercised. This lays each inner list out as its own trading day,
    starting at `session_start` on consecutive dates.

    Args:
        sessions: one list of (open, high, low, close[, volume]) tuples per day.
    """
    frames = []
    for day_offset, rows in enumerate(sessions):
        day = pd.Timestamp(start_date) + pd.Timedelta(days=day_offset)
        anchor = f"{day.date().isoformat()} {session_start}"
        frames.append(make_bars(rows, start=anchor, freq=freq))
    return pd.concat(frames)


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
