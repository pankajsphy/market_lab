import pandas as pd

from market_lab.core.pd_array import find_fair_value_gaps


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
