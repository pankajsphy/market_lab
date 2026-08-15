import pytest
from market_lab.core.volume_profile import compute_volume_profile

from tests.synth import make_profile_window
from market_lab.scanning import risk


def _profile(bin_volumes, low=100.0, high=110.0):
    df = make_profile_window(bin_volumes, low, high)
    return compute_volume_profile(df, num_bins=len(bin_volumes), value_area_pct=0.70)


# ---------------------------------------------------------------------------
# Fixed (ATR-based) SL/PT
# ---------------------------------------------------------------------------


def test_fixed_distance_scales_atr():
    assert risk.fixed_distance(atr_value=10.0, atr_fraction=0.15) == pytest.approx(1.5)


# ---------------------------------------------------------------------------
# Volume-based SL/PT
# ---------------------------------------------------------------------------


def test_volume_based_long_sl_and_pt():
    # entry sits at the big peak (bin 2); a thin bin right behind it (bin 1)
    # gives the SL room, and a secondary heavier zone ahead (bin 7) caps the PT
    profile = _profile([20, 20, 900, 20, 20, 20, 20, 300, 300, 20])

    sl = risk.volume_based_stop(profile, entry_price=102.5, direction="long", buffer_frac_of_bin=0.1)
    pt = risk.volume_based_target(profile, entry_price=102.5, direction="long", buffer_frac_of_bin=0.1)

    assert sl == pytest.approx(100.9)  # just past bin 1's low edge (101.0) - buffer
    assert pt == pytest.approx(106.9)  # just before bin 7's low edge (107.0) - buffer


def test_volume_based_short_sl_and_pt():
    # mirror layout: entry at the peak (bin 7), a thin bin right behind it
    # (bin 8) for the SL, a secondary heavier zone ahead (bin 1/2) for the PT
    profile = _profile([20, 300, 300, 20, 20, 20, 20, 900, 20, 20])

    sl = risk.volume_based_stop(profile, entry_price=107.5, direction="short", buffer_frac_of_bin=0.1)
    pt = risk.volume_based_target(profile, entry_price=107.5, direction="short", buffer_frac_of_bin=0.1)

    assert sl == pytest.approx(109.1)  # just past bin 8's high edge (109.0) + buffer
    assert pt == pytest.approx(103.1)  # just before bin 2's high edge (103.0) + buffer


def test_volume_based_stop_falls_back_to_profile_edge_when_no_gap():
    # every bin is equally heavy -- no gap anywhere behind the entry
    profile = _profile([100] * 10)

    sl = risk.volume_based_stop(profile, entry_price=105.5, direction="long", buffer_frac_of_bin=0.1)

    assert sl == pytest.approx(100.0 - 0.1)


# ---------------------------------------------------------------------------
# Catastrophic SL / RRR / position sizing / drawdown-based risk
# ---------------------------------------------------------------------------


def test_catastrophic_stop_extends_the_normal_sl_by_the_multiplier():
    # long trade: normal SL is 10 below entry -> catastrophic SL is 15 below
    assert risk.catastrophic_stop(entry_price=100.0, normal_stop_price=90.0, multiplier=1.5) == pytest.approx(85.0)
    # short trade: normal SL is 10 above entry -> catastrophic SL is 15 above
    assert risk.catastrophic_stop(entry_price=100.0, normal_stop_price=110.0, multiplier=1.5) == pytest.approx(115.0)


def test_risk_reward_ratio():
    assert risk.risk_reward_ratio(entry_price=100.0, stop_price=98.0, target_price=104.0) == pytest.approx(2.0)


def test_position_size_risks_exactly_the_requested_fraction():
    size = risk.position_size(account_balance=10_000.0, risk_pct=0.02, entry_price=100.0, stop_price=98.0)
    assert size == pytest.approx(100.0)  # $200 risk / $2 stop distance = 100 units
    assert size * 2.0 == pytest.approx(10_000.0 * 0.02)


def test_risk_pct_from_drawdown_tolerance_matches_the_books_worked_example():
    # the book's own example: 6 losses, x1.2 safety factor -> 7.2, 25% tolerance -> ~3.58%
    pct = risk.risk_pct_from_drawdown_tolerance(max_consecutive_losses=6, max_drawdown_tolerance_pct=25.0)
    assert pct == pytest.approx(25.0 / 7.2, rel=1e-6)
