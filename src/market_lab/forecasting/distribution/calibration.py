"""Causal, regularized PIT calibration of terminal and extremum marginals.

Histogram bin masses have a uniform Dirichlet prior. The data contribution is
limited by the number of non-overlapping outcome windows, not the simulated
path count. This is a conservative evidence proxy, not an independence claim.
"""
from __future__ import annotations

import hashlib
import numpy as np

from .models.distribution import Distribution


DEFAULTS = {"enabled": True, "bins": 10, "min_samples": 100,
            "min_disjoint_windows": 30, "prior_strength": 60.0,
            "window_samples": 500, "match_features": True}
METHOD = "regularized_pit_histogram_v1"


def feature_key(names):
    return "|".join(sorted(names))


def pit(distribution, actual, key):
    """Stable randomized PIT: spread observations tied with empirical atoms."""
    left, right = float(distribution.cdf(actual, side="left")), float(distribution.cdf(actual))
    uniform = (int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big") + .5) / 2**64
    return {"pit": float(np.clip(left + uniform * (right - left), 0, 1)),
            "cdf_left_at_actual": left, "cdf_at_actual": right,
            "outside_support": float(actual < distribution.sorted_values[0] or actual > distribution.sorted_values[-1])}


def disjoint_count(records):
    end, count = -1, 0
    for row in sorted(records, key=lambda r: r["label_end_position"]):
        if row["origin_position"] >= end:
            count += 1
            end = row["label_end_position"]
    return count


def fit(records, cfg, *, model, horizon, as_of, features=""):
    settings = {**DEFAULTS, **cfg.get("calibration", {})}
    eligible = [r for r in records if r["model"] == model
                and r.get("variant", "raw") == "raw" and int(r["horizon_sessions"]) == horizon
                and r["label_end"] < as_of
                and (not settings["match_features"] or r.get("feature_key", "") == features)]
    eligible = sorted(eligible, key=lambda r: r["origin"])[-settings["window_samples"]:]
    count = len(eligible)
    disjoint = disjoint_count(eligible)
    evidence = {"method": METHOD, "as_of_session": as_of, "horizon_sessions": horizon,
                "model": model, "feature_key": features, "samples": count,
                "disjoint_windows": disjoint, "min_samples": settings["min_samples"],
                "min_disjoint_windows": settings["min_disjoint_windows"],
                "first_origin": eligible[0]["origin"] if count else None,
                "last_origin": eligible[-1]["origin"] if count else None,
                "last_label_end": max(r["label_end"] for r in eligible) if count else None,
                "status": "insufficient_evidence", "maps": {},
                "note": "Disjoint windows are an evidence proxy; serial dependence can remain. Calibration is not a validated edge."}
    if not settings["enabled"]:
        evidence.update(status="disabled", reason="Calibration is disabled in configuration.")
        return evidence
    if count < settings["min_samples"] or disjoint < settings["min_disjoint_windows"]:
        evidence["reason"] = (f"Need {settings['min_samples']} completed forecasts and "
                              f"{settings['min_disjoint_windows']} disjoint windows with matching features; "
                              f"available: {count} and {disjoint}.")
        return evidence
    edges = np.linspace(0.0, 1.0, settings["bins"] + 1)
    for name, column in (("terminal", "pit"), ("high", "pit_high"), ("low", "pit_low")):
        observations = np.asarray([r.get(column, np.nan) for r in eligible], dtype=float)
        if not np.isfinite(observations).all():
            continue
        histogram = np.histogram(observations, bins=edges)[0]
        mass = (histogram / count * disjoint + settings["prior_strength"] / settings["bins"]) / (disjoint + settings["prior_strength"])
        cumulative = np.r_[0.0, np.cumsum(mass)]
        cumulative[-1] = 1.0
        evidence["maps"][name] = {"x": edges.tolist(), "y": cumulative.tolist(),
                                   "pit_counts": histogram.tolist()}
    if "terminal" not in evidence["maps"]:
        evidence["reason"] = "The forecast history lacks finite PIT observations; regenerate the backtest."
        return evidence
    evidence.update(status="applied", reason="Correction fitted using previously completed forecasts only.",
                    data_weight=disjoint / (disjoint + settings["prior_strength"]),
                    outside_support_fraction=float(np.mean([r["outside_support"] for r in eligible])))
    return evidence


def _from_cdf(values, cumulative):
    weights = np.diff(np.r_[0.0, np.clip(cumulative, 0, 1)])
    weights = np.maximum(weights, 0.0)
    keep = weights > 0
    return Distribution(np.asarray(values)[keep], weights[keep])


def remap(distribution, mapping):
    # Transform total mass at a tied value once, independent of sample ordering.
    values = np.unique(distribution.values)
    cumulative = np.interp(distribution.cdf(values), mapping["x"], mapping["y"])
    return _from_cdf(values, cumulative)


def _ordered_extremum(extremum, terminal, *, high):
    """Project marginal CDFs onto min <= terminal <= max stochastic ordering.

    This preserves threshold nesting and certain touches at the starting price.
    It does not create a joint path model across horizons or barrier ordering.
    """
    values = np.union1d(extremum.values, terminal.values)
    a, b = extremum.cdf(values), terminal.cdf(values)
    cumulative = np.minimum(a, b) if high else np.maximum(a, b)
    return _from_cdf(values, cumulative)


def apply(distribution, fitted):
    if fitted["status"] != "applied":
        return distribution
    terminal = remap(distribution, fitted["maps"]["terminal"])
    for name in ("high", "low"):
        extremum = distribution.extrema(name)
        if extremum is None:
            continue
        if name in fitted["maps"]:
            extremum = remap(extremum, fitted["maps"][name])
        extremum = _ordered_extremum(extremum, terminal, high=name == "high")
        if name == "high":
            terminal.peak = extremum
        else:
            terminal.trough = extremum
    return terminal


def attach(report, distributions, records, cfg):
    """Keep both raw and adjusted summaries, with explicit eligibility per horizon."""
    f = cfg["forecast"]
    artifacts = []
    for row in report["forecasts"]:
        h = row["horizon_sessions"]
        raw = {k: v for k, v in row.items() if k not in {"raw", "calibration"}}
        key = feature_key(row["training"].get("active_features", []))
        fitted = fit(records, cfg, model=report["model"], horizon=h,
                     as_of=report["as_of_session"], features=key)
        adjusted = apply(distributions[h], fitted)
        row.update(adjusted.summary(report["spot"], quantiles=f["quantiles"], thresholds=f["thresholds"],
                                    intervals=f["intervals"], confidence=f["risk_confidence"]))
        row["raw"], row["calibration"] = raw, fitted
        artifacts.append(fitted)
    applied = sum(a["status"] == "applied" for a in artifacts)
    report["calibration_status"] = "applied" if applied == len(artifacts) else ("partially_applied" if applied else "not_applied")
    report["notes"][0] = ("Adjusted estimates use a rolling correction from earlier completed forecasts with matching features. "
                           "Raw estimates remain available. Applied calibration does not establish predictive advantage.")
    report["notes"].extend([
        "Terminal, maximum and minimum returns have separate PIT corrections; extremum distributions are constrained to respect terminal/touch probability bounds. These are marginal distributions, not a reconstructed joint path model.",
        "Calibration reweights existing empirical support; it cannot create unseen tail events or guarantee conditional reliability, accurate expected prices, or expected shortfall.",
        "Long horizons may retain raw estimates because there are too few disjoint completed outcomes. Cross-horizon touch monotonicity is not enforced."])
    return artifacts
