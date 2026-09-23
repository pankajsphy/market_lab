"""Black-Scholes, checked against itself and against known values.

**The finite-difference tests are the backbone.** Every Greek is a derivative
of the price, so differencing our own price function and comparing catches
every sign error and every scaling error at once -- and does it without any
external reference. A Greek that is right by that test and wrong against the
vendor is a convention difference; one that fails here is a bug.
"""

import datetime as dt
import math

import pytest

from market_lab.options.pricing import (
    Greeks,
    greeks,
    implied_vol,
    intrinsic,
    norm_cdf,
    price,
    raw_greeks,
    years_to,
)

# A liquid, unremarkable option: spot 100, a year out, 25% vol, 4% rates.
BASE = dict(spot=100.0, strike=100.0, t=1.0, r=0.04, q=0.0, sigma=0.25)


def _price(**over) -> float:
    args = {**BASE, **over}
    return price(**{k: args[k] for k in ("spot", "strike", "t", "r", "q", "sigma")},
                 right=args.get("right", "C"))


# ------------------------------------------------------------ the normal CDF
def test_the_normal_cdf_is_right_where_it_is_known():
    assert norm_cdf(0.0) == pytest.approx(0.5)
    assert norm_cdf(1.959964) == pytest.approx(0.975, abs=1e-6)
    assert norm_cdf(-1.959964) == pytest.approx(0.025, abs=1e-6)
    assert norm_cdf(8.0) == pytest.approx(1.0)


# ------------------------------------------------------------ known values
def test_a_textbook_call_matches_its_published_value():
    """Hull's worked example: S=42, K=40, r=10%, sigma=20%, T=0.5 -> 4.76."""
    assert price(42.0, 40.0, 0.5, 0.10, 0.0, 0.20, "C") == pytest.approx(4.76, abs=0.005)


def test_a_textbook_put_matches_its_published_value():
    """The same inputs: the put is 0.81."""
    assert price(42.0, 40.0, 0.5, 0.10, 0.0, 0.20, "P") == pytest.approx(0.81, abs=0.005)


# -------------------------------------------------------------- invariants
def test_put_call_parity_holds():
    """C - P = S*e^-qT - K*e^-rT. The single strongest check that the two
    branches are consistent with each other."""
    call = _price(right="C")
    put = _price(right="P")
    expected = (BASE["spot"] * math.exp(-BASE["q"] * BASE["t"])
                - BASE["strike"] * math.exp(-BASE["r"] * BASE["t"]))

    assert call - put == pytest.approx(expected, abs=1e-9)


def test_put_call_parity_holds_with_a_dividend_yield():
    call = _price(right="C", q=0.03)
    put = _price(right="P", q=0.03)
    expected = 100.0 * math.exp(-0.03) - 100.0 * math.exp(-0.04)

    assert call - put == pytest.approx(expected, abs=1e-9)


def test_a_call_is_worth_more_as_the_underlying_rises():
    assert _price(spot=90.0) < _price(spot=100.0) < _price(spot=110.0)


def test_both_are_worth_more_with_more_volatility():
    for right in ("C", "P"):
        assert _price(right=right, sigma=0.15) < _price(right=right, sigma=0.45)


def test_a_call_is_worth_less_at_a_higher_strike():
    assert _price(strike=110.0) < _price(strike=100.0) < _price(strike=90.0)


@pytest.mark.parametrize("right,spot", [("C", 120.0), ("C", 80.0), ("P", 80.0), ("P", 120.0)])
def test_price_collapses_to_intrinsic_as_time_runs_out(right, spot):
    """The limit that makes the expiry payoff and the model agree -- if this
    failed, the two curves in the simulator would not meet."""
    assert _price(right=right, spot=spot, t=1e-9) == pytest.approx(
        intrinsic(spot, 100.0, right), abs=1e-6
    )


def test_no_time_left_is_exactly_intrinsic():
    """Not an approximation: t <= 0 short-circuits, because an expiring
    contract is the commonest thing this will be asked about."""
    assert _price(right="C", spot=120.0, t=0.0) == pytest.approx(20.0)
    assert _price(right="P", spot=120.0, t=0.0) == 0.0


def test_zero_volatility_is_the_discounted_certain_payoff():
    """An untraded strike reports a vendor IV of zero, so this path is
    reached in practice, not just in theory."""
    value = _price(right="C", spot=120.0, sigma=0.0)

    assert value == pytest.approx(120.0 - 100.0 * math.exp(-0.04), abs=1e-9)


# ------------------------------------------- Greeks against finite differences
def _numeric(fn, x: float, h: float) -> float:
    return (fn(x + h) - fn(x - h)) / (2.0 * h)


@pytest.mark.parametrize("right", ["C", "P"])
@pytest.mark.parametrize("spot", [85.0, 100.0, 115.0])
def test_delta_matches_a_finite_difference_of_our_own_price(right, spot):
    computed = raw_greeks(spot, 100.0, 1.0, 0.04, 0.0, 0.25, right).delta
    numeric = _numeric(lambda s: price(s, 100.0, 1.0, 0.04, 0.0, 0.25, right), spot, 1e-4)

    assert computed == pytest.approx(numeric, abs=1e-6)


@pytest.mark.parametrize("right", ["C", "P"])
def test_gamma_matches_the_second_difference_of_price(right):
    h = 1e-3
    up = price(100.0 + h, 100.0, 1.0, 0.04, 0.0, 0.25, right)
    mid = price(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, right)
    down = price(100.0 - h, 100.0, 1.0, 0.04, 0.0, 0.25, right)
    numeric = (up - 2 * mid + down) / (h * h)

    assert raw_greeks(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, right).gamma == pytest.approx(
        numeric, abs=1e-5
    )


