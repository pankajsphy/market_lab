"""American pricing on a binomial tree.

**The European check comes first.** A lattice that cannot reproduce the
closed-form value with early exercise switched off is not one to trust with
it switched on -- that single test validates the tree's construction,
probabilities and discounting all at once, against an independent answer.
"""

import numpy as np
import pytest

from market_lab.options.binomial import (
    american_price,
    option_price,
    early_exercise_premium,
    prefers_american,
)
from market_lab.options.pricing import price as european


@pytest.mark.parametrize("right", ["C", "P"])
@pytest.mark.parametrize("strike", [80.0, 100.0, 120.0])
def test_the_tree_reproduces_black_scholes_without_early_exercise(right, strike):
    """The tree's own correctness check, against an independent closed form."""
    lattice = american_price(100.0, strike, 1.0, 0.04, 0.0, 0.25, right,
                             steps=400, american=False)
    closed = european(100.0, strike, 1.0, 0.04, 0.0, 0.25, right)

    assert lattice == pytest.approx(closed, abs=0.01)


def test_the_early_exercise_premium_is_never_negative():
    """More rights cannot be worth less. Asserted on the *premium* rather
    than on the raw tree price, because the tree's own discretisation error
    (~1.5 cents at 160 steps) is larger than a zero premium and would make
    this fail for reasons that have nothing to do with exercise."""
    for strike in (70.0, 85.0, 100.0, 115.0, 130.0):
        for right in ("C", "P"):
            assert early_exercise_premium(100.0, strike, 0.5, 0.04, 0.0, 0.30, right) >= -1e-9


def test_an_american_call_on_a_non_payer_is_worth_exactly_the_european_one():
    """The textbook result, and the reason calls are left on Black-Scholes:
    early exercise is never optimal without a dividend to capture. The
    control variate makes this exact rather than approximate."""
    for strike in (80.0, 100.0, 120.0):
        assert option_price(100.0, strike, 1.0, 0.04, 0.0, 0.25, "C") == pytest.approx(
            european(100.0, strike, 1.0, 0.04, 0.0, 0.25, "C"), abs=1e-9
        )


def test_the_control_variate_removes_the_trees_own_error():
    """Measured: on a call with a known-zero premium the raw tree is off by
    0.0154 at 160 steps, and pairing the tree against itself is exact.
    Without this the correction would carry more error than it removes."""
    raw = american_price(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, "C", steps=160)
    closed = european(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, "C")

    assert abs(raw - closed) > 0.005                     # the tree really is off
    assert option_price(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, "C") == pytest.approx(
        closed, abs=1e-9
    )                                                     # and the correction is not


def test_an_in_the_money_put_carries_a_real_early_exercise_premium():
    """The measured gap this module was built for: holding an ITM put forgoes
    interest on the strike, so the right to take it now is worth something."""
    premium = early_exercise_premium(70.0, 100.0, 1.0, 0.06, 0.0, 0.25, "P")

    assert premium > 0.5


def test_an_out_of_the_money_put_still_carries_a_premium_worth_keeping():
    """The test that corrected the design. The premium was assumed to vanish
    out of the money -- there is no intrinsic value to take early -- so the
    first gate skipped these. Measured, it does not vanish: the underlying can
    still *fall* to where exercise pays, and over a year that is 3% of the
    option's value. It shrinks with time, which is why the two-month vendor
    comparison showed almost nothing and nearly hid this."""
    far_out = early_exercise_premium(130.0, 100.0, 1.0, 0.04, 0.0, 0.25, "P")
    at_the_money = early_exercise_premium(100.0, 100.0, 1.0, 0.04, 0.0, 0.25, "P")

    assert 0.01 < far_out < at_the_money        # real, and smaller than ATM
    assert far_out / european(130.0, 100.0, 1.0, 0.04, 0.0, 0.25, "P") > 0.02

    # Two months out the same contract's premium is an order of magnitude less.
    assert early_exercise_premium(130.0, 100.0, 0.17, 0.04, 0.0, 0.25, "P") < far_out / 10


def test_the_premium_grows_with_the_rate():
    """It *is* interest on the strike, so a higher rate makes the right to
    have that money now worth more. If this failed, the correction would be
    some other effect wearing its name."""
    low = early_exercise_premium(70.0, 100.0, 1.0, 0.01, 0.0, 0.25, "P")
    high = early_exercise_premium(70.0, 100.0, 1.0, 0.08, 0.0, 0.25, "P")

    assert high > low


def test_prices_are_computed_across_a_whole_grid_at_once():
    """A tree per price point would be hundreds of millions of operations for
    one chart. The grid is a leading axis instead."""
    grid = np.linspace(60.0, 140.0, 101)

    values = american_price(grid, 100.0, 0.5, 0.04, 0.0, 0.30, "P")

    assert values.shape == (101,)
    # A put is worth less as the underlying rises, everywhere.
    assert np.all(np.diff(values) < 0)


def test_the_grid_result_matches_pricing_each_point_alone():
    """Vectorising must not change the answer."""
    grid = np.array([80.0, 100.0, 120.0])

    together = american_price(grid, 100.0, 0.5, 0.04, 0.0, 0.30, "P")
    separately = [american_price(float(s), 100.0, 0.5, 0.04, 0.0, 0.30, "P") for s in grid]

    assert together == pytest.approx(separately)


def test_an_expired_or_volatility_free_option_is_intrinsic():
    assert american_price(120.0, 100.0, 0.0, 0.04, 0.0, 0.25, "C") == pytest.approx(20.0)
    assert american_price(80.0, 100.0, 0.5, 0.04, 0.0, 0.0, "P") == pytest.approx(20.0)


def test_puts_take_the_tree_and_calls_do_not():
    """Right, not moneyness. A curve spans both sides of the strike, so a
    moneyness gate would either step discontinuously part-way along the drawn
    line or be decided arbitrarily by one endpoint."""
    assert prefers_american("P") is True
    assert prefers_american("PUT") is True
    assert prefers_american("C") is False
    assert prefers_american("CALL") is False


def test_the_corrected_price_is_drawn_across_a_grid_in_one_pass():
    """What `value_at` actually calls: array in, array out, with the tree
    running once over the whole grid rather than once per point."""
    grid = np.linspace(60.0, 140.0, 81)

    curve = option_price(grid, 100.0, 0.5, 0.04, 0.0, 0.30, "P")

    assert curve.shape == (81,)
    assert np.all(np.diff(curve) < 0)               # a put falls as spot rises
    # Every point sits above the European value, by a premium that shrinks
    # smoothly -- no step where the curve crosses the strike.
    premium = curve - np.array([european(float(s), 100.0, 0.5, 0.04, 0.0, 0.30, "P") for s in grid])
    assert np.all(premium > 0)
    assert np.all(np.diff(premium) < 0)


def test_a_call_grid_is_the_closed_form_untouched():
    grid = np.linspace(60.0, 140.0, 21)

    assert option_price(grid, 100.0, 0.5, 0.04, 0.0, 0.30, "C") == pytest.approx(
        [european(float(s), 100.0, 0.5, 0.04, 0.0, 0.30, "C") for s in grid], abs=1e-12
    )
