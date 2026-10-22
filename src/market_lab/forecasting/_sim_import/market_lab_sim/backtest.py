"""Walk-forward forecasts, matured-outcome calibration and paired evaluation."""
from __future__ import annotations

from copy import deepcopy
import numpy as np
import pandas as pd

from .engine import forecast
from .calibration import fit, apply, pit, feature_key, disjoint_count
from .models.sequence_paths import InsufficientHistory


def score(distribution, actual, high, low, cfg, *, key):
    f = cfg["forecast"]
    p = distribution.probability(distribution.values > 0)
    y = float(actual > 0)
    safe_p = np.clip(p, 1e-8, 1-1e-8)
    mean = float(distribution.weights @ distribution.values)
    row = {"actual_return": actual, "actual_high_return": high, "actual_low_return": low,
           "p_up": p, "actual_up": y, "brier_up": (p-y)**2,
           "log_loss_up": -y*np.log(safe_p)-(1-y)*np.log1p(-safe_p),
           "crps": distribution.crps(actual), "expected_return": mean,
           "mean_error": mean-actual, "absolute_error": abs(mean-actual), "squared_error": (mean-actual)**2,
           **pit(distribution, actual, key)}
    extrema = {kind: distribution.extrema(kind) for kind in ("high", "low")}
    for kind, outcome in (("high", high), ("low", low)):
        if extrema[kind] is not None:
            row.update({f"{k}_{kind}": v for k, v in pit(extrema[kind], outcome, key+kind).items()})
            row[f"crps_{kind}"] = extrema[kind].crps(outcome)
    for level in f["intervals"]:
        lower, upper = distribution.quantile((1-level)/2), distribution.quantile((1+level)/2)
        row.update({f"lower_{level:g}": lower, f"upper_{level:g}": upper,
                    f"coverage_{level:g}": float(lower <= actual <= upper), f"width_{level:g}": upper-lower})
    for q in f["quantiles"]:
        prediction = distribution.quantile(q)
        error = actual-prediction
        row[f"quantile_{q:g}"] = prediction
        row[f"pinball_{q:g}"] = max(q*error, (q-1)*error)
    tail = 1-f["risk_confidence"]
    row["var_return_quantile"] = distribution.quantile(tail)
    row["var_breach"] = float(actual < row["var_return_quantile"])
    for threshold in f["thresholds"]:
        events = [("le", distribution.probability(distribution.values <= threshold), float(actual <= threshold))]
        if extrema["high"] is not None:
            events.append(("touch_ge", extrema["high"].probability(extrema["high"].values >= threshold), float(high >= threshold)))
        if extrema["low"] is not None:
            events.append(("touch_le", extrema["low"].probability(extrema["low"].values <= threshold), float(low <= threshold)))
        for name, probability, outcome in events:
            suffix = f"{name}_{threshold:g}"
            row[f"p_{suffix}"] = probability
            row[f"actual_{suffix}"] = outcome
            row[f"brier_{suffix}"] = (probability-outcome)**2
    return row


def reliability(group, probability="p_up", outcome="actual_up"):
    result = []
    known = group[[probability, outcome]].dropna()
    buckets = np.minimum(np.floor(known[probability].to_numpy()*10).astype(int), 9)
    for bucket in range(10):
        selected = known[buckets == bucket]
        if len(selected):
            result.append({"lower": bucket/10, "count": len(selected),
                           "mean_probability": float(selected[probability].mean()),
                           "observed_frequency": float(selected[outcome].mean())})
    return result


