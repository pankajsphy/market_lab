import pandas as pd

from market_lab.core.pd_array import (
    BreakerBlock,
    FairValueGap,
    OrderBlock,
    classify_zone_strength,
    find_breaker_blocks,
    find_fair_value_gaps,
    find_order_blocks,
    find_unicorn_setups,
    find_volume_weighted_order_blocks,
    find_zone_confluence,
    zone_entry_prices,
)
from market_lab.core.structure import StructureEvent
from tests.synth import make_bars


def _bars(rows, start="2026-01-01", freq="D"):
    idx = pd.date_range(start, periods=len(rows), freq=freq)
    return pd.DataFrame(
        [{"open": o, "high": h, "low": l, "close": c} for o, h, l, c in rows],
        index=idx,
    )


def _gap_formed_at(df, formed_at):
    """The specific gap formed at a given bar -- fixtures with several
    consecutive gapping candles can produce more than one FairValueGap
    (e.g. candles 0-2 *and* 1-3), so tests key on the one they care about
    rather than assuming a single-element result.
    """
    matches = [g for g in find_fair_value_gaps(df) if g.formed_at == df.index[formed_at]]
    assert len(matches) == 1, f"expected exactly one gap formed at bar {formed_at}, got {matches}"
    return matches[0]


def test_bullish_gap_is_not_trivially_filled_by_its_own_forming_candle():
    # Candle 0: high=101. Candle 1 (index 1, "formed_at"): middle. Candle 2:
    # low=103.5 -- this is the candle whose own low *defines* gap.top, so it
    # must never count as a "retrace into the gap" on its own (regression
    # test for the bug where the mitigation scan started at this exact
    # candle). Candles 3-4 hold flat, well above the gap -- never retraces.
    df = _bars([
        (100.0, 101.0, 99.0, 100.5),
        (101.0, 103.0, 100.5, 102.5),
        (104.0, 106.0, 103.5, 105.5),
        (105.5, 106.0, 105.0, 105.5),
        (105.5, 106.0, 105.0, 105.5),
    ])

    gap = _gap_formed_at(df, 1)

    assert gap.type == "bullish"
    assert gap.bottom == 101.0
    assert gap.top == 103.5
    assert gap.filled is False
    assert gap.end_date == df.index[-1]


def test_bullish_gap_is_filled_once_a_later_bar_actually_retraces_into_it():
    df = _bars([
        (100.0, 101.0, 99.0, 100.5),
        (101.0, 103.0, 100.5, 102.5),
        (104.0, 106.0, 103.5, 105.5),  # gap forms at bar 1: (101.0, 103.5)
        (105.5, 106.0, 105.0, 105.5),  # still above the gap
        (102.0, 102.5, 101.5, 102.3),  # dips back into (101.0, 103.5) -- filled here
    ])

    gap = _gap_formed_at(df, 1)

    assert gap.filled is True
    assert gap.end_date == df.index[4]


def test_bearish_gap_is_not_trivially_filled_by_its_own_forming_candle():
    df = _bars([
        (105.0, 106.0, 104.0, 105.5),
        (104.0, 104.5, 102.0, 102.5),
        (101.0, 101.5, 100.0, 100.5),  # forms gap at bar 1: (101.5, 104.0)
        (100.5, 101.0, 100.0, 100.5),
        (100.5, 101.0, 100.0, 100.5),
    ])

    gap = _gap_formed_at(df, 1)

    assert gap.type == "bearish"
    assert gap.bottom == 101.5
    assert gap.top == 104.0
    assert gap.filled is False
    assert gap.end_date == df.index[-1]


def test_bearish_gap_is_filled_once_a_later_bar_actually_retraces_into_it():
    df = _bars([
        (105.0, 106.0, 104.0, 105.5),
        (104.0, 104.5, 102.0, 102.5),
        (101.0, 101.5, 100.0, 100.5),  # gap forms at bar 1: (101.5, 104.0)
        (100.5, 101.0, 100.0, 100.5),  # still below the gap
        (102.5, 103.0, 102.0, 102.8),  # rises back into (101.5, 104.0) -- filled here
    ])

    gap = _gap_formed_at(df, 1)

    assert gap.filled is True
    assert gap.end_date == df.index[4]


