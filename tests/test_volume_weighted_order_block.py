import pandas as pd

from tests.synth import make_bars
from market_lab.strategies.vp_playbook.setups import volume_weighted_order_block


def _flat_atr(df, value=1.0):
    return pd.Series(value, index=df.index)


_CONFIRMED_BARS = [
    (102.0, 103.0, 99.0, 100.0, 1000),   # 0: bearish candle -> OB zone bottom=99, top=103
    (100.0, 101.0, 95.0, 96.0, 1000),    # 1: pivot low at 95
    (96.0, 99.5, 99.0, 99.2, 1000),      # 2: confirms the pivot
    (99.2, 112.0, 99.5, 110.0, 1000),    # 3: close=110 crosses the ATR-displacement trigger
    (110.0, 111.0, 109.0, 110.5, 1000),  # 4: holds -- never invalidated
]

_KWARGS = dict(swing_lookback=1, displacement=2.0, atr_period=2, vol_window=1, min_vol_strength=0.0)


def test_confirmed_block_emits_a_long_tradelevel_priced_at_its_top_edge():
    df = make_bars(_CONFIRMED_BARS)

    levels = [
        lvl for lvl in volume_weighted_order_block.detect(df, _flat_atr(df), **_KWARGS)
        if lvl.direction == "long"
    ]
    [level] = levels

    assert level.setup_kind == "volume_weighted_order_block"
    assert level.direction == "long"
    assert level.price == 103.0  # top edge of a bullish block -- the retracement entry
    assert level.timestamp == df.index[3]  # confirmed_date, not the formation bar
    assert level.window_start == df.index[0]
    assert level.metadata["bottom"] == 99.0
    assert level.metadata["top"] == 103.0
    assert level.metadata["volume_strength"] == 1.0


def test_unconfirmed_block_emits_nothing():
    df = make_bars([
        (102.0, 103.0, 99.0, 100.0, 1000),  # 0: bearish candle -> OB zone
        (100.0, 101.0, 95.0, 96.0, 1000),   # 1: pivot low at 95
        (96.0, 99.5, 99.0, 99.2, 1000),     # 2: confirms pivot; close stays low
        (99.2, 100.0, 99.3, 99.8, 1000),    # 3: still low
        (99.8, 100.5, 99.4, 100.0, 1000),   # 4: never rallies far enough to confirm
    ])

    assert volume_weighted_order_block.detect(df, _flat_atr(df), **_KWARGS) == []


def test_confirmed_then_invalidated_block_emits_nothing():
    df = make_bars([
        *_CONFIRMED_BARS,
        (110.5, 110.8, 98.5, 99.5, 1000),  # 5: low=98.5 breaches the zone's bottom -- invalidated
        (99.5, 100.0, 95.0, 96.0, 1000),   # 6
    ])

    levels = [
        lvl for lvl in volume_weighted_order_block.detect(df, _flat_atr(df), **_KWARGS)
        if lvl.direction == "long"
    ]

    assert levels == []


def test_candidate_below_min_vol_strength_emits_nothing():
    df = make_bars([
        (100.0, 100.5, 99.5, 100.0, 1000),  # 0: baseline volume
        (100.0, 100.5, 99.5, 100.0, 1000),  # 1: baseline volume
        (102.0, 103.0, 99.0, 100.0, 200.0),  # 2: bearish OB candle, weak volume (ratio ~0.33)
        (100.0, 101.0, 95.0, 96.0, 1000),   # 3: pivot low at 95
        (96.0, 99.5, 99.0, 99.2, 1000),     # 4: confirms pivot
    ])
    kwargs = dict(swing_lookback=1, displacement=2.0, atr_period=2, vol_window=2, min_vol_strength=1.2)

    assert volume_weighted_order_block.detect(df, _flat_atr(df), **kwargs) == []