def summarize(frame, cfg):
    summaries = []
    metrics = [c for c in frame if c.startswith(("brier_", "log_loss_", "crps", "coverage_", "width_", "pinball_"))
               or c in {"absolute_error", "squared_error", "mean_error", "var_breach", "outside_support"}]
    for (model, variant, h), group in frame.groupby(["model", "variant", "horizon_sessions"]):
        record = {"model": model, "variant": variant, "horizon_sessions": int(h), "origins": len(group),
                  "first_origin": str(group.origin.min()), "last_origin": str(group.origin.max()),
                  "disjoint_windows": disjoint_count(group.to_dict("records")),
                  "overlapping_outcomes": bool(np.any(np.diff(np.sort(group.origin_position)) < h)),
                  "metrics": {c: float(group[c].mean()) for c in metrics},
                  "reliability_up": reliability(group), "reliability_events": {},
                  "pit_counts": np.histogram(group.pit, bins=np.linspace(0, 1, 11))[0].tolist(),
                  "regime_scores": []}
        for probability in [c for c in group if c.startswith(("p_le_", "p_touch_"))]:
            record["reliability_events"][probability[2:]] = reliability(group, probability, "actual_"+probability[2:])
        for regime, subset in group.groupby("regime"):
            record["regime_scores"].append({"regime": regime, "origins": len(subset),
                                            "metrics": {c: float(subset[c].mean()) for c in metrics}})
        summaries.append(record)
    return summaries


def paired_comparisons(frame, cfg):
    selected = frame[(frame.model == cfg["forecast"]["model"]) & (frame.variant == "calibrated")]
    if selected.empty:
        return [], []
    # All comparisons use exactly the same dates within each horizon.
    keys = selected[["origin", "horizon_sessions"]]
    paired = frame.merge(keys, on=["origin", "horizon_sessions"], how="inner", validate="many_to_one")
    comparisons = []
    for h, group in paired.groupby("horizon_sessions"):
        raw = group[(group.model == cfg["forecast"]["model"]) & (group.variant == "raw")].sort_values("origin")
        calibrated = group[(group.model == cfg["forecast"]["model"]) & (group.variant == "calibrated")].sort_values("origin")
        n = len(raw)
        block = max(5, int(np.ceil(h/cfg["backtest"]["step_sessions"])))
        entry = {"horizon_sessions": int(h), "origins": n, "disjoint_windows": disjoint_count(raw.to_dict("records")),
                 "block_origins": block, "deltas": {},
                 "note": "Calibrated minus raw: negative loss differences favor calibration. Block intervals are approximate under nonstationarity, not a significance claim."}
        rng = np.random.default_rng(cfg["forecast"]["seed"]+int(h))
        indices = None
        if n >= 30 and n//block >= 5:
            starts = rng.integers(0, n-block+1, size=(1000, int(np.ceil(n/block))))
            indices = (starts[:, :, None] + np.arange(block)).reshape(1000, -1)[:, :n]
        for metric in ("brier_up", "log_loss_up", "crps", "absolute_error", "crps_high", "crps_low"):
            if metric not in raw:
                continue
            difference = calibrated[metric].to_numpy()-raw[metric].to_numpy()
            item = {"mean": float(np.mean(difference)), "interval_95": None}
            if indices is not None:
                item["interval_95"] = np.quantile(difference[indices].mean(axis=1), [.025, .975]).tolist()
            entry["deltas"][metric] = item
        comparisons.append(entry)
    return summarize(paired, cfg), comparisons


