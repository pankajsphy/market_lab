from __future__ import annotations

from datetime import datetime, timezone
import numpy as np

from .features import build_features
from .models import analog, markov, dtmc, hmm
from .models.sequence_paths import simulate as simulate_states
from .models.distribution import mixture
from .data.storage import validate_bars
from .model_store import ModelStore


def forecast(bars, cfg, *, code, options=None, surface=None, source="unknown", mode=None, paths=None):
    bars = validate_bars(bars)
    d, f, m = cfg["data"], cfg["forecast"], cfg["model"]
    mode = mode or f["model"]
    if mode not in {"markov", "analog", "ensemble", "historical", "dtmc", "dtmc2", "hmm"}:
        raise ValueError(f"Unknown model {mode!r}.")
    features = build_features(bars, options, surface, iv_lag=d["iv_lag_sessions"],
                              oi_lag=d["oi_lag_sessions"], max_age_days=d["snapshot_max_age_days"])
    simulated, regime_info = {}, None
    sequence_training = {}
    if mode in {"dtmc", "dtmc2", "hmm"}:
        module = hmm if mode == "hmm" else dtmc
        store = ModelStore(cfg["model_store"]["database"])
        model_settings = cfg["hmm"].copy() if mode == "hmm" else {**cfg["dtmc"], "order": 2 if mode == "dtmc2" else 1}
        settings = {"model": model_settings, "fit_seed": f["seed"] if mode == "hmm" else None,
                    "data": {k: v for k, v in d.items() if k != "directory"}}
        artifact = store.get_or_fit(symbol=code, model=mode, bars=bars, features=features, settings=settings,
                                    builder=lambda: module.fit(bars, features, settings=model_settings, seed=f["seed"]))
        regime_info, sequence_training = artifact["info"], artifact["training"]
        pools = {(p["source"], p["destination"]): (np.asarray(p["moves"], dtype=float),
                 None if p["weights"] is None else np.asarray(p["weights"], dtype=float)) for p in artifact["pools"]}
        simulated, future_states = simulate_states(artifact["transition"], artifact["initial"], pools,
                f["horizons"], paths=paths or f["paths"], seed=f["seed"], names=regime_info["state_names"])
        regime_info.update(paths=paths or f["paths"], state_forecasts=future_states)
    if mode in {"markov", "ensemble"}:
        simulated, regime_info = markov.simulate(bars, features.regime, f["horizons"], paths=paths or f["paths"],
                                                seed=f["seed"], prior=m["transition_prior"], min_cell=m["min_transition_samples"],
                                                window_sessions=m["markov_window_sessions"])
        # The legacy model's count matrix is cheap to compute. Persist its
        # diagnostics as well; full expensive-fit reuse is for DTMC/HMM above.
        store = ModelStore(cfg["model_store"]["database"])
        settings = {"transition_prior": m["transition_prior"], "min_cell": m["min_transition_samples"],
                    "window_sessions": m["markov_window_sessions"]}
        key = store.identity(code, "markov", bars, features, settings)
        store.put(key, symbol=code, model="markov", as_of=str(bars.index[-1].date()), settings=settings,
                  artifact={"info": {k: regime_info[k] for k in ("state", "transition_counts", "transition_matrix")},
                            "training": {"active_features": ["rv_20"]}}, kind="transition_snapshot")
    rows, distributions = [], {}
    for h in f["horizons"]:
        info = sequence_training.copy()
        if mode in {"analog", "ensemble", "historical"}:
            dist, info = analog.fit_predict(bars, features, h, neighbors=m["neighbors"],
                                           min_rows=m["min_training_rows"], historical=mode == "historical")
        if mode in {"markov", "dtmc", "dtmc2", "hmm"}:
            dist = simulated[h]
        elif mode == "ensemble":
            dist = mixture(simulated[h], dist, m["markov_weight"])
        distributions[h] = dist
        row = dist.summary(float(bars.close.iloc[-1]), quantiles=f["quantiles"], thresholds=f["thresholds"],
                           intervals=f["intervals"], confidence=f["risk_confidence"])
        row.update({"horizon_sessions": h, "training": info})
        rows.append(row)
    note = ["Probabilities are uncalibrated research estimates; calibration must be assessed on held-out real data.",
            "Targets use QFQ adjusted close-to-close simple returns. Price ranges are anchored to the last saved adjusted close.",
            "Touch events include the starting price and future daily highs/lows, not trade execution or barrier ordering.",
            "Analog horizons are fitted separately; their marginal distributions do not form a joint price-path model.",
            "Long horizons and tail estimates have limited independent historical evidence. No earnings-event conditioning is implemented."]
    if options is not None:
        note.append("Historical option publication times are assumed with configured session lags; downloaded history may contain later revisions.")
    if surface is not None:
        note.append("Surface features are joined using actual collection time; quote quality filters do not guarantee freshness of vendor IV.")
    if regime_info:
        note.extend(regime_info.get("notes", []))
    return {"symbol": code, "model": mode, "source": source, "as_of_session": str(bars.index[-1].date()),
            "feature_cutoff": "16:30 America/New_York on as_of_session", "spot": float(bars.close.iloc[-1]),
            "generated_at": datetime.now(timezone.utc).isoformat(), "history_rows": len(bars),
            "calibration_status": "not_calibrated", "regimes": regime_info, "forecasts": rows,
            "current_features": features.iloc[-1].to_dict(), "notes": note}, distributions
