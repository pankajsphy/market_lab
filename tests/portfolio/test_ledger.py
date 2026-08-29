import pandas as pd
import pytest

from market_lab.portfolio import ledger
from market_lab.portfolio.ledger import OversellError, Trade


def _trade(id, ticker, side, trade_date, shares, price, commission=0.0):
    return Trade(id=id, ticker=ticker, side=side, trade_date=trade_date, shares=shares, price=price, commission=commission)


def test_single_buy_open_position():
    trades = [_trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0)]
    replayed, position = ledger.replay_ticker(trades)
    assert position.status == "Open"
    assert position.shares == 100
    assert position.avg_cost == 10.0
    assert position.total_cost == 1000.0
    assert position.realized_gain == 0.0
    assert replayed[0].realized_gain is None


def test_weighted_average_cost_across_two_buys():
    trades = [
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0),
        _trade(2, "AAA", "BUY", "2026-01-05", 100, 20.0),
    ]
    _, position = ledger.replay_ticker(trades)
    assert position.shares == 200
    assert position.total_cost == 3000.0
    assert position.avg_cost == 15.0


def test_partial_sell_realized_gain_and_avg_cost_unchanged():
    trades = [
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0),
        _trade(2, "AAA", "SELL", "2026-02-01", 40, 15.0),
    ]
    replayed, position = ledger.replay_ticker(trades)
    sell = replayed[1]
    # cost_basis = 40*10 = 400; proceeds = 40*15 = 600; realized = 200
    assert sell.realized_gain == pytest.approx(200.0)
    assert sell.realized_gain_pct == pytest.approx(50.0)
    assert position.shares == 60
    assert position.avg_cost == pytest.approx(10.0)  # unchanged by a sell
    assert position.total_cost == pytest.approx(600.0)
    assert position.realized_gain == pytest.approx(200.0)
    assert position.status == "Open"


def test_full_sell_closes_position_but_keeps_realized_gain():
    trades = [
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0),
        _trade(2, "AAA", "SELL", "2026-02-01", 100, 12.0),
    ]
    _, position = ledger.replay_ticker(trades)
    assert position.status == "Closed"
    assert position.shares == 0.0
    assert position.total_cost == 0.0
    assert position.realized_gain == pytest.approx(200.0)


def test_commission_reduces_sell_proceeds_and_increases_buy_cost():
    trades = [
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0, commission=5.0),
        _trade(2, "AAA", "SELL", "2026-02-01", 100, 12.0, commission=3.0),
    ]
    replayed, position = ledger.replay_ticker(trades)
    assert replayed[0].avg_cost_after == pytest.approx((1000.0 + 5.0) / 100)
    sell = replayed[1]
    # proceeds = 100*12 - 3 = 1197; cost_basis = 100*10.05 = 1005; realized = 192
    assert sell.total_value == pytest.approx(1197.0)
    assert sell.realized_gain == pytest.approx(192.0)


def test_oversell_raises():
    trades = [
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0),
        _trade(2, "AAA", "SELL", "2026-02-01", 150, 12.0),
    ]
    with pytest.raises(OversellError):
        ledger.replay_ticker(trades)


def test_trades_are_ordered_by_trade_date_not_insertion_order():
    # Inserted out of chronological order -- replay must sort by trade_date.
    trades = [
        _trade(2, "AAA", "SELL", "2026-02-01", 50, 15.0),
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0),
    ]
    _, position = ledger.replay_ticker(trades)
    assert position.shares == 50
    assert position.status == "Open"


def test_editing_a_past_trade_correctly_changes_downstream_realized_gain():
    original = [
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0),
        _trade(2, "AAA", "SELL", "2026-02-01", 100, 15.0),
    ]
    _, before = ledger.replay_ticker(original)
    assert before.realized_gain == pytest.approx(500.0)

    edited = [
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 12.0),  # buy price edited 10 -> 12
        _trade(2, "AAA", "SELL", "2026-02-01", 100, 15.0),
    ]
    _, after = ledger.replay_ticker(edited)
    assert after.realized_gain == pytest.approx(300.0)


