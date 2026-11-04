import pandas as pd
import pytest

from market_lab.options.backtest import catalog
from market_lab.options.backtest.packages import (
    PackageLeg, PackageRules, PackageStructure, PackageTrade, compare_targets, replay_trade, trade_columns,
    trades_from_frame,
)
from market_lab.options.payoff import extremes
from market_lab.options.positions import Leg, Position
from market_lab.portfolio.contracts import OptionContract

DAY = pd.Timestamp("2026-01-05T15:00Z")
EXPIRY = pd.Timestamp("2026-01-23T21:00Z")
BACK = pd.Timestamp("2026-02-20T21:00Z")
SESSIONS = pd.DataFrame({"open_at": ["2026-01-05T14:30Z"], "close_at": ["2026-01-05T21:00Z"]})


def trade(strikes: dict, *, expiries=None, quantity=1, spot=70.):
    expiries = expiries or {}
    legs = {name: PackageLeg(f"AAPL-{name}-{k}", k, expiries.get(name, EXPIRY)) for name, k in strikes.items()}
    return PackageTrade("t1", "AAPL", DAY, DAY + pd.Timedelta(minutes=3), spot, legs, quantity)


def quotes(t: PackageTrade, bids: dict, *, spread=.10, size=10):
    """One row per minute per leg: bids[role] is the bid path, ask = bid + spread."""
    rows = []
    for name, path in bids.items():
        for i, bid in enumerate(path):
            at = DAY + pd.Timedelta(minutes=i)
            rows.append({"timestamp": at, "contract": t.legs[name].contract, "bid": bid, "ask": bid + spread,
                         "bid_size": size, "ask_size": size})
    return pd.DataFrame(rows)


def replay(t, q, strategy, **rules):
    row, _ = replay_trade(q, SESSIONS, t, PackageStructure(strategy, **rules.pop("structure", {})),
                          PackageRules(**rules))
    return row


def test_a_bull_call_spread_buys_the_lower_strike_at_ask_and_sells_the_upper_at_bid():
    t = trade({"long": 70., "short": 75.})
    q = quotes(t, {"long": [2.0, 2.0, 2.0, 3.0], "short": [0.5, 0.5, 0.5, 0.9]})
    row = replay(t, q, "bull_call_spread", take_profit=5., fee_per_contract=.65)
    assert row["status"] == "closed" and row["package_exit_reason"] == "time_exit"
    assert row["long_entry_price"] == pytest.approx(2.10) and row["short_entry_price"] == pytest.approx(.50)
    # Exit sells the long at bid 3.00 and buys the short back at ask 1.00.
    assert row["long_exit_price"] == pytest.approx(3.0) and row["short_exit_price"] == pytest.approx(1.0)
    gross = (3.0 - 2.10) * 100 - (1.0 - .50) * 100
    assert row["net_pnl"] == pytest.approx(gross - 4 * .65)
    # Debit 1.60 + entry fees is the most a 5-wide debit spread can lose.
    assert row["max_expiry_loss"] == pytest.approx(160 + 2 * .65)
    assert row["capital_basis"] == pytest.approx(row["max_expiry_loss"])
    assert row["net_return"] == pytest.approx(row["net_pnl"] / row["max_expiry_loss"])


def test_a_credit_vertical_is_based_on_width_minus_credit():
    t = trade({"long": 75., "short": 70.})
    q = quotes(t, {"long": [0.5] * 4, "short": [2.0] * 4})
    row = replay(t, q, "bear_call_spread", take_profit=5., fee_per_contract=0.)
    credit = (2.0 - 0.6) * 100
    assert row["entry_credit_before_fees"] == pytest.approx(credit)
    assert row["max_expiry_loss"] == pytest.approx(500 - credit)


