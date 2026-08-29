import pandas as pd
import pytest

from market_lab.core.smc_luxalgo import (
    LegPivot,
    SmcStructureEvent,
    compute_premium_discount_zones,
    compute_prior_period_high_low,
    compute_strong_weak_high_low,
    detect_structure_events,
    find_equal_highs_lows,
    find_fair_value_gaps,
    find_leg_pivots,
    find_order_blocks,
)
from tests.synth import make_bars


def test_find_leg_pivots_matches_hand_derived_sequence():
    # size=2: leg flips are one-sided/delayed (see module docstring), hand
    # traced bar-by-bar against the exact Pine formula.
    df = make_bars([
        (0, 10, 9, 0),   # 0
        (0, 12, 11, 0),  # 1
        (0, 15, 14, 0),  # 2
        (0, 13, 12, 0),  # 3
        (0, 11, 10, 0),  # 4
        (0, 9, 8, 0),    # 5
        (0, 11, 10, 0),  # 6
        (0, 14, 13, 0),  # 7
    ])

    pivots = find_leg_pivots(df, size=2)

    assert [(p.type, p.level_date, p.price, p.date) for p in pivots] == [
        ("L", df.index[0], 9.0, df.index[2]),
        ("H", df.index[2], 15.0, df.index[4]),
        ("L", df.index[5], 8.0, df.index[7]),
    ]


def test_too_few_bars_returns_no_pivots():
    df = make_bars([(0, 10, 9, 0)] * 2)

    assert find_leg_pivots(df, size=5) == []


def test_structure_events_first_break_in_either_direction_is_always_bos():
    df = make_bars([(100, 101, 99, 100)] * 6)
    pivots = [
        LegPivot(date=df.index[1], level_date=df.index[0], price=110.0, type="H"),
        LegPivot(date=df.index[3], level_date=df.index[2], price=90.0, type="L"),
    ]
    # bar 4 closes above 110 (bullish break) -- the very first break, always BOS
    df.loc[df.index[4], "close"] = 112.0

    events = detect_structure_events(df, pivots)

    assert [(e.label, e.direction, e.price) for e in events] == [
        ("BOS", "bullish", 110.0),
    ]


def test_a_break_against_the_current_trend_is_choch_then_the_next_same_direction_break_is_bos():
    df = make_bars([(100, 101, 99, 100)] * 7)
    pivots = [
        LegPivot(date=df.index[1], level_date=df.index[0], price=110.0, type="H"),
        LegPivot(date=df.index[2], level_date=df.index[1], price=90.0, type="L"),
        # confirmed *after* the bar-4 CHoCH so it can't interfere with that break
        LegPivot(date=df.index[5], level_date=df.index[4], price=80.0, type="L"),
    ]
    df.loc[df.index[3], "close"] = 112.0  # bullish BOS (first break, no trend yet)
    df.loc[df.index[4], "close"] = 85.0   # breaks the 90 low while trend is bullish -> CHoCH
    df.loc[df.index[6], "close"] = 75.0   # breaks the 80 low while trend is now bearish -> BOS (continuation)

    events = detect_structure_events(df, pivots)

    assert [(e.label, e.direction) for e in events] == [
        ("BOS", "bullish"),
        ("CHoCH", "bearish"),
        ("BOS", "bearish"),
    ]


def test_bullish_order_block_anchors_to_the_lowest_low_between_pivot_and_breakout_exclusive():
    df = make_bars([
        (100, 101, 99, 100),   # 0: pivot bar (level_date)
        (100, 102, 95, 100),   # 1: lowest low in the window -> anchor
        (100, 103, 97, 100),   # 2
        (100, 110, 100, 108),  # 3: breakout bar -- excluded from the scan window
        (108, 109, 107, 108),  # 4
    ])
    events = [SmcStructureEvent(date=df.index[3], level_date=df.index[0], price=103.0, label="BOS", direction="bullish")]

    [block] = find_order_blocks(df, events)

    assert block.start_date == df.index[1]
    assert block.top == 102.0
    assert block.bottom == 95.0
    assert block.bias == "bullish"
    assert block.end_date == df.index[-1]


def test_bearish_order_block_anchors_to_the_highest_high_between_pivot_and_breakout_exclusive():
    df = make_bars([
        (100, 101, 99, 100),   # 0: pivot bar
        (100, 108, 98, 100),   # 1: highest high in the window -> anchor
        (100, 103, 97, 100),   # 2
        (90, 91, 85, 88),      # 3: breakout bar -- excluded
    ])
    events = [SmcStructureEvent(date=df.index[3], level_date=df.index[0], price=97.0, label="BOS", direction="bearish")]

    [block] = find_order_blocks(df, events)

    assert block.start_date == df.index[1]
    assert block.top == 108.0
    assert block.bottom == 98.0
    assert block.bias == "bearish"


