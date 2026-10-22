"""Diagonal Gaussian HMM fitted with scaled Baum-Welch EM using NumPy.

Continuous feature emissions identify latent regimes. Price paths then use a
posterior-weighted empirical OHLC emission model; they are not Gaussian price
samples. Every fit receives only the available historical prefix.
"""
from __future__ import annotations

import numpy as np

from .sequence_paths import InsufficientHistory, day_moves

DEFAULTS = {"states": 3, "min_rows": 200, "window_sessions": 252,
            "max_iterations": 100, "restarts": 3, "tolerance": 1e-4,
            "variance_floor": .03, "transition_prior": .1,
            "min_state_mass": 10.0, "min_emission_effective_rows": 20,
            "required_features": ["return_1", "rv_20", "rsi_14", "macd_hist"],
            "optional_features": ["option_iv", "option_iv_percentile"]}


def prepare(bars, features, settings):
    start = max(1, len(bars)-settings["window_sessions"])
    positions = np.arange(start, len(bars))
    required = settings["required_features"]
    if any(c not in features or not np.isfinite(features[c].iloc[-1]) for c in required):
        raise InsufficientHistory("HMM required features are unavailable at this forecast origin.")
    active, excluded = list(required), []
    positions = positions[np.isfinite(features.iloc[positions][active].to_numpy(float)).all(axis=1)]
    for name in settings["optional_features"]:
        if name not in features or not np.isfinite(features[name].iloc[-1]):
            excluded.append(name)
            continue
        known = np.isfinite(features[name].iloc[positions].to_numpy(float))
        if known.sum() < settings["min_rows"]:
            excluded.append(name)
            continue
        active.append(name)
        positions = positions[known]
    if len(positions) < settings["min_rows"]:
        raise InsufficientHistory(f"HMM has {len(positions)} complete observations; needs {settings['min_rows']}.")
    # A missing day starts a new sequence; it is never treated as one transition.
    starts = np.r_[True, np.diff(positions) != 1]
    if np.sum(~starts) < 50:
        raise InsufficientHistory("HMM needs at least 50 adjacent complete emission pairs.")
    x = features.iloc[positions][active].to_numpy(float)
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale = np.where(scale > 1e-10, scale, 1.0)
    return (x-center)/scale, positions, starts, active, excluded, center, scale


def expectation(x, means, variances, transition, initial, starts):
    n, k = len(x), len(initial)
    log_b = -.5*np.sum(np.log(2*np.pi*variances)[None, :, :]
                        +(x[:, None, :]-means[None, :, :])**2/variances[None, :, :], axis=2)
    offset = log_b.max(axis=1)
    b = np.exp(log_b-offset[:, None])
    filtered, normalizers = np.empty((n, k)), np.empty(n)
    for t in range(n):
        prior = initial if starts[t] else filtered[t-1] @ transition
        weights = prior*b[t]
        normalizers[t] = max(float(weights.sum()), np.finfo(float).tiny)
        filtered[t] = weights/normalizers[t]
    beta = np.ones((n, k))
    for t in range(n-2, -1, -1):
        if not starts[t+1]:
            beta[t] = transition @ (b[t+1]*beta[t+1])/normalizers[t+1]
    gamma = filtered*beta
    gamma /= gamma.sum(axis=1, keepdims=True)
    adjacent = np.flatnonzero(~starts[1:])
    xi = (filtered[adjacent, :, None]*transition[None, :, :]
          *(b[adjacent+1]*beta[adjacent+1])[:, None, :])
    xi /= xi.sum(axis=(1, 2), keepdims=True)
    counts = xi.sum(axis=0)
    likelihood = float(np.sum(offset+np.log(normalizers)))
    if not np.isfinite(likelihood) or not np.isfinite(gamma).all():
        raise ValueError("Nonfinite HMM likelihood/posterior.")
    return likelihood, filtered, gamma, counts


def initialize(x, k, rng):
    # K-means++ seeds followed by a few Lloyd steps; EM does the sequence fit.
    centers = [x[rng.integers(len(x))]]
    while len(centers) < k:
        distance = np.min(np.sum((x[:, None, :]-np.asarray(centers)[None, :, :])**2, axis=2), axis=1)
        probability = distance/distance.sum() if distance.sum() > 1e-12 else None
        centers.append(x[rng.choice(len(x), p=probability)])
    means = np.asarray(centers)
    for _ in range(10):
        labels = np.argmin(np.sum((x[:, None, :]-means[None, :, :])**2, axis=2), axis=1)
        means = np.asarray([x[labels == s].mean(axis=0) if np.any(labels == s) else x[rng.integers(len(x))] for s in range(k)])
    transition = np.full((k, k), .1/(k-1))
    np.fill_diagonal(transition, .9)
    return means, np.ones_like(means), transition, np.full(k, 1/k)


