"""The shared interval and scoring helpers every forecaster and backtest uses."""
import numpy as np
import pytest

from market_lab.forecasting import evaluation as ev


def test_every_observation_is_drawn_equally_often():
    """The four old copies gave the endpoints ~0.22x weight at n=40, block=5."""
    idx = ev.circular_block_indices(40, 5, np.random.default_rng(0), replicates=20_000)
    counts = np.bincount(idx.ravel(), minlength=40)
    share = counts / counts.mean()
    assert idx.shape == (20_000, 40) and share.min() > 0.97 and share.max() < 1.03


def test_one_resample_has_the_right_length_and_wraps():
    idx = ev.circular_block_indices(7, 3, np.random.default_rng(1))
    assert idx.shape == (7,) and idx.min() >= 0 and idx.max() <= 6


@pytest.mark.parametrize("n,block,eligible", [(29, 5, False), (30, 5, True), (30, 7, False), (35, 7, True)])
def test_eligibility_needs_thirty_pairs_and_five_blocks(n, block, eligible):
    assert (ev.block_indices(n, block, seed=1) is not None) is eligible


def test_paired_interval_brackets_the_mean_and_is_none_without_resamples():
    delta = np.random.default_rng(2).normal(0.5, 1.0, 200)
    lo, hi = ev.paired_interval(delta, ev.block_indices(200, 5, seed=3))
    assert lo < delta.mean() < hi
    assert ev.paired_interval(delta, None) is None
    assert ev.paired_interval(np.full(100, 0.3), ev.block_indices(100, 5, seed=4)) == pytest.approx([0.3, 0.3])


def test_scores():
    assert ev.brier([0.9, 0.1], [1, 0]) == pytest.approx(0.01)
    assert ev.log_loss([0.5, 0.5], [1, 0]) == pytest.approx(np.log(2))
    assert np.isfinite(ev.log_loss([0.0, 1.0], [1, 0]))          # clipped, never infinite
