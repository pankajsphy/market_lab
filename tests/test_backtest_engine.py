import pandas as pd
import pytest

from tests.synth import make_bars, make_intraday_bars
from market_lab.strategies.vp_playbook.backtest.engine import Trade, default_stop_fn, default_target_fn, simulate_trades
from market_lab.strategies.vp_playbook.backtest.exit_rules import (
    Exit,
    AlternativeStopRule,
    BreakevenAtProgressRule,
    ExitState,
    FixedExitRule,
    LockInProfitAtProgressRule,
)
from market_lab.strategies.vp_playbook.backtest.report import summarize
from market_lab.strategies.vp_playbook.setups.base import TradeLevel


def _bar(*, high, low, close):
    return pd.Series({"open": close if open is None else open,
                      "high": high, "low": low, "close": close})


# ---------------------------------------------------------------------------
# Exit rules
# ---------------------------------------------------------------------------


def test_fixed_exit_rule_stop_target_and_tie():
    rule = FixedExitRule()
    state = ExitState(entry_price=100.0, direction="long", stop_price=98.0, target_price=104.0)

    assert rule.check(state, _bar(high=101.0, low=99.0, close=100.5)) is None
    assert rule.check(state, _bar(high=101.0, low=97.5, close=98.5)) == Exit("stop", 98.0)
    assert rule.check(state, _bar(high=104.5, low=99.5, close=104.2)) == Exit("target", 104.0)
    # both touched -> stop wins the tie
    assert rule.check(state, _bar(high=105.0, low=97.0, close=100.0)) == Exit("stop", 98.0)


def test_alternative_stop_rule_requires_a_close_through_not_just_a_touch():
    rule = AlternativeStopRule(catastrophic_multiplier=1.5)
    state = ExitState(entry_price=100.0, direction="long", stop_price=98.0, target_price=110.0)

    # dips to 97.5 (through the normal SL) but closes back above it -> no exit
    assert rule.check(state, _bar(high=100.2, low=97.5, close=98.5)) is None
    # closes below the normal SL -> exit, **at that close**. Booking it at the
    # untouched 98.0 stop would report this 1.1R loss as 1.0R, and a bar that
    # closed far below would be understated far worse.
    assert rule.check(state, _bar(high=98.4, low=97.6, close=97.8)) == Exit(
        "stop", 97.8, on_touch=False)


def test_alternative_stop_rule_catastrophic_backstop_exits_on_a_touch():
    rule = AlternativeStopRule(catastrophic_multiplier=1.5)
    state = ExitState(entry_price=100.0, direction="long", stop_price=98.0, target_price=110.0)
    # catastrophic = 100 - (100-98)*1.5 = 97.0. The point of this stop is that
    # it sits *further out* than the ordinary one, so pricing it at the
    # ordinary stop -- which is what the engine used to do -- erases the
    # difference it exists to create.
    assert rule.check(state, _bar(high=99.0, low=96.5, close=99.0)) == Exit("stop", 97.0)


def test_breakeven_rule_moves_stop_once_progress_reached():
    rule = BreakevenAtProgressRule(trigger_frac=0.75)
    state = ExitState(entry_price=100.0, direction="long", stop_price=95.0, target_price=110.0)

    assert rule.check(state, _bar(high=106.0, low=101.0, close=105.0)) is None  # below the 107.5 trigger
    assert rule.check(state, _bar(high=108.0, low=100.5, close=107.5)) is None  # reaches trigger, moves SL to 100
    assert state.stop_price == 100.0
    assert rule.check(state, _bar(high=101.0, low=99.0, close=99.5)) == Exit("stop", 100.0)


def test_lock_in_profit_rule_moves_stop_to_a_partial_gain():
    rule = LockInProfitAtProgressRule(trigger_frac=0.75, lock_in_frac=0.3)
    state = ExitState(entry_price=100.0, direction="long", stop_price=95.0, target_price=110.0)

    assert rule.check(state, _bar(high=108.0, low=103.5, close=107.5)) is None  # trigger 107.5 reached -> SL to 103
    assert state.stop_price == 103.0
    assert rule.check(state, _bar(high=104.0, low=102.5, close=103.5)) == Exit("stop", 103.0)


# ---------------------------------------------------------------------------
# simulate_trades
# ---------------------------------------------------------------------------


def _level(timestamp, price=100.0, direction="long"):
    return TradeLevel(timestamp=timestamp, price=price, direction=direction, setup_kind="volume_accumulation")


