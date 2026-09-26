"""Date-grouped, purged daily baseline. No calibration claim without evidence."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from market_lab.data.router import market_of

from .dataset import DailyDataset
from .features import make_price_features

MIN_INDEPENDENT_DATES = 60


@dataclass
class DailyModel:
    estimator: object
    feature_columns: tuple[str, ...]
    train_end: pd.Timestamp
    train_target_end: pd.Timestamp
    test_start: pd.Timestamp
    test_symbols: tuple[str, ...]
    metrics: dict
    version: str
    holdout: pd.DataFrame


def _metrics(y: pd.Series, p: np.ndarray) -> dict[str, float]:
    return {
        "brier": float(brier_score_loss(y, p)),
        "log_loss": float(log_loss(y, p, labels=[0, 1])),
        "accuracy": float(accuracy_score(y, p >= 0.5)),
    }


def fit_daily_model(dataset: DailyDataset, *, holdout_fraction: float = 0.2) -> DailyModel:
    """Fit a simple pooled baseline; holdout is the final contiguous dates.

    Rows are split on session *dates* across all symbols, never by ticker row.
    The final train date is purged when its next-day label reaches the first
    holdout date. Scalers/imputers see the training slice only.
    """
    if not 0.1 <= holdout_fraction <= 0.4:
        raise ValueError("holdout_fraction must be between 0.1 and 0.4")
    f, labels = dataset.features, dataset.labels
    dates = pd.DatetimeIndex(f["as_of"].unique()).sort_values()
    if len(dates) < MIN_INDEPENDENT_DATES:
        raise ValueError(f"need at least {MIN_INDEPENDENT_DATES} independent dates")
    test_start = dates[int(len(dates) * (1 - holdout_fraction))]
    train_mask = (f["as_of"] < test_start) & (labels["target_date"] < test_start)
    test_mask = f["as_of"] >= test_start
    train, test = f.loc[train_mask], f.loc[test_mask]
    y_train, y_test = labels.loc[train_mask, "up"].astype(int), labels.loc[test_mask, "up"].astype(int)
    if train.empty or test.empty or y_train.nunique() != 2:
        raise ValueError("training requires nonempty train/test and two training classes")
    feature_columns = tuple(c for c in f if c not in ("symbol", "as_of"))
    if not feature_columns:
        raise ValueError("no numeric feature columns")
    estimator = make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegression(max_iter=2000),
    )
    estimator.fit(train[list(feature_columns)], y_train)
    p = estimator.predict_proba(test[list(feature_columns)])[:, 1]
    baseline_p = np.full(len(y_test), float(y_train.mean()))
    scores = _metrics(y_test, p)
    baseline = _metrics(y_test, baseline_p)
    scores.update({
        "baseline_brier": baseline["brier"],
        "baseline_log_loss": baseline["log_loss"],
        "model_brier_delta": baseline["brier"] - scores["brier"],
        "train_rows": int(len(train)), "test_rows": int(len(test)),
        "train_dates": int(train["as_of"].nunique()),
        "test_dates": int(test["as_of"].nunique()),
        "calibrated": False,
    })
    holdout = test[["symbol", "as_of"]].copy()
    holdout["target_date"] = labels.loc[test_mask, "target_date"].values
    holdout["outcome_up"] = y_test.values
    holdout["p_up"] = p
    coef = estimator.named_steps["logisticregression"].coef_.round(12).tolist()
    fingerprint = hashlib.sha256(json.dumps([str(train["as_of"].max()), feature_columns, coef], default=str).encode()).hexdigest()[:12]
    return DailyModel(
        estimator=estimator, feature_columns=feature_columns,
        train_end=pd.Timestamp(train["as_of"].max()),
        train_target_end=pd.Timestamp(labels.loc[train_mask, "target_date"].max()),
        test_start=pd.Timestamp(test_start), test_symbols=tuple(sorted(test["symbol"].unique())),
        metrics=scores, version=f"daily-logreg-v1-{fingerprint}", holdout=holdout,
    )


def predict_latest(model: DailyModel, frames: dict[str, pd.DataFrame]) -> list[dict]:
    """Score the most recent supplied *completed* bar; no future bar is read."""
    results: list[dict] = []
    for symbol, bars in sorted(frames.items()):
        if bars.empty:
            continue
        if not bars.index.is_monotonic_increasing or not bars.index.is_unique:
            raise ValueError(f"{symbol}: bars must have unique ascending dates")
        feature = make_price_features(bars).iloc[[-1]]
        if feature[list(model.feature_columns)].isna().all(axis=None):
            continue
        p_up = float(model.estimator.predict_proba(feature[list(model.feature_columns)])[:, 1][0])
        as_of = pd.Timestamp(bars.index[-1]).isoformat()
        results.append({
            "symbol": symbol.upper(), "market": market_of(symbol),
            "timeframe": "daily", "as_of": as_of, "target_bar_end": None,
            "p_up": p_up, "p_not_up": 1.0 - p_up,
            "model_version": model.version, "coverage": model.metrics["train_rows"],
            "data_freshness": "historical", "no_call_reason": None,
        })
    return results