def evaluate(bars, cfg, *, code, options=None, surface=None, source="unknown", progress=None, on_record=None):
    b, f = cfg["backtest"], cfg["forecast"]
    by_origin = {}
    for h in f["horizons"]:
        start = max(b["initial_sessions"]-1, cfg["model"]["min_training_rows"]+h+150)
        selected = list(range(start, len(bars)-h, b["step_sessions"]))[-b["max_origins"]:]
        if not selected:
            raise ValueError(f"No evaluable origins for {h} sessions: need more than {start+h} daily bars.")
        for t in selected:
            by_origin.setdefault(t, []).append(h)
    rows, history, skipped = [], [], []
    origins = sorted(by_origin)
    for n, t in enumerate(origins):
        if progress:
            progress(f"Origin {n+1}/{len(origins)}: {bars.index[t].date()}")
        prefix = bars.iloc[:t+1]
        origin_cfg = deepcopy(cfg)
        origin_cfg["forecast"]["horizons"] = by_origin[t]
        origin = str(bars.index[t].date())
        for mode in dict.fromkeys([f["model"], "historical"]):
            try:
                report, distributions = forecast(prefix, origin_cfg, code=code, options=options, surface=surface,
                                                  source=source, mode=mode, paths=b["paths"])
            except InsufficientHistory as exc:
                if mode != f["model"]:
                    raise
                skipped.append({"origin": origin, "horizons": by_origin[t], "reason": str(exc)})
                if progress:
                    progress(f"  Skipped: {exc}")
                # The baseline is evaluated only on the primary model's dates.
                break
            details = {row["horizon_sessions"]: row for row in report.get("forecasts", [])}
            regime = (report.get("regimes") or {}).get("state")
            if regime is None:
                state = report.get("current_features", {}).get("regime")
                regime = {0: "calm", 1: "elevated", 2: "stressed"}.get(state, "unknown")
            for h, dist in distributions.items():
                actual = float(bars.close.iloc[t+h]/bars.close.iloc[t]-1)
                high = float(max(1, bars.high.iloc[t+1:t+h+1].max()/bars.close.iloc[t])-1)
                low = float(min(1, bars.low.iloc[t+1:t+h+1].min()/bars.close.iloc[t])-1)
                features = details.get(h, {}).get("training", {}).get("active_features", [])
                base = {"symbol": code, "model": mode, "origin": origin, "origin_position": t,
                        "label_end": str(bars.index[t+h].date()), "label_end_position": t+h,
                        "horizon_sessions": h, "feature_key": feature_key(features), "regime": regime}
                fitted = fit(history, cfg, model=mode, horizon=h, as_of=origin, features=base["feature_key"])
                key = f"{code}/{mode}/{origin}/{h}/{f['seed']}"
                raw = {**base, "variant": "raw", **score(dist, actual, high, low, cfg, key=key),
                       "calibration_status": fitted["status"], "calibration_samples": fitted["samples"],
                       "calibration_disjoint_windows": fitted["disjoint_windows"],
                       "calibration_last_label_end": fitted["last_label_end"]}
                rows.append(raw)
                # fit() always filters label_end < forecast_origin, even though this
                # retrospective ledger already contains eventual outcomes.
                history.append(raw)
                adjusted = None
                if mode == f["model"] and fitted["status"] == "applied":
                    adjusted = apply(dist, fitted)
                    rows.append({**raw, "variant": "calibrated", **score(adjusted, actual, high, low, cfg, key=key)})
                if on_record:
                    on_record({"schema_version": 2, **raw, "source": source, "training": details.get(h, {}).get("training", {}),
                               "forecast": details.get(h), "calibration": fitted if mode == f["model"] else None,
                               "distribution": {"returns": dist.values, "weights": dist.weights,
                                                "high": dist.high, "low": dist.low}})
    if not rows:
        reason = skipped[-1]["reason"] if skipped else "No eligible forecast dates."
        raise ValueError(f"No evaluable {f['model']} forecasts: {reason}")
    frame = pd.DataFrame(rows)
    scores, comparisons = paired_comparisons(frame, cfg)
    return {"schema_version": 2, "symbol": code, "source": source, "scores": summarize(frame, cfg),
            "paired_scores": scores, "calibration_comparisons": comparisons, "skipped_origins": skipped,
            "notes": ["Models use each historical prefix; exact matching fits may be loaded from the model database. Analog and calibration labels end strictly before the forecast origin.",
                      "Sequence-model transition/emission estimation can include the current observed close. Origins with insufficient inputs are explicitly skipped, along with their baseline forecast.",
                      "Calibration uses raw out-of-sample forecasts only, with matching features by default; each adjustment is evaluated on a later outcome.",
                      "Paired scores compare raw, calibrated and historical forecasts on exactly the same dates within each horizon; full-history scores have different coverage.",
                      "Touch events are scored against actual forward daily highs/lows, including the starting price. Separate extrema PIT maps are constrained by terminal probabilities.",
                      "Disjoint windows are not necessarily independent. Approximate moving-block intervals retain local dependence but do not guarantee coverage under regime changes.",
                      "Calibration thresholds and smoothing are fixed configuration, not selected to maximize these results. No predictive advantage or profitability is claimed."]}, frame
