import pandas as pd

from tests.synth import make_bars
from market_lab.strategies.vp_playbook.setups import rejection, reversal, trend, volume_accumulation
from market_lab.strategies.vp_playbook.setups.base import TradeLevel

# ---------------------------------------------------------------------------
# Setup #1: Volume Accumulation
# ---------------------------------------------------------------------------


def _flat_atr(df, value=1.0):
    return pd.Series(value, index=df.index)


def test_volume_accumulation_levels_at_the_rotations_poc():
    df = make_bars([
        (100.2, 100.5, 100.0, 100.3, 100),
        (100.3, 100.6, 100.1, 100.4, 100),
        (100.4, 100.7, 100.2, 100.5, 5000),  # dominant volume -> POC should land here
        (100.5, 100.8, 100.3, 100.6, 100),
        (100.6, 101.0, 100.4, 100.7, 100),  # rotation: 100.0-101.0
        (100.7, 102.6, 100.6, 102.5, 100),  # breakout
    ])
    atr = _flat_atr(df)

    [level] = volume_accumulation.detect(
        df, atr, min_bars=5, max_range_atr_mult=1.5, breakout_atr_mult=1.0, num_bins=10
    )

    assert level.setup_kind == "volume_accumulation"
    assert level.direction == "long"
    assert level.timestamp == df.index[5]
    assert level.window_start == df.index[0]
    assert level.window_end == df.index[4]
    # POC should sit near bar #2's typical price (100.2+100.7+100.5)/3 = 100.467,
    # the bar carrying almost all the rotation's volume
    assert 100.4 <= level.price <= 100.6
    assert level.metadata["poc_volume"] >= 5000


def test_volume_accumulation_empty_when_no_rotation_breaks_out():
    df = make_bars([
        (100.2, 100.5, 100.0, 100.3),
        (100.3, 100.6, 100.1, 100.4),
        (100.4, 100.7, 100.2, 100.5),
        (100.5, 100.8, 100.3, 100.6),
        (100.6, 101.0, 100.4, 100.7),
        (100.7, 100.9, 100.5, 100.6),  # no breakout
    ])
    atr = _flat_atr(df)

    assert volume_accumulation.detect(df, atr, min_bars=5) == []


# ---------------------------------------------------------------------------
# Setup #2: Trend
# ---------------------------------------------------------------------------

# Shared trend-establishing prefix (lookback=1, so each swing only needs one
# neighbor bar on each side): a swing low at idx1 (99.0), a swing high at
# idx3 (102.5), then idx5 closes above 102.5 -- a bullish BOS establishing
# bias "up" as of idx5. A tight 5-bar rotation (idx6-10, range 102.6-103.6)
# follows; the two tests below differ only in which way idx11 breaks out of it.
_TREND_PREFIX = [
    (101.0, 101.2, 100.8, 101.0, 100),
    (101.0, 101.1, 99.0, 99.2, 100),  # swing low
    (99.2, 100.0, 99.5, 99.8, 100),
    (99.8, 102.5, 99.7, 102.3, 100),  # swing high
    (102.3, 102.4, 101.5, 101.8, 100),
    (101.8, 103.0, 101.7, 102.8, 100),  # closes above 102.5 -> bullish BOS, bias "up"
    (102.8, 103.1, 102.6, 102.9, 100),
    (102.9, 103.2, 102.7, 103.0, 100),
    (103.0, 103.3, 102.8, 103.1, 5000),  # dominant volume within the rotation
    (103.1, 103.4, 102.9, 103.2, 100),
    (103.2, 103.6, 103.0, 103.3, 100),  # rotation: 102.6-103.6
]


def test_trend_setup_keeps_breakout_that_continues_the_bias():
    df = make_bars([*_TREND_PREFIX, (103.3, 104.8, 103.2, 104.7, 100)])  # continuation: long
    atr = _flat_atr(df)

    [level] = trend.detect(df, atr, swing_lookback=1, min_bars=5, num_bins=10)

    assert level.setup_kind == "trend"
    assert level.direction == "long"
    assert level.metadata["trend_bias"] == "up"
    assert level.timestamp == df.index[11]
    assert level.window_start == df.index[6]
    assert level.window_end == df.index[10]
    assert level.metadata["poc_volume"] >= 5000


