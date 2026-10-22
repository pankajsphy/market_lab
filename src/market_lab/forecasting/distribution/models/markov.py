"""Whole-day Markov bootstrap adapted from market_lab squeeze_sim.py.

Realized volatility regimes are observable and causally defined. This is not
an HMM. Sparse transition cells back off explicitly to destination/global pools.
"""
from __future__ import annotations

import numpy as np

from market_lab.probabilities import regimes
from .distribution import Distribution


def simulate(bars, states, horizons, *, paths=5000, seed=42, prior=.5, min_cell=15, window_sessions=252):
    states = states.reindex(bars.index)
    bars, states = bars.iloc[-window_sessions:], states.iloc[-window_sessions:]
    if states.dropna().empty or np.isnan(states.iloc[-1]):
        raise ValueError("Insufficient history to identify today's volatility regime.")
    counts = regimes.transition_counts(states)
    alpha = counts + prior
    transition = alpha / alpha.sum(axis=1, keepdims=True)
    o, h, l, c = (bars[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    # gap, open->high, open->low, open->close, exactly as market_lab's day_moves.
    moves = np.column_stack([np.log(o[1:]/c[:-1]), np.log(h[1:]/o[1:]),
                             np.log(l[1:]/o[1:]), np.log(c[1:]/o[1:])])
    src, dst = states.to_numpy()[:-1], states.to_numpy()[1:]
    valid = np.isfinite(src) & np.isfinite(dst)
    moves, src, dst = moves[valid], src[valid].astype(int), dst[valid].astype(int)
    if len(moves) < 50:
        raise ValueError("At least 50 observed regime transitions are required.")
    pools, fallback = {}, []
    for a in range(3):
        for b in range(3):
            pool = moves[(src == a) & (dst == b)]
            if len(pool) < min_cell:
                pool = moves[dst == b]
                fallback.append(f"{regimes.NAMES[a]} -> {regimes.NAMES[b]}: destination pool")
            if len(pool) < min_cell:
                pool = moves
                fallback[-1] = f"{regimes.NAMES[a]} -> {regimes.NAMES[b]}: global pool"
            pools[a, b] = pool
    rng = np.random.default_rng(seed)
    # Parameter uncertainty: one posterior transition matrix per simulated path.
    mats = rng.gamma(np.broadcast_to(alpha, (paths, 3, 3)))
    mats /= mats.sum(axis=2, keepdims=True)
    state = np.full(paths, int(states.iloc[-1]))
    price, high, low = np.ones(paths), np.ones(paths), np.ones(paths)
    forecasts, state_forecasts = {}, {}
    for step in range(1, max(horizons) + 1):
        cum = np.cumsum(mats[np.arange(paths), state], axis=1)
        nxt = np.minimum((rng.random(paths)[:, None] > cum).sum(axis=1), 2)
        drawn = np.empty((paths, 4))
        for a in range(3):
            for b in range(3):
                idx = np.flatnonzero((state == a) & (nxt == b))
                if len(idx):
                    pool = pools[a, b]
                    drawn[idx] = pool[rng.integers(0, len(pool), len(idx))]
        opens = price * np.exp(drawn[:, 0])
        high = np.maximum(high, opens * np.exp(drawn[:, 1]))
        low = np.minimum(low, opens * np.exp(drawn[:, 2]))
        price = opens * np.exp(drawn[:, 3])
        state = nxt
        if step in horizons:
            forecasts[step] = Distribution(price - 1, high=high - 1, low=low - 1)
            state_forecasts[step] = dict(zip(regimes.NAMES, np.bincount(state, minlength=3) / paths))
    return forecasts, {"state": regimes.NAMES[int(states.iloc[-1])], "transition_counts": counts,
                        "transition_matrix": transition, "state_forecasts": state_forecasts,
                        "window_sessions": window_sessions, "first_training_session": str(bars.index[0].date()),
                        "sparse_cell_fallbacks": fallback, "paths": paths}