def test_simulate_trades_wins_on_target_touch():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.0),  # level's own timestamp bar
        (100.0, 100.1, 99.9, 100.0),  # entry touch (level.price=100.0 is within [99.9,100.1])
        (100.0, 101.0, 99.9, 100.8),  # touches target (101.0, since ATR=1.0)
    ])
    atr = pd.Series(1.0, index=df.index)
    level = _level(df.index[0])

    [trade] = simulate_trades(df, [level], atr, stop_fn=default_stop_fn, target_fn=default_target_fn)

    assert trade.entry_date == df.index[1]
    assert trade.entry_price == 100.0
    assert trade.initial_stop_price == 99.0
    assert trade.target_price == 101.0
    assert trade.exit_reason == "target"
    assert trade.exit_price == 101.0
    assert trade.r_multiple == pytest.approx(1.0)


def test_simulate_trades_loses_on_stop_touch():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.1, 99.9, 100.0),  # entry
        (100.0, 100.2, 98.5, 98.7),  # touches stop (99.0)
    ])
    atr = pd.Series(1.0, index=df.index)
    level = _level(df.index[0])

    [trade] = simulate_trades(df, [level], atr)

    assert trade.exit_reason == "stop"
    assert trade.exit_price == 99.0
    assert trade.r_multiple == pytest.approx(-1.0)


def test_simulate_trades_no_entry_when_price_never_returns_to_the_level():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.0),
        (100.5, 100.8, 100.4, 100.7),  # never trades back down to 100.0
        (100.7, 101.0, 100.6, 100.9),
    ])
    atr = pd.Series(1.0, index=df.index)
    level = _level(df.index[0])

    [trade] = simulate_trades(df, [level], atr, max_wait_bars=2)

    assert trade.exit_reason == "no_entry"
    assert trade.entry_price is None
    assert trade.r_multiple is None


def test_simulate_trades_times_out_at_the_last_close():
    df = make_bars([
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.1, 99.9, 100.0),  # entry
        (100.0, 100.3, 99.8, 100.1),  # neither stop nor target touched
    ])
    atr = pd.Series(1.0, index=df.index)
    level = _level(df.index[0])

    [trade] = simulate_trades(df, [level], atr)

    assert trade.exit_reason == "timeout"
    assert trade.exit_date == df.index[-1]
    assert trade.exit_price == 100.1
    assert trade.r_multiple == pytest.approx(0.1)


# ---------------------------------------------------------------------------
# flat_at_session_close (intraday horizons)
# ---------------------------------------------------------------------------


def _two_quiet_sessions():
    """Two 3-bar sessions where price touches the level on session 1 bar 2 and
    then goes nowhere -- neither stop nor target is ever reached, on either day.
    """
    quiet = [
        (100.0, 100.2, 99.8, 100.0),
        (100.0, 100.1, 99.9, 100.0),  # entry: the level's price is inside this range
        (100.0, 100.3, 99.8, 100.1),
    ]
    return make_intraday_bars([quiet, quiet])


def test_flat_at_session_close_exits_at_the_entry_sessions_last_bar():
    df = _two_quiet_sessions()
    atr = pd.Series(1.0, index=df.index)
    level = _level(df.index[0])

    [trade] = simulate_trades(df, [level], atr, flat_at_session_close=True)

    assert trade.exit_reason == "session_close"
    assert trade.exit_date == df.index[2]  # last bar of day 1, not of the frame
    assert trade.exit_date.date() == trade.entry_date.date()
    assert trade.exit_price == 100.1


def test_without_the_flag_the_same_trade_runs_into_the_next_session():
    df = _two_quiet_sessions()
    atr = pd.Series(1.0, index=df.index)
    level = _level(df.index[0])

    [trade] = simulate_trades(df, [level], atr)

    assert trade.exit_reason == "timeout"
    assert trade.exit_date == df.index[-1]
    assert trade.exit_date.date() > trade.entry_date.date()


def test_session_close_does_not_pre_empt_a_stop_or_target_within_the_session():
    df = make_intraday_bars([
        [
            (100.0, 100.2, 99.8, 100.0),
            (100.0, 100.1, 99.9, 100.0),  # entry
            (100.0, 101.5, 99.9, 101.2),  # target (entry + 1x ATR) touched
            (100.0, 100.1, 99.9, 100.0),
        ],
    ])
    atr = pd.Series(1.0, index=df.index)

    [trade] = simulate_trades(df, [_level(df.index[0])], atr, flat_at_session_close=True)

    assert trade.exit_reason == "target"


def test_summarize_counts_session_closes_apart_from_timeouts():
    df = _two_quiet_sessions()
    atr = pd.Series(1.0, index=df.index)

    report = summarize(simulate_trades(df, [_level(df.index[0])], atr, flat_at_session_close=True))

    assert report.session_closes == 1
    assert report.timeouts == 0


