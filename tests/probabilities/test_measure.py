import pandas as pd
import pytest

from market_lab.core.indicators import atr as compute_atr
from market_lab.horizons import resolve
from market_lab.probabilities.measure import (
    MIN_MEANINGFUL_SAMPLE,
    measure_setup,
    pending_levels,
    wilson_lower_bound,
)
from market_lab.strategies.trade_level import TradeLevel
from tests.synth import make_bars, make_intraday_bars

SWING = resolve("swing", "US")
INTRADAY = resolve("intraday", "US")


def _detector(levels):
    """A stub detector returning fixed levels, so a measurement can be checked
    against a known answer rather than against whatever a real detector found."""
    return lambda df, atr, **kwargs: list(levels)


# ---------------------------------------------------------------------------
# wilson_lower_bound
# ---------------------------------------------------------------------------


def test_wilson_bound_punishes_a_thin_sample():
    """The reason the matrix ranks on this: 1/1 is 100% and 40/60 is 67%, and
    only one of them is worth acting on."""
    assert wilson_lower_bound(1, 1) < wilson_lower_bound(40, 60)


def test_wilson_bound_sits_below_the_raw_rate_and_tightens_with_evidence():
    assert wilson_lower_bound(6, 10) < 0.6
    assert wilson_lower_bound(60, 100) > wilson_lower_bound(6, 10)


def test_wilson_bound_is_undefined_without_trials():
    assert wilson_lower_bound(0, 0) is None


# ---------------------------------------------------------------------------
# measure_setup
# ---------------------------------------------------------------------------


def test_measures_a_known_win_and_a_known_loss():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.1, 99.9, 100.0),  # both levels fill here
        (100.0, 102.0, 99.9, 101.5),  # target (+1 ATR) for the long
        (100.0, 100.1, 97.0, 98.0),   # stop (-1 ATR) for the short's target side
    ] + [(100.0, 100.1, 99.9, 100.0)] * 6)
    atr = pd.Series(1.0, index=df.index)
    levels = [
        TradeLevel(timestamp=df.index[0], price=100.0, direction="long", setup_kind="s"),
        TradeLevel(timestamp=df.index[0], price=100.0, direction="short", setup_kind="s"),
    ]

    measurement, trades, _ = measure_setup(df, atr, "s", _detector(levels), SWING)

    assert measurement.levels == 2
    assert measurement.entered == 2
    assert measurement.wins + measurement.losses == 2
    assert measurement.win_rate == 0.5
    assert measurement.win_rate_lb < measurement.win_rate
    assert measurement.avg_r == pytest.approx(sum(t.r_multiple for t in trades) / 2)


def test_a_thin_sample_is_flagged_in_the_note():
    df = make_bars([(100.0, 100.2, 99.8, 100.0)] * 12)
    atr = pd.Series(1.0, index=df.index)
    levels = [TradeLevel(timestamp=df.index[0], price=100.0, direction="long", setup_kind="s")]

    measurement, _, _ = measure_setup(df, atr, "s", _detector(levels), SWING)

    assert 0 < measurement.entered < MIN_MEANINGFUL_SAMPLE
    assert "too few to read as a rate" in measurement.note


def test_a_detector_that_raises_becomes_a_note_not_a_crash():
    df = make_bars([(100.0, 101.0, 99.0, 100.0)] * 30)

    def broken(df, atr, **kwargs):
        raise RuntimeError("boom")

    measurement, trades, levels = measure_setup(df, compute_atr(df), "s", broken, SWING)

    assert measurement.levels == 0
    assert "detector failed: boom" in measurement.note
    assert trades == [] and levels == []


def test_a_filter_narrows_the_measurement_and_is_labelled():
    df = make_bars([(100.0, 100.2, 99.8, 100.0)] * 20)
    atr = pd.Series(1.0, index=df.index)
    levels = [
        TradeLevel(timestamp=df.index[0], price=100.0, direction="long", setup_kind="s"),
        TradeLevel(timestamp=df.index[0], price=100.0, direction="short", setup_kind="s"),
    ]

    filtered, _, kept = measure_setup(
        df, atr, "s", _detector(levels), SWING,
        variant="longs_only",
        level_filter=lambda frame, lv: [x for x in lv if x.direction == "long"],
    )

    assert filtered.variant == "longs_only"
    assert filtered.levels == 1
    assert [lv.direction for lv in kept] == ["long"]


def test_the_horizon_supplies_the_hold_rules():
    """An intraday measurement must not hold a trade into the next session."""
    quiet = [(100.0, 100.2, 99.8, 100.0)] * 4
    df = make_intraday_bars([quiet, quiet])
    atr = pd.Series(1.0, index=df.index)
    levels = [TradeLevel(timestamp=df.index[0], price=100.0, direction="long", setup_kind="s")]

    intraday, trades, _ = measure_setup(df, atr, "s", _detector(levels), INTRADAY)
    swing, _, _ = measure_setup(df, atr, "s", _detector(levels), SWING)

    assert intraday.session_closes == 1
    assert trades[0].exit_date.date() == trades[0].entry_date.date()
    assert swing.session_closes == 0


def test_the_exit_parameters_measured_under_are_recorded():
    """Quote a different stop and the rate no longer describes it, so the rate
    has to travel with the rules it was measured under."""
    df = make_bars([(100.0, 100.2, 99.8, 100.0)] * 20)
    atr = pd.Series(1.0, index=df.index)
    levels = [TradeLevel(timestamp=df.index[0], price=100.0, direction="long", setup_kind="s")]

    measurement, _, _ = measure_setup(
        df, atr, "s", _detector(levels), SWING,
        exit_rule="breakeven", stop_atr_mult=0.5, target_atr_mult=2.0,
    )

    assert (measurement.exit_rule, measurement.stop_atr_mult, measurement.target_atr_mult) == ("breakeven", 0.5, 2.0)


def test_an_empty_frame_measures_to_nothing():
    measurement, trades, levels = measure_setup(
        make_bars([]), pd.Series(dtype=float), "s", _detector([]), SWING
    )

    assert (measurement.levels, measurement.entered, measurement.note) == (0, 0, "no data")
    assert trades == [] and levels == []


# ---------------------------------------------------------------------------
# pending_levels
# ---------------------------------------------------------------------------


def test_pending_levels_are_the_recent_ones_price_never_reached():
    df = make_bars([(100.0, 100.2, 99.8, 100.0)] * 10)
    atr = pd.Series(1.0, index=df.index)
    levels = [
        TradeLevel(timestamp=df.index[-2], price=120.0, direction="short", setup_kind="s"),  # far above
        TradeLevel(timestamp=df.index[-2], price=101.0, direction="short", setup_kind="s"),  # closer
    ]

    _, trades, _ = measure_setup(df, atr, "s", _detector(levels), SWING)
    live = pending_levels(df, atr, trades, SWING)

    assert [lv.entry for lv in live] == [101.0, 120.0]  # nearest to triggering first
    assert live[0].stop is not None and live[0].target is not None
    assert live[0].distance_pct == pytest.approx(1.0, abs=0.05)


def test_a_level_that_filled_is_not_pending():
    df = make_bars([(100.0, 100.2, 99.8, 100.0)] * 10)
    atr = pd.Series(1.0, index=df.index)
    levels = [TradeLevel(timestamp=df.index[-3], price=100.0, direction="long", setup_kind="s")]

    _, trades, _ = measure_setup(df, atr, "s", _detector(levels), SWING)

    assert pending_levels(df, atr, trades, SWING) == []
