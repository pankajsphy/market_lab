"""Rolling first/second-order DTMCs using causal RSI and IV percentile rules."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .sequence_paths import InsufficientHistory, day_moves

NAMES = ("bear_high_vol", "neutral_low_vol", "bull_trending", "mixed")
DEFAULTS = {"rsi_lower": .40, "rsi_upper": .60, "bear_ivp_min": .65,
            "neutral_ivp_max": .35, "bull_ivp_max": .50,
            "transition_prior": 0.0, "min_transitions": 100, "min_cell": 15,
            "window_sessions": 252, "order2_prior_strength": 20.0}
FEATURES = ["rsi_14", "option_iv_percentile"]


def classify(features, settings):
    states = pd.Series(np.nan, index=features.index, name="dtmc_state")
    if not set(FEATURES).issubset(features):
        return states
    rsi, ivp = (features[c] for c in FEATURES)
    known = np.isfinite(rsi) & np.isfinite(ivp)
    states.loc[known] = 3
    states.loc[known & (rsi < settings["rsi_lower"]) & (ivp > settings["bear_ivp_min"])] = 0
    states.loc[known & rsi.between(settings["rsi_lower"], settings["rsi_upper"])
               & (ivp < settings["neutral_ivp_max"])] = 1
    states.loc[known & (rsi > settings["rsi_upper"]) & (ivp < settings["bull_ivp_max"])] = 2
    return states


def normalize_counts(counts):
    totals = counts.sum(axis=1)
    return np.divide(counts, totals[:, None], out=np.full(counts.shape, np.nan), where=totals[:, None] > 0)


def fit(bars, features, *, settings, seed=None):
    settings = {**DEFAULTS, **settings}
    order = settings.get("order", 1)
    if order not in (1, 2):
        raise ValueError("DTMC supports order 1 or 2.")
    start = max(0, len(bars)-settings["window_sessions"])
    states = classify(features, settings).iloc[start:]
    values = states.to_numpy()
    if len(states) <= order or not np.isfinite(values[-order:]).all():
        raise InsufficientHistory(f"Order-{order} DTMC needs finite RSI and lagged IV percentile for its latest {order} sessions; missing IV stays unknown.")
    previous, current = values[:-1], values[1:]
    known = np.isfinite(previous) & np.isfinite(current)
    src, dst = previous[known].astype(int), current[known].astype(int)
    moves = day_moves(bars.iloc[start:])[known]
    first_counts = np.zeros((4, 4), dtype=int)
    np.add.at(first_counts, (src, dst), 1)
    if known.sum() < settings["min_transitions"]:
        raise InsufficientHistory(f"DTMC has {int(known.sum())} adjacent known transitions inside its window; needs {settings['min_transitions']}.")
    alpha = first_counts.astype(float)+settings["transition_prior"]
    first_transition = np.zeros_like(alpha)
    populated = alpha.sum(axis=1) > 0
    first_transition[populated] = alpha[populated]/alpha[populated].sum(axis=1, keepdims=True)
    pooled = first_counts.sum(axis=0)/first_counts.sum()
    first_transition[~populated] = pooled
    triple_src = triple_dst = triple_moves = None
    if order == 1:
        names = NAMES
        counts = first_counts
        transition = first_transition
        mle = normalize_counts(counts)
        conditional_counts, conditional_mle = counts, mle
        current_state = int(values[-1])
        training_rows = int(known.sum())
        estimator = "row-count MLE" if settings["transition_prior"] == 0 else "Dirichlet posterior mean"
        fallback_policy = "Undefined MLE rows use pooled destination frequencies, or the configured prior if positive."
    else:
        triples = np.column_stack([values[:-2], values[1:-1], values[2:]])
        valid = np.isfinite(triples).all(axis=1)
        triples = triples[valid].astype(int)
        if len(triples) < settings["min_transitions"]:
            raise InsufficientHistory(f"Second-order DTMC has {len(triples)} adjacent known triples; needs {settings['min_transitions']}.")
        triple_src = 4*triples[:, 0]+triples[:, 1]
        triple_dst = 4*triples[:, 1]+triples[:, 2]
        triple_moves = day_moves(bars.iloc[start:])[1:][valid]
        conditional_counts = np.zeros((16, 4), dtype=int)
        np.add.at(conditional_counts, (triple_src, triples[:, 2]), 1)
        conditional_mle = normalize_counts(conditional_counts)
        parent = first_transition[np.arange(16) % 4]
        strength = settings["order2_prior_strength"]
        adjusted = conditional_counts+strength*parent
        totals = adjusted.sum(axis=1)
        probabilities = np.divide(adjusted, totals[:, None], out=parent.copy(), where=totals[:, None] > 0)
        names = tuple(f"{a} -> {b}" for a in NAMES for b in NAMES)
        counts, transition, mle = np.zeros((16, 16), dtype=int), np.zeros((16, 16)), np.zeros((16, 16))
        for row in range(16):
            destinations = (row % 4)*4+np.arange(4)
            counts[row, destinations] = conditional_counts[row]
            transition[row, destinations] = probabilities[row]
            mle[row, destinations] = conditional_mle[row]
        current_state = 4*int(values[-2])+int(values[-1])
        training_rows = len(triples)
        estimator = "second-order counts with first-order shrinkage" if strength > 0 else "second-order row-count MLE with first-order fallback"
        fallback_policy = "Unobserved pairs back off to the current base state's first-order row; observed pairs also use configured shrinkage."
    pools, fallbacks = [], []
    for a in range(len(names)):
        destinations = range(4) if order == 1 else range((a % 4)*4, (a % 4)*4+4)
        for b in destinations:
            last, arriving = (a, b) if order == 1 else (a % 4, b % 4)
            pool = moves[(src == last) & (dst == arriving)] if order == 1 else triple_moves[(triple_src == a) & (triple_dst == b)]
            fallback = None
            if order == 2 and len(pool) < settings["min_cell"]:
                pool, fallback = moves[(src == last) & (dst == arriving)], "first-order transition"
            if len(pool) < settings["min_cell"]:
                pool, fallback = moves[dst == arriving], "destination state"
            if len(pool) < settings["min_cell"]:
                pool, fallback = moves, "all known transitions in the window"
            if fallback:
                fallbacks.append(f"{names[a]} => {names[b]}: {fallback}")
            pools.append({"source": a, "destination": b, "moves": pool, "weights": None})
    initial = np.eye(len(names))[current_state]
    unseen = [names[i] for i in np.flatnonzero(counts.sum(axis=1) == 0)]
    training = {"training_rows": training_rows, "selected_rows": training_rows,
                "active_features": FEATURES, "excluded_features": [],
                "last_training_label_end": str(bars.index[-1].date()),
                "first_training_session": str(states.index[0].date()),
                "window_sessions": settings["window_sessions"],
                "training_label_description": "Latest observed transition ended",
                "note": "All counted adjacent transitions and return pools are inside the rolling fit window; indicator lookbacks can extend before it."}
    info = {"model_type": "dtmc" if order == 1 else "dtmc2", "order": order,
            "state": names[current_state], "state_names": names, "base_state_names": NAMES,
            "state_probabilities": dict(zip(names, initial)), "transition_counts": counts,
            "transition_matrix_mle": mle, "transition_matrix": transition,
            "conditional_next_state_counts": conditional_counts, "conditional_next_state_mle": conditional_mle,
            "conditional_next_state_matrix": transition if order == 1 else np.asarray([
                transition[row, (row % 4)*4+np.arange(4)] for row in range(16)]),
            "first_order_transition_matrix": first_transition,
            "transition_prior": settings["transition_prior"],
            "order2_prior_strength": settings["order2_prior_strength"] if order == 2 else None,
            "transition_estimator": estimator, "unobserved_transition_rows": unseen,
            "unobserved_row_policy": fallback_policy,
            "base_state_counts": dict(zip(NAMES, np.bincount(states.dropna().astype(int), minlength=4))),
            "unknown_sessions_in_window": int(states.isna().sum()), "window_sessions": settings["window_sessions"],
            "first_training_session": str(states.index[0].date()), "sparse_cell_fallbacks": fallbacks,
            "rules": [{"state": NAMES[0], "rule": f"RSI < {100*settings['rsi_lower']:g} and IVP > {100*settings['bear_ivp_min']:g}%"},
                      {"state": NAMES[1], "rule": f"{100*settings['rsi_lower']:g} <= RSI <= {100*settings['rsi_upper']:g} and IVP < {100*settings['neutral_ivp_max']:g}%"},
                      {"state": NAMES[2], "rule": f"RSI > {100*settings['rsi_upper']:g} and IVP < {100*settings['bull_ivp_max']:g}%"},
                      {"state": NAMES[3], "rule": "All remaining finite RSI/IVP combinations"}],
            "notes": ["The low-volatility RSI band is labelled neutral; mean reversion is a hypothesis, not established by the rule.",
                      "Rolling windows adapt the next fitted matrix; transitions remain time-homogeneous within each simulated forecast.",
                      "Second order remembers the last two state labels, not time spent in a regime. RSI/IV percentile already summarize some longer history.",
                      "Price paths bootstrap whole observed OHLC days. Fitted transition probabilities are held fixed; parameter uncertainty is not included."]}
    return {"transition": transition, "initial": initial, "pools": pools,
            "info": info, "training": training,
            "parameters": {"features": FEATURES, "rules": settings,
                           "state_history": values, "transition_counts": counts}}
