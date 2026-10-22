"""Uncertainty intervals over dated, cross-sectional validation predictions."""
import numpy as np
import pandas as pd
import pytest

from market_lab.forecasting.direction.uncertainty import date_block_brier_delta_ci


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


def test_circular_blocks_give_every_date_equal_weight():
    """The old start range gave the first and last dates ~0.22x their share."""
    from market_lab.forecasting.direction.uncertainty import circular_block_indices

    rng = np.random.default_rng(0)
    n, block = 40, 5
    counts = np.zeros(n)
    for _ in range(20_000):
        np.add.at(counts, circular_block_indices(n, block, rng), 1)
    share = counts / counts.mean()
    assert share.min() > 0.95 and share.max() < 1.05


def test_grouping_by_date_widens_the_interval_when_tickers_move_together():
    """The property the interval exists for: same-day rows are one observation."""
    rng = np.random.default_rng(3)
    rows = []
    for day in pd.bdate_range("2025-01-01", periods=60):
        y = int(rng.random() < 0.5)
        p = float(np.clip(0.5 + rng.normal(0, 0.25), 0.01, 0.99))     # one call per day, shared by tickers
        for symbol in ("A", "B", "C", "D", "E", "F"):
            rows.append({"as_of": day, "symbol": symbol, "outcome_up": y, "p_up": p, "baseline_p_up": 0.5})
    frame = pd.DataFrame(rows)
    lo, hi = date_block_brier_delta_ci(frame, block_dates=1, iterations=2000, seed=1)
    delta = ((frame["baseline_p_up"] - frame["outcome_up"]) ** 2 - (frame["p_up"] - frame["outcome_up"]) ** 2).to_numpy()
    naive = [delta[rng.integers(0, len(delta), len(delta))].mean() for _ in range(2000)]
    n_lo, n_hi = np.quantile(naive, [0.025, 0.975])
    assert (hi - lo) > 1.8 * (n_hi - n_lo)               # ~sqrt(6) wider: six tickers, one day
