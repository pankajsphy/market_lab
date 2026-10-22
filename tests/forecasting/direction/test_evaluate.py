"""Walk-forward evaluation contracts on deterministic multi-ticker daily rows."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from market_lab.forecasting.direction.dataset import DailyDataset
from market_lab.forecasting.direction.evaluate import walk_forward_evaluate


def daily_dataset(n: int = 16) -> DailyDataset:
    dates = pd.bdate_range("2025-01-02", periods=n + 1)
    rows, labels = [], []
    for i in range(n):
        for symbol, offset in (("AAA", 0), ("AU.BHP", 1)):
            ret = (1 if (i + offset) % 3 else -1) * (0.01 + i / 10000)
            rows.append({"symbol": symbol, "as_of": dates[i], "ret_1": ret,
                         "signal": float((i + offset) % 4)})
            labels.append({"target_date": dates[i + 1], "up": int((i + offset) % 3 != 0),
                           "next_return": ret})
    return DailyDataset(pd.DataFrame(rows), pd.DataFrame(labels))


def test_expanding_folds_group_tickers_purge_targets_and_leave_final_holdout_untouched():
    ds = daily_dataset(20)
    result = walk_forward_evaluate(ds, min_train_dates=5, validation_dates=3,
                                   step_dates=3, holdout_fraction=0.25)
    assert result.holdout_start == ds.features["as_of"].unique()[15]
    assert isinstance(result.folds, pd.DataFrame)
    assert isinstance(result.predictions, pd.DataFrame)
    assert len(result.folds) == 2
    assert list(result.folds[["validation_start", "validation_end"]].itertuples(index=False, name=None)) == [
        (ds.features["as_of"].iloc[12], ds.features["as_of"].iloc[16]),
        (ds.features["as_of"].iloc[18], ds.features["as_of"].iloc[22]),
    ]
    required = {"train_end", "train_target_end", "validation_start", "validation_end",
                "train_rows", "validation_rows", "model_brier", "baseline_brier",
                "previous_sign_brier"}
    assert required.issubset(result.folds.columns)
    assert {"symbol", "as_of", "target_date", "outcome_up", "p_up",
            "baseline_p_up", "previous_sign_p_up", "fold"}.issubset(result.predictions.columns)
    for index, fold in result.folds.iterrows():
        preds = result.predictions.loc[result.predictions["fold"] == index]
        assert fold.train_end < fold.validation_start
        assert fold.train_target_end < fold.validation_start
        assert fold.train_dates == ds.features.loc[
            (ds.features["as_of"] < fold.validation_start)
            & (ds.labels["target_date"] < fold.validation_start), "as_of"].nunique()
        assert fold.validation_dates == 3
        assert fold.validation_rows == 6
        assert set(preds.groupby("as_of").size()) == {2}
        assert preds["as_of"].max() < result.holdout_start
        assert preds["target_date"].max() < result.holdout_start
        assert set(preds["market"]) == {"US", "AU"}
        assert fold.ticker_count == 2
        assert fold.market_counts == {"US": 3, "AU": 3}
        assert fold.train_ticker_count == 2
        assert fold.train_market_counts == {"US": fold.train_dates, "AU": fold.train_dates}
        assert all(np.isfinite(preds[["p_up", "baseline_p_up", "previous_sign_p_up"]]).all())
        assert all(np.isfinite([fold[f"{name}_{metric}"] for metric in ("brier", "log_loss", "accuracy")]).all()
                   for name in ("model", "baseline", "previous_sign"))


def test_baseline_probabilities_and_scores_are_row_aligned():
    ds = daily_dataset(20)
    ds.features.loc[ds.features["as_of"] == ds.features["as_of"].unique()[6], "ret_1"] = np.nan
    result = walk_forward_evaluate(ds, min_train_dates=5, validation_dates=3,
                                   step_dates=3, holdout_fraction=0.25)
    fold = result.folds.iloc[0]
    preds = result.predictions.loc[result.predictions["fold"] == 0]
    train_mask = (ds.features["as_of"] < fold.validation_start) & (ds.labels["target_date"] < fold.validation_start)
    assert preds["baseline_p_up"].eq(ds.labels.loc[train_mask, "up"].mean()).all()
    source_rows = ds.features.set_index(["symbol", "as_of"])
    val_up = (source_rows.loc[pd.MultiIndex.from_frame(preds[["symbol", "as_of"]]), "ret_1"]
              .fillna(0).to_numpy() > 0)
    train_up = ds.features.loc[train_mask, "ret_1"].fillna(0).to_numpy() > 0
    y_train = ds.labels.loc[train_mask, "up"].to_numpy()
    def jeffreys(mask):
        return (y_train[mask].sum() + 0.5) / (mask.sum() + 1)
    expected = np.where(val_up, jeffreys(train_up), jeffreys(~train_up))
    # A probability from the training fold, never a hard 0/1 -- so its Brier
    # and log loss are comparable with the model's.
    np.testing.assert_allclose(preds["previous_sign_p_up"], expected)
    assert preds["previous_sign_p_up"].between(0, 1, inclusive="neither").all()
    from sklearn.metrics import brier_score_loss, log_loss, accuracy_score
    for baseline, column in (("baseline", "baseline_p_up"), ("previous_sign", "previous_sign_p_up")):
        p, y = preds[column].to_numpy(), preds["outcome_up"].to_numpy()
        assert fold[f"{baseline}_brier"] == pytest.approx(brier_score_loss(y, p))
        assert fold[f"{baseline}_log_loss"] == pytest.approx(log_loss(y, p, labels=[0, 1]))
        assert fold[f"{baseline}_accuracy"] == pytest.approx(accuracy_score(y, p >= .5))


def test_future_outcomes_and_holdout_features_do_not_change_past_predictions():
    ds = daily_dataset(20)
    kwargs = dict(min_train_dates=5, validation_dates=3, step_dates=3, holdout_fraction=0.25)
    original = walk_forward_evaluate(ds, **kwargs)
    altered = DailyDataset(ds.features.copy(), ds.labels.copy())
    first_end = original.folds.iloc[0].validation_end
    altered.labels.loc[altered.features["as_of"] > first_end, "up"] ^= 1
    altered.features.loc[altered.features["as_of"] >= original.holdout_start, "signal"] = 1e100
    replayed = walk_forward_evaluate(altered, **kwargs)
    pd.testing.assert_frame_equal(original.predictions.loc[original.predictions["fold"] == 0],
                                  replayed.predictions.loc[replayed.predictions["fold"] == 0])
    assert replayed.predictions["as_of"].max() < original.holdout_start


def test_no_fold_sees_outcomes_after_its_own_validation_window():
    """Every fold, not just the first: flip every outcome after fold k's window
    and folds 0..k must not move. Catches a purge or holdout cut that drifts
    later in a refactor."""
    ds = daily_dataset(30)
    kwargs = dict(min_train_dates=5, validation_dates=3, step_dates=3, holdout_fraction=0.25)
    original = walk_forward_evaluate(ds, **kwargs)
    assert len(original.folds) >= 3
    for k, fold in original.folds.iterrows():
        altered = DailyDataset(ds.features.copy(), ds.labels.copy())
        altered.labels.loc[altered.features["as_of"] > fold.validation_end, "up"] ^= 1
        replayed = walk_forward_evaluate(altered, **kwargs)
        keep = original.predictions["fold"] <= k
        pd.testing.assert_frame_equal(original.predictions.loc[keep].reset_index(drop=True),
                                      replayed.predictions.loc[replayed.predictions["fold"] <= k].reset_index(drop=True))


def test_holdout_features_change_no_fold():
    ds = daily_dataset(30)
    kwargs = dict(min_train_dates=5, validation_dates=3, step_dates=3, holdout_fraction=0.25)
    original = walk_forward_evaluate(ds, **kwargs)
    altered = DailyDataset(ds.features.copy(), ds.labels.copy())
    altered.features.loc[altered.features["as_of"] >= original.holdout_start, "signal"] = 1e100
    pd.testing.assert_frame_equal(original.predictions, walk_forward_evaluate(altered, **kwargs).predictions)


def test_overlapping_validation_blocks_are_refused_in_the_library():
    with pytest.raises(ValueError, match="step_dates must be >= validation_dates"):
        walk_forward_evaluate(daily_dataset(30), min_train_dates=5, validation_dates=3, step_dates=2,
                              holdout_fraction=0.25)


def test_holdout_labels_are_not_inspected_even_when_invalid():
    ds = daily_dataset(20)
    held_out = ds.features["as_of"] >= ds.features["as_of"].unique()[15]
    ds.labels.loc[held_out, "up"] = np.nan
    ds.labels.loc[held_out, "target_date"] = pd.NaT
    # Its preceding bar also points *into* holdout, so its outcome is withheld.
    ds.labels.loc[ds.labels["target_date"] == ds.features["as_of"].unique()[15], "up"] = np.nan
    result = walk_forward_evaluate(ds, min_train_dates=5, validation_dates=3,
                                   step_dates=3, holdout_fraction=0.25)
    assert len(result.folds) == 2


def test_impossible_date_budget_fails_explicitly():
    with pytest.raises(ValueError, match="insufficient independent dates"):
        walk_forward_evaluate(daily_dataset(10), min_train_dates=8,
                              validation_dates=3, step_dates=3, holdout_fraction=0.2)
