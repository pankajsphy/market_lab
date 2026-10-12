"""Volatility regimes, defined so they cannot leak the answer.

Rebuilt from `squeeze_intelligence.py`, whose three states were Quiet /
"Squeeze" / Crash: a volatile day that closed *up* was a squeeze, one that
closed down a crash. Two problems, both measured on GME 2024-26:

- **The direction was part of the state.** The "Squeeze" state's smallest
  daily return was +0.09% -- by construction -- so a simulation that enters
  that state and then draws a return has decided the direction already. Its
  two volatile rows flipped between each other almost at random (0.49 /
  0.42), because the sign of tomorrow is close to a coin.
- **The thresholds saw the future.** Volatility was compared with the
  whole sample's mean and spread, so a 2024 day was classified using 2026.
  A 20-day window also lags: a -12.25% day was filed as "Quiet".

Here a state is volatility only -- `calm`, `elevated`, `stressed` -- from the
20-session realised volatility *including today* ranked against the previous
VOL_HISTORY sessions of that same measure. Nothing after the day is used, so
the state at t is the same whether or not later bars exist (tested).
Direction is never a state; it comes from the day that is drawn.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

CALM, ELEVATED, STRESSED = 0, 1, 2
NAMES = ("calm", "elevated", "stressed")
N_STATES = 3

VOL_WINDOW = 20        # sessions of returns in the realised-vol measure
VOL_HISTORY = 250      # sessions it is ranked against
MIN_HISTORY = 120      # fewer than this and the rank is not worth taking


def realised_vol(close: pd.Series, window: int = VOL_WINDOW) -> pd.Series:
    """Annualised close-to-close volatility over `window` sessions ending today."""
    return np.log(close.astype(float)).diff().rolling(window).std() * np.sqrt(252)


def classify(close: pd.Series, *, window: int = VOL_WINDOW, history: int = VOL_HISTORY,
             min_history: int = MIN_HISTORY) -> pd.Series:
    """The regime of every session, or NaN where there is too little history.

    Terciles of today's realised vol among the previous `history` readings:
    below a third of them is calm, above two thirds is stressed.
    """
    rv = realised_vol(close, window).to_numpy(float)
    out = np.full(len(rv), np.nan)
    for t in range(len(rv)):
        if np.isnan(rv[t]):
            continue
        past = rv[max(0, t - history):t]
        past = past[~np.isnan(past)]
        if len(past) < min_history:
            continue
        pct = float((past < rv[t]).mean())
        out[t] = CALM if pct < 1 / 3 else (ELEVATED if pct < 2 / 3 else STRESSED)
    return pd.Series(out, index=close.index, name="regime")


def transition_counts(states: pd.Series) -> np.ndarray:
    """3x3 counts of state(t-1) -> state(t), consecutive known states only."""
    s = states.to_numpy(float)
    counts = np.zeros((N_STATES, N_STATES))
    prev, cur = s[:-1], s[1:]
    ok = ~np.isnan(prev) & ~np.isnan(cur)
    np.add.at(counts, (prev[ok].astype(int), cur[ok].astype(int)), 1)
    return counts


def probabilities(counts: np.ndarray) -> np.ndarray:
    """Row-normalised counts. A row with no observations stays all-NaN --
    not the uniform 1/3 the original filled in, which invented evidence."""
    with np.errstate(invalid="ignore", divide="ignore"):
        return counts / counts.sum(axis=1, keepdims=True)


def dated_transitions(states: pd.Series) -> pd.DataFrame:
    """One row per transition: the date of the *arriving* session, from, to.

    The unit the pooled prior is built from, dated so it can be cut at any
    point without using transitions that had not happened yet.
    """
    s = states.dropna()
    if len(s) < 2:
        return pd.DataFrame(columns=["date", "src", "dst"])
    consecutive = states.index.get_indexer(s.index)
    keep = np.diff(consecutive) == 1
    return pd.DataFrame({"date": s.index[1:][keep], "src": s.to_numpy()[:-1][keep].astype(int),
                         "dst": s.to_numpy()[1:][keep].astype(int)})


def pooled_counts(transitions: pd.DataFrame, *, key: str = "band", until=None) -> dict[str, np.ndarray]:
    """Counts summed across tickers per conditioning key, from rows dated <= `until`."""
    t = transitions if until is None else transitions[transitions["date"] <= pd.Timestamp(until)]
    out: dict[str, np.ndarray] = {}
    for k, g in t.groupby(key):
        counts = np.zeros((N_STATES, N_STATES))
        np.add.at(counts, (g["src"].to_numpy(int), g["dst"].to_numpy(int)), 1)
        out[str(k)] = counts
    return out