def _bullish_vwobs(df, **kwargs):
    return [b for b in find_volume_weighted_order_blocks(df, **kwargs) if b.type == "bullish"]


def test_vwob_forms_from_last_bearish_candle_before_a_pivot_low_and_confirms():
    df = make_bars([
        (102.0, 103.0, 99.0, 100.0, 1000),   # 0: bearish candle -> OB zone bottom=99, top=103
        (100.0, 101.0, 95.0, 96.0, 1000),    # 1: pivot low at 95
        (96.0, 99.5, 99.0, 99.2, 1000),      # 2: confirms the pivot; close still below trigger
        (99.2, 112.0, 99.5, 110.0, 1000),    # 3: close=110 -- crosses the ATR-displacement trigger here
        (110.0, 111.0, 109.0, 110.5, 1000),  # 4: holds above the zone -- never invalidated
    ])

    [block] = _bullish_vwobs(df, swing_lookback=1, displacement=2.0, atr_period=2, vol_window=1, min_vol_strength=0.0)

    assert block.bottom == 99.0
    assert block.top == 103.0
    assert block.start_date == df.index[0]
    assert block.confirmed is True
    assert block.confirmed_date == df.index[3]
    assert block.filled is False
    assert block.end_date == df.index[-1]


def test_vwob_stays_unconfirmed_when_displacement_trigger_is_never_reached():
    df = make_bars([
        (102.0, 103.0, 99.0, 100.0, 1000),  # 0: bearish candle -> OB zone bottom=99, top=103
        (100.0, 101.0, 95.0, 96.0, 1000),   # 1: pivot low at 95
        (96.0, 99.5, 99.0, 99.2, 1000),     # 2: confirms pivot; close stays low
        (99.2, 100.0, 99.3, 99.8, 1000),    # 3: close stays low
        (99.8, 100.5, 99.4, 100.0, 1000),   # 4: never rallies far enough to hit the trigger
    ])

    [block] = _bullish_vwobs(df, swing_lookback=1, displacement=2.0, atr_period=2, vol_window=1, min_vol_strength=0.0)

    assert block.confirmed is False
    assert block.confirmed_date is None
    assert block.filled is False
    assert block.end_date == df.index[-1]


def test_vwob_invalidated_when_a_later_bar_breaches_the_opposite_boundary():
    df = make_bars([
        (102.0, 103.0, 99.0, 100.0, 1000),   # 0: bearish candle -> OB zone bottom=99, top=103
        (100.0, 101.0, 95.0, 96.0, 1000),    # 1: pivot low at 95
        (96.0, 99.5, 99.0, 99.2, 1000),      # 2: confirms pivot
        (99.2, 112.0, 99.5, 110.0, 1000),    # 3: confirms the block (close crosses trigger)
        (110.0, 111.0, 109.0, 110.5, 1000),  # 4: still fine
        (110.5, 110.8, 98.5, 99.5, 1000),    # 5: low=98.5 breaches the zone's bottom (99) -- invalidated here
        (99.5, 100.0, 95.0, 96.0, 1000),     # 6: irrelevant, zone already dead
    ])

    [block] = _bullish_vwobs(df, swing_lookback=1, displacement=2.0, atr_period=2, vol_window=1, min_vol_strength=0.0)

    assert block.confirmed is True
    assert block.confirmed_date == df.index[3]
    assert block.filled is True
    assert block.end_date == df.index[5]


