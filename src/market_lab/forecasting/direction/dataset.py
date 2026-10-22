"""Daily cross-sectional rows. Targets never enter the feature matrix."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .features import make_price_features
from .labels import make_daily_labels


@dataclass(frozen=True)
class DailyDataset:
    features: pd.DataFrame
    labels: pd.DataFrame


def build_daily_dataset(frames: dict[str, pd.DataFrame]) -> DailyDataset:
    """Assemble one row per symbol/completed bar with a known next-day outcome.

    The supplied frames must be historical, final regular-session bars using a
    consistent corporate-action adjustment policy. They are never fetched here.
    """
    feature_parts: list[pd.DataFrame] = []
    label_parts: list[pd.DataFrame] = []
    for symbol, raw in sorted(frames.items()):
        if raw.empty:
            continue
        bars = raw.copy()
        index = pd.DatetimeIndex(pd.to_datetime(bars.index))
        # Daily vendor bars arrive at exchange-local midnight with a zone.
        # Drop only the offset, retaining the local *session date*; converting
        # to UTC first would turn many ASX sessions into the previous day.
        bars.index = index.tz_localize(None) if index.tz is not None else index
        if not bars.index.is_unique or not bars.index.is_monotonic_increasing:
            raise ValueError(f"{symbol}: bars must have unique ascending dates")
        feats = make_price_features(bars)
        targets = make_daily_labels(bars)
        if not feats.index.equals(bars.index) or not targets.index.equals(bars.index[:-1]):
            raise ValueError(f"{symbol}: features and labels must align to bars")
        if targets.empty:
            continue
        f = feats.loc[targets.index].copy()
        f.insert(0, "as_of", f.index)
        f.insert(0, "symbol", symbol.upper())
        y = targets[["target_date", "target_close", "next_return", "up"]].copy()
        feature_parts.append(f.reset_index(drop=True))
        label_parts.append(y.reset_index(drop=True))
    if not feature_parts:
        raise ValueError("No completed daily labels in supplied bars")
    features = pd.concat(feature_parts, ignore_index=True)
    labels = pd.concat(label_parts, ignore_index=True)
    order = features.sort_values(["as_of", "symbol"]).index
    return DailyDataset(features.loc[order].reset_index(drop=True), labels.loc[order].reset_index(drop=True))
