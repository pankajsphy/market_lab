import pandas as pd

from market_lab.core.structure import (
    StructureEvent,
    SwingPoint,
    classify_structural_protection,
    compute_previous_week_high_low,
    find_swing_failure_patterns,
)
from tests.synth import make_bars


def _bars_starting(start, n):
    idx = pd.date_range(start, periods=n, freq="D")
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000},
        index=idx,
    )


def test_returns_the_most_recent_fully_completed_weeks_high_low():
    # Week 1: Mon 2026-01-05 .. Fri 2026-01-09 -- high=112, low=97.
    week1 = make_bars(
        [
            (100, 110, 100, 105),
            (100, 111, 101, 106),
            (100, 112, 99, 107),
            (100, 109, 98, 104),
            (100, 108, 97, 103),
        ],
        start="2026-01-05",
        freq="D",
    )
    # Week 2 (current, only partially through) -- must NOT be picked, even
    # though its high/low (121/114) differ from week 1's.
    week2 = make_bars(
        [
            (100, 120, 116, 118),
            (100, 121, 115, 119),
            (100, 119, 114, 117),
        ],
        start="2026-01-12",
        freq="D",
    )
    df = pd.concat([week1, week2])

    result = compute_previous_week_high_low(df)

    assert result.high == 112
    assert result.low == 97
    assert result.week_start == df.index[0]
    assert result.week_end == df.index[4]


def test_returns_none_when_data_spans_only_one_week():
    df = _bars_starting("2026-01-05", 5)  # Mon-Fri, one ISO week only

    assert compute_previous_week_high_low(df) is None


def test_returns_none_on_empty_dataframe():
    df = _bars_starting("2026-01-05", 0)

    assert compute_previous_week_high_low(df) is None


def test_structural_protection_flags_a_high_whose_supporting_low_already_broke():
    swings = [
        SwingPoint(date=pd.Timestamp("2026-01-01"), type="L", price=90.0),
        SwingPoint(date=pd.Timestamp("2026-01-02"), type="H", price=110.0),
        SwingPoint(date=pd.Timestamp("2026-01-03"), type="L", price=95.0),
        SwingPoint(date=pd.Timestamp("2026-01-04"), type="H", price=120.0),
    ]
    # The higher-low at 01-03 gets broken (a ChoCH) before the next high forms.
    events = [
        StructureEvent(
            date=pd.Timestamp("2026-01-03T12:00"), price=95.0, label="ChoCH",
            direction="bearish", level_date=pd.Timestamp("2026-01-03"),
        ),
    ]

    labels = classify_structural_protection(swings, events)

    assert labels == ["strong", "strong", "strong", "weak"]


def test_structural_protection_defaults_strong_when_nothing_broke():
    swings = [
        SwingPoint(date=pd.Timestamp("2026-01-01"), type="L", price=90.0),
        SwingPoint(date=pd.Timestamp("2026-01-02"), type="H", price=110.0),
    ]

    assert classify_structural_protection(swings, events=[]) == ["strong", "strong"]


def _sfp_fixture():
    df = make_bars(
        [
            (100, 101, 90, 100),   # 0: L swing pivot at 90
            (100, 105, 99, 102),   # 1
            (100, 110, 99, 105),   # 2: H swing pivot at 110
            (100, 104, 95, 100),   # 3
            (100, 103, 96, 100),   # 4
            (100, 112, 100, 108),  # 5: wicks above 110, closes back at 108 -> bearish SFP
            (100, 106, 100, 103),  # 6: does not re-break 110 -> confirms bar 5's SFP
            (100, 101, 84, 88),    # 7: genuine close-through of the 90 low -- not an SFP
        ],
    )
    swings = [
        SwingPoint(date=df.index[0], type="L", price=90.0),
        SwingPoint(date=df.index[2], type="H", price=110.0),
    ]
    return df, swings


def test_finds_a_bearish_sfp_sweeping_a_prior_swing_high_and_confirms_it():
    df, swings = _sfp_fixture()

    sfps = find_swing_failure_patterns(df, swings)

    bearish = [s for s in sfps if s.type == "bearish"]
    assert len(bearish) == 1
    sfp = bearish[0]
    assert sfp.date == df.index[5]
    assert sfp.swept_level == 110.0
    assert sfp.swept_swing_date == df.index[2]
    assert sfp.confirmed is True
    assert 0.0 < sfp.close_back_ratio < 1.0


def test_a_genuine_close_through_is_not_flagged_as_an_sfp():
    df, swings = _sfp_fixture()

    sfps = find_swing_failure_patterns(df, swings)

    assert not [s for s in sfps if s.type == "bullish"]
