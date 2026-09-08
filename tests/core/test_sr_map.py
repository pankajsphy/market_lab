"""Tests for `core.sr_map` -- BigBeluga Market Concepts Lesson 14.

Swings are built by hand rather than run through `find_swings`, so the level
logic is tested independently of pivot detection -- the same isolation
`test_liquidity.py` and `test_waves.py` use.
"""

from __future__ import annotations

import pandas as pd
import pytest

from market_lab.core.sr_map import (
    SRLevel,
    build_sr_map,
    clear_run,
    find_sr_levels,
    next_obstacle,
)
from market_lab.core.structure import SwingPoint


def _bars(rows: list[tuple], *, start: str = "2026-01-01", freq: str = "D") -> pd.DataFrame:
    """Rows of (open, high, low, close[, volume])."""
    index = pd.date_range(start, periods=len(rows), freq=freq)
    return pd.DataFrame(
        [
            {"open": r[0], "high": r[1], "low": r[2], "close": r[3],
             "volume": r[4] if len(r) > 4 else 1000.0}
            for r in rows
        ],
        index=index,
    )


def _flat(n: int, level: float = 100.0, *, volume: float = 1000.0) -> list[tuple]:
    return [(level, level + 0.2, level - 0.2, level, volume)] * n


def _touch(level: float, *, volume: float = 1000.0) -> tuple:
    """A bar that wicks down into `level` and closes back above it."""
    return (level + 1.0, level + 1.2, level - 0.1, level + 0.9, volume)


def _away(level: float, distance: float, *, volume: float = 1000.0) -> tuple:
    base = level + distance
    return (base, base + 0.2, base - 0.2, base, volume)


def _swing(df: pd.DataFrame, i: int, kind: str, price: float) -> SwingPoint:
    return SwingPoint(date=df.index[i], type=kind, price=price, label=None)


# ------------------------------------------------------------- the gate

def test_a_level_touched_only_once_is_not_a_level():
    rows = _flat(6, 110.0) + [_touch(100.0)] + [_away(100.0, 10.0)] * 8
    df = _bars(rows)
    swings = [_swing(df, 6, "L", 100.0)]
    assert find_sr_levels(df, swings, min_tests=2) == []


def test_two_separate_visits_to_the_same_price_qualify_it():
    rows = (
        _flat(4, 110.0)
        + [_touch(100.0)]
        + [_away(100.0, 10.0)] * 6
        + [_touch(100.0)]
        + [_away(100.0, 10.0)] * 6
    )
    df = _bars(rows)
    swings = [_swing(df, 4, "L", 100.0), _swing(df, 11, "L", 100.0)]
    levels = find_sr_levels(df, swings, min_tests=2)
    assert len(levels) == 1
    assert levels[0].test_count >= 2


def test_consecutive_bars_in_one_visit_count_as_a_single_test():
    rows = _flat(3, 110.0) + [_touch(100.0)] * 5 + [_away(100.0, 10.0)] * 8
    df = _bars(rows)
    swings = [_swing(df, 3, "L", 100.0), _swing(df, 7, "L", 100.0)]
    levels = find_sr_levels(df, swings, min_tests=1)
    assert len(levels) == 1
    assert levels[0].test_count == 1, "five bars chopping in the zone is one visit"


def test_a_one_bar_step_out_and_back_stays_the_same_visit():
    rows = (
        _flat(3, 110.0)
        + [_touch(100.0), _away(100.0, 6.0), _touch(100.0)]
        + [_away(100.0, 10.0)] * 8
    )
    df = _bars(rows)
    swings = [_swing(df, 3, "L", 100.0), _swing(df, 5, "L", 100.0)]
    levels = find_sr_levels(df, swings, min_tests=1)
    assert levels[0].test_count == 1