def fit_em(x, starts, settings, seed):
    results, diagnostics = [], []
    for restart in range(settings["restarts"]):
        means, variances, transition, initial = initialize(x, settings["states"], np.random.default_rng(seed+1009*restart))
        history, converged = [], False
        try:
            for iteration in range(settings["max_iterations"]+1):
                ll, filtered, gamma, counts = expectation(x, means, variances, transition, initial, starts)
                history.append(ll)
                mass = gamma.sum(axis=0)
                if np.min(mass) < settings["min_state_mass"]:
                    raise ValueError("A latent state has too little posterior mass.")
                if len(history) > 1:
                    improvement = (history[-1]-history[-2])/len(x)
                    if abs(improvement) < settings["tolerance"]:
                        converged = True
                        break
                if iteration == settings["max_iterations"]:
                    break
                means = gamma.T @ x/mass[:, None]
                variances = np.maximum(gamma.T @ (x*x)/mass[:, None]-means*means, settings["variance_floor"])
                # Positive pseudo-counts and a variance floor regularize EM.
                transition = counts+settings["transition_prior"]
                transition /= transition.sum(axis=1, keepdims=True)
                initial = gamma[starts].sum(axis=0)+settings["transition_prior"]
                initial /= initial.sum()
            diagnostics.append({"restart": restart, "converged": converged, "iterations": len(history)-1,
                                "log_likelihood": ll, "minimum_state_mass": float(mass.min()),
                                "likelihood_decreases": int(np.sum(np.diff(history) < -1e-6)), "error": None})
            results.append({"restart": restart, "means": means, "variances": variances,
                            "transition": transition, "initial": initial, "filtered": filtered,
                            "gamma": gamma, "counts": counts, "likelihood": ll,
                            "history": history, "converged": converged})
        except (ValueError, FloatingPointError) as exc:
            diagnostics.append({"restart": restart, "converged": False, "error": str(exc)})
    if not results:
        raise InsufficientHistory("All HMM initializations failed or collapsed; inspect features, history, or state count.")
    # Select by training likelihood, never by future returns or backtest scores.
    best = max(results, key=lambda r: r["likelihood"])
    return best, diagnostics


def fit(bars, features, *, settings, seed):
    settings = {**DEFAULTS, **settings}
    x, positions, starts, active, excluded, center, scale = prepare(bars, features, settings)
    fitted, diagnostics = fit_em(x, starts, settings, seed)
    # Deterministic labels for this fit only; state semantics can change on refit.
    anchor = active.index("return_1") if "return_1" in active else 0
    order = np.argsort(fitted["means"][:, anchor], kind="stable")
    means = fitted["means"][order]
    variances = fitted["variances"][order]
    transition = fitted["transition"][np.ix_(order, order)]
    posterior = fitted["filtered"][-1, order]
    gamma = fitted["gamma"][:, order]
    names = [f"latent_{i}" for i in range(settings["states"])]
    moves = day_moves(bars)[positions-1]
    pools, fallbacks, profiles = [], [], []
    for state, name in enumerate(names):
        weights = gamma[:, state]/gamma[:, state].sum()
        effective = float(1/np.sum(weights**2))
        if effective < settings["min_emission_effective_rows"]:
            weights = np.full(len(moves), 1/len(moves))
            fallbacks.append(f"{name}: all training days (insufficient effective emission rows)")
        for previous in range(settings["states"]):
            pools.append({"source": previous, "destination": state, "moves": moves, "weights": weights})
        profiles.append({"state": name, "posterior_mass": float(gamma[:, state].sum()),
                         "effective_emission_rows": effective,
                         "mean_features": dict(zip(active, means[state]*scale+center)),
                         "std_features": dict(zip(active, np.sqrt(variances[state])*scale))})
    training = {"training_rows": len(x), "selected_rows": len(x), "active_features": active,
                "excluded_features": excluded, "last_training_label_end": str(bars.index[-1].date()),
                "training_label_description": "Latest observed emission ended",
                "first_training_session": str(bars.index[positions[0]].date()),
                "window_sessions": settings["window_sessions"],
                "sequence_count": int(starts.sum()),
                "note": "All EM/scaling/emission fitting is inside the historical prefix. Past smoothed responsibilities estimate emissions; only the last filtered posterior starts the forecast."}
    info = {"model_type": "hmm", "state": names[int(np.argmax(posterior))], "state_names": names,
            "state_probabilities": dict(zip(names, posterior)), "transition_matrix": transition,
            "transition_counts": fitted["counts"][np.ix_(order, order)],
            "transition_estimator": "Baum-Welch expected counts with Dirichlet regularization",
            "sparse_cell_fallbacks": fallbacks, "state_profiles": profiles,
            "converged": fitted["converged"], "selected_restart": fitted["restart"],
            "fit_diagnostics": diagnostics, "log_likelihood_history": fitted["history"],
            "covariance_type": "diagonal", "transition_prior": settings["transition_prior"],
            "window_sessions": settings["window_sessions"], "first_training_session": str(bars.index[positions[0]].date()),
            "notes": ["Continuous Gaussian feature emissions learn statistical regimes, not named institutional behavior.",
                      "Latent states are ordered by mean daily log return when present; their economic interpretation can change after refitting.",
                      "Diagonal Gaussian emissions approximate correlated, bounded and heavy-tailed indicators; overlapping rolling features also violate simple conditional independence.",
                      "Pricing uses posterior-weighted historical whole-day OHLC emissions, with fixed fitted transitions. This is a hybrid empirical pricing model; parameter uncertainty and unseen tail events are not simulated.",
                      "A converged likelihood is a numerical criterion, not evidence of predictive advantage."]}
    if not fitted["converged"]:
        info["notes"].append("The selected restart reached the iteration limit without convergence; interpret this fit cautiously.")
    return {"transition": transition, "initial": posterior, "pools": pools,
            "info": info, "training": training,
            "parameters": {"features": active, "scaler_mean": center, "scaler_scale": scale,
                           "means_standardized": means, "variances_standardized": variances,
                           "sequence_initial_probabilities": fitted["initial"][order],
                           "training_positions": positions, "smoothed_training_responsibilities": gamma,
                           "filtered_current_probabilities": posterior}}
