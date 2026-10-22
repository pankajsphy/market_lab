"""Direct multi-horizon forecasts from similar historical feature vectors."""
from __future__ import annotations

import numpy as np

from ..features import base_columns
from .distribution import Distribution


def fit_predict(bars, features, horizon, *, neighbors=100, min_rows=200, historical=False):
    # Forecast is issued after the last close. Exclude any label whose endpoint
    # is this origin or later: i + h < t. No overlapping training/forecast windows.
    t = len(bars) - 1
    candidates = np.arange(max(0, t - horizon))
    if len(candidates) < min_rows:
        raise ValueError(f"{horizon} sessions needs more matured historical labels.")
    if historical:
        active, skipped = [], []
    else:
        base = base_columns(features)
        active = [c for c in base if np.isfinite(features[c].iloc[-1])]
        skipped = [c for c in base if c not in active]
        if len(active) < 3:
            raise ValueError("Current features have insufficient history.")
        known = np.isfinite(features.iloc[candidates][active].to_numpy()).all(axis=1)
        candidates = candidates[known]
        for col in [c for c in features if c not in base]:
            valid = np.isfinite(features[col].iloc[candidates].to_numpy())
            if np.isfinite(features[col].iloc[-1]) and valid.sum() >= min_rows:
                active.append(col)
                candidates = candidates[valid]
            else:
                skipped.append(col)
    if len(candidates) < min_rows:
        raise ValueError(f"{horizon} sessions has only {len(candidates)} complete training rows; need {min_rows}.")
    training_count = len(candidates)
    if historical:
        chosen, weights = candidates, np.ones(len(candidates))
    else:
        x = features.iloc[candidates][active].to_numpy(float)
        current = features.iloc[-1][active].to_numpy(float)
        # Scaling is fitted exclusively on eligible training rows for this horizon.
        scale = np.std(x, axis=0)
        scale = np.where(scale > 1e-12, scale, 1.0)
        distance = np.sqrt(np.mean(((x - current) / scale) ** 2, axis=1))
        nearest = np.argsort(distance, kind="stable")[:min(neighbors, len(candidates))]
        chosen = candidates[nearest]
        bandwidth = max(float(np.median(distance[nearest])), .25)
        weights = np.exp(-.5 * (distance[nearest] / bandwidth) ** 2)
        weights /= weights.sum()
    c, hi, lo = (bars[k].to_numpy(float) for k in ("close", "high", "low"))
    terminal = c[chosen + horizon] / c[chosen] - 1
    peak = np.array([max(1.0, hi[i+1:i+horizon+1].max() / c[i]) - 1 for i in chosen])
    trough = np.array([min(1.0, lo[i+1:i+horizon+1].min() / c[i]) - 1 for i in chosen])
    distribution = Distribution(terminal, weights, high=peak, low=trough)
    return distribution, {"training_rows": training_count, "selected_rows": len(chosen),
                           "effective_weight_count": float(1 / np.sum(distribution.weights ** 2)),
                           "last_training_label_end": str(bars.index[candidates[-1]+horizon].date()),
                           "active_features": active, "excluded_features": skipped,
                           "note": "Training labels may overlap each other; effective weight count is not an independent sample count."}
