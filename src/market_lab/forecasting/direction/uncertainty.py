"""Moving-block bootstrap over validation dates, keeping same-day tickers together."""
from __future__ import annotations

import numpy as np
import pandas as pd


def date_block_brier_delta_ci(
    predictions: pd.DataFrame, *, block_dates: int = 5,
    iterations: int = 1000, seed: int = 42,
) -> tuple[float, float]:
    """95% interval for baseline Brier minus model Brier (positive is better).

    Resample contiguous groups of session dates, not ticker rows, so a broad
    market day remains one correlated observation. This is descriptive
    uncertainty for the pre-holdout walk-forward predictions, not a release
    or significance test and not a cure for current-watchlist selection.
    """
    required = {"as_of", "outcome_up", "p_up", "baseline_p_up"}
    if not required.issubset(predictions):
        raise ValueError(f"missing prediction columns: {sorted(required - set(predictions))}")
    if block_dates < 1 or iterations < 100:
        raise ValueError("block_dates must be positive and iterations >= 100")
    frame = predictions[list(required)].copy()
    if frame.empty or frame["as_of"].isna().any():
        raise ValueError("need dated predictions")
    for col in ("outcome_up", "p_up", "baseline_p_up"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
        if not np.isfinite(frame[col].to_numpy(dtype=float)).all():
            raise ValueError("predictions and outcomes must be finite")
    if not frame["outcome_up"].isin([0, 1]).all() or not frame[["p_up", "baseline_p_up"]].ge(0).all().all() or not frame[["p_up", "baseline_p_up"]].le(1).all().all():
        raise ValueError("outcome must be binary and probabilities in [0,1]")
    frame["delta"] = (frame["baseline_p_up"] - frame["outcome_up"]) ** 2 - (frame["p_up"] - frame["outcome_up"]) ** 2
    grouped = frame.groupby("as_of", sort=True)["delta"].agg(["sum", "count"])
    n = len(grouped)
    if n < 2:
        raise ValueError("need at least two independent dates")
    block = min(block_dates, n)
    sums = grouped["sum"].to_numpy(dtype=float)
    counts = grouped["count"].to_numpy(dtype=float)
    rng = np.random.default_rng(seed)
    samples = np.empty(iterations, dtype=float)
    for i in range(iterations):
        selected = circular_block_indices(n, block, rng)
        samples[i] = sums[selected].sum() / counts[selected].sum()
    low, high = np.quantile(samples, [0.025, 0.975])
    return float(low), float(high)


def circular_block_indices(n: int, block: int, rng) -> np.ndarray:
    """n indices drawn as contiguous blocks that wrap around the end.

    Wrapping is what makes every date equally likely to be drawn. Starting
    blocks only where a full block fits (the previous version) gave the first
    and last dates about a fifth of their fair weight at n=40, block=5 -- the
    edges of the sample were nearly never resampled.
    """
    starts = rng.integers(0, n, size=-(-n // block))
    return ((starts[:, None] + np.arange(block)[None, :]) % n).ravel()[:n]