def test_vwob_formation_candle_itself_does_not_trivially_self_invalidate():
    # Regression test mirroring the FVG mitigation off-by-one lesson: the
    # invalidation scan must never check the formation candle (or the pivot
    # bar) against its own range -- both trivially "overlap" themselves.
    df = make_bars([
        (102.0, 103.0, 99.0, 100.0, 1000),  # 0: bearish candle -- its own low (99) must not self-invalidate
        (100.0, 101.0, 95.0, 96.0, 1000),   # 1: pivot low -- its own low (95) is below zone.bottom (99) but must not count
        (96.0, 99.5, 99.0, 99.2, 1000),     # 2: confirms pivot; low stays at the boundary (99), not below it
        (99.2, 100.0, 99.3, 99.8, 1000),    # 3
    ])

    [block] = _bullish_vwobs(df, swing_lookback=1, displacement=2.0, atr_period=2, vol_window=1, min_vol_strength=0.0)

    assert block.filled is False
    assert block.end_date == df.index[-1]


def test_vwob_candidate_below_min_vol_strength_is_dropped():
    base_rows = [
        (100.0, 100.5, 99.5, 100.0, 1000),  # 0: baseline volume
        (100.0, 100.5, 99.5, 100.0, 1000),  # 1: baseline volume
        (102.0, 103.0, 99.0, 100.0, None),  # 2: bearish OB candle -- volume varied per test below
        (100.0, 101.0, 95.0, 96.0, 1000),   # 3: pivot low at 95
        (96.0, 99.5, 99.0, 99.2, 1000),     # 4: confirms pivot
    ]

    def _with_volume(vol):
        rows = [r[:4] + (vol,) if r[4] is None else r for r in base_rows]
        return make_bars(rows)

    kwargs = dict(swing_lookback=1, displacement=2.0, atr_period=2, vol_window=2, min_vol_strength=1.2)

    strong = _with_volume(3000.0)  # ratio = 3000 / mean(1000, 3000) = 1.5 -- passes
    weak = _with_volume(200.0)     # ratio = 200 / mean(1000, 200) = 0.33 -- filtered out

    kept = _bullish_vwobs(strong, **kwargs)
    dropped = _bullish_vwobs(weak, **kwargs)

    assert len(kept) == 1
    assert kept[0].volume_strength == 1.5
    assert dropped == []


def test_classify_zone_strength_grades_candle_imbalance_not_zone_size():
    df = make_bars([
        (100.0, 110.0, 100.0, 100.5),  # body=0.5/range=10 -> weak
        (100.0, 110.0, 100.0, 104.0),  # body=4/10=0.4 -> balanced
        (100.0, 110.0, 100.0, 106.5),  # body=6.5/10=0.65 -> high
        (100.0, 110.0, 100.0, 109.0),  # body=9/10=0.9 -> strong
    ])

    assert classify_zone_strength(df, df.index[0]) == "weak"
    assert classify_zone_strength(df, df.index[1]) == "balanced"
    assert classify_zone_strength(df, df.index[2]) == "high"
    assert classify_zone_strength(df, df.index[3]) == "strong"


def test_order_block_carries_the_origin_candles_strength_tier():
    df = make_bars([
        (100.0, 101.0, 99.0, 100.5),  # 0
        (102.0, 103.0, 92.0, 92.5),   # 1: bearish, near-marubozu -> the OB candle, "strong"
        (92.5, 112.0, 92.0, 111.0),   # 2: bullish BOS impulse bar
    ])
    events = [StructureEvent(date=df.index[2], price=103.0, label="BOS", direction="bullish", level_date=df.index[0])]

    [ob] = find_order_blocks(df, events, max_lookback=5)

    assert ob.start_date == df.index[1]
    assert ob.strength == "strong"


def test_breaker_block_inherits_its_origin_order_blocks_strength():
    df = make_bars([
        (100.0, 101.0, 99.0, 100.5),  # 0: OB's own start bar
        (100.5, 101.0, 90.0, 90.5),   # 1: closes below ob.bottom -> breaker forms here
    ])
    ob = OrderBlock(
        kind="ob", type="bullish", start_date=df.index[0], event_date=df.index[0],
        bottom=99.0, top=101.0, strength="strong",
    )

    [breaker] = find_breaker_blocks([ob], df)

    assert breaker.strength == "strong"