# ---------------------------------------------------------------------------
# report.summarize
# ---------------------------------------------------------------------------


def _trade(r_multiple, *, entry=100.0, stop=99.0, target=101.0, exit_reason="target"):
    return Trade(
        level=_level("t"),
        entry_date="entry",
        entry_price=entry,
        initial_stop_price=stop,
        target_price=target,
        exit_date="exit",
        exit_price=None,
        exit_reason=exit_reason,
        r_multiple=r_multiple,
    )


def test_summarize_win_rate_and_expectancy():
    trades = [_trade(1.0), _trade(1.0), _trade(-1.0), Trade(
        level=_level("t"), entry_date=None, entry_price=None, initial_stop_price=None,
        target_price=None, exit_date=None, exit_price=None, exit_reason="no_entry", r_multiple=None,
    )]

    report = summarize(trades)

    assert report.total_levels == 4
    assert report.entered_trades == 3
    assert report.no_entry == 1
    assert report.wins == 2
    assert report.losses == 1
    assert report.win_rate == pytest.approx(2 / 3)
    assert report.avg_r_multiple == pytest.approx(1 / 3)
    assert report.total_r_multiple == pytest.approx(1.0)
    assert report.planned_rrr_avg == pytest.approx(1.0)  # (101-100)/(100-99) == 1.0 for every trade


def test_summarize_max_drawdown_tracks_the_worst_peak_to_trough_dip():
    # equity curve (cumulative R): -1, -2, -1, 2  -> worst dip is -2 (from a starting peak of 0)
    trades = [_trade(-1.0), _trade(-1.0), _trade(1.0), _trade(3.0)]

    report = summarize(trades)

    assert report.max_drawdown_r == pytest.approx(-2.0)


# ---------------------------------------------------------------------------
# Execution realism: the entry bar, and what a stop actually fills at.
#
# Both of these were found by review, reproduced, and fixed. They shared a
# root cause -- an exit rule returned a *reason* and the engine supplied the
# price -- and both biased results the same way, which is the direction that
# flatters the strategy.
# ---------------------------------------------------------------------------

def _ohlc(rows) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="D")
    frame = pd.DataFrame(rows, index=idx, columns=["open", "high", "low", "close"])
    return frame.assign(volume=1000)


def _one(df, *, stop, target, rule=None, price=100.0):
    level = TradeLevel(timestamp=df.index[0], price=price, direction="long", setup_kind="probe")
    return simulate_trades(
        df, [level], pd.Series(1.0, index=df.index), exit_rule=rule,
        stop_fn=lambda *a: stop, target_fn=lambda *a: target,
    )[0]


def test_a_stop_hit_on_the_entry_bar_is_not_missed():
    """The bar that fills the entry can also blow through the stop -- the fill
    happens *inside* it. Checking only from the next bar recorded this exact
    trade as a +2R winner: entered at 100 on a bar that traded to 98, stop at
    99, and the target reached two bars later."""
    df = _ohlc([
        [100, 101, 99, 100],      # the level's own bar
        [100, 100.5, 98, 100],    # fills at 100, then trades to 98
        [100, 103, 100, 103],     # would have reached the 102 target
        [103, 104, 102, 103],
    ])

    trade = _one(df, stop=99.0, target=102.0)

    assert trade.exit_reason == "stop"
    assert trade.r_multiple == pytest.approx(-1.0)


def test_the_entry_bar_resolves_a_tie_the_same_way_every_other_bar_does():
    """Both levels inside the entry bar. Intrabar order is unknowable from
    OHLC, so the stop wins -- the same convention `FixedExitRule` already
    applies everywhere else, and the one that does not flatter the result."""
    df = _ohlc([
        [100, 101, 99, 100],
        [100, 103, 98, 100],      # touches the 102 target *and* the 99 stop
        [100, 101, 99, 100],
    ])

    assert _one(df, stop=99.0, target=102.0).exit_reason == "stop"


def test_a_catastrophic_stop_is_priced_where_it_actually_exits():
    """Its whole purpose is to sit further out than the ordinary stop, so
    booking it at the ordinary one erases the difference it exists to create.
    Here the close never breaks the ordinary stop, so the catastrophic touch
    is the only trigger -- and it is a 1.5R loss, not the 1.0R once recorded."""
    df = _ohlc([
        [100, 101, 99.5, 100],
        [100, 100.5, 99.6, 100],
        [100, 100.2, 98.0, 99.5],   # low 98 <= catastrophic 98.5; closes above the stop
        [99.5, 100, 99, 99.5],
    ])

    trade = _one(df, stop=99.0, target=105.0, rule=AlternativeStopRule(catastrophic_multiplier=1.5))

    assert trade.exit_price == pytest.approx(98.5)
    assert trade.r_multiple == pytest.approx(-1.5)


