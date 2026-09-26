import pandas as pd

from tests.synth import make_bars
from market_lab.strategies.vp_playbook.setups import price_action
from market_lab.strategies.vp_playbook.setups.base import TradeLevel


def _flat_atr(df, value=1.0):
    return pd.Series(value, index=df.index)


# ---------------------------------------------------------------------------
# Strategy 1: Support becoming resistance (and vice versa)
# ---------------------------------------------------------------------------


def test_sr_flip_support_breaks_and_flips_to_resistance():
    df = make_bars([
        (101.0, 101.2, 100.8, 101.0),
        (101.0, 101.1, 99.0, 99.2),
        (99.2, 100.0, 99.5, 99.8),
        (99.8, 102.5, 99.7, 102.3),
        (102.3, 102.4, 101.5, 101.8),
        (100.0, 100.5, 97.0, 100.4),  # pivot: strong swing low
        (100.4, 101.0, 99.8, 99.5),  # confirms "strong" (moved 2.5 >= 1*ATR)
        (99.5, 102.0, 99.4, 101.8),
        (101.8, 103.0, 101.5, 102.9),
        (102.9, 103.0, 100.0, 100.2),
        (100.2, 100.3, 96.5, 96.6),  # breaks the 97.0 support
        (96.6, 96.8, 96.0, 96.2),  # confirm bar 1
        (96.2, 96.4, 95.8, 96.0),  # confirm bar 2 -> flip confirmed here
    ])
    atr = _flat_atr(df, 2.0)

    [level] = price_action.sr_flip(df, atr, swing_lookback=1, confirm_bars=2)

    assert level.setup_kind == "sr_flip"
    assert level.direction == "short"
    assert level.price == 97.0
    assert level.window_start == df.index[5]
    assert level.timestamp == df.index[12]
    assert level.metadata["original_role"] == "support"


def test_sr_flip_empty_when_the_level_never_breaks():
    df = make_bars([
        (101.0, 101.2, 100.8, 101.0),
        (101.0, 101.1, 99.0, 99.2),
        (99.2, 100.0, 99.5, 99.8),
        (99.8, 102.5, 99.7, 102.3),
        (102.3, 102.4, 101.5, 101.8),
        (100.0, 100.5, 97.0, 100.4),  # pivot
        (100.4, 101.0, 99.8, 99.5),
        (99.5, 102.0, 99.4, 101.8),
        (101.8, 103.0, 101.5, 102.9),
        (102.9, 103.5, 102.5, 103.2),  # stays well above 97.0 -- never breaks
    ])
    atr = _flat_atr(df, 2.0)

    assert price_action.sr_flip(df, atr, swing_lookback=1, confirm_bars=2) == []


# ---------------------------------------------------------------------------
# Strategy 6: Daily/weekly high and low
# ---------------------------------------------------------------------------


def test_daily_high_flips_to_support_after_confirmed_break():
    df = make_bars([
        (100.0, 101.0, 99.0, 100.5, 100),  # day 0: high 101.0, low 99.0
        (100.5, 100.8, 100.2, 100.5, 100),
        (100.5, 101.6, 100.4, 101.5, 100),  # breaks day 0's high (101.0)
        (101.5, 101.8, 101.3, 101.6, 100),  # confirm 1
        (101.6, 101.9, 101.4, 101.7, 100),  # confirm 2 -> flip confirmed
    ])
    atr = _flat_atr(df)

    levels = price_action.daily_weekly_high_low_flip(df, atr, period="D", confirm_bars=2)
    matches = [lv for lv in levels if lv.price == 101.0]

    assert len(matches) == 1
    [level] = matches
    assert level.direction == "long"
    assert level.setup_kind == "daily_high_low_flip"
    assert level.timestamp == df.index[4]
    assert level.metadata["original_role"] == "resistance"


def test_daily_high_low_flip_empty_when_nothing_breaks():
    df = make_bars([
        (100.0, 101.0, 99.0, 100.5, 100),
        (100.5, 100.8, 100.2, 100.5, 100),
        (100.5, 100.9, 100.3, 100.6, 100),
    ])
    atr = _flat_atr(df)

    assert price_action.daily_weekly_high_low_flip(df, atr, period="D", confirm_bars=2) == []