def test_find_zone_confluence_flags_overlapping_same_direction_zones():
    ob = OrderBlock(
        kind="ob", type="bullish", start_date=pd.Timestamp("2026-01-01"), event_date=pd.Timestamp("2026-01-02"),
        bottom=100.0, top=105.0, end_date=pd.Timestamp("2026-01-10"),
    )
    fvg = FairValueGap(
        kind="fvg", type="bullish", start_date=pd.Timestamp("2026-01-01"), formed_at=pd.Timestamp("2026-01-02"),
        bottom=103.0, top=108.0, end_date=pd.Timestamp("2026-01-10"),
    )

    [confluence] = find_zone_confluence([ob], [fvg], kind="ob_fvg")

    assert confluence.kind == "ob_fvg"
    assert confluence.bottom == 103.0
    assert confluence.top == 105.0


def test_find_zone_confluence_ignores_non_overlapping_or_opposite_direction_zones():
    bullish_ob = OrderBlock(
        kind="ob", type="bullish", start_date=pd.Timestamp("2026-01-01"), event_date=pd.Timestamp("2026-01-02"),
        bottom=100.0, top=105.0, end_date=pd.Timestamp("2026-01-10"),
    )
    bearish_fvg = FairValueGap(
        kind="fvg", type="bearish", start_date=pd.Timestamp("2026-01-01"), formed_at=pd.Timestamp("2026-01-02"),
        bottom=103.0, top=108.0, end_date=pd.Timestamp("2026-01-10"),
    )
    non_overlapping_fvg = FairValueGap(
        kind="fvg", type="bullish", start_date=pd.Timestamp("2026-01-01"), formed_at=pd.Timestamp("2026-01-02"),
        bottom=110.0, top=115.0, end_date=pd.Timestamp("2026-01-10"),
    )

    assert find_zone_confluence([bullish_ob], [bearish_fvg], kind="ob_fvg") == []
    assert find_zone_confluence([bullish_ob], [non_overlapping_fvg], kind="ob_fvg") == []


def test_find_unicorn_setups_still_returns_unicorn_kind_after_generalization():
    breaker = BreakerBlock(
        kind="breaker", type="bullish", start_date=pd.Timestamp("2026-01-01"),
        ob_start_date=pd.Timestamp("2025-12-30"), bottom=100.0, top=105.0, end_date=pd.Timestamp("2026-01-10"),
    )
    fvg = FairValueGap(
        kind="fvg", type="bullish", start_date=pd.Timestamp("2026-01-01"), formed_at=pd.Timestamp("2026-01-02"),
        bottom=103.0, top=108.0, end_date=pd.Timestamp("2026-01-10"),
    )

    [setup] = find_unicorn_setups([breaker], [fvg])

    assert setup.kind == "unicorn"
    assert setup.bottom == 103.0
    assert setup.top == 105.0


def test_zone_entry_prices_aggressive_is_the_near_zone_edge():
    df = make_bars([(100.0, 101.0, 99.0, 100.5)])
    bullish = OrderBlock(kind="ob", type="bullish", start_date=df.index[0], event_date=df.index[0], bottom=90.0, top=95.0)
    bearish = OrderBlock(kind="ob", type="bearish", start_date=df.index[0], event_date=df.index[0], bottom=90.0, top=95.0)

    assert zone_entry_prices(df, bullish)["aggressive"] == 95.0
    assert zone_entry_prices(df, bearish)["aggressive"] == 90.0


def test_zone_entry_prices_conservative_waits_for_a_confirmed_rejection_candle():
    df = make_bars([
        (100.0, 101.0, 99.0, 100.5),  # 0: zone's own origin bar
        (91.0, 99.0, 90.0, 98.0),     # 1: shallow wick into the zone -- doesn't qualify
        (96.0, 97.0, 90.0, 96.5),     # 2: deep wick, closes back above zone.bottom -- qualifies
    ])
    zone = OrderBlock(kind="ob", type="bullish", start_date=df.index[0], event_date=df.index[0], bottom=95.0, top=100.0)

    not_yet = zone_entry_prices(df.iloc[:2], zone)
    confirmed = zone_entry_prices(df, zone)

    assert not_yet["conservative"] is None
    assert confirmed["conservative"] == 96.5
