import pandas as pd
import pytest

from market_lab.core.liquidity import LiquidityLevel, find_liquidity_levels
from market_lab.core.structure import SwingPoint, find_swings, find_swing_failure_patterns


def _bars(rows: list[tuple]) -> pd.DataFrame:
    """OHLCV from (open, high, low, close) tuples on a daily index."""
    idx = pd.date_range("2026-01-05", periods=len(rows), freq="D")
    return pd.DataFrame(
        [{"open": o, "high": h, "low": lo, "close": c, "volume": 1000.0} for o, h, lo, c in rows],
        index=idx,
    )


def _swing(df, i, kind):
    price = df["high"].iloc[i] if kind == "H" else df["low"].iloc[i]
    return SwingPoint(date=df.index[i], type=kind, price=float(price))


def _flat(n, level=100.0):
    return [(level, level + 1, level - 1, level)] * n


def test_an_unswept_swing_high_is_resting_buyside_liquidity():
    """Also the guard against the naming inversion: this lesson calls a
    swing *low* "buyside", ICT (and this repo) calls a swing *high* buyside.
    """
    df = _bars(_flat(4) + [(100, 110, 99, 100)] + _flat(5))

    levels = find_liquidity_levels(df, [_swing(df, 4, "H")])

    assert len(levels) == 1
    level = levels[0]
    assert level.side == "buyside"
    assert level.price == 110.0
    assert level.swept is False
    assert level.swept_date is None
    assert level.end_date == df.index[-1]  # projects to the right edge


def test_an_unswept_swing_low_is_resting_sellside_liquidity():
    df = _bars(_flat(4) + [(100, 101, 90, 100)] + _flat(5))

    levels = find_liquidity_levels(df, [_swing(df, 4, "L")])

    assert levels[0].side == "sellside"
    assert levels[0].price == 90.0
    assert levels[0].swept is False


def test_a_later_bar_trading_beyond_the_level_sweeps_it():
    df = _bars(_flat(4) + [(100, 110, 99, 100)] + _flat(3) + [(100, 112, 99, 101)] + _flat(2))

    levels = find_liquidity_levels(df, [_swing(df, 4, "H")])

    level = levels[0]
    assert level.swept is True
    assert level.swept_date == df.index[8]
    assert level.end_date == df.index[8]  # stops at the sweep, not the right edge


def test_only_the_first_sweep_counts():
    # Levels get revisited constantly -- 27 of 28 swept levels on a real
    # 380-day chart -- so a later exceedance must not move the date.
    df = _bars(_flat(4) + [(100, 110, 99, 100)] + _flat(2) + [(100, 112, 99, 101)]
               + _flat(2) + [(100, 115, 99, 101)] + _flat(2))

    levels = find_liquidity_levels(df, [_swing(df, 4, "H")])

    assert levels[0].swept_date == df.index[7]


def test_an_exact_touch_does_not_sweep_the_level():
    """`find_swings` picks pivots with `high == rolling max`, so two bars can
    tie on the same high. A tie is not a sweep -- nothing traded past the
    resting orders.
    """
    df = _bars(_flat(4) + [(100, 110, 99, 100)] + _flat(2) + [(100, 110, 99, 100)] + _flat(2))

    levels = find_liquidity_levels(df, [_swing(df, 4, "H")])

    assert levels[0].swept is False


def test_near_equal_highs_collapse_into_one_pool():
    df = _bars(_flat(3) + [(100, 110.0, 99, 100)] + _flat(3) + [(100, 110.2, 99, 100)] + _flat(3))
    swings = [_swing(df, 3, "H"), _swing(df, 7, "H")]

    levels = find_liquidity_levels(df, swings, tolerance_atr=1.0)

    assert len(levels) == 1
    assert levels[0].pool_size == 2
    # Stops rest beyond the furthest of the equal highs, not their average.
    assert levels[0].price == 110.2
    assert levels[0].start_date == df.index[3]  # spans from the first of the pair


def test_clearly_separated_highs_stay_separate_levels():
    df = _bars(_flat(3) + [(100, 110, 99, 100)] + _flat(3) + [(100, 130, 99, 100)] + _flat(3))
    swings = [_swing(df, 3, "H"), _swing(df, 7, "H")]

    levels = find_liquidity_levels(df, swings, tolerance_atr=0.1)

    assert len(levels) == 2
    assert all(lv.pool_size == 1 for lv in levels)


def test_equal_highs_are_not_pooled_when_one_was_already_swept():
    # The first high is taken before the second forms, so they never rest
    # together and are not one pool.
    df = _bars(
        _flat(2)
        + [(100, 110.0, 99, 100)]   # high A
        + [(100, 115.0, 99, 100)]   # sweeps A
        + _flat(2)
        + [(100, 110.1, 99, 100)]   # high B, near-equal to A but still resting
        + _flat(3)
    )
    swings = [_swing(df, 2, "H"), _swing(df, 6, "H")]

    levels = find_liquidity_levels(df, swings, tolerance_atr=1.0)

    assert len(levels) == 2
    assert {lv.swept for lv in levels} == {True, False}