# ---------------------------------------------------------------------------
# Strategy 2: Open-drive
# ---------------------------------------------------------------------------


def test_open_drive_detects_a_one_sided_session_open_push():
    df = make_bars(
        [
            (100.0, 100.3, 99.9, 100.2),
            (100.2, 100.8, 100.1, 100.7),
            (100.7, 101.6, 100.6, 101.5),
        ],
        start="2026-01-01",
        freq="h",
    )
    atr = _flat_atr(df)

    [level] = price_action.open_drive(df, atr, drive_bars=3, drive_atr_mult=1.5)

    assert level.setup_kind == "open_drive"
    assert level.direction == "long"
    assert level.price == 100.0
    assert level.window_start == df.index[0]
    assert level.timestamp == df.index[2]


def test_open_drive_empty_when_a_bar_pulls_back():
    df = make_bars(
        [
            (100.0, 100.3, 99.9, 100.2),
            (100.7, 100.8, 100.1, 100.1),  # closes red -- breaks the one-directional requirement
            (100.1, 101.6, 100.0, 101.5),
        ],
        start="2026-01-01",
        freq="h",
    )
    atr = _flat_atr(df)

    assert price_action.open_drive(df, atr, drive_bars=3, drive_atr_mult=1.5) == []


# ---------------------------------------------------------------------------
# Strategy 4/5: Session Open / Daily Open
# ---------------------------------------------------------------------------


def test_session_open_levels_the_configured_hour_with_move_direction():
    df = make_bars(
        [
            (100.0, 100.2, 99.9, 100.1),  # hour 0 -> "asian" session open
            (100.1, 100.4, 100.0, 100.3),
            (100.3, 100.6, 100.2, 100.5),
            (100.5, 100.9, 100.4, 100.8),
        ],
        start="2026-01-01 00:00",
        freq="h",
    )

    [level] = price_action.session_open(df, confirm_bars=3)

    assert level.setup_kind == "session_open"
    assert level.direction == "long"
    assert level.price == 100.0
    assert level.timestamp == df.index[3]
    assert level.metadata["session_name"] == "asian"


def test_daily_open_levels_the_sessions_first_bar():
    df = make_bars(
        [
            (100.0, 100.2, 99.9, 100.1),
            (100.1, 100.3, 100.0, 100.2),
            (100.2, 100.4, 100.1, 100.3),
            (100.3, 100.5, 100.2, 100.4),
            (100.4, 100.6, 100.3, 100.5),
        ],
        start="2026-01-01 00:00",
        freq="h",
    )

    [level] = price_action.daily_open(df, confirm_bars=3)

    assert level.setup_kind == "daily_open"
    assert level.direction == "long"
    assert level.price == 100.0
    assert level.timestamp == df.index[3]


# ---------------------------------------------------------------------------
# Strategy 3: AB = CD
# ---------------------------------------------------------------------------


def test_bullish_ab_cd_projects_d_below_c():
    df = make_bars([
        (105.0, 105.2, 104.8, 105.0),
        (105.0, 110.0, 104.9, 109.5),  # A: swing high 110.0
        (109.5, 109.8, 105.0, 105.2),
        (105.2, 105.5, 100.0, 100.3),  # B: swing low 100.0
        (100.3, 103.0, 100.5, 102.8),
        (102.8, 106.0, 102.5, 105.8),  # C: swing high 106.0 (retraces 60% of A->B)
        (105.8, 105.9, 103.0, 103.5),
        (103.5, 103.6, 97.0, 97.2),
        (97.2, 98.0, 96.5, 97.8),
    ])

    [level] = price_action.ab_cd(df, swing_lookback=1, min_retracement=0.5)

    assert level.setup_kind == "ab_cd"
    assert level.direction == "long"
    assert level.price == 96.0  # C(106.0) - leg(A-B=10.0)
    assert level.window_start == df.index[1]
    # C prints at index 5 but a centred swing window cannot see it until index
    # 6, and the backtester treats `timestamp` as "tradeable strictly after
    # this" -- so dating it at C would hand the level to a backtest a bar
    # before it could have been recognised. C itself stays in metadata.
    assert level.timestamp == df.index[6]
    assert level.metadata["c_date"] == df.index[5]
    assert level.metadata == {"a_price": 110.0, "b_price": 100.0, "c_price": 106.0,
                              "c_date": df.index[5]}


