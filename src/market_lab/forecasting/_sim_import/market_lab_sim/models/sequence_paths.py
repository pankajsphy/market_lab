"""Whole-day OHLC bootstrap driven by an externally fitted state chain."""
from __future__ import annotations

import numpy as np

from .distribution import Distribution


class InsufficientHistory(ValueError):
    """A model cannot be fitted at this origin with the available observations."""


def day_moves(bars):
    o, h, l, c = (bars[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    return np.column_stack([np.log(o[1:]/c[:-1]), np.log(h[1:]/o[1:]),
                            np.log(l[1:]/o[1:]), np.log(c[1:]/o[1:])])


def simulate(transition, initial, pools, horizons, *, paths, seed, names):
    """pools[(source, destination)] contains (whole-day moves, weights or None).

    The fitted transition matrix is fixed. Initial-state uncertainty and return
    uncertainty are propagated; parameter uncertainty is not bootstrapped.
    """
    transition = np.asarray(transition, dtype=float)
    initial = np.asarray(initial, dtype=float)
    n = len(initial)
    if (transition.shape != (n, n) or not np.isfinite(transition).all()
            or (transition < 0).any() or not np.allclose(transition.sum(axis=1), 1)
            or not np.isfinite(initial).all() or (initial < 0).any() or not np.isclose(initial.sum(), 1)):
        raise ValueError("Invalid fitted state probabilities.")
    rng = np.random.default_rng(seed)
    states = rng.choice(n, size=paths, p=initial)
    price, peak, trough = np.ones(paths), np.ones(paths), np.ones(paths)
    forecasts, state_forecasts = {}, {}
    for step in range(1, max(horizons)+1):
        cumulative = np.cumsum(transition[states], axis=1)
        cumulative[:, -1] = 1.0
        nxt = np.minimum((rng.random(paths)[:, None] >= cumulative).sum(axis=1), n-1)
        drawn = np.empty((paths, 4))
        pairs = states*n+nxt
        for pair in np.unique(pairs):
            a, b = divmod(int(pair), n)
            selected = np.flatnonzero(pairs == pair)
            moves, weights = pools[a, b]
            indices = rng.choice(len(moves), size=len(selected), p=weights)
            drawn[selected] = moves[indices]
        opens = price*np.exp(drawn[:, 0])
        peak = np.maximum(peak, opens*np.exp(drawn[:, 1]))
        trough = np.minimum(trough, opens*np.exp(drawn[:, 2]))
        price = opens*np.exp(drawn[:, 3])
        states = nxt
        if step in horizons:
            forecasts[step] = Distribution(price-1, high=peak-1, low=trough-1)
            state_forecasts[step] = dict(zip(names, np.bincount(states, minlength=n)/paths))
    return forecasts, state_forecasts
