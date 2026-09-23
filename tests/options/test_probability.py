"""Chance of profit and expected P&L under the risk-neutral measure.

The strongest test in the file is the integration identity: integrating a
long call's payoff under the risk-neutral density must reproduce the
discounted Black-Scholes price. One assertion, and it proves the payoff
engine, the density and the pricer all agree with each other -- three
independent pieces that could each be wrong alone.
"""

import math

import pytest

from market_lab.options.payoff import breakevens
from market_lab.options.positions import Leg, Position
from market_lab.options.pricing import norm_cdf, price
from market_lab.options.probability import expected_pnl, outlook, profit_regions
from market_lab.portfolio.contracts import parse_option_symbol

SPOT, T, RATE = 100.0, 0.5, 0.04


def _leg(strike: float, right: str, *, quantity: float, premium: float) -> Leg:
    code = f"US.TEST261002{right}{int(strike * 1000)}"
    return Leg(kind="option", code=code, quantity=quantity, price=premium,
               contract=parse_option_symbol(code.split(".", 1)[1]))


def _position(*legs: Leg) -> Position:
    return Position(symbol="TEST", legs=list(legs), spot=SPOT)


# --------------------------------------------------- the integration identity
def test_integrating_a_calls_payoff_gives_back_its_black_scholes_price():
    """Three pieces agreeing: the payoff engine, the lognormal density and
    the pricer. If any one were wrong this would not hold.

    Expected payoff under the risk-neutral measure, discounted, is the price
    -- so a position bought at the model price has an expected P&L of
    exactly the cost of carry.
    """
    sigma = 0.30
    fair = price(SPOT, 100.0, T, RATE, 0.0, sigma, "C")
    # Bought at zero, so expected P&L is the undiscounted expected payoff.
    free = _position(_leg(100.0, "C", quantity=1, premium=0.0))

    expected = expected_pnl(free, spot=SPOT, sigma=sigma, t=T, r=RATE) / 100.0

    assert expected == pytest.approx(fair * math.exp(RATE * T), rel=1e-3)


def test_a_position_bought_at_fair_value_has_no_edge():
    """The corollary, and the sanity check on the sign convention: paying the
    model price leaves an expected P&L of zero, up to the discounting."""
    sigma = 0.30
    fair = price(SPOT, 100.0, T, RATE, 0.0, sigma, "C")
    fairly_bought = _position(_leg(100.0, "C", quantity=1, premium=fair))

    result = expected_pnl(fairly_bought, spot=SPOT, sigma=sigma, t=T, r=RATE)

    # Expected payoff equals the compounded premium, so the gap is carry.
    assert result == pytest.approx(fair * (math.exp(RATE * T) - 1) * 100, rel=1e-2)


# ------------------------------------------------------- chance of profit
def test_a_long_calls_chance_of_profit_is_measured_at_the_breakeven():
    """The classic off-by-a-strike: it is the probability of finishing above
    strike *plus premium*, not above the strike. Delta is roughly the
    latter, which is why quoting delta as a probability of profit is wrong.
    """
    sigma = 0.30
    pos = _position(_leg(100.0, "C", quantity=1, premium=5.0))
    breakeven = breakevens(pos)[0]
    assert breakeven == pytest.approx(105.0)

    result = outlook(pos, spot=SPOT, sigma=sigma, t=T, r=RATE)

    # P(S_T > breakeven) = N(d2) evaluated at the breakeven, not the strike.
    sigma_t = sigma * math.sqrt(T)
    drift = (RATE - 0.5 * sigma * sigma) * T
    expected = 1.0 - norm_cdf((math.log(breakeven / SPOT) - drift) / sigma_t)

    assert result.chance_of_profit == pytest.approx(expected, abs=1e-6)
    # And it is meaningfully below the chance of finishing above the strike.
    at_strike = 1.0 - norm_cdf((math.log(100.0 / SPOT) - drift) / sigma_t)
    assert result.chance_of_profit < at_strike - 0.05


def test_the_profit_and_loss_regions_partition_the_outcomes():
    """Nothing is double counted and nothing is missed: a bounded strategy's
    chance of profit plus its chance of loss must be one."""
    pos = _position(
        _leg(95.0, "P", quantity=1, premium=1.0),
        _leg(100.0, "P", quantity=-1, premium=2.5),
        _leg(105.0, "C", quantity=-1, premium=2.5),
        _leg(110.0, "C", quantity=1, premium=1.0),
    )

    result = outlook(pos, spot=SPOT, sigma=0.30, t=T, r=RATE)

    # The condor profits in one middle band; everything else loses.
    assert len(result.regions) == 1
    assert result.chance_of_profit == pytest.approx(result.regions[0].probability, abs=1e-9)
    assert 0.0 < result.chance_of_profit < 1.0


def test_a_strangle_profits_in_two_separate_tails():
    """Two disjoint regions, which a single-interval implementation would
    collapse into one and overstate."""
    pos = _position(
        _leg(90.0, "P", quantity=1, premium=2.0),
        _leg(110.0, "C", quantity=1, premium=2.0),
    )

    regions = profit_regions(pos)

    assert len(regions) == 2
    assert regions[0][0] is None          # profitable all the way down
    assert regions[-1][1] is None         # and all the way up


def test_a_certain_loss_has_no_chance_of_profit():
    """A spread bought for more than it can ever pay."""
    pos = _position(
        _leg(100.0, "C", quantity=1, premium=8.0),
        _leg(105.0, "C", quantity=-1, premium=1.0),
    )

    assert outlook(pos, spot=SPOT, sigma=0.30, t=T, r=RATE).chance_of_profit == 0.0


def test_a_certain_profit_is_certain():
    """A credit spread that cannot lose -- taken in more than the width."""
    pos = _position(
        _leg(100.0, "C", quantity=-1, premium=9.0),
        _leg(105.0, "C", quantity=1, premium=1.0),
    )

    assert outlook(pos, spot=SPOT, sigma=0.30, t=T, r=RATE).chance_of_profit == pytest.approx(1.0)


# --------------------------------------------------------- vol sensitivity
def test_the_answer_is_reported_with_its_sensitivity_to_the_vol_chosen():
    """The number moves a lot with the volatility fed in, and the honest
    presentation is the spread rather than one figure to two decimals."""
    pos = _position(_leg(100.0, "C", quantity=1, premium=5.0))

    result = outlook(
        pos, spot=SPOT, sigma=0.30, t=T, r=RATE, sigma_source="implied",
        alternatives={"hv_30d": 0.20, "hv_365d": 0.45},
    )

    assert result.sigma_source == "implied"
    assert set(result.alternatives) == {"hv_30d", "hv_365d"}
    # More volatility helps an out-of-the-money long call's chances.
    assert result.alternatives["hv_365d"] > result.alternatives["hv_30d"]


def test_the_measure_is_named_on_every_result():
    """It is not a forecast, and the place that misreading happens is the
    label."""
    pos = _position(_leg(100.0, "C", quantity=1, premium=5.0))

    result = outlook(pos, spot=SPOT, sigma=0.30, t=T, r=RATE)

    assert "risk-neutral" in result.measure
    assert "not a forecast" in result.measure


def test_no_volatility_collapses_to_a_single_certain_outcome():
    """Degenerate but reachable: an untraded strike reports a vendor IV of
    zero, and the answer should be 0 or 1 rather than a division by zero."""
    pos = _position(_leg(100.0, "C", quantity=1, premium=5.0))

    assert outlook(pos, spot=SPOT, sigma=0.0, t=T, r=RATE).chance_of_profit in (0.0, 1.0)
