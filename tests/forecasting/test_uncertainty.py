"""Uncertainty intervals over dated, cross-sectional validation predictions."""
import numpy as np
import pandas as pd
import pytest

from market_lab.forecasting.uncertainty import date_block_brier_delta_ci


def _predictions(n=40, *, perfect=False):
    rows = []
    for i, day in enumerate(pd.bdate_range("2025-01-01", periods=n)):
        for symbol in ("AAA", "BBB"):
            y = i % 2
            rows.append({"as_of": day, "symbol": symbol, "outcome_up": y,
                         "p_up": float(y) if perfect else 0.5,
                         "baseline_p_up": 0.5})
    return pd.DataFrame(rows)


def test_date_block_interval_is_deterministic_and_groups_tickers():
    frame = _predictions(perfect=True)
    a = date_block_brier_delta_ci(frame, block_dates=5, iterations=500, seed=17)
    b = date_block_brier_delta_ci(frame.sample(frac=1, random_state=9),
                                   block_dates=5, iterations=500, seed=17)
    assert a == b
    assert a[0] == pytest.approx(0.25)
    assert a[1] == pytest.approx(0.25)


def test_date_block_interval_spans_zero_for_equal_models():
    lo, hi = date_block_brier_delta_ci(_predictions(), iterations=300, seed=7)
    assert lo == pytest.approx(0)
    assert hi == pytest.approx(0)


def test_date_block_interval_rejects_missing_or_nonfinite_predictions():
    frame = _predictions(10)
    frame.loc[0, "p_up"] = np.nan
    with pytest.raises(ValueError, match="finite"):
        date_block_brier_delta_ci(frame)