def test_the_basis_matches_the_payoff_module_for_an_iron_condor():
    strikes = {"long_put": 60., "short_put": 65., "short_call": 75., "long_call": 80.}
    t = trade(strikes)
    bids = {"long_put": [0.3] * 4, "short_put": [1.0] * 4, "short_call": [1.1] * 4, "long_call": [0.4] * 4}
    row = replay(t, quotes(t, bids), "iron_condor", take_profit=5., fee_per_contract=.65)
    fills = {"long_put": .4, "short_put": 1.0, "short_call": 1.1, "long_call": .5}
    signs = {"long_put": 1, "short_put": -1, "short_call": -1, "long_call": 1}
    legs = [Leg(kind="option", code=n, quantity=signs[n], price=fills[n],
                contract=OptionContract("AAPL", EXPIRY.date(), "P" if "put" in n else "C", strikes[n]))
            for n in strikes]
    worst = extremes(Position(symbol="AAPL", legs=legs)).max_loss
    assert row["max_expiry_loss"] == pytest.approx(-worst + 4 * .65)
    assert row["max_expiry_loss"] == pytest.approx(500 - 120 + 4 * .65)   # wing width minus credit, plus fees
    assert row["status"] == "closed"


def test_a_butterfly_sells_two_middle_contracts_per_unit():
    t = trade({"lower": 65., "middle": 70., "upper": 75.}, quantity=3)
    bids = {"lower": [5.5] * 4, "middle": [2.0] * 4, "upper": [0.4] * 4}
    row = replay(t, quotes(t, bids), "call_butterfly", take_profit=5., fee_per_contract=0.)
    assert (row["lower_quantity"], row["middle_quantity"], row["upper_quantity"]) == (3, 6, 3)
    debit = (5.6 + 0.5 - 2 * 2.0) * 100 * 3
    assert row["entry_cashflow"] == pytest.approx(-debit)
    assert row["max_expiry_loss"] == pytest.approx(debit)


def test_a_short_straddle_uses_reference_capital_because_its_loss_is_unlimited():
    t = trade({"call": 70., "put": 70.}, quantity=2)
    q = quotes(t, {"call": [2.0, 1.5, 1.2, 1.2], "put": [1.8, 1.6, 1.4, 1.4]})
    row = replay(t, q, "short_straddle", take_profit=.05, fee_per_contract=0.,
                 structure={"capital_basis": 1000.})
    assert row["expiry_loss_type"] == "unlimited" and row["max_expiry_loss"] is None
    assert row["capital_basis"] == 2000.
    # Bought back at the ask: minute 1 marks (1.6, 1.7) against (2.0, 1.8) sold is +$100, 5% of $2,000.
    assert row["package_exit_reason"] == "take_profit" and row["exit_at"] == DAY + pd.Timedelta(minutes=1)
    assert row["net_pnl"] == pytest.approx(((2.0 - 1.6) + (1.8 - 1.7)) * 100 * 2)


def test_a_calendar_is_based_on_its_debit_and_exits_before_the_near_expiry():
    near = pd.Timestamp("2026-01-05T15:02Z")   # the near leg expires inside the planned window
    t = PackageTrade("t1", "AAPL", DAY, DAY + pd.Timedelta(minutes=1), 70.,
                     {"short_front": PackageLeg("AAPL-C70-JAN", 70., near),
                      "long_back": PackageLeg("AAPL-C70-FEB", 70., BACK)})
    q = quotes(t, {"short_front": [1.0, 0.8, 0.8], "long_back": [3.0, 3.1, 3.1]})
    row = replay(t, q, "call_calendar", take_profit=5., fee_per_contract=0.)
    assert row["expiry_loss_type"] == "not_single_expiry"
    assert row["capital_basis"] == pytest.approx((3.1 - 1.0) * 100)
    assert row["planned_exit_deadline"] < near and row["expiry_at"] == near
    assert row["long_back_expiry_at"] == BACK


def test_a_calendar_entered_for_a_credit_is_skipped_with_the_reason():
    t = trade({"short_front": 70., "long_back": 70.}, expiries={"long_back": BACK})
    q = quotes(t, {"short_front": [3.0] * 4, "long_back": [1.0] * 4})
    row = replay(t, q, "call_calendar", fee_per_contract=0.)
    assert row["status"] == "skipped" and row["issue"] == "credit_entry"


