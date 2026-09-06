"""SFP at a resting liquidity pool -- BigBeluga Market Concepts lesson 13.

Bars and swings are built by hand rather than run through `find_swings`, so
the join is tested independently of pivot detection -- the isolation
`test_liquidity.py` and `test_waves.py` both use.

The assertion this file exists for is the *exclusion*: the lesson says "a
wick that closes back inside a candle doesn't count as an SFP+liquidity setup
if there's no liquidity zone at that level", and a detector that quietly
returned every SFP would look right on a chart and be wrong.
"""

import pandas as pd

from market_lab.core.pd_array import PDArrayZone
from market_lab.core.sfp_liquidity import find_sfp_liquidity_combos
from market_lab.core.structure import SwingPoint


def _bars(rows: list[tuple]) -> pd.DataFrame:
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


# A swing high at 110, later wicked to 115 with the close back at 100 -- the
# sweep -- and a bar after it that does not re-break 110, which confirms.
def _swept_high():
    df = _bars(_flat(4) + [(100, 110, 99, 100)] + _flat(3) + [(100, 115, 99, 100)] + _flat(3))
    return df, [_swing(df, 4, "H")]


def _swept_low():
    df = _bars(_flat(4) + [(100, 101, 90, 100)] + _flat(3) + [(100, 101, 85, 100)] + _flat(3))
    return df, [_swing(df, 4, "L")]


def test_a_sweep_of_resting_buyside_liquidity_is_a_combo():
    df, swings = _swept_high()

    combos = find_sfp_liquidity_combos(df, swings)

    assert len(combos) == 1
    combo = combos[0]
    assert combo.side == "buyside"
    # The three-vocabulary trap: a *bearish* SFP sweeps a *buyside* level and
    # is traded *short*. A silent flip here would be invisible on a chart.
    assert combo.direction == "short"
    assert combo.level == 110.0
    assert combo.date == df.index[8]
    assert combo.confirmed is True


def test_the_mirrored_sellside_sweep_is_a_long():
    df, swings = _swept_low()

    combos = find_sfp_liquidity_combos(df, swings)

    assert combos[0].side == "sellside"
    assert combos[0].direction == "long"
    assert combos[0].level == 90.0


def test_an_sfp_with_no_liquidity_at_that_level_is_not_a_combo():
    """The lesson's own exclusion, and the whole point of the detector: "a
    wick that closes back inside a candle doesn't count as an SFP+liquidity
    setup if there's no liquidity zone at that level."
    """
    df, swings = _swept_high()

    # No swings at all means no liquidity pool -- the sweep bar is unchanged.
    assert find_sfp_liquidity_combos(df, []) == []


def test_a_level_closed_through_is_spent_not_a_combo():
    """`swept_kind="close"` means the pool was taken and price kept going.
    There is no rejection to trade.
    """
    df = _bars(_flat(4) + [(100, 110, 99, 100)] + _flat(3) + [(100, 115, 99, 114)] + _flat(3))

    assert find_sfp_liquidity_combos(df, [_swing(df, 4, "H")]) == []


def test_the_wick_extreme_is_the_sweep_bars_own_extreme():
    """The lesson puts the stop beyond this, and names stops inside the wick
    as a critical mistake -- so it must be the wick, not the level.
    """
    df, swings = _swept_high()

    assert find_sfp_liquidity_combos(df, swings)[0].wick_extreme == 115.0


def test_without_zones_every_combo_is_a_pair():
    df, swings = _swept_high()

    combo = find_sfp_liquidity_combos(df, swings)[0]

    assert combo.conviction == "pair"
    assert combo.confluence_kind is None


def test_a_zone_in_the_swept_wicks_path_makes_it_a_triple():
    df, swings = _swept_high()
    # Sits between the level (110) and the wick extreme (115) -- the
    # territory the sweep actually traded through.
    zone = PDArrayZone(
        kind="order_block", type="bearish", start_date=df.index[0], bottom=111.0, top=113.0
    )

    combo = find_sfp_liquidity_combos(df, swings, zones=[zone])[0]

    assert combo.conviction == "triple"
    assert combo.confluence_kind == "order_block"


def test_a_zone_created_after_the_sweep_does_not_count():
    """Otherwise the tier credits a zone the sweep itself produced."""
    df, swings = _swept_high()
    zone = PDArrayZone(
        kind="order_block", type="bearish", start_date=df.index[9], bottom=111.0, top=113.0
    )

    assert find_sfp_liquidity_combos(df, swings, zones=[zone])[0].conviction == "pair"


def test_a_zone_already_mitigated_before_the_sweep_does_not_count():
    """`end_date` is when price traded back through the zone. Reading
    `filled` instead would be lookahead -- it is true if the zone was *ever*
    filled, including after the bar being judged.
    """
    df, swings = _swept_high()
    zone = PDArrayZone(
        kind="fvg", type="bearish", start_date=df.index[0], end_date=df.index[5],
        bottom=111.0, top=113.0,
    )

    assert find_sfp_liquidity_combos(df, swings, zones=[zone])[0].conviction == "pair"


def test_a_zone_on_the_other_side_does_not_count():
    df, swings = _swept_high()
    zone = PDArrayZone(
        kind="order_block", type="bullish", start_date=df.index[0], bottom=111.0, top=113.0
    )

    assert find_sfp_liquidity_combos(df, swings, zones=[zone])[0].conviction == "pair"


def test_empty_and_flat_frames_produce_nothing():
    assert find_sfp_liquidity_combos(pd.DataFrame(), []) == []
    df = _bars(_flat(20))
    assert find_sfp_liquidity_combos(df, [_swing(df, 5, "H")]) == []