def test_bullish_order_block_is_dropped_once_mitigated():
    df = make_bars([
        (100, 101, 99, 100),   # 0: pivot bar
        (100, 102, 95, 100),   # 1: anchor, bottom=95
        (100, 103, 97, 100),   # 2
        (100, 110, 100, 108),  # 3: breakout bar
        (108, 109, 90, 91),    # 4: low=90 trades back below the block's bottom (95) -> mitigated
    ])
    events = [SmcStructureEvent(date=df.index[3], level_date=df.index[0], price=103.0, label="BOS", direction="bullish")]

    assert find_order_blocks(df, events) == []


def test_only_the_most_recent_max_blocks_are_returned():
    df = make_bars([(100 + i, 101 + i, 99 + i, 100 + i) for i in range(12)])
    events = [
        SmcStructureEvent(date=df.index[i], level_date=df.index[max(0, i - 2)], price=100.0, label="BOS", direction="bullish")
        for i in range(3, 12, 2)
    ]

    blocks = find_order_blocks(df, events, max_blocks=2)

    assert len(blocks) == 2


def _equal_highs_lows_fixture():
    # two lows at exactly 79.0, and two highs 0.5 apart (111.0 vs 110.5)
    closes = [100, 96, 92, 88, 84, 80, 90, 100, 110, 107, 104, 101, 90, 80, 95, 105, 109.5, 106, 103, 100]
    return make_bars([(c, c + 1, c - 1, c) for c in closes])


def test_finds_equal_highs_and_equal_lows_within_threshold():
    df = _equal_highs_lows_fixture()

    results = find_equal_highs_lows(df, size=2, threshold=0.15, atr_length=3)

    assert {(r.type, r.first_price, r.second_price) for r in results} == {
        ("EQL", 79.0, 79.0),
        ("EQH", 111.0, 110.5),
    }


def test_a_tight_threshold_excludes_the_near_but_not_exact_equal_high():
    df = _equal_highs_lows_fixture()

    # the two lows are an exact match (diff=0, survives any positive threshold);
    # the two highs are 0.5 apart and get excluded by a tight enough threshold.
    results = find_equal_highs_lows(df, size=2, threshold=0.001, atr_length=3)

    assert {r.type for r in results} == {"EQL"}


def test_bullish_fvg_requires_the_middle_candle_to_close_past_the_gap_and_gets_mitigated():
    df = make_bars([
        (100, 100, 98, 100),   # 0: last2 -- high=100
        (100, 109, 99, 108),   # 1: middle ("last") -- closes at 108, past last2's high (100)
        (100, 110, 103, 105),  # 2: current -- low=103 > last2 high (100) -> bullish FVG [100, 103]
        (105, 106, 95, 96),    # 3: low=95 dips back below 100 -> mitigated here
    ])

    [gap] = find_fair_value_gaps(df, auto_threshold=False)

    assert gap.bias == "bullish"
    assert gap.start_date == df.index[1]
    assert gap.top == 103.0
    assert gap.bottom == 100.0
    assert gap.filled is True
    assert gap.end_date == df.index[3]


def test_no_fvg_when_the_middle_candle_does_not_close_past_the_gap():
    df = make_bars([
        (100, 100, 98, 100),   # 0: last2 high=100
        (100, 101, 99, 99),    # 1: middle closes at 99 -- does NOT clear last2's high (100)
        (100, 110, 103, 105),  # 2: current low=103 > 100, but middle's close fails the filter
    ])

    assert find_fair_value_gaps(df, auto_threshold=False) == []


def test_auto_threshold_filters_out_a_gap_from_an_unremarkable_middle_candle():
    df = make_bars([
        (100, 100, 98, 100),     # 0
        (100, 100.05, 99, 100.02),  # 1: tiny move -- fails a real auto threshold
        (100, 110, 100.5, 105),  # 2: low=100.5 > last2 high (100) -> would qualify with threshold=0
    ])

    assert find_fair_value_gaps(df, auto_threshold=True) == []
    assert find_fair_value_gaps(df, auto_threshold=False) != []


