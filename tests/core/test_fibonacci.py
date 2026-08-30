import math

import pytest

from market_lab.core.fibonacci import (
    band_fit,
    nearest_ratio,
    projection,
    projection_ratio,
    retracement,
)


def test_retracement_on_a_rising_leg():
    # 100 -> 200, pulled back to 150 = half the move given back.
    assert retracement(100.0, 200.0, 150.0) == pytest.approx(0.5)
    assert retracement(100.0, 200.0, 138.2) == pytest.approx(0.618, abs=1e-4)


def test_retracement_is_direction_agnostic():
    """The whole point of measuring along the leg: a selloff retraced 61.8%
    reads the same as a rally retraced 61.8%, so callers need no branching.
    """
    rising = retracement(100.0, 200.0, 138.2)
    falling = retracement(200.0, 100.0, 161.8)
    assert rising == pytest.approx(falling, abs=1e-4)


def test_retracement_past_the_origin_exceeds_one():
    # Elliott's first rule is exactly this test -- wave 2 may not exceed 1.0.
    assert retracement(100.0, 200.0, 90.0) > 1.0
    assert retracement(200.0, 100.0, 210.0) > 1.0


def test_retracement_of_a_flat_leg_is_nan():
    # Two swings at the same price have no move to take a fraction of.
    assert math.isnan(retracement(100.0, 100.0, 100.0))


def test_projection_extends_in_the_legs_own_direction():
    # Wave 1 of 100, wave 2 ending at 150, wave 3 projected at 1.618.
    assert projection(100.0, 200.0, 150.0, 1.618) == pytest.approx(311.8)
    # The same call on a falling leg projects downward.
    assert projection(200.0, 100.0, 150.0, 1.618) == pytest.approx(-11.8)


def test_projection_ratio_inverts_projection():
    target = projection(100.0, 200.0, 150.0, 1.618)
    assert projection_ratio(100.0, 200.0, 150.0, target) == pytest.approx(1.618)


def test_projection_ratio_is_direction_agnostic():
    rising = projection_ratio(100.0, 200.0, 150.0, 311.8)
    falling = projection_ratio(200.0, 100.0, 150.0, -11.8)
    assert rising == pytest.approx(falling, abs=1e-4)


def test_nearest_ratio_snaps_to_the_closest_level():
    ratio, distance = nearest_ratio(0.61)
    assert ratio == 0.618
    assert distance == pytest.approx(0.008)


def test_nearest_ratio_reports_no_fit_for_nan():
    # A degenerate leg must propagate as "no fit" rather than silently
    # snapping to whichever level happens to be closest to NaN.
    ratio, distance = nearest_ratio(float("nan"))
    assert math.isnan(ratio)
    assert distance == math.inf


def test_band_fit_is_full_inside_the_band_and_tapers_outside():
    assert band_fit(0.55, 0.5, 0.618, tolerance=0.2) == 1.0
    assert band_fit(0.5, 0.5, 0.618, tolerance=0.2) == 1.0     # inclusive
    assert band_fit(0.618, 0.5, 0.618, tolerance=0.2) == 1.0   # inclusive
    # Halfway through the tolerance either side scores a half mark.
    assert band_fit(0.4, 0.5, 0.618, tolerance=0.2) == pytest.approx(0.5)
    assert band_fit(0.718, 0.5, 0.618, tolerance=0.2) == pytest.approx(0.5)


def test_band_fit_is_zero_far_outside_and_for_nan():
    assert band_fit(0.1, 0.5, 0.618, tolerance=0.2) == 0.0
    assert band_fit(float("nan"), 0.5, 0.618, tolerance=0.2) == 0.0