@pytest.mark.parametrize("strategy, strikes, message", [
    ("bull_call_spread", {"long": 75., "short": 70.}, "long strike must be below short"),
    ("iron_condor", {"long_put": 60., "short_put": 66., "short_call": 65., "long_call": 80.}, "short_put strike must be below"),
    ("iron_butterfly", {"long_put": 60., "short_put": 69., "short_call": 70., "long_call": 80.}, "equal to"),
    ("long_straddle", {"call": 70., "put": 69.}, "equal to"),
    ("call_diagonal", {"short_front": 70., "long_back": 70.}, "different from"),
])
def test_strikes_that_do_not_make_the_named_strategy_are_refused(strategy, strikes, message):
    expiries = {"long_back": BACK} if catalog.get(strategy).time_spread else None
    t = trade(strikes, expiries=expiries)
    with pytest.raises(ValueError, match=message):
        replay(t, quotes(t, {n: [1.0] * 4 for n in strikes}), strategy)


def test_a_time_spread_needs_the_later_leg_to_expire_later():
    t = trade({"short_front": 70., "long_back": 70.}, expiries={"short_front": BACK, "long_back": EXPIRY})
    with pytest.raises(ValueError, match="expire after"):
        replay(t, quotes(t, {"short_front": [1.0] * 4, "long_back": [2.0] * 4}), "call_calendar")


def test_fixed_strategies_refuse_custom_counts_and_types():
    with pytest.raises(ValueError, match="fixes its contract counts"):
        PackageStructure("iron_condor", long_count=2)
    with pytest.raises(ValueError, match="fixes its option types"):
        PackageStructure("bull_call_spread", option_type="put")
    with pytest.raises(ValueError, match="Unknown strategy"):
        PackageStructure("jade_lizard")


def test_one_leg_without_an_exit_quote_keeps_the_whole_package_open():
    t = trade({"long": 70., "short": 75.})
    q = quotes(t, {"long": [2.0] * 4, "short": [0.5]})   # the short leg stops quoting after entry
    row = replay(t, q, "bull_call_spread", fee_per_contract=0., max_quote_age_seconds=30.)
    assert row["status"] == "incomplete" and row["net_pnl"] is None


def test_trades_round_trip_through_role_named_columns():
    required, optional = trade_columns("iron_condor")
    assert "short_call_contract" in required and "expiry_at" in required and "quantity" in optional
    assert "long_back_expiry" in trade_columns("put_calendar")[0]
    frame = pd.DataFrame([{"trade_id": "a", "symbol": "AAPL", "entry_at": DAY, "exit_at": DAY + pd.Timedelta(minutes=3),
                           "spot": 70., "expiry_at": EXPIRY, "long_contract": "L", "long_strike": 70.,
                           "short_contract": "S", "short_strike": 75., "quantity": 2.0, "earnings_at": ""}])
    (parsed,) = trades_from_frame(frame, "bull_call_spread")
    assert parsed.quantity == 2 and parsed.symbol == "US.AAPL" and parsed.legs["short"].contract == "S"
    with pytest.raises(ValueError, match="missing columns"):
        trades_from_frame(frame.drop(columns="short_strike"), "bull_call_spread")


def test_compare_targets_pairs_the_same_trades_across_targets():
    t = trade({"long": 70., "short": 75.})
    q = quotes(t, {"long": [2.0, 2.4, 2.6, 2.6], "short": [0.5, 0.6, 0.6, 0.6]})
    summary, ledger = compare_targets(q, [t], SESSIONS, structure=PackageStructure("bull_call_spread"),
                                      targets=(.10, .50), rules=PackageRules(fee_per_contract=0.))
    assert summary["return_basis_kind"] == "max_loss" and summary["roles"] == ["long", "short"]
    assert ledger.take_profit.tolist() == [.10, .50]
    assert ledger.paired_eligible.all()