def test_swept_levels_are_capped_but_resting_ones_are_not():
    rows = _flat(2)
    swings_at = []
    # Ten separated highs, each swept by the bar right after it.
    for k in range(10):
        rows += [(100, 110.0 + k * 5, 99, 100)]
        swings_at.append(len(rows) - 1)
        rows += [(100, 110.0 + k * 5 + 100, 99, 100)]
    rows += _flat(2)
    df = _bars(rows)
    swings = [_swing(df, i, "H") for i in swings_at]

    levels = find_liquidity_levels(df, swings, tolerance_atr=0.01, max_swept_per_side=3)

    swept = [lv for lv in levels if lv.swept]
    assert len(swept) == 3
    # The ones kept are the most recent, which is what price just cleared.
    assert swept == sorted(swept, key=lambda lv: lv.swept_date)


def test_a_swept_level_agrees_with_the_sfp_detector():
    """A wick past the level that closes back inside is both a sweep here
    and an SFP there -- the two detectors must agree, not contradict.
    """
    rows = (
        [(100, 101, 99, 100)] * 3
        + [(100, 110, 99, 100)]          # the swing high
        + [(100, 101, 99, 100)] * 3
        + [(100, 112, 99, 100)]          # wicks past it, closes back inside
        + [(100, 101, 99, 100)] * 3
    )
    df = _bars(rows)
    swings = find_swings(df, lookback=3)
    highs = [s for s in swings if s.type == "H"]
    assert highs, "fixture must produce a swing high"

    levels = find_liquidity_levels(df, swings)
    sfps = find_swing_failure_patterns(df, swings)

    swept = [lv for lv in levels if lv.swept and lv.side == "buyside"]
    assert swept, "the wick past the high should mark the level swept"
    assert any(s.type == "bearish" and s.date == swept[0].swept_date for s in sfps)


def test_empty_inputs_produce_no_levels():
    assert find_liquidity_levels(pd.DataFrame(), []) == []
    assert find_liquidity_levels(_bars(_flat(5)), []) == []


def test_levels_come_back_in_chronological_order():
    df = _bars(_flat(2) + [(100, 130, 99, 100)] + _flat(2) + [(100, 120, 99, 100)] + _flat(3))
    swings = [_swing(df, 2, "H"), _swing(df, 5, "H")]

    levels = find_liquidity_levels(df, swings, tolerance_atr=0.01)

    assert [lv.start_date for lv in levels] == sorted(lv.start_date for lv in levels)
    assert all(isinstance(lv, LiquidityLevel) for lv in levels)


def test_a_wick_sweep_and_a_close_through_are_distinguished():
    """The lesson treats these very differently: a wick that takes the stops
    and closes back off the level is the reversal setup, while a close
    through means the pool is spent.
    """
    wick = _bars(_flat(3) + [(100, 110, 99, 100)] + _flat(2) + [(100, 112, 99, 101)] + _flat(2))
    through = _bars(_flat(3) + [(100, 110, 99, 100)] + _flat(2) + [(100, 115, 99, 114)] + _flat(2))

    assert find_liquidity_levels(wick, [_swing(wick, 3, "H")])[0].swept_kind == "wick"
    assert find_liquidity_levels(through, [_swing(through, 3, "H")])[0].swept_kind == "close"
    # Resting levels have no sweep kind at all.
    resting = _bars(_flat(3) + [(100, 110, 99, 100)] + _flat(4))
    assert find_liquidity_levels(resting, [_swing(resting, 3, "H")])[0].swept_kind is None


def test_a_ladder_of_swings_does_not_chain_into_one_mega_pool():
    """Measuring each candidate against the previous *member* rather than the
    pool's anchor lets a run of swings each just inside the tolerance merge
    into a pool spanning many times it -- on a trending symbol that collapses
    the whole chart into one absurd level.
    """
    rows = _flat(2)
    at = []
    for k in range(6):
        rows += [(100, 110.0 + k * 0.9, 99, 100)]
        at.append(len(rows) - 1)
        rows += _flat(1)
    rows += _flat(2)
    df = _bars(rows)
    swings = [_swing(df, i, "H") for i in at]

    levels = find_liquidity_levels(df, swings, tolerance_atr=0.5)

    # Tolerance here is ~1.0 in price terms; the ladder spans 4.5, so it must
    # not come back as a single pool.
    assert len(levels) > 1
    assert max(lv.pool_size for lv in levels) < len(swings)


def test_sellside_pool_prices_at_the_lowest_low():
    df = _bars(_flat(3) + [(100, 101, 90.2, 100)] + _flat(2) + [(100, 101, 90.0, 100)] + _flat(3))
    swings = [_swing(df, 3, "L"), _swing(df, 6, "L")]

    levels = find_liquidity_levels(df, swings, tolerance_atr=1.0)

    assert len(levels) == 1
    assert levels[0].side == "sellside"
    assert levels[0].pool_size == 2
    assert levels[0].price == 90.0  # the extreme, not the average
