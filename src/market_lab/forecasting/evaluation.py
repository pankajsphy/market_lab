"""The one way forecasts and strategy comparisons get intervals and scores.

Four places used to carry their own copy of the same moving-block bootstrap
-- the direction forecaster, the distribution backtest and model comparison,
and the option strategy backtests -- and all four drew block starts only
where a whole block fit (``rng.integers(0, n - block + 1)``). That gives the
first and last observations a fraction of their fair weight (about 0.22x at
n=40, block=5), so the most recent and the earliest forecasts barely moved
the interval. Here blocks wrap around the end (circular block bootstrap), so
every observation is drawn equally often, and every caller gets the fix.

The eligibility rule is the one all of them already used: an interval needs
at least MIN_PAIRS paired observations and MIN_BLOCKS whole blocks, otherwise
the answer is "no interval", never a narrow one from too little data.
Intervals describe dependence-aware uncertainty in a mean difference; none
of the callers makes a significance claim from them.
"""

from __future__ import annotations

import math

import numpy as np

REPLICATES = 1000
MIN_PAIRS = 30
MIN_BLOCKS = 5


def circular_block_indices(n: int, block: int, rng, replicates: int | None = None) -> np.ndarray:
    """Indices for one resample of length n (or `replicates` of them), drawn as
    contiguous blocks that wrap around the end."""
    if n < 1 or block < 1:
        raise ValueError("n and block must be positive")
    count = math.ceil(n / block)
    shape = (count,) if replicates is None else (replicates, count)
    starts = rng.integers(0, n, size=shape)
    idx = (starts[..., None] + np.arange(block)) % n
    return idx.reshape(*shape[:-1], -1)[..., :n]


def block_indices(n: int, block: int, seed: int, *, replicates: int = REPLICATES) -> np.ndarray | None:
    """A (replicates, n) resample matrix, or None when the sample is too small for one."""
    if n < MIN_PAIRS or n // block < MIN_BLOCKS:
        return None
    return circular_block_indices(n, block, np.random.default_rng(seed), replicates)


def paired_interval(delta, indices: np.ndarray | None, level: float = 0.95) -> list[float] | None:
    """The central `level` interval of the mean of `delta` over the resamples."""
    if indices is None:
        return None
    delta = np.asarray(delta, dtype=float)
    tail = (1 - level) / 2
    return np.quantile(delta[indices].mean(axis=1), [tail, 1 - tail]).tolist()


def brier(p, y) -> float:
    p, y = np.asarray(p, float), np.asarray(y, float)
    return float(((p - y) ** 2).mean())


def log_loss(p, y, eps: float = 1e-12) -> float:
    p = np.clip(np.asarray(p, float), eps, 1 - eps)
    y = np.asarray(y, float)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
