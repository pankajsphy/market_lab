"""Expanding, date-grouped validation; the final contiguous holdout is never scored.

``walk_forward_evaluate`` returns ``EvaluationResult`` with ``folds`` and
``predictions`` DataFrames plus ``holdout_start``. Fold rows include training
and validation boundaries/counts and model/baseline/previous_sign scores.
Prediction rows contain symbol, as_of, target_date, outcome_up, probabilities,
and an integer fold id indexing ``folds``. No estimator escapes a fold.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from market_lab.data.router import market_of

from .dataset import DailyDataset
from .train import _metrics


@dataclass
class EvaluationResult:
    holdout_start: pd.Timestamp
    folds: pd.DataFrame
    predictions: pd.DataFrame


def walk_forward_evaluate(
    dataset: DailyDataset, *, min_train_dates: int = 120,
    validation_dates: int = 30, step_dates: int = 30,
    holdout_fraction: float = 0.2,
) -> EvaluationResult:
    """Fit fresh pooled logistic models on expanding, purged session-date slices.

    ``min_train_dates`` counts *eligible* training dates after purging rows whose
    target reaches the validation start. Only full validation blocks are used;
    the final holdout dates are entirely excluded, even from preprocessing.
    ``previous_sign_p_up`` is a *probabilistic* momentum baseline: the training
    fold's up-rate after an up day, or after a non-up day (missing ret_1 counts
    as non-up). It used to be a hard 0/1 sign, whose log loss was clipping
    arithmetic and whose Brier was not comparable with the model's. Both
    baselines use only training labels.

    ``step_dates`` must be at least ``validation_dates``: overlapping blocks
    would score dates twice and narrow every interval built on these rows.
    """
    if min_train_dates < 1 or validation_dates < 1 or step_dates < 1:
        raise ValueError("min_train_dates, validation_dates and step_dates must be positive")
    if step_dates < validation_dates:
        raise ValueError("step_dates must be >= validation_dates: overlapping validation blocks "
                         "would score the same dates twice")
    if not 0 < holdout_fraction < 1:
        raise ValueError("holdout_fraction must be between 0 and 1")
    f, all_labels = dataset.features, dataset.labels
    if len(f) != len(all_labels) or f.empty or not f.index.equals(all_labels.index):
        raise ValueError("features and labels must have matching nonempty rows")
    required_f = {"symbol", "as_of", "ret_1"}
    if not required_f.issubset(f) or not {"target_date", "up"}.issubset(all_labels):
        raise ValueError("features need symbol/as_of/ret_1 and labels need target_date/up")
    if f["as_of"].isna().any():
        raise ValueError("as_of dates must be present")
    dates = pd.DatetimeIndex(f["as_of"].unique()).sort_values()
    holdout_index = int(len(dates) * (1 - holdout_fraction))
    if holdout_index >= len(dates) or holdout_index < 1:
        raise ValueError("insufficient dates for a final holdout")
    holdout_start = dates[holdout_index]
    # Drop final holdout rows before reading *any* outcome or target date.
    f = f.loc[f["as_of"] < holdout_start]
    labels = all_labels.loc[f.index]
    feature_columns = [c for c in f if c not in ("symbol", "as_of")]
    if not all(pd.api.types.is_numeric_dtype(f[c]) for c in feature_columns):
        raise ValueError("all model features must be numeric")
    if labels["target_date"].isna().any():
        raise ValueError("target dates must be present before holdout")
    eligible_labels = labels.loc[labels["target_date"] < holdout_start, "up"]
    if eligible_labels.isna().any():
        raise ValueError("outcomes must be present before holdout")
    if not (labels["target_date"] > f["as_of"]).all():
        raise ValueError("target_date must follow as_of for every pre-holdout row")
    fold_rows: list[dict] = []
    prediction_parts: list[pd.DataFrame] = []
    # Start only once the purge leaves at least min_train_dates eligible dates.
    for start in range(1, holdout_index - validation_dates + 1):
        validation_start = dates[start]
        train_mask = (f["as_of"] < validation_start) & (labels["target_date"] < validation_start)
        validation_mask = (f["as_of"] >= validation_start) & (f["as_of"] <= dates[start + validation_dates - 1])
        if (f.loc[train_mask, "as_of"].nunique() >= min_train_dates
                and (labels.loc[validation_mask, "target_date"] < holdout_start).all()):
            break
    else:
        raise ValueError("insufficient independent dates for a purged training and validation fold before holdout")
    for start in range(start, holdout_index - validation_dates + 1, step_dates):
        validation_start = pd.Timestamp(dates[start])
        validation_end = pd.Timestamp(dates[start + validation_dates - 1])
        train_mask = (f["as_of"] < validation_start) & (labels["target_date"] < validation_start)
        validation_mask = (f["as_of"] >= validation_start) & (f["as_of"] <= validation_end)
        if not (labels.loc[validation_mask, "target_date"] < holdout_start).all():
            break  # The held-out price must not supply even a validation outcome.
        train, val = f.loc[train_mask], f.loc[validation_mask]
        y_train = labels.loc[train_mask, "up"].astype(int)
        y_val = labels.loc[validation_mask, "up"].astype(int)
        if train.empty or val.empty or y_train.nunique() != 2:
            raise ValueError("each fold needs nonempty validation and two training classes")
        estimator = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True),
                                  StandardScaler(), LogisticRegression(max_iter=2000))
        estimator.fit(train[feature_columns], y_train)
        model_p = estimator.predict_proba(val[feature_columns])[:, 1]
        frequency_p = np.full(len(val), float(y_train.mean()))
        train_up_prev = train["ret_1"].fillna(0).to_numpy() > 0
        y_arr = y_train.to_numpy()

        def jeffreys(mask):
            # (ups + 1/2) / (n + 1): never exactly 0 or 1, so a small or lopsided
            # training sample cannot turn the baseline back into a hard call.
            return float((y_arr[mask].sum() + 0.5) / (mask.sum() + 1))

        after_up, after_not_up = jeffreys(train_up_prev), jeffreys(~train_up_prev)
        previous_p = np.where(val["ret_1"].fillna(0).to_numpy() > 0, after_up, after_not_up)
        predictions = val[["symbol", "as_of"]].copy()
        predictions["market"] = val["symbol"].map(market_of)
        predictions["target_date"] = labels.loc[validation_mask, "target_date"].to_numpy()
        predictions["outcome_up"] = y_val.to_numpy()
        predictions["p_up"] = model_p
        predictions["baseline_p_up"] = frequency_p
        predictions["previous_sign_p_up"] = previous_p
        predictions["fold"] = len(fold_rows)
        market_counts = {str(market): int(count) for market, count in
                         predictions["market"].value_counts().items()}
        fold_row = {
            "train_end": train["as_of"].max(),
            "train_target_end": labels.loc[train_mask, "target_date"].max(),
            "validation_start": validation_start, "validation_end": validation_end,
            "train_dates": int(train["as_of"].nunique()), "train_rows": len(train),
            "validation_dates": int(val["as_of"].nunique()), "validation_rows": len(val),
            "train_ticker_count": int(train["symbol"].nunique()),
            "train_market_counts": {str(market): int(count) for market, count in
                                    train["symbol"].map(market_of).value_counts().items()},
            "ticker_count": int(val["symbol"].nunique()), "market_counts": market_counts,
        }
        for name, p in (("model", model_p), ("baseline", frequency_p),
                        ("previous_sign", previous_p)):
            fold_row.update({f"{name}_{metric}": score for metric, score in _metrics(y_val, p).items()})
        fold_rows.append(fold_row)
        prediction_parts.append(predictions.reset_index(drop=True))
    return EvaluationResult(holdout_start=holdout_start, folds=pd.DataFrame(fold_rows),
                            predictions=pd.concat(prediction_parts, ignore_index=True))
