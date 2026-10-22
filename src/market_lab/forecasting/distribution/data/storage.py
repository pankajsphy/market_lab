from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone
import json
import os
import tempfile
import gzip
from contextlib import contextmanager

import numpy as np
import pandas as pd

from market_lab.data.moomoo_frames import scrub


def json_safe(value):
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [json_safe(v) for v in value]
    if isinstance(value, (Path, pd.Timestamp, datetime)):
        return str(value)
    return scrub(value)


def save_json(path: Path, value) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(json_safe(value), f, indent=2, allow_nan=False)
        f.write("\n")
        temp = f.name
    os.replace(temp, path)
    return path


def save_csv(path: Path, frame: pd.DataFrame, *, index=False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        frame.to_csv(f, index=index)
        temp = f.name
    os.replace(temp, path)
    return path


@contextmanager
def forecast_ledger(path: Path, metadata):
    """Stream complete forecast distributions; publish only a completed ledger."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".jsonl.gz.tmp")
    os.close(fd)
    try:
        with gzip.open(temp, "wt", encoding="utf-8", compresslevel=1) as stream:
            def write(record):
                stream.write(json.dumps(json_safe(record), allow_nan=False, separators=(",", ":"))+"\n")
            write({"kind": "metadata", **metadata})
            yield write
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def validate_bars(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    if "date" in frame:
        frame.index = pd.to_datetime(frame.pop("date"))
    elif "time_key" in frame:
        frame.index = pd.to_datetime(frame.pop("time_key"))
    if not isinstance(frame.index, pd.DatetimeIndex):
        raise ValueError("Daily bars require a date index or a date/time_key column.")
    if frame.index.tz is not None:
        frame.index = frame.index.tz_convert("America/New_York").tz_localize(None)
    frame.index = frame.index.normalize()
    if frame.index.has_duplicates or frame.index.hasnans:
        raise ValueError("Daily bars contain duplicate or invalid dates.")
    frame = frame.sort_index()
    frame.index.name = "date"
    cols = ["open", "high", "low", "close", "volume"]
    if not set(cols).issubset(frame):
        raise ValueError("Daily bars must contain open, high, low, close, volume.")
    frame[cols] = frame[cols].apply(pd.to_numeric, errors="raise")
    if frame.empty or not np.isfinite(frame[cols].to_numpy(float)).all():
        raise ValueError("Daily OHLCV is empty or contains missing/nonfinite values.")
    if (frame[cols[:4]] <= 0).any().any() or (frame.volume < 0).any():
        raise ValueError("Prices must be positive and volumes nonnegative.")
    if ((frame.high < frame[["open", "close", "low"]].max(axis=1)) |
        (frame.low > frame[["open", "close", "high"]].min(axis=1))).any():
        raise ValueError("Invalid OHLC price ordering.")
    return frame


def load_dataset(directory: Path, code: str):
    folder = directory / code
    path = folder / "bars.csv"
    if not path.exists():
        raise ValueError(f"No saved bars for {code}. Run collect first, or use demo.")
    bars = validate_bars(pd.read_csv(path))
    opt_path = folder / "options_history.csv"
    options = pd.read_csv(opt_path) if opt_path.exists() else None
    snaps = [pd.read_csv(p) for p in sorted((folder / "surface_features").glob("*.csv"))]
    surface = pd.concat(snaps, ignore_index=True) if snaps else None
    metadata_path = folder / "metadata.json"
    metadata = json.loads(metadata_path.read_text()) if metadata_path.exists() else {}
    return bars, options, surface, metadata
