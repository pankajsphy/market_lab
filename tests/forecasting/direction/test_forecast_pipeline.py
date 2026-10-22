"""Behavioral tests for daily forecasting, using deterministic OHLCV fixtures."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from market_lab.forecasting.direction.dataset import build_daily_dataset
from market_lab.forecasting.direction.train import fit_daily_model, predict_latest


def bars(n: int = 120, *, offset: float = 0) -> pd.DataFrame:
    dates = pd.bdate_range("2025-01-02", periods=n)
    drift = np.arange(n) * 0.04
    close = 100 + offset + drift + np.sin(np.arange(n) * 0.6) * 2
    return pd.DataFrame({
        "open": close - 0.1, "high": close + 0.7,
        "low": close - 0.8, "close": close,
        "volume": 1000 + np.arange(n) % 17 * 30,
    }, index=dates)


def test_dataset_keeps_targets_separate_and_never_labels_last_bar():
    dataset = build_daily_dataset({"AAA": bars(), "BBB": bars(offset=30)})
    assert not dataset.features.empty
    assert set(dataset.features["symbol"]) == {"AAA", "BBB"}
    assert "next_return" not in dataset.features
    assert "target_close" not in dataset.features
    assert dataset.labels["target_date"].gt(dataset.features["as_of"]).all()
    assert dataset.features.groupby("symbol")["as_of"].max().eq(bars().index[-2]).all()
    assert not dataset.features.duplicated(["symbol", "as_of"]).any()


def test_training_split_is_date_grouped_and_purged():
    ds = build_daily_dataset({"AAA": bars(), "BBB": bars(offset=30)})
    model = fit_daily_model(ds, holdout_fraction=0.25)
    assert model.train_end < model.test_start
    assert model.train_target_end < model.test_start
    assert model.metrics["test_rows"] > 0
    assert set(model.test_symbols) == {"AAA", "BBB"}
    assert 0 <= model.metrics["brier"] <= 1
    assert 0 <= model.metrics["baseline_brier"] <= 1
    assert model.metrics["model_brier_delta"] == pytest.approx(
        model.metrics["baseline_brier"] - model.metrics["brier"]
    )
    assert model.metrics["calibrated"] is False  # never claim unvalidated calibration


def test_prediction_uses_last_completed_row_without_target():
    ds = build_daily_dataset({"AAA": bars(), "BBB": bars(offset=30)})
    model = fit_daily_model(ds)
    latest = predict_latest(model, {"AAA": bars()})
    assert len(latest) == 1
    assert latest[0]["as_of"] == bars().index[-1].isoformat()
    assert latest[0]["target_bar_end"] is None  # next session is unknown until calendar confirms it
    assert latest[0]["p_up"] is not None
    assert 0 <= latest[0]["p_up"] <= 1
    assert latest[0]["p_not_up"] == pytest.approx(1 - latest[0]["p_up"])
    assert latest[0]["model_version"] == model.version
    assert latest[0]["no_call_reason"] is None


def test_au_prefixed_symbol_uses_australian_market_clock():
    ds = build_daily_dataset({"AAA": bars(), "AU.BHP": bars(offset=30)})
    model = fit_daily_model(ds)
    [forecast] = predict_latest(model, {"AU.BHP": bars(offset=30)})
    assert forecast["market"] == "AU"


def test_dataset_accepts_exchange_local_timezone_dates():
    local = bars(75)
    local.index = local.index.tz_localize("Australia/Sydney")
    dataset = build_daily_dataset({"BHP.AX": local})
    assert dataset.features["as_of"].iloc[0].tzinfo is None
    assert dataset.features["as_of"].iloc[-1].date() == local.index[-2].date()


def test_training_rejects_insufficient_independent_dates():
    ds = build_daily_dataset({"AAA": bars(24)})
    with pytest.raises(ValueError, match="independent dates"):
        fit_daily_model(ds)