def test_a_wick_through_the_zone_still_counts_as_a_test_not_a_break():
    """Lesson 11's swing failure is the most decisive reaction there is;
    counting it as a break would delete the best levels on the chart."""
    deep_wick = (101.0, 101.2, 96.0, 100.8, 1000.0)   # far through, closes back inside
    rows = _flat(3, 110.0) + [deep_wick] + [_away(100.0, 10.0)] * 6 + [_touch(100.0)] + [_away(100.0, 10.0)] * 6
    df = _bars(rows)
    swings = [_swing(df, 3, "L", 100.0), _swing(df, 10, "L", 100.0)]
    levels = find_sr_levels(df, swings, min_tests=2)
    assert len(levels) == 1
    assert all(t.kind == "test" for t in levels[0].tests)


def test_two_closes_beyond_the_zone_break_it():
    below = (97.0, 97.2, 96.8, 97.0, 1000.0)
    rows = _flat(3, 110.0) + [_touch(100.0)] + [below, below] + _flat(8, 96.0)
    df = _bars(rows)
    swings = [_swing(df, 3, "L", 100.0)]
    # Broken and never revisited -> dropped as obsolete.
    assert find_sr_levels(df, swings, min_tests=1) == []


# --------------------------------------------------- zones and clustering

def test_the_zone_contains_every_swing_that_formed_it():
    rows = _flat(3, 110.0) + [_touch(100.0)] + [_away(100.0, 8.0)] * 5 + [_touch(100.4)] + [_away(100.0, 8.0)] * 6
    df = _bars(rows)
    swings = [_swing(df, 3, "L", 100.0), _swing(df, 9, "L", 100.4)]
    level = find_sr_levels(df, swings, min_tests=1)[0]
    assert level.low < 100.0
    assert level.high > 100.4


def test_the_anchor_price_is_the_mean_of_its_members_not_the_extreme():
    """Deliberately the opposite of `find_liquidity_levels`, which uses the
    extreme because stops rest beyond the furthest swing."""
    rows = _flat(3, 110.0) + [_touch(100.0)] + [_away(100.0, 8.0)] * 5 + [_touch(101.0)] + [_away(100.0, 8.0)] * 6
    df = _bars(rows)
    swings = [_swing(df, 3, "L", 100.0), _swing(df, 9, "L", 101.0)]
    # A wide cluster tolerance so the two swings are certain to form one
    # level; the point under test is the anchor, not the clustering.
    level = find_sr_levels(df, swings, min_tests=1, cluster_atr=5.0)[0]
    assert level.price == pytest.approx(100.5)


def test_a_ladder_of_swings_does_not_chain_into_one_mega_zone():
    """The anchor-based clustering guard, mirroring test_liquidity.py's."""
    rows = _flat(40, 100.0)
    df = _bars(rows)
    # Each rung is inside the tolerance of the one below, but not of the anchor.
    swings = [_swing(df, i, "L", 100.0 + i * 0.1) for i in range(20)]
    levels = find_sr_levels(df, swings, min_tests=1)
    assert len(levels) > 1, "a ladder must not collapse into a single level"


def test_swing_highs_and_lows_at_the_same_price_cluster_into_one_level():
    rows = _flat(3, 110.0) + [_touch(100.0)] + [_away(100.0, 8.0)] * 5 + [_touch(100.0)] + [_away(100.0, 8.0)] * 6
    df = _bars(rows)
    swings = [_swing(df, 3, "H", 100.0), _swing(df, 9, "L", 100.0)]
    levels = find_sr_levels(df, swings, min_tests=1)
    assert len(levels) == 1
    assert levels[0].swing_count == 2


# ----------------------------------------------------- flip and obsolescence

def test_resistance_broken_then_held_from_above_is_marked_flipped():
    above = (104.0, 104.2, 103.8, 104.0, 1000.0)
    rows = (
        _flat(3, 96.0)
        + [(99.0, 100.1, 98.8, 99.5, 1000.0)]      # tests 100 from below
        + [_away(100.0, -6.0)] * 5
        + [above, above]                            # breaks up through it
        + _flat(4, 104.0)
        + [(101.0, 101.2, 99.9, 101.0, 1000.0)]    # retests from above, holds
        + _flat(6, 104.0)
    )
    df = _bars(rows)
    swings = [_swing(df, 3, "H", 100.0), _swing(df, 14, "L", 100.0)]
    levels = find_sr_levels(df, swings, min_tests=2)
    assert len(levels) == 1
    assert levels[0].flipped is True
    assert levels[0].flip_date is not None


