import pandas as pd

from tests.synth import make_bars
from market_lab.strategies.vp_playbook.setups import fair_value_gap, price_action
from market_lab.strategies.vp_playbook.setups.base import TradeLevel


def _flat_atr(df, value=1.0):
    return pd.Series(value, index=df.index)


def test_bullish_gap_big_enough_detected_as_long_from_its_bottom():
    df = make_bars([
        (100.0, 101.0, 99.0, 100.5),  # candle 1: high 101.0
        (101.0, 103.0, 100.5, 102.5),  # candle 2 (formation bar)
        (104.0, 106.0, 103.5, 105.0),  # candle 3: low 103.5 -- gap is (101.0, 103.5)
    ])
    atr = _flat_atr(df, 1.0)

    [level] = fair_value_gap.detect(df, atr, min_gap_atr_mult=0.5)

    assert level.setup_kind == "fair_value_gap"
    assert level.direction == "long"
    assert level.price == 101.0
    assert level.timestamp == df.index[1]
    assert level.window_start == df.index[0]
    assert level.metadata["gap_bottom"] == 101.0
    assert level.metadata["gap_top"] == 103.5


def test_bearish_gap_big_enough_detected_as_short_from_its_top():
    df = make_bars([
        (105.0, 106.0, 104.0, 105.5),  # candle 1: low 104.0
        (104.0, 104.5, 102.0, 102.5),  # candle 2 (formation bar)
        (101.0, 101.5, 100.0, 100.5),  # candle 3: high 101.5 -- gap is (101.5, 104.0)
    ])
    atr = _flat_atr(df, 1.0)

    [level] = fair_value_gap.detect(df, atr, min_gap_atr_mult=0.5)

    assert level.setup_kind == "fair_value_gap"
    assert level.direction == "short"
    assert level.price == 104.0
    assert level.timestamp == df.index[1]
    assert level.metadata["gap_bottom"] == 101.5
    assert level.metadata["gap_top"] == 104.0


def test_small_gap_filtered_out_by_min_gap_atr_mult():
    df = make_bars([
        (100.0, 101.0, 99.0, 100.5),  # candle 1: high 101.0
        (101.0, 101.3, 100.5, 101.1),  # candle 2
        (101.2, 101.4, 101.05, 101.3),  # candle 3: low 101.05 -- gap is only 0.05 wide
    ])
    atr = _flat_atr(df, 1.0)

    assert fair_value_gap.detect(df, atr, min_gap_atr_mult=0.5) == []


def test_fair_value_gap_level_feeds_add_confluences():
    df = make_bars([
        (100.0, 101.0, 99.0, 100.5),
        (101.0, 103.0, 100.5, 102.5),
        (104.0, 106.0, 103.5, 105.0),
    ])
    atr = _flat_atr(df, 1.0)
    [fvg_level] = fair_value_gap.detect(df, atr, min_gap_atr_mult=0.5)

    core_level = TradeLevel(timestamp="t", price=101.0, direction="long", setup_kind="volume_accumulation")

    [result] = price_action.add_confluences([core_level], [fvg_level], price_tolerance=0.01)

    assert result.confluences == ["fair_value_gap"]
