"""American option pricing on a Cox-Ross-Rubinstein tree.

**Built because the error was measured, not because American pricing is more
correct in principle.** Against 67 quoted NFLX contracts, Black-Scholes fed
the vendor's own implied volatility agreed everywhere except one place:

    right  moneyness        n   median signed error vs mid
    C      deep ITM >10%    7    0.0000
    C      OTM             24   -0.0032
    P      OTM              9   -0.0078
    P      ITM 0-10%        3   -0.0616
    P      deep ITM >10%   21   -0.4461      <- underpriced by 45 cents

The sign is the point. We *underprice* in-the-money puts and agree on calls,
which is exactly the early-exercise premium: holding an in-the-money put
forgoes interest on the strike you could have now, so the right to exercise
early is worth something -- and for a call on a non-dividend payer it is
worth nothing, which is why the call column is flat.

**Vectorised across the price grid**, because the caller wants a curve. A
tree per price point would be a few hundred million Python operations for
one chart; carrying the whole grid as a leading numpy axis makes it one
array operation per time step instead, and the whole curve takes
milliseconds.

**The size of the correction depends on time to expiry**, which is worth
stating because it explains why two honest measurements of it disagree. The
table above is a book roughly a month out. The recorded fixture in
`tests/fixtures/options/` is nine days out, and there the same correction is
worth cents rather than half a dollar -- the premium is interest on the strike
over the remaining life, so it shrinks as that life does. The regression test
is written against the short-dated fixture deliberately: it is the weakest
case, and the correction still has to earn its place there.

**Used only where it earns its cost.** Payoff at expiry is intrinsic and
exact, so the expiry curve never touches this. Black-Scholes still prices
calls, which it gets right. This is for puts with time left.
"""

from __future__ import annotations

import math

import numpy as np

# Enough steps that the discretisation error sits well under the quote
# spread it is being compared against, and few enough to stay instant.
# Checked against Black-Scholes for the European case in the tests.
DEFAULT_STEPS = 160


def american_price(spot, strike: float, t: float, r: float, q: float,
                   sigma: float, right: str, *, steps: int = DEFAULT_STEPS,
                   american: bool = True):
    """Value one option across a whole array of underlying prices.

    `spot` may be a scalar or an array; the return matches.

    `american=False` prices the same tree *without* early exercise. It has two
    users: the tests, which hold the lattice to the Black-Scholes closed form
    (a tree that cannot reproduce the European value is not one to trust for
    the American one), and `early_exercise_premium`, which differences the two
    to cancel the lattice's own error.
    """
    from market_lab.options.pricing import intrinsic as _intrinsic

    prices = np.atleast_1d(np.asarray(spot, dtype=float))
    right = "C" if str(right).upper().startswith("C") else "P"

    if t <= 0 or sigma <= 0:
        out = np.array([_intrinsic(float(s), strike, right) for s in prices])
        return out if np.ndim(spot) else float(out[0])

    dt = t / steps
    up = math.exp(sigma * math.sqrt(dt))
    down = 1.0 / up
    discount = math.exp(-r * dt)
    # Risk-neutral up-probability. Clamped because an extreme rate against a
    # tiny volatility can push it outside [0, 1], where the tree stops being
    # a probability model and starts producing nonsense quietly.
    p = (math.exp((r - q) * dt) - down) / (up - down)
    p = min(max(p, 0.0), 1.0)

    # Terminal nodes: j up-moves out of `steps`, for every price in the grid.
    j = np.arange(steps + 1)
    terminal = prices[:, None] * (up ** j)[None, :] * (down ** (steps - j))[None, :]
    values = (np.maximum(terminal - strike, 0.0) if right == "C"
              else np.maximum(strike - terminal, 0.0))

    for step in range(steps - 1, -1, -1):
        values = discount * (p * values[:, 1:] + (1.0 - p) * values[:, :-1])
        if american:
            j = np.arange(step + 1)
            node_prices = prices[:, None] * (up ** j)[None, :] * (down ** (step - j))[None, :]
            exercise = (np.maximum(node_prices - strike, 0.0) if right == "C"
                        else np.maximum(strike - node_prices, 0.0))
            # The whole difference from European: at every node you may take
            # the intrinsic value instead of holding on.
            values = np.maximum(values, exercise)

    return values[:, 0] if np.ndim(spot) else float(values[0, 0])


def early_exercise_premium(spot, strike: float, t: float, r: float,
                           q: float, sigma: float, right: str,
                           *, steps: int = DEFAULT_STEPS):
    """What the right to exercise early is worth, in price terms.

    **Both sides come from the same tree**, which is what makes this accurate.
    A lattice has its own discretisation error -- about 1.5 cents at 160 steps
    on a $12 option, and it oscillates with step count rather than shrinking
    cleanly, because the error depends on where the strike falls between
    nodes. Differencing the tree against the *closed form* would carry all of
    that into the answer. Differencing it against itself cancels it: measured
    on a call with a known-zero premium, the raw tree is off by 0.0154 at 160
    steps and this is off by 0.00000 at every step count tried.

    Reported separately rather than folded in silently, so the size of the
    correction stays visible -- about 45 cents on a deep in-the-money NFLX
    put and essentially nothing on any call.
    """
    with_exercise = american_price(spot, strike, t, r, q, sigma, right, steps=steps)
    without = american_price(spot, strike, t, r, q, sigma, right, steps=steps, american=False)
    return with_exercise - without


def option_price(spot, strike: float, t: float, r: float, q: float,
                 sigma: float, right: str, *, steps: int = DEFAULT_STEPS):
    """The production pricer: Black-Scholes, corrected where it is wrong.

    Calls go straight to the closed form -- the measurement says it gets them
    right, and the theory says why. Puts get the early-exercise premium added
    as a control variate.

    Accepts an array and returns one, because the caller is drawing a curve.
    The closed form is scalar-only so it is mapped; the tree is one vectorised
    pass over the whole grid, which makes the corrected put *cheaper* than the
    201 separate Black-Scholes calls it replaces.
    """
    from market_lab.options.pricing import price as european

    prices = np.atleast_1d(np.asarray(spot, dtype=float))
    values = np.array([european(float(s), strike, t, r, q, sigma, right) for s in prices])

    if t > 0 and sigma > 0 and prefers_american(right):
        values = values + np.atleast_1d(
            early_exercise_premium(prices, strike, t, r, q, sigma, right, steps=steps)
        )

    return values if np.ndim(spot) else float(values[0])


def prefers_american(right: str) -> bool:
    """Whether this contract needs the tree at all.

    **Every put does; no call does.** A call on a non-dividend payer is never
    worth exercising early, so the tree would return the Black-Scholes value
    after a few hundred times the work, and the measured call column is flat.

    An earlier version of this also excluded out-of-the-money puts, on the
    reasoning that there is no intrinsic value to capture early. **Measuring
    it showed the reasoning was wrong**: at spot 130 against a 100 strike a
    year out, the premium is still 0.046 -- 3% of the option's value -- because
    the underlying can *fall* to where exercise pays, and a year is long enough
    for that to be worth something. It shrinks to 0.5% at two months, which is
    why the vendor comparison at that expiry showed almost nothing.

    Dropping the moneyness test also removes a worse problem. `value_at` prices
    a whole grid running from deep in the money to deep out of it, for one leg.
    A per-price gate would put a step discontinuity in the middle of the drawn
    curve; a whole-grid gate decided by one endpoint would be arbitrary. Right
    is a property of the contract, so it is the same for every point on the
    curve.
    """
    return not str(right).upper().startswith("C")