def test_role_reflects_where_price_sits_now():
    rows = _flat(3, 110.0) + [_touch(100.0)] + [_away(100.0, 8.0)] * 5 + [_touch(100.0)] + [_away(100.0, 8.0)] * 6
    df = _bars(rows)
    swings = [_swing(df, 3, "L", 100.0), _swing(df, 9, "L", 100.0)]
    level = find_sr_levels(df, swings, min_tests=1)[0]
    assert level.role == "support", "price closed above the level"


# ------------------------------------------------------------- scoring

def _level_with(n_visits: int, *, volume: float = 1000.0) -> SRLevel:
    rows = _flat(3, 110.0)
    swing_positions = []
    for _ in range(n_visits):
        swing_positions.append(len(rows))
        rows = rows + [_touch(100.0, volume=volume)] + [_away(100.0, 8.0)] * 5
    df = _bars(rows)
    swings = [_swing(df, i, "L", 100.0) for i in swing_positions]
    return find_sr_levels(df, swings, min_tests=1)[0]


def test_more_tests_score_higher_all_else_equal():
    assert _level_with(4).components["tests"] > _level_with(2).components["tests"]


def test_a_high_volume_bounce_scores_higher_than_a_quiet_one():
    rows = _flat(3, 110.0, volume=1000.0)
    positions = []
    for vol in (5000.0, 5000.0):
        positions.append(len(rows))
        rows = rows + [_touch(100.0, volume=vol)] + [_away(100.0, 8.0, volume=1000.0)] * 5
    rows = rows + _flat(20, 108.0, volume=1000.0)
    df = _bars(rows)
    swings = [_swing(df, i, "L", 100.0) for i in positions]
    loud = find_sr_levels(df, swings, min_tests=1)[0]
    assert loud.components["volume"] > 0.5


def test_a_frame_with_no_volume_data_scores_neutral_rather_than_zero():
    rows = _flat(3, 110.0, volume=0.0)
    positions = []
    for _ in range(2):
        positions.append(len(rows))
        rows = rows + [_touch(100.0, volume=0.0)] + [_away(100.0, 8.0, volume=0.0)] * 5
    df = _bars(rows)
    swings = [_swing(df, i, "L", 100.0) for i in positions]
    level = find_sr_levels(df, swings, min_tests=1)[0]
    assert level.components["volume"] == pytest.approx(0.5)


def test_the_score_is_the_mean_of_its_components():
    level = _level_with(3)
    assert level.score == pytest.approx(sum(level.components.values()) / 4)


# --------------------------------------------------------------- merge

def _one_level_frame(price: float, *, freq: str = "D") -> tuple:
    rows = _flat(3, price + 10.0)
    positions = []
    for _ in range(3):
        positions.append(len(rows))
        rows = rows + [_touch(price)] + [_away(price, 8.0)] * 5
    df = _bars(rows, freq=freq)
    return df, [_swing(df, i, "L", price) for i in positions]


def test_the_daily_level_wins_and_absorbs_a_nearby_lower_timeframe_one():
    daily, _ = _one_level_frame(100.0)
    intraday, _ = _one_level_frame(100.05)
    levels = build_sr_map({"1d": daily, "4h": intraday}, quotas={"1d": 4, "4h": 3})
    assert [lv.timeframe for lv in levels] == ["1d"]
    assert levels[0].absorbed >= 1


def test_the_total_is_capped_at_max_levels():
    rows = _flat(4, 200.0)
    swing_positions = []
    for price in range(100, 130, 2):
        for _ in range(2):
            swing_positions.append((len(rows), float(price)))
            rows = rows + [_touch(float(price))] + [_away(float(price), 12.0)] * 4
    df = _bars(rows)
    levels = build_sr_map({"1d": df}, max_levels=8)
    assert len(levels) <= 8