def test_prior_period_high_low_daily():
    df = make_bars([
        (100, 105, 95, 100),   # day 1
        (100, 110, 90, 100),   # day 2 (the "prior" day once day 3 is current)
        (100, 103, 98, 100),   # day 3 (current, partial)
    ], start="2026-01-05", freq="D")

    result = compute_prior_period_high_low(df, "D")

    assert result.high == 110.0
    assert result.low == 90.0
    assert result.period_start == df.index[1]
    assert result.period_end == df.index[1]


def test_prior_period_high_low_monthly():
    jan = make_bars([(100, 120, 90, 100), (100, 115, 95, 100)], start="2026-01-15", freq="D")
    feb = make_bars([(100, 105, 98, 100)], start="2026-02-03", freq="D")
    df = pd.concat([jan, feb])

    result = compute_prior_period_high_low(df, "M")

    assert result.high == 120.0
    assert result.low == 90.0


def test_prior_period_high_low_none_when_only_one_period_present():
    # all 3 bars fall on the same calendar day -- no "prior" day exists yet
    df = make_bars([(100, 101, 99, 100)] * 3, start="2026-01-05 10:00", freq="h")

    assert compute_prior_period_high_low(df, "D") is None


def _strong_weak_fixture():
    df = make_bars([
        (100, 105, 95, 100),   # 0
        (100, 108, 100, 100),  # 1
        (100, 102, 92, 100),   # 2
        (100, 105, 95, 100),   # 3
        (100, 115, 93, 100),   # 4: high=115 extends the trailing top live, past the pivot's own 110
    ])
    pivots = [
        LegPivot(date=df.index[1], level_date=df.index[0], price=110.0, type="H"),
        LegPivot(date=df.index[2], level_date=df.index[1], price=90.0, type="L"),
    ]
    return df, pivots


def test_strong_weak_high_low_extends_live_and_labels_by_final_trend_bias_bullish():
    df, pivots = _strong_weak_fixture()
    events = [SmcStructureEvent(date=df.index[3], level_date=df.index[0], price=110.0, label="BOS", direction="bullish")]

    top, bottom = compute_strong_weak_high_low(df, pivots, events)

    assert top.price == 115.0  # extended by bar 4's high, beyond the pivot's own 110
    assert top.date == df.index[0]
    assert top.label == "Weak High"  # bullish trend -> a new high is unremarkable

    assert bottom.price == 90.0
    assert bottom.date == df.index[1]
    assert bottom.label == "Strong Low"  # bullish trend -> the low is resisting it


def test_strong_weak_high_low_labels_flip_when_the_final_trend_is_bearish():
    df, pivots = _strong_weak_fixture()
    events = [SmcStructureEvent(date=df.index[3], level_date=df.index[1], price=90.0, label="BOS", direction="bearish")]

    top, bottom = compute_strong_weak_high_low(df, pivots, events)

    assert top.label == "Strong High"
    assert bottom.label == "Weak Low"


def test_strong_weak_high_low_is_none_before_any_pivot_confirms():
    df, _ = _strong_weak_fixture()

    top, bottom = compute_strong_weak_high_low(df, [], [])

    assert top is None
    assert bottom is None


def test_premium_discount_zones_are_thin_bands_not_a_50_50_split():
    df, pivots = _strong_weak_fixture()  # trailing top=115.0 (extended), bottom=90.0

    zones = compute_premium_discount_zones(df, pivots)
    premium, equilibrium, discount = zones

    top, bottom = 115.0, 90.0
    span = top - bottom
    assert premium.top == top
    assert premium.bottom == pytest.approx(0.95 * top + 0.05 * bottom)
    assert (premium.top - premium.bottom) == pytest.approx(0.05 * span)  # only the top 5% of the range

    assert discount.bottom == bottom
    assert discount.top == pytest.approx(0.95 * bottom + 0.05 * top)
    assert (discount.top - discount.bottom) == pytest.approx(0.05 * span)

    assert equilibrium.label_price == pytest.approx((top + bottom) / 2)
    assert (equilibrium.top - equilibrium.bottom) == pytest.approx(0.05 * span)  # +-2.5% band

    # unshaded gap between equilibrium and premium/discount on both sides
    assert equilibrium.top < premium.bottom
    assert discount.top < equilibrium.bottom

    # left edge shared by all three -- whichever pivot (H or L) confirmed most recently
    assert premium.start_date == equilibrium.start_date == discount.start_date == max(pivots[0].level_date, pivots[1].level_date)


def test_premium_discount_zones_is_none_before_both_a_high_and_low_pivot_confirm():
    df, pivots = _strong_weak_fixture()

    assert compute_premium_discount_zones(df, [pivots[0]]) is None  # only a high pivot so far
    assert compute_premium_discount_zones(df, []) is None
