"""Trading costs in the backtester.

Until now every figure this repo produced was gross -- no commission, no
spread, no slippage. `docs/research_rigour.md` measured what that was worth:
at 1:1 R the breakeven win rate is 50.9% on swing but 54.5% intraday at 5bp,
so roughly half the intraday setups flip sign once costs are paid.

The load-bearing test here is `test_zero_cost_changes_nothing`. Every number
in `probabilities.db`, `docs/STRATEGIES.md` and the registry notes was
measured before costs existed, and they all stay true only because the default
is zero and zero is a no-op.
"""

import pandas as pd
import pytest

from market_lab.strategies.trade_level import TradeLevel
from market_lab.strategies.vp_playbook.backtest.engine import simulate_trades


def _frame(rows: list[tuple]) -> pd.DataFrame:
    o, h, low, c = zip(*rows)
    return pd.DataFrame(
        {"open": o, "high": h, "low": low, "close": c, "volume": 1_000_000.0},
        index=pd.date_range("2026-01-01", periods=len(rows), freq="D"),
    )


def _winner():
    """A long filled at 100 that runs to its target at 110. ATR is 10, so the
    stop sits at 90 and the trade is worth exactly +1R gross.
    """
    rows = [(100, 101, 99, 100)] * 3 + [(100, 100.5, 99.5, 100)] + [(100, 112, 99, 111)] * 3
    df = _frame(rows)
    atr = pd.Series(10.0, index=df.index)
    level = TradeLevel(
        timestamp=df.index[2], price=100.0, direction="long", setup_kind="test",
    )
    return df, atr, level


def test_zero_cost_changes_nothing():
    """The default, and the reason every previously measured figure still
    reads the same.
    """
    df, atr, level = _winner()

    trades = simulate_trades(df, [level], atr)
    filled = [t for t in trades if t.exit_reason != "no_entry"]

    assert filled
    for t in filled:
        assert t.cost == 0.0
        assert t.r_multiple_net == pytest.approx(t.r_multiple)


def test_the_cost_is_charged_on_both_sides():
    """Basis points per side: a round trip pays on the entry notional and
    again on the exit notional.
    """
    df, atr, level = _winner()

    t = [x for x in simulate_trades(df, [level], atr, cost_bps=10.0) if x.exit_reason != "no_entry"][0]

    expected = (t.entry_price + t.exit_price) * 10.0 / 10_000.0
    assert t.cost == pytest.approx(expected)


def test_the_net_r_is_the_gross_r_less_the_cost_over_the_risk():
    """Worked by hand rather than against the code: entry 100, exit 110, stop
    90, so risk is 10 and gross R is +1.0. At 10bp the round trip costs
    (100 + 110) * 0.001 = 0.21, which is 0.021R, leaving 0.979.
    """
    df, atr, level = _winner()

    t = [x for x in simulate_trades(df, [level], atr, cost_bps=10.0) if x.exit_reason != "no_entry"][0]

    assert t.entry_price == pytest.approx(100.0)
    assert t.initial_stop_price == pytest.approx(90.0)
    assert t.r_multiple == pytest.approx(1.0)
    assert t.cost == pytest.approx(0.21)
    assert t.r_multiple_net == pytest.approx(0.979)


def test_a_cost_can_turn_a_winning_trade_negative():
    """The whole point. A trade that scraped a small gross profit is a loss
    once the round trip is paid for, and a backtest that never charges it
    reports an edge nobody could collect.
    """
    df, atr, level = _winner()

    cheap = [x for x in simulate_trades(df, [level], atr, cost_bps=1.0) if x.r_multiple is not None][0]
    dear = [x for x in simulate_trades(df, [level], atr, cost_bps=600.0) if x.r_multiple is not None][0]

    assert cheap.r_multiple_net > 0
    assert dear.r_multiple > 0 and dear.r_multiple_net < 0


def test_an_unfilled_level_is_charged_nothing():
    """No entry, no round trip. Charging it would tax a trade that never
    happened and drag every setup's expectancy down by its miss rate.
    """
    df = _frame([(100, 101, 99, 100)] * 8)
    atr = pd.Series(10.0, index=df.index)
    # Priced far below anything the bars reach, so it never fills.
    level = TradeLevel(timestamp=df.index[2], price=50.0, direction="long", setup_kind="test")

    trades = simulate_trades(df, [level], atr, cost_bps=50.0)

    assert [t.exit_reason for t in trades] == ["no_entry"]
    assert trades[0].cost == 0.0
    assert trades[0].r_multiple_net is None


def test_cost_scales_linearly_with_the_rate():
    df, atr, level = _winner()

    one = [x for x in simulate_trades(df, [level], atr, cost_bps=5.0) if x.r_multiple is not None][0]
    two = [x for x in simulate_trades(df, [level], atr, cost_bps=10.0) if x.r_multiple is not None][0]

    assert two.cost == pytest.approx(one.cost * 2)
