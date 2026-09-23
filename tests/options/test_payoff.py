"""Payoff at expiry: exact, model-free arithmetic.

Every expected value here is hand-checkable from the position alone. That is
the point of testing this layer separately -- it involves no volatility, no
rate and no distribution, so a failure is an arithmetic bug and nothing else.

**Breakevens and extremes are asserted exactly.** A grid-sampled
implementation passes "roughly the right shape" tests and still reports a max
loss that is off by whatever fell between two sample points. These fail it.
"""

from datetime import date

import pytest

from market_lab.options.payoff import breakevens, expiry_payoff, extremes, net_greeks, profile
from market_lab.options.positions import Leg, Position, leg_from_chain_row, stock_leg
from market_lab.portfolio.contracts import parse_option_symbol

EXPIRY = date(2026, 10, 2)


def _option(strike: float, right: str, *, quantity: float, price: float, **greeks) -> Leg:
    code = f"US.NFLX261002{right}{int(strike * 1000):d}"
    return Leg(
        kind="option", code=code, quantity=quantity, price=price,
        contract=parse_option_symbol(code.split(".", 1)[1]), **greeks,
    )


def _position(*legs: Leg, spot: float = 72.0) -> Position:
    return Position(symbol="NFLX", legs=list(legs), spot=spot)


# --------------------------------------------------------------- long call
def test_a_long_call_costs_what_it_costs_and_gains_without_limit():
    """Max loss is the premium, breakeven is strike plus premium, and the
    upside has no cap -- which must be reported as unbounded, not as whatever
    number the chart's right-hand edge happens to hit."""
    pos = _position(_option(70, "C", quantity=1, price=3.0))

    assert pos.net_cost == pytest.approx(300.0)
    assert breakevens(pos) == pytest.approx([73.0])

    edges = extremes(pos)
    assert edges.max_loss == pytest.approx(-300.0)
    assert edges.unbounded_up is True
    assert edges.max_gain is None


def test_a_long_call_below_its_strike_loses_exactly_the_premium():
    pos = _position(_option(70, "C", quantity=1, price=3.0))

    assert expiry_payoff(pos, [50.0, 60.0, 70.0])[0] == pytest.approx(-300.0)
    assert expiry_payoff(pos, [80.0])[0] == pytest.approx(700.0)  # 10 intrinsic - 3


# --------------------------------------------------------------- long put
def test_a_long_puts_best_case_is_the_underlying_at_zero():
    """The maximum is at spot zero, which is not a strike -- an implementation
    that only evaluates strikes misses it."""
    pos = _position(_option(70, "P", quantity=1, price=2.0))

    edges = extremes(pos)
    assert edges.max_gain == pytest.approx(6800.0)   # (70 - 0) x 100 - 200
    assert edges.max_gain_at == pytest.approx(0.0)
    assert edges.max_loss == pytest.approx(-200.0)
    assert breakevens(pos) == pytest.approx([68.0])
    # Bounded, because a share price cannot go below zero.
    assert edges.unbounded_down is False


def test_a_short_puts_risk_is_the_strike_not_infinity():
    """Commonly described as unlimited. It is not: the underlying stops at
    zero, so the worst case is the strike less the credit received."""
    pos = _position(_option(70, "P", quantity=-1, price=2.0))

    edges = extremes(pos)
    assert edges.max_loss == pytest.approx(-6800.0)  # -(70 x 100) + 200
    assert edges.unbounded_down is False
    assert edges.max_gain == pytest.approx(200.0)


def test_a_short_calls_risk_really_is_unbounded():
    """The genuine asymmetry: upward there is no ceiling."""
    edges = extremes(_position(_option(70, "C", quantity=-1, price=3.0)))

    assert edges.max_loss is None
    assert edges.unbounded_up is False   # it loses upward, does not gain
    assert edges.max_gain == pytest.approx(300.0)


# ------------------------------------------------------------ vertical
def test_a_bull_call_spread_is_bounded_on_both_sides():
    """Max gain is the width minus the debit, and both extremes sit exactly
    at a strike."""
    pos = _position(
        _option(70, "C", quantity=1, price=3.0),
        _option(75, "C", quantity=-1, price=1.2),
    )

    assert pos.net_cost == pytest.approx(180.0)     # 300 paid - 120 received
    edges = extremes(pos)
    assert edges.max_gain == pytest.approx(320.0)   # (75-70) x 100 - 180
    assert edges.max_loss == pytest.approx(-180.0)
    assert edges.unbounded_up is False
    assert edges.unbounded_down is False
    assert breakevens(pos) == pytest.approx([71.8])


def test_a_credit_spread_has_a_negative_net_cost():
    """The one sign rule: quantity > 0 means you paid, so a net credit is
    negative and every money figure follows from that."""
    pos = _position(
        _option(65, "P", quantity=-1, price=2.0),
        _option(60, "P", quantity=1, price=0.8),
    )

    assert pos.net_cost == pytest.approx(-120.0)
    edges = extremes(pos)
    assert edges.max_gain == pytest.approx(120.0)   # keep the credit
    assert edges.max_loss == pytest.approx(-380.0)  # width 500 - credit 120


# ---------------------------------------------------------- iron condor
def test_an_iron_condor_has_two_breakevens_and_is_bounded_both_ways():
    pos = _position(
        _option(60, "P", quantity=1, price=0.4),
        _option(65, "P", quantity=-1, price=1.1),
        _option(80, "C", quantity=-1, price=1.0),
        _option(85, "C", quantity=1, price=0.35),
    )

    assert pos.net_cost == pytest.approx(-135.0)    # a credit
    points = breakevens(pos)
    assert len(points) == 2
    assert points[0] == pytest.approx(63.65)        # 65 - 1.35
    assert points[1] == pytest.approx(81.35)        # 80 + 1.35

    edges = extremes(pos)
    assert edges.max_gain == pytest.approx(135.0)
    assert edges.max_loss == pytest.approx(-365.0)  # width 500 - credit 135
    assert not edges.unbounded_up and not edges.unbounded_down


