"""Option contracts in a ledger that otherwise counts shares.

`NFLX261002P69000` bought at 0.53 is 2 contracts over 100 underlying shares
each -- $106, not $1.06. These pin the arithmetic that distinction changes,
and, just as importantly, that it changes nothing for an equity.
"""

from datetime import date

import pandas as pd
import pytest

from market_lab.portfolio import ledger
from market_lab.portfolio.contracts import (
    STANDARD_OPTION_MULTIPLIER,
    contract_multiplier,
    parse_option_symbol,
)

PUT = "NFLX261002P69000"
CALL = "NFLX261002C76000"


def _trade(idx, ticker, side, day, shares, price, commission=0.0):
    return ledger.Trade(
        id=idx, ticker=ticker, side=side, trade_date=day,
        shares=shares, price=price, commission=commission,
    )


# ------------------------------------------------------------------ parsing
def test_an_occ_symbol_is_decoded():
    contract = parse_option_symbol(PUT)

    assert contract.root == "NFLX"
    assert contract.expiry == date(2026, 10, 2)
    assert contract.right == "P"
    # OCC encodes the strike in thousandths, and the broker strips the
    # leading zeros OCC would pad it with.
    assert contract.strike == pytest.approx(69.0)


@pytest.mark.parametrize("ticker", ["NFLX", "AAPL", "ZIP.AX", "BRK.B"])
def test_an_equity_is_not_an_option(ticker):
    assert parse_option_symbol(ticker) is None
    assert contract_multiplier(ticker) == 1


def test_six_digits_that_are_not_a_date_stay_an_equity():
    """The date is what separates an option from a ticker ending in digits;
    without checking it, any such ticker would silently gain a 100x.
    """
    assert parse_option_symbol("ABC991332C1000") is None
    assert contract_multiplier("ABC991332C1000") == 1


# ------------------------------------------------------------------- ledger
def test_cost_basis_counts_the_whole_contract():
    """The reported bug: 2 contracts at 0.53 is $106 of exposure."""
    _, position = ledger.replay_ticker([_trade(1, PUT, "BUY", "2026-09-21", 2, 0.53)])

    assert position.total_cost == pytest.approx(106.0)


def test_avg_cost_stays_in_quote_units():
    """It sits next to `last_price` in the holdings table, which is quoted
    per underlying share. Scaling it to 53.0 would make the pair
    incomparable and read as a 100x loss.
    """
    _, position = ledger.replay_ticker([_trade(1, PUT, "BUY", "2026-09-21", 2, 0.53)])

    assert position.avg_cost == pytest.approx(0.53)
    assert position.total_cost == pytest.approx(
        position.avg_cost * position.shares * STANDARD_OPTION_MULTIPLIER
    )


def test_realized_gain_counts_the_whole_contract():
    """Bought 2 at 0.45, sold at 0.70: 0.25 x 2 x 100."""
    _, position = ledger.replay_ticker([
        _trade(1, CALL, "BUY", "2026-09-21", 2, 0.45),
        _trade(2, CALL, "SELL", "2026-09-21", 2, 0.70),
    ])

    assert position.realized_gain == pytest.approx(50.0)
    assert position.status == "Closed"


def test_commission_is_money_already_and_is_not_multiplied():
    """Only quantity x price is in contract units; the fee is dollars."""
    _, position = ledger.replay_ticker(
        [_trade(1, PUT, "BUY", "2026-09-21", 2, 0.53, commission=1.50)]
    )

    assert position.total_cost == pytest.approx(107.50)


def test_the_transaction_rows_own_cash_flow_is_scaled():
    replayed, _ = ledger.replay_ticker([
        _trade(1, CALL, "BUY", "2026-09-21", 2, 0.45),
        _trade(2, CALL, "SELL", "2026-09-21", 2, 0.70),
    ])

    assert replayed[0].total_value == pytest.approx(90.0)
    assert replayed[1].total_value == pytest.approx(140.0)


def test_an_equity_is_unchanged():
    """Every figure measured before options existed must still read the
    same -- the multiplier is 1 and the arithmetic is untouched.
    """
    _, position = ledger.replay_ticker([
        _trade(1, "NFLX", "BUY", "2026-08-07", 3, 73.0),
        _trade(2, "NFLX", "SELL", "2026-08-18", 3, 78.3),
    ])

    assert position.realized_gain == pytest.approx(15.9)


def test_the_value_series_prices_contracts_whole():
    """Otherwise the performance chart understates an option position by
    99% on every date it was held.
    """
    series = ledger.compute_portfolio_value_series(
        {PUT: [_trade(1, PUT, "BUY", "2026-09-21", 2, 0.53)]},
        {PUT: pd.Series([0.24], index=pd.to_datetime(["2026-09-22"]))},
        [date(2026, 9, 22)],
    )

    assert series.iloc[0] == pytest.approx(48.0)