def test_output_is_sorted_by_price():
    daily, _ = _one_level_frame(100.0)
    levels = build_sr_map({"1d": daily})
    assert [lv.price for lv in levels] == sorted(lv.price for lv in levels)


# ------------------------------------------------------------ degenerate

def test_an_empty_frame_returns_no_levels():
    empty = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    assert find_sr_levels(empty) == []
    assert build_sr_map({"1d": empty}) == []


def test_a_flat_frame_returns_no_levels():
    df = _bars(_flat(40, 100.0))
    assert find_sr_levels(df) == []


def test_build_sr_map_on_no_frames_returns_nothing():
    assert build_sr_map({}) == []


def test_levels_far_outside_the_visible_range_are_dropped():
    """A level a third of the chart's own range away can't be reached from
    here, and drawing it drags the y-axis out and squashes the candles."""
    near, _ = _one_level_frame(100.0)
    far, _ = _one_level_frame(40.0)
    levels = build_sr_map({"1d": far, "chart": near})
    assert all(lv.price > 60.0 for lv in levels), [lv.price for lv in levels]


# ---------------------------------------------------------------------------
# Proximity -- what price hits first, not what scores best
# ---------------------------------------------------------------------------


def _zone(price: float, *, score: float = 0.5, role: str = "resistance") -> SRLevel:
    return SRLevel(
        price=price, low=price - 0.5, high=price + 0.5, timeframe="1d", role=role,
        flipped=False, flip_date=None, swing_count=2, round_number=False,
        first_date=None, last_test_date=None, score=score,
    )


class _Pool:
    """Stand-in for `liquidity.LiquidityLevel` -- only two fields are read."""

    def __init__(self, price: float, swept: bool = False):
        self.price = price
        self.swept = swept


def test_the_next_obstacle_is_the_nearest_not_the_best():
    """`find_sr_levels` ranks by historical quality, which answers a different
    question. A weak zone just overhead obstructs a move that a strong one
    far above does not.
    """
    levels = [_zone(101.0, score=0.1), _zone(120.0, score=0.99)]

    assert next_obstacle(levels, 100.0, direction="long").price == 101.0


def test_a_short_looks_down_and_a_long_looks_up():
    levels = [_zone(95.0), _zone(105.0)]

    assert next_obstacle(levels, 100.0, direction="long").price == 105.0
    assert next_obstacle(levels, 100.0, direction="short").price == 95.0


def test_a_zone_price_is_already_inside_is_not_an_obstacle():
    """Price is in it, not approaching it."""
    assert next_obstacle([_zone(100.0)], 100.0, direction="long") is None


def test_nothing_ahead_returns_nothing():
    assert next_obstacle([_zone(95.0)], 100.0, direction="long") is None
    assert next_obstacle([], 100.0, direction="long") is None


def test_clear_run_measures_from_the_obstacle_to_the_first_pool():
    levels = [_zone(105.0)]
    pools = [_Pool(120.0), _Pool(140.0)]

    obstacle, beyond, atr_gap = clear_run(levels, pools, 100.0, direction="long", atr=2.0)

    assert obstacle.price == 105.0
    assert [p.price for p in beyond] == [120.0, 140.0]
    # 120 - 105.5 (the zone's top edge) = 14.5, over a 2.0 ATR
    assert atr_gap == pytest.approx(7.25)


def test_a_swept_pool_is_not_a_destination():
    levels = [_zone(105.0)]
    pools = [_Pool(120.0, swept=True), _Pool(140.0)]

    _, beyond, _ = clear_run(levels, pools, 100.0, direction="long", atr=2.0)

    assert [p.price for p in beyond] == [140.0]


def test_no_pool_beyond_the_obstacle_gives_no_run():
    obstacle, beyond, atr_gap = clear_run(
        [_zone(105.0)], [_Pool(90.0)], 100.0, direction="long", atr=2.0
    )

    assert obstacle.price == 105.0
    assert beyond == []
    assert atr_gap == 0.0
