from market_lab.core.volume_profile import compute_volume_profile

from tests.synth import make_profile_window
from market_lab.scanning.profile_shapes import classify_profile_shape


def _profile(bin_volumes, low=100.0, high=110.0):
    df = make_profile_window(bin_volumes, low, high)
    profile = compute_volume_profile(df, num_bins=len(bin_volumes), value_area_pct=0.70)
    assert profile is not None
    return profile


def test_d_profile_balanced_bell_centered():
    # symmetric bell across the full range, POC in the middle
    profile = _profile([10, 30, 80, 150, 200, 200, 150, 80, 30, 10])
    result = classify_profile_shape(profile)
    assert result.shape == "D"
    assert 0.35 <= result.poc_position <= 0.65
    assert abs(result.upper_volume_frac - result.lower_volume_frac) < 0.1


def test_p_profile_thick_top_thin_tail_below():
    # bulk of volume in the upper half (bins 5-9), a thin tail near the bottom (bins 0-2)
    profile = _profile([10, 10, 10, 0, 0, 150, 200, 200, 300, 200])
    result = classify_profile_shape(profile)
    assert result.shape == "P"
    assert result.poc_position > 0.65
    assert result.lower_volume_frac < 0.4


def test_b_profile_thick_bottom_thin_tail_above():
    # mirror of the P fixture: bulk of volume in the lower half, thin tail near the top
    profile = _profile([200, 300, 200, 200, 150, 0, 0, 0, 10, 10])
    result = classify_profile_shape(profile)
    assert result.shape == "b"
    assert result.poc_position < 0.35
    assert result.upper_volume_frac < 0.4


def test_thin_profile_flat_distribution():
    # volume spread ~evenly across every bin -- no bin dominates, so capturing
    # 70% of volume requires spanning most of the range
    profile = _profile([100] * 10)
    result = classify_profile_shape(profile)
    assert result.shape == "thin"
    assert result.value_area_width_frac > 0.65


def test_unclassified_when_poc_centered_but_volume_heavily_skewed():
    # POC sits in the middle (bin 4-5), but almost all volume is still in
    # the upper half -- contradicts D's "balanced" requirement while not
    # being extreme enough (POC not far enough toward an edge) for P/b
    profile = _profile([0, 0, 0, 0, 300, 250, 250, 200, 150, 100])
    result = classify_profile_shape(profile)
    assert result.shape == "unclassified"