def test_ab_cd_skipped_when_retracement_too_shallow():
    df = make_bars([
        (105.0, 105.2, 104.8, 105.0),
        (105.0, 110.0, 104.9, 109.5),  # A: 110.0
        (109.5, 109.8, 105.0, 105.2),
        (105.2, 105.5, 100.0, 100.3),  # B: 100.0
        (100.3, 102.0, 100.5, 101.8),
        (101.8, 103.0, 101.5, 102.8),  # C: only 30% retracement
        (102.8, 102.9, 101.0, 101.2),
        (101.2, 101.3, 95.0, 95.2),
        (95.2, 96.0, 94.5, 95.8),
    ])

    assert price_action.ab_cd(df, swing_lookback=1, min_retracement=0.5) == []


# ---------------------------------------------------------------------------
# add_confluences
# ---------------------------------------------------------------------------


def test_add_confluences_tags_matching_confirmations_only():
    level = TradeLevel(timestamp="t", price=100.0, direction="long", setup_kind="volume_accumulation")
    matching = TradeLevel(timestamp="t2", price=100.03, direction="long", setup_kind="sr_flip")
    wrong_direction = TradeLevel(timestamp="t3", price=100.02, direction="short", setup_kind="daily_open")
    too_far = TradeLevel(timestamp="t4", price=101.0, direction="long", setup_kind="open_drive")

    [result] = price_action.add_confluences([level], [matching, wrong_direction, too_far], price_tolerance=0.05)

    assert result.confluences == ["sr_flip"]
    assert level.confluences == []  # original untouched -- add_confluences returns copies


def test_an_ab_cd_level_is_not_tradeable_before_its_pivot_could_be_seen():
    """The lookahead this convention used to allow.

    `find_swings` centres its window, so pivot C at bar t is invisible until
    bar t + lookback. Dating the level at C made it available during exactly
    the bars the setup is about -- the retrace from C toward D -- using a
    pivot nobody could yet have identified. With lookback 3 that is three
    free bars of hindsight on every level.
    """
    df = make_bars([
        (105.0, 105.2, 104.8, 105.0),
        (105.0, 110.0, 104.9, 109.5),   # A
        (109.5, 109.8, 105.0, 105.2),
        (105.2, 105.5, 100.0, 100.3),   # B
        (100.3, 103.0, 100.5, 102.8),
        (102.8, 106.0, 102.5, 105.8),   # C at index 5
        (105.8, 105.9, 103.0, 103.5),
        (103.5, 103.6, 97.0, 97.2),
        (97.2, 98.0, 96.5, 97.8),
        (97.8, 98.5, 97.0, 98.0),
    ])

    [level] = price_action.ab_cd(df, swing_lookback=1, min_retracement=0.5)

    c_position = list(df.index).index(level.metadata["c_date"])
    known_position = list(df.index).index(level.timestamp)

    # Exactly `swing_lookback` bars of hindsight removed. At the production
    # default of 3 it is three bars per level.
    assert known_position == c_position + 1


def test_an_ab_cd_whose_pivot_is_never_confirmed_is_not_emitted():
    """A C in the last few bars of the frame was never tradeable -- the bars
    that would have confirmed it do not exist yet. Emitting it dated at C is
    how the lookahead produced levels that could not have been acted on at
    all."""
    # C is the last bar that could be a pivot, and nothing follows to confirm
    # it -- with lookback 1 the confirming bar would be index 6, past the end.
    df = make_bars([
        (105.0, 105.2, 104.8, 105.0),
        (105.0, 110.0, 104.9, 109.5),   # A
        (109.5, 109.8, 105.0, 105.2),
        (105.2, 105.5, 100.0, 100.3),   # B
        (100.3, 103.0, 100.5, 102.8),
        (102.8, 106.0, 102.5, 105.8),   # C at index 5, the final bar
    ])

    assert price_action.ab_cd(df, swing_lookback=1, min_retracement=0.5) == []