@pytest.mark.parametrize("right", ["C", "P"])
def test_vega_matches_a_finite_difference_in_volatility(right):
    computed = raw_greeks(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, right).vega
    numeric = _numeric(lambda v: price(100.0, 100.0, 1.0, 0.04, 0.0, v, right), 0.25, 1e-5)

    assert computed == pytest.approx(numeric, abs=1e-4)


@pytest.mark.parametrize("right", ["C", "P"])
def test_theta_matches_the_change_in_price_as_time_passes(right):
    """Sign included: theta is the derivative with respect to *calendar time*,
    so it is the negative of the derivative with respect to time remaining."""
    computed = raw_greeks(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, right).theta
    numeric = -_numeric(lambda tt: price(100.0, 100.0, tt, 0.04, 0.0, 0.25, right), 1.0, 1e-5)

    assert computed == pytest.approx(numeric, abs=1e-4)


@pytest.mark.parametrize("right", ["C", "P"])
def test_rho_matches_a_finite_difference_in_the_rate(right):
    computed = raw_greeks(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, right).rho
    numeric = _numeric(lambda rr: price(100.0, 100.0, 1.0, rr, 0.0, 0.25, right), 0.04, 1e-6)

    assert computed == pytest.approx(numeric, abs=1e-4)


# -------------------------------------------------------------- Greek units
def test_the_reported_greeks_are_scaled_to_the_units_people_read():
    """Vega per volatility point, theta per calendar day, rho per rate point
    -- which is how the vendor reports them and how the chain table already
    renders them. Getting this wrong is a factor of 100 or 365."""
    raw = raw_greeks(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, "C")
    scaled = greeks(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, "C")

    assert scaled.vega == pytest.approx(raw.vega / 100.0)
    assert scaled.theta == pytest.approx(raw.theta / 365.0)
    assert scaled.rho == pytest.approx(raw.rho / 100.0)
    # Delta and gamma are per share in both -- no scaling.
    assert scaled.delta == raw.delta and scaled.gamma == raw.gamma


def test_a_long_calls_greeks_have_the_signs_everyone_expects():
    g = greeks(100.0, 100.0, 0.25, 0.04, 0.0, 0.25, "C")

    assert 0 < g.delta < 1
    assert g.gamma > 0 and g.vega > 0
    assert g.theta < 0          # time decay costs a long option
    assert g.rho > 0


def test_a_long_puts_delta_and_rho_are_negative():
    g = greeks(100.0, 100.0, 0.25, 0.04, 0.0, 0.25, "P")

    assert -1 < g.delta < 0
    assert g.rho < 0
    assert g.gamma > 0 and g.vega > 0   # both are positive for either right


def test_an_expired_option_has_a_step_delta_and_nothing_else():
    itm = greeks(120.0, 100.0, 0.0, 0.04, 0.0, 0.25, "C")

    assert itm == Greeks(delta=1.0, gamma=0.0, vega=0.0, theta=0.0, rho=0.0)
    assert greeks(80.0, 100.0, 0.0, 0.04, 0.0, 0.25, "C").delta == 0.0


# ------------------------------------------------------------- implied vol
@pytest.mark.parametrize("sigma", [0.08, 0.15, 0.25, 0.60, 1.20])
@pytest.mark.parametrize("strike", [70.0, 100.0, 140.0])
@pytest.mark.parametrize("right", ["C", "P"])
def test_implied_vol_recovers_the_volatility_that_made_the_price(sigma, strike, right):
    """Across the strikes where Newton would fail -- deep out-of-the-money,
    where vega is nearly zero and the iteration diverges."""
    target = price(100.0, strike, 0.5, 0.04, 0.0, sigma, right)
    if target < 1e-6:
        pytest.skip("price rounds to nothing; no volatility is recoverable from it")

    assert implied_vol(target, 100.0, strike, 0.5, 0.04, 0.0, right) == pytest.approx(
        sigma, abs=1e-4
    )


def test_an_unreachable_price_returns_none_rather_than_a_wrong_number():
    """A stale last price or a crossed quote produces this constantly. None
    says "no volatility explains this", which is worth knowing; a clamped
    number would hide it."""
    # More than the underlying itself -- no volatility can produce it.
    assert implied_vol(150.0, 100.0, 100.0, 0.5, 0.04, 0.0, "C") is None
    # Below intrinsic.
    assert implied_vol(0.01, 100.0, 50.0, 0.5, 0.04, 0.0, "C") is None


def test_a_non_positive_price_or_expired_option_has_no_implied_vol():
    assert implied_vol(0.0, 100.0, 100.0, 0.5, 0.04, 0.0, "C") is None
    assert implied_vol(5.0, 100.0, 100.0, 0.0, 0.04, 0.0, "C") is None


# ------------------------------------------------------------------- misc
def test_an_unknown_right_is_refused():
    for bad in ("", "x", "calls"):
        with pytest.raises(ValueError, match="call or a put"):
            price(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, bad)


def test_both_spellings_of_a_right_are_accepted():
    """The vendor says CALL/PUT; the OCC symbol says C/P."""
    assert price(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, "CALL") == pytest.approx(
        price(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, "C")
    )


def test_time_to_expiry_is_never_negative():
    """An expired contract is zero time, which `price` already treats as
    intrinsic -- rather than a negative that would produce a nonsense d1."""
    assert years_to(dt.date(2026, 1, 1), as_of=dt.date(2026, 7, 1)) == 0.0
    assert years_to(dt.date(2027, 1, 1), as_of=dt.date(2026, 1, 1)) == pytest.approx(365 / 365)
