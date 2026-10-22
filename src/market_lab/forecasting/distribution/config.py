from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import os
import re
import tomllib

from dotenv import dotenv_values
import numpy as np


def symbol(value: str) -> str:
    value = value.upper().strip()
    if not value.startswith("US."):
        value = "US." + value
    if not re.fullmatch(r"US\.[A-Z0-9][A-Z0-9.-]*", value):
        raise ValueError(f"Invalid US stock symbol: {value!r}")
    return value


def horizons(value: str) -> list[int]:
    if ":" in value:
        a, b = (int(v) for v in value.split(":"))
        if a < 1 or b < a or b > 1260:
            raise ValueError("Horizon range must be between 1 and 1260 sessions.")
        return list(range(a, b + 1))
    return sorted(set(int(v) for v in value.split(",")))


# Inside market_lab the config lives in the repo's config/ folder, and every
# directory in it is relative to that file -- not to whatever directory a
# command happens to be run from.
DEFAULT_CONFIG = Path(__file__).resolve().parents[4] / "config" / "forecasting.toml"


def load(path: str | Path | None = None) -> dict:
    path = Path(path or os.environ.get("MARKET_LAB_FORECAST_CONFIG") or DEFAULT_CONFIG).resolve()
    with path.open("rb") as f:
        cfg = tomllib.load(f)
    cfg = deepcopy(cfg)
    cfg["root"] = path.parent
    # Scratch space for scheduled runs and their lock: beside the reports
    # (gitignored), never inside config/.
    for group in ("data", "report"):
        cfg[group]["directory"] = (path.parent / cfg[group]["directory"]).resolve()
    cfg["work"] = cfg["report"]["directory"] / "work"
    cfg.setdefault("model_store", {"database": "data/models.sqlite3"})
    cfg["model_store"]["database"] = (path.parent / cfg["model_store"]["database"]).resolve()
    cfg["universe"]["symbols"] = [symbol(v) for v in cfg["universe"]["symbols"]]
    # Do not load passwords, account identifiers or other unrelated settings.
    endpoint = cfg["moomoo"]
    values = {}
    for envfile in (endpoint.get("shared_env", ""), ".env"):
        p = path.parent / envfile
        if envfile and p.is_file():
            values.update({k: v for k, v in dotenv_values(p, interpolate=False).items()
                           if k.startswith(("MOOMOO_OPEND_HOST", "MOOMOO_OPEND_PORT")) and v})
    values.update({k: v for k, v in os.environ.items() if k.startswith("MOOMOO_OPEND_")})
    suffix = "_" + endpoint["owner"].upper() if endpoint.get("owner") else ""
    if suffix and f"MOOMOO_OPEND_PORT{suffix}" not in values:
        raise ValueError(f"No MOOMOO_OPEND_PORT{suffix} configured for this owner.")
    endpoint["host"] = values.get(f"MOOMOO_OPEND_HOST{suffix}", values.get("MOOMOO_OPEND_HOST", endpoint["host"]))
    endpoint["port"] = int(values.get(f"MOOMOO_OPEND_PORT{suffix}", endpoint["port"]))
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    from .calibration import DEFAULTS
    from .models.dtmc import DEFAULTS as DTMC_DEFAULTS
    from .models.hmm import DEFAULTS as HMM_DEFAULTS
    cfg["calibration"] = {**DEFAULTS, **cfg.get("calibration", {})}
    cfg["dtmc"] = {**DTMC_DEFAULTS, **cfg.get("dtmc", {})}
    cfg["hmm"] = {**HMM_DEFAULTS, **cfg.get("hmm", {})}
    cfg.setdefault("model_store", {"database": Path(cfg.get("root", "."))/"data/models.sqlite3"})
    f = cfg["forecast"]
    if not f["horizons"] or any(type(h) is not int or not 1 <= h <= 1260 for h in f["horizons"]):
        raise ValueError("Horizons must be positive integer trading sessions, at most 1260.")
    f["horizons"] = sorted(set(f["horizons"]))
    for name in ("quantiles", "intervals"):
        if not f[name] or any(not 0 < v < 1 for v in f[name]):
            raise ValueError(f"{name} must contain probabilities strictly between 0 and 1.")
    if any(not np.isfinite(v) or v <= -1 for v in f["thresholds"]):
        raise ValueError("Return thresholds must be finite and greater than -1.")
    if not 0 < f["risk_confidence"] < 1 or f["paths"] < 100:
        raise ValueError("Use a valid risk confidence and at least 100 simulation paths.")
    if f["model"] not in {"ensemble", "markov", "analog", "historical", "dtmc", "dtmc2", "hmm"}:
        raise ValueError("Unknown model.")
    m = cfg["model"]
    m.setdefault("markov_window_sessions", 252)
    if type(m["markov_window_sessions"]) is not int or m["markov_window_sessions"] < 60:
        raise ValueError("Markov fitting window must be at least 60 sessions.")
    if m["neighbors"] < 10 or m["min_training_rows"] < 50 or not 0 <= m["markov_weight"] <= 1:
        raise ValueError("Invalid model sample sizes or mixture weight.")
    if m["transition_prior"] <= 0 or m["min_transition_samples"] < 1:
        raise ValueError("Transition prior and minimum cell count must be positive.")
    d = cfg["data"]
    if d["adjustment"] != "QFQ":
        raise ValueError("This version requires QFQ adjusted history for stock return targets.")
    if d["iv_lag_sessions"] < 1 or d["oi_lag_sessions"] < 1:
        raise ValueError("Historical option features require at least one session availability lag.")
    if not 0 <= d["options_min_days_to_expiry"] <= d["options_max_days_to_expiry"]:
        raise ValueError("Invalid option expiry range.")
    b = cfg["backtest"]
    if min(b["initial_sessions"], b["step_sessions"], b["max_origins"]) < 1 or b["paths"] < 100:
        raise ValueError("Backtest settings must be positive; use at least 100 paths.")
    if not 1 <= cfg["moomoo"]["port"] <= 65535:
        raise ValueError("Invalid OpenD port.")
    c = cfg["calibration"]
    for key in ("bins", "min_samples", "min_disjoint_windows", "window_samples"):
        if type(c[key]) is not int or c[key] < 1:
            raise ValueError(f"calibration.{key} must be a positive integer.")
    if not 2 <= c["bins"] <= 50 or c["min_samples"] < 50 or c["min_disjoint_windows"] < 10:
        raise ValueError("Calibration requires 2–50 bins, at least 50 samples and at least 10 disjoint windows.")
    if c["window_samples"] < c["min_samples"] or not np.isfinite(c["prior_strength"]) or c["prior_strength"] <= 0:
        raise ValueError("Calibration needs a sufficient history window and positive finite prior strength.")
    if type(c["enabled"]) is not bool or type(c["match_features"]) is not bool:
        raise ValueError("Calibration switches must be booleans.")
    if c["enabled"] and b["paths"] != f["paths"]:
        raise ValueError("Use the same forecast.paths and backtest.paths when calibration is enabled.")
    dt = cfg["dtmc"]
    for name in ("rsi_lower", "rsi_upper", "bear_ivp_min", "neutral_ivp_max", "bull_ivp_max"):
        if not np.isfinite(dt[name]) or not 0 < dt[name] < 1:
            raise ValueError(f"dtmc.{name} must be a fraction between zero and one.")
    if dt["rsi_lower"] >= dt["rsi_upper"]:
        raise ValueError("DTMC RSI lower bound must be below the upper bound.")
    if not np.isfinite(dt["transition_prior"]) or dt["transition_prior"] < 0:
        raise ValueError("DTMC transition prior must be finite and nonnegative; zero selects MLE.")
    for key in ("min_transitions", "min_cell", "window_sessions"):
        if type(dt[key]) is not int or dt[key] < 1:
            raise ValueError(f"dtmc.{key} must be a positive integer.")
    if dt["window_sessions"] < dt["min_transitions"]+2:
        raise ValueError("DTMC window must hold the required adjacent triples.")
    if not np.isfinite(dt["order2_prior_strength"]) or dt["order2_prior_strength"] < 0:
        raise ValueError("Second-order shrinkage strength must be finite and nonnegative.")
    hm = cfg["hmm"]
    for key in ("states", "min_rows", "window_sessions", "max_iterations", "restarts", "min_emission_effective_rows"):
        if type(hm[key]) is not int or hm[key] < 1:
            raise ValueError(f"hmm.{key} must be a positive integer.")
    if not 2 <= hm["states"] <= 6 or hm["min_rows"] < 100 or hm["window_sessions"] < hm["min_rows"]:
        raise ValueError("HMM needs 2–6 states, at least 100 rows, and a sufficient training window.")
    for key in ("tolerance", "variance_floor", "transition_prior", "min_state_mass"):
        if not np.isfinite(hm[key]) or hm[key] <= 0:
            raise ValueError(f"hmm.{key} must be positive and finite.")
    if hm["min_state_mass"]*hm["states"] >= hm["min_rows"]:
        raise ValueError("HMM minimum state masses must fit within the training sample.")
    features = hm["required_features"]+hm["optional_features"]
    if (not hm["required_features"] or len(features) != len(set(features))
            or any(not isinstance(v, str) or not v for v in features)):
        raise ValueError("HMM feature names must be nonempty and unique, with at least one required feature.")
