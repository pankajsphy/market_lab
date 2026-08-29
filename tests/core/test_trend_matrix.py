import pandas as pd

from market_lab.core.trend_matrix import compute_trend_matrix
from tests.synth import make_bars


def test_returns_an_empty_result_when_too_few_bars_for_a_single_pivot():
    df = make_bars([(100, 101, 99, 100)] * 3)  # ms_len=2 needs at least 5 bars

    result = compute_trend_matrix(df, ms_len=2)

    assert result.flips == []
    assert result.hit_targets == []
    assert result.active_target is None
    assert result.trailing_stop.isna().all()
    assert not result.direction.any()


def test_latest_pivot_high_wins_over_an_older_more_extreme_one_no_alternation():
    # Two pivot highs: an EARLIER, HIGHER one (122) and a LATER, LOWER one
    # (119). The scripted behavior always tracks the *latest* confirmed
    # pivot regardless of which is more extreme -- unlike
    # `structure.find_swings`, which would collapse these and keep the
    # more extreme (122). Crossing 119 (not 122) must trigger the flip.
    closes = [
        100, 108, 116, 121, 118, 115, 112,  # 0-6: rise to peak @3 (high=122), then decline (confirms @5)
        114, 116, 118, 116, 113, 110,        # 7-12: smaller peak @9 (high=119), then decline (confirms @11)
        112, 116, 120,                        # 13-15: rally crosses 119 (not 122) at bar 15
    ]
    df = make_bars([(c, c + 1, c - 1, c) for c in closes])

    result = compute_trend_matrix(df, ms_len=2)

    assert len(result.flips) == 1
    flip = result.flips[0]
    assert flip.direction == "bullish"
    assert flip.price == 119.0
    assert flip.date == df.index[15]


def _zigzag_bars():
    """Down (valley ~bar 5) -> up to a peak (~bar 11) -> pullback (confirms
    it) -> strong rally that breaks above the peak (bullish flip) and keeps
    making new highs (must not re-fire) -> pullback -> sharp decline that
    breaks below the most recently tracked pivot low (bearish flip)."""
    phase_a = [100, 96, 92, 88, 84, 80]       # 0-5: decline to a valley
    phase_b = [85, 90, 95, 100, 105, 110]     # 6-11: rise to a peak
    phase_c = [107, 104, 101]                  # 12-14: pullback, confirms the peak
    phase_d = [105, 112, 120, 130, 140, 150]  # 15-20: rally crosses the peak, new higher high
    phase_e = [147, 144, 141]                  # 21-23: pullback, confirms the new high
    phase_f = [130, 110, 90, 70, 50, 30]      # 24-29: decline, crosses below the tracked pivot low
    closes = phase_a + phase_b + phase_c + phase_d + phase_e + phase_f
    return make_bars([(c, c + 1, c - 1, c) for c in closes])


def test_flip_does_not_repeat_while_the_trend_simply_continues():
    df = _zigzag_bars()

    result = compute_trend_matrix(df, ms_len=2, atr_length=3)

    # Exactly one bullish and one bearish flip -- the several new higher
    # highs during the rally (phase d/e) must not print extra events.
    assert [f.direction for f in result.flips] == ["bullish", "bearish"]


def test_direction_series_reflects_the_two_flips_correctly():
    df = _zigzag_bars()

    result = compute_trend_matrix(df, ms_len=2, atr_length=3)
    bull_date, bear_date = (f.date for f in result.flips)

    before = result.direction[df.index < bull_date]
    during = result.direction[(df.index >= bull_date) & (df.index < bear_date)]
    after = result.direction[df.index >= bear_date]

    assert not before.any()
    assert during.all()
    assert not after.any()


def test_trailing_stop_only_ratchets_toward_price_and_is_nan_on_flip_bars():
    df = _zigzag_bars()

    result = compute_trend_matrix(df, ms_len=2, atr_length=3)
    bull_date, bear_date = (f.date for f in result.flips)

    assert pd.isna(result.trailing_stop.loc[bull_date])
    assert pd.isna(result.trailing_stop.loc[bear_date])

    during = result.direction[(df.index >= bull_date) & (df.index < bear_date)]
    stop_values = result.trailing_stop[during.index].dropna()
    assert list(stop_values) == sorted(stop_values)  # only ever ratchets up while bullish


def test_a_target_gets_hit_during_the_rally_with_a_self_consistent_percent():
    df = _zigzag_bars()

    result = compute_trend_matrix(df, ms_len=2, atr_length=3, atr_mult=1.0, target_step_mult=1.0)
    bull_flip = next(f for f in result.flips if f.direction == "bullish")

    assert result.hit_targets, "the ~40-point rally should clear at least one ATR-sized target"
    hit = result.hit_targets[0]
    assert hit.direction == "bullish"
    expected_percent = (hit.price - bull_flip.price) / bull_flip.price * 100
    assert hit.percent == expected_percent