def test_trend_setup_drops_breakout_that_contradicts_the_bias():
    df = make_bars([*_TREND_PREFIX, (103.2, 103.3, 101.4, 101.5, 100)])  # against the bias: short
    atr = _flat_atr(df)

    assert trend.detect(df, atr, swing_lookback=1, min_bars=5) == []


# ---------------------------------------------------------------------------
# Setup #3: Rejection
# ---------------------------------------------------------------------------


def test_rejection_levels_a_strong_swing_at_its_windows_poc():
    df = make_bars([
        (101.0, 101.2, 100.8, 101.0, 100),
        (100.0, 100.5, 97.0, 100.4, 5000),  # pivot: swing low, big lower wick, dominant volume
        (100.4, 101.0, 99.8, 99.5, 100),  # close 99.5 -> moved 2.5 >= 1*ATR(2.0): confirms "strong"
        (99.5, 102.0, 99.4, 101.8, 100),
        (101.8, 103.0, 101.5, 102.9, 100),
    ])
    atr = pd.Series(2.0, index=df.index)

    [level] = rejection.detect(df, atr, swing_lookback=1, window_bars_before=2, num_bins=5)

    assert level.setup_kind == "rejection"
    assert level.direction == "long"
    assert level.window_start == df.index[0]
    assert level.window_end == df.index[2]  # pivot (idx1) + reversal_bars (1)
    assert level.timestamp == df.index[2]
    assert level.metadata["swing_price"] == 97.0
    assert level.metadata["poc_volume"] >= 5000


def test_rejection_skips_weak_swings():
    df = make_bars([
        (101.0, 101.2, 100.8, 101.0),
        (100.0, 100.5, 97.0, 100.4),  # pivot, big wick but...
        (100.4, 100.6, 97.8, 97.9),  # ...price never reverses away fast enough
        (97.9, 98.2, 97.5, 98.0),
        (98.0, 98.3, 97.6, 98.1),
        (98.1, 98.4, 97.7, 98.2),
        (98.2, 98.5, 97.8, 98.3),
        (98.3, 98.6, 97.9, 98.4),
    ])
    atr = pd.Series(2.0, index=df.index)

    assert rejection.detect(df, atr, swing_lookback=1) == []


# ---------------------------------------------------------------------------
# Reversal wrapper
# ---------------------------------------------------------------------------


def _make_level(timestamp, price=100.0, direction="long"):
    return TradeLevel(timestamp=timestamp, price=price, direction=direction, setup_kind="volume_accumulation")


def test_reversal_emitted_when_price_shoots_through_against_direction():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.1, 98.4, 98.5),  # closes 1.5 below the level -> fails
        (98.5, 98.7, 98.3, 98.6),
        (98.6, 98.9, 98.4, 98.7),
    ])
    atr = pd.Series(1.0, index=df.index)
    level = _make_level(df.index[0])

    [rev] = reversal.apply_reversals(df, [level], atr, fail_atr_mult=1.0, max_lookahead=3)

    assert rev.setup_kind == "reversal"
    assert rev.direction == "short"
    assert rev.price == 100.0
    assert rev.timestamp == df.index[1]
    assert rev.metadata["original_setup"] == "volume_accumulation"
    assert rev.metadata["original_direction"] == "long"
    assert rev.metadata["original_timestamp"] == df.index[0]


def test_no_reversal_when_the_level_works_first():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 101.6, 99.9, 101.5),  # closes 1.5 above -- the level worked, no reversal
        (101.5, 101.8, 101.3, 101.6),
        (101.6, 101.9, 101.4, 101.7),
    ])
    atr = pd.Series(1.0, index=df.index)
    level = _make_level(df.index[0])

    assert reversal.apply_reversals(df, [level], atr, fail_atr_mult=1.0, max_lookahead=3) == []


def test_no_reversal_when_still_undetermined_within_lookahead():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.3, 99.7, 100.2),  # move +0.2, below threshold
        (100.2, 100.4, 99.6, 99.8),  # move -0.2, below threshold
        (99.8, 100.0, 99.5, 99.9),  # move -0.1, below threshold
    ])
    atr = pd.Series(1.0, index=df.index)
    level = _make_level(df.index[0])

    assert reversal.apply_reversals(df, [level], atr, fail_atr_mult=1.0, max_lookahead=3) == []