def test_a_close_triggered_stop_fills_at_that_close():
    """`AlternativeStopRule` waits for a close beyond the stop. The close is
    the fill -- a bar closing at 97 through a 99 stop is a 3R loss, and
    pricing it at the stop would report 1R."""
    df = _ohlc([
        [100, 101, 99.5, 100],
        [100, 100.5, 99.6, 100],
        [100, 100.1, 97.0, 97.0],   # closes far through the stop, above catastrophic? no --
        [97, 98, 96, 97],
    ])

    trade = _one(df, stop=99.0, target=105.0, rule=AlternativeStopRule(catastrophic_multiplier=5.0))

    assert trade.exit_price == pytest.approx(97.0)
    assert trade.r_multiple == pytest.approx(-3.0)


def test_a_stop_gapped_through_fills_at_the_open_not_the_stop():
    """A level can only be traded at if price traded there. When a bar opens
    already below the stop the fill is the open, and that gap is the whole
    reason stops are not guarantees."""
    df = _ohlc([
        [100, 101, 99.5, 100],
        [100, 100.5, 99.6, 100],
        [97, 97.5, 96, 97],         # opens 2 points below the 99 stop
        [97, 98, 96, 97],
    ])

    trade = _one(df, stop=99.0, target=105.0)

    assert trade.exit_price == pytest.approx(97.0)
    assert trade.r_multiple == pytest.approx(-3.0)


def test_the_entry_bars_own_open_is_not_treated_as_a_gap():
    """The position does not exist at the entry bar's open, so that open says
    nothing about the fill -- only the level itself is defensible there.
    Without this the entry-bar check would invent losses on any bar that
    happened to open low and then rally into the entry."""
    df = _ohlc([
        [100, 101, 99, 100],
        [95, 100.5, 94, 100],       # opens at 95, but entry is at 100 and the stop is 99
        [100, 101, 99.5, 100],
    ])

    trade = _one(df, stop=99.0, target=102.0)

    # The bar did trade to 94, so it is a stop -- but at 99, not at the 95 open.
    assert trade.exit_reason == "stop"
    assert trade.exit_price == pytest.approx(99.0)


def test_a_target_reached_on_the_entry_bar_is_not_booked_as_a_win():
    """The asymmetry that makes the entry-bar check honest.

    A long filled at 100 on a bar whose high was 103 may well have printed
    that high *before* the dip that filled it. OHLC cannot say. Treating the
    stop and the target the same way here is not neutral -- it hands the
    strategy every ambiguous bar. Measured: doing so moved 179 trades from
    loss to win across the sweep and nearly doubled total R, which is a larger
    bias than the one the entry-bar check was added to remove.
    """
    df = _ohlc([
        [100, 101, 99.5, 100],
        [103, 103.5, 99.8, 100],    # high 103 clears the 102 target; fills at 100
        [100, 100.5, 100, 100],
        [100, 100.5, 100, 100],
    ])

    trade = _one(df, stop=99.0, target=102.0)

    assert trade.exit_reason != "target"


def test_an_adverse_entry_bar_is_still_honoured():
    """The other half: the stop side of the same ambiguity is taken, because
    assuming the worst ordering is the safe reading rather than the flattering
    one. Without this the original bug is back."""
    df = _ohlc([
        [100, 101, 99.5, 100],
        [100, 100.5, 98, 100],
        [100, 103, 100, 103],
        [103, 104, 102, 103],
    ])

    assert _one(df, stop=99.0, target=102.0).exit_reason == "stop"


def test_the_entry_bar_cannot_advance_a_trailing_stop():
    """`BreakevenAtProgressRule` moves the stop to entry once price has run
    most of the way to target. On the entry bar that progress cannot be timed,
    so allowing it would turn a genuine loss into a breakeven on exactly the
    bars where we know least."""
    df = _ohlc([
        [100, 101, 99.5, 100],
        [100, 108.0, 99.2, 100],   # reaches the 107.5 trigger *and* dips to 99.2
        [100, 100.5, 94, 95],      # then falls hard
        [95, 95.5, 94, 95],
    ])

    trade = _one(df, stop=99.0, target=110.0, rule=BreakevenAtProgressRule(trigger_frac=0.75))

    # Stopped at the original 99, not rescued to breakeven at 100.
    assert trade.exit_price == pytest.approx(99.0)
    assert trade.r_multiple == pytest.approx(-1.0)