def test_deleting_a_trade_recomputes_from_remaining_rows():
    trades = [
        _trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0),
        _trade(2, "AAA", "BUY", "2026-01-05", 100, 20.0),
        _trade(3, "AAA", "SELL", "2026-02-01", 100, 25.0),
    ]
    _, before = ledger.replay_ticker(trades)
    assert before.shares == 100
    assert before.avg_cost == pytest.approx(15.0)  # avg of the two buys

    # Delete the second buy -- position should now be based only on the first.
    remaining = [trades[0], trades[2]]
    _, after = ledger.replay_ticker(remaining)
    assert after.shares == 0.0
    assert after.status == "Closed"
    assert after.realized_gain == pytest.approx((25.0 - 10.0) * 100)


def test_compute_holdings_multiple_tickers():
    by_ticker = {
        "AAA": [_trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0)],
        "BBB": [
            _trade(2, "BBB", "BUY", "2026-01-01", 50, 5.0),
            _trade(3, "BBB", "SELL", "2026-01-15", 50, 6.0),
        ],
    }
    holdings = ledger.compute_holdings(by_ticker)
    by_symbol = {p.ticker: p for p in holdings}
    assert by_symbol["AAA"].status == "Open"
    assert by_symbol["BBB"].status == "Closed"
    assert by_symbol["BBB"].realized_gain == pytest.approx(50.0)


def test_group_trades_by_ticker_from_dataframe():
    df = pd.DataFrame(
        [
            {"id": 1, "ticker": "aaa", "side": "BUY", "trade_date": "2026-01-01", "shares": 10.0,
             "price": 1.0, "commission": 0.0, "note": None},
        ]
    )
    grouped = ledger.group_trades_by_ticker(df)
    assert list(grouped.keys()) == ["aaa"]
    assert grouped["aaa"][0].shares == 10.0


def test_compute_portfolio_value_series_basic():
    by_ticker = {
        "AAA": [_trade(1, "AAA", "BUY", "2026-01-01", 100, 10.0)],
    }
    prices = {
        "AAA": pd.Series(
            [10.0, 11.0, 12.0],
            index=pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]),
        )
    }
    dates = ["2026-01-01", "2026-01-02", "2026-01-03"]
    series = ledger.compute_portfolio_value_series(by_ticker, prices, dates)
    assert list(series.values) == pytest.approx([1000.0, 1100.0, 1200.0])


def test_compute_portfolio_value_series_before_first_buy_is_zero():
    by_ticker = {"AAA": [_trade(1, "AAA", "BUY", "2026-01-05", 100, 10.0)]}
    prices = {"AAA": pd.Series([10.0], index=pd.to_datetime(["2026-01-05"]))}
    dates = ["2026-01-01", "2026-01-05"]
    series = ledger.compute_portfolio_value_series(by_ticker, prices, dates)
    assert series.iloc[0] == 0.0
    assert series.iloc[1] == 1000.0


def test_compute_portfolio_value_series_handles_tz_aware_price_history():
    # yfinance-backed price history comes back tz-aware (exchange-local
    # midnight); as_of_dates are plain calendar dates -- this must not
    # raise a tz-naive/tz-aware comparison error.
    by_ticker = {"AAA": [_trade(1, "AAA", "BUY", "2026-01-01", 10, 10.0)]}
    prices = {
        "AAA": pd.Series(
            [10.0, 20.0],
            index=pd.to_datetime(["2026-01-01", "2026-01-02"]).tz_localize("Australia/Sydney"),
        )
    }
    series = ledger.compute_portfolio_value_series(by_ticker, prices, ["2026-01-02"])
    assert series.iloc[0] == pytest.approx(200.0)


def test_compute_portfolio_value_series_uses_asof_for_missing_dates():
    # Price history only has a Friday close; Saturday should fall back to it.
    by_ticker = {"AAA": [_trade(1, "AAA", "BUY", "2026-01-01", 10, 10.0)]}
    prices = {"AAA": pd.Series([10.0, 20.0], index=pd.to_datetime(["2026-01-02", "2026-01-09"]))}
    dates = ["2026-01-03"]  # a Saturday, no exact price -- should use 2026-01-02's close
    series = ledger.compute_portfolio_value_series(by_ticker, prices, dates)
    assert series.iloc[0] == pytest.approx(100.0)