# ------------------------------------------------------------ stock legs
def test_a_covered_call_caps_the_upside():
    """The stock leg has to be in the model or the whole position is wrong:
    without it a short call looks like unlimited risk."""
    pos = _position(
        stock_leg("NFLX", quantity=100, price=72.0),
        _option(75, "C", quantity=-1, price=1.5),
    )

    assert pos.net_cost == pytest.approx(7050.0)    # 7200 paid - 150 received
    edges = extremes(pos)
    assert edges.unbounded_up is False              # the call caps it
    assert edges.max_gain == pytest.approx(450.0)   # (75-72)x100 + 150
    assert breakevens(pos) == pytest.approx([70.5])


def test_a_covered_calls_net_delta_includes_the_shares():
    pos = _position(
        stock_leg("NFLX", quantity=100, price=72.0),
        _option(75, "C", quantity=-1, price=1.5, delta=0.35),
    )

    assert net_greeks(pos)["delta"] == pytest.approx(100 - 35)


def test_a_leg_without_greeks_is_reported_as_missing_not_counted_as_zero():
    """A partial total must be visible as partial. Silently treating an
    absent delta as zero makes an incomplete number look complete."""
    pos = _position(
        _option(70, "C", quantity=1, price=3.0,
                delta=0.5, gamma=0.02, vega=0.05, theta=-0.04, rho=0.01),
        _option(75, "C", quantity=-1, price=1.2),   # no greeks at all
    )

    greeks = net_greeks(pos)
    assert greeks["delta"] == pytest.approx(50.0)
    assert greeks["missing_greeks_for"] == ["US.NFLX261002C75000"]


# --------------------------------------------------------------- profile
def test_a_multi_expiry_position_is_refused_rather_than_drawn():
    """A calendar has no single payoff-at-expiry, and drawing one produces a
    straight line that looks plausible and is wrong."""
    near = _option(70, "C", quantity=-1, price=1.0)
    far = Leg(
        kind="option", code="US.NFLX261120C70000", quantity=1, price=3.0,
        contract=parse_option_symbol("NFLX261120C70000"),
    )

    with pytest.raises(ValueError, match="more than one expiry"):
        profile(_position(near, far))


def test_the_profile_carries_the_curve_and_the_exact_answers_together():
    pos = _position(_option(70, "C", quantity=1, price=3.0))

    out = profile(pos)

    assert len(out.prices) == len(out.expiry_pnl) > 50
    assert out.breakevens == pytest.approx([73.0])
    assert out.unbounded_up is True
    assert out.expiry == "2026-10-02"


def test_a_wide_spread_is_flagged_as_a_limit_on_what_can_be_known():
    """The honest statement is about the entry price, not the Greeks: if the
    quote is 0.10/0.50 nobody can say what this costs to open."""
    pos = _position(
        _option(70, "C", quantity=1, price=0.30, bid=0.10, ask=0.50, volume=5),
    )

    assert any("not knowable" in w for w in profile(pos).warnings)


def test_an_untraded_leg_says_so():
    pos = _position(
        _option(70, "C", quantity=1, price=0.30, bid=0.28, ask=0.32, volume=0),
    )

    assert any("not traded today" in w for w in profile(pos).warnings)


# ----------------------------------------------------- building from rows
def _chain_row(**overrides) -> dict:
    row = {
        "code": "US.NFLX261002P69000", "option_type": "PUT",
        "option_strike_price": 69.0, "bid_price": 0.36, "ask_price": 0.38,
        "last_price": 0.37, "option_implied_volatility": 31.778,
        "option_delta": -0.18, "option_contract_multiplier": 100.0, "volume": 1034,
    }
    row.update(overrides)
    return row


def test_a_leg_built_from_a_chain_row_uses_the_mid_by_default():
    """Mid is the only one of bid/ask/last that is a current statement about
    value -- a last price can be hours old."""
    leg = leg_from_chain_row(_chain_row(), quantity=2)

    assert leg.price == pytest.approx(0.37)
    assert leg.price_basis == "mid"
    assert leg.contract.describe() == "NFLX 02 Oct 2026 69 put"


def test_the_vendors_percent_volatility_becomes_a_decimal_exactly_once():
    """The single conversion boundary. Getting this wrong by a factor of 100
    is the most common error in this domain."""
    leg = leg_from_chain_row(_chain_row(), quantity=1)

    assert leg.iv == pytest.approx(0.31778)


def test_the_natural_basis_crosses_the_spread_in_the_direction_you_trade():
    """What it would actually cost: buy the ask, sell the bid."""
    buy = leg_from_chain_row(_chain_row(), quantity=1, price_basis="natural")
    sell = leg_from_chain_row(_chain_row(), quantity=-1, price_basis="natural")

    assert (buy.price, buy.price_basis) == (pytest.approx(0.38), "ask")
    assert (sell.price, sell.price_basis) == (pytest.approx(0.36), "bid")


def test_an_unquoted_row_falls_back_to_last_and_says_so():
    """An untraded strike has no bid. The caller still wants a number, with
    an honest label rather than a failure."""
    leg = leg_from_chain_row(
        _chain_row(bid_price=None, ask_price=None), quantity=1
    )

    assert leg.price_basis == "last"


def test_a_row_that_is_not_an_option_is_refused():
    with pytest.raises(ValueError, match="not an option contract"):
        leg_from_chain_row(_chain_row(code="US.NFLX"), quantity=1)
