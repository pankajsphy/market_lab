"""Black-Scholes-Merton: price, Greeks and an implied-volatility solver.

**No new dependency.** `math.erf` is stdlib and gives the normal CDF to about
1e-15 in double precision, so nothing here needs scipy -- which matters
because scipy is importable in this project only as a transitive dependency
of scikit-learn and is not declared, making any use of it a latent break.

**European -- which is the whole answer for calls and only part of it for
puts.** US equity options are American. Early exercise is never optimal for a
call on a non-dividend payer, so what is here is exact for those and is what
the vendor comparison found. For puts it is short by the early-exercise
premium, essentially interest on the strike: 45 cents on a deep in-the-money
NFLX contract, measured, not assumed. `binomial.option_price` is the pricer
callers should reach for -- it is this function plus that premium where one is
owed. This one stays European deliberately, because the premium is computed by
differencing a tree against *itself* and the closed form is the reference the
tree is held to.

**Conventions, matching what the chain table already renders** (see the
package docstring, which fixes them once):

- sigma is a **decimal** (0.32), never the vendor's percent
- `t` is in **years**, ACT/365
- **delta and gamma are per share**; the contract multiplier belongs to the
  position layer, not here
- **vega is per volatility point**, theta **per calendar day**, rho **per
  rate point** -- the units a reader expects, not the raw derivatives.
  `raw_greeks` returns the unscaled versions, which is what the
  finite-difference tests check against.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Bisection bounds for the implied-vol solver. 500% annualised is far beyond
# anything a listed equity option trades at; a target price needing more than
# that is telling you the price is wrong, not that the vol is high.
_IV_LOW, _IV_HIGH = 1e-4, 5.0
_IV_TOLERANCE = 1e-7
_IV_MAX_ITERATIONS = 100


def norm_cdf(x: float) -> float:
    """P(Z <= x) for a standard normal, from the stdlib alone."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


@dataclass(frozen=True)
class Greeks:
    delta: float
    gamma: float
    vega: float      # per volatility point
    theta: float     # per calendar day
    rho: float       # per rate point


def _normalise_right(right: str) -> str:
    value = (right or "").strip().upper()
    if value in {"C", "CALL"}:
        return "C"
    if value in {"P", "PUT"}:
        return "P"
    raise ValueError(f"right must be a call or a put, not {right!r}")


def intrinsic(spot: float, strike: float, right: str) -> float:
    """What the option is worth if exercised now. No model involved."""
    return max(spot - strike, 0.0) if _normalise_right(right) == "C" else max(strike - spot, 0.0)


def _d1_d2(spot: float, strike: float, t: float, r: float, q: float, sigma: float):
    vol_time = sigma * math.sqrt(t)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / vol_time
    return d1, d1 - vol_time


def price(spot: float, strike: float, t: float, r: float, q: float,
          sigma: float, right: str) -> float:
    """The Black-Scholes-Merton value of one option, per share.

    Degenerate inputs return the defensible answer rather than raising: with
    no time left an option is worth its intrinsic value, and with no
    volatility it is worth the discounted certain payoff. Both are the
    limits of the formula, and both occur constantly -- an expiring contract
    and an untraded strike whose vendor IV is zero.
    """
    right = _normalise_right(right)
    if spot <= 0 or strike <= 0:
        raise ValueError("spot and strike must be positive")

    if t <= 0:
        return intrinsic(spot, strike, right)
    if sigma <= 0:
        forward = spot * math.exp(-q * t)
        discounted_strike = strike * math.exp(-r * t)
        return (max(forward - discounted_strike, 0.0) if right == "C"
                else max(discounted_strike - forward, 0.0))

    d1, d2 = _d1_d2(spot, strike, t, r, q, sigma)
    if right == "C":
        return spot * math.exp(-q * t) * norm_cdf(d1) - strike * math.exp(-r * t) * norm_cdf(d2)
    return strike * math.exp(-r * t) * norm_cdf(-d2) - spot * math.exp(-q * t) * norm_cdf(-d1)


def raw_greeks(spot: float, strike: float, t: float, r: float, q: float,
               sigma: float, right: str) -> Greeks:
    """Greeks as the unscaled partial derivatives.

    Vega per unit of sigma, theta per year, rho per unit of rate. Only the
    finite-difference tests want these; every caller wants `greeks`.
    """
    right = _normalise_right(right)
    if t <= 0 or sigma <= 0:
        # At expiry delta is a step and everything else has collapsed. Stated
        # rather than left to a division by zero.
        itm = (spot > strike) if right == "C" else (spot < strike)
        return Greeks(delta=(1.0 if right == "C" else -1.0) if itm else 0.0,
                      gamma=0.0, vega=0.0, theta=0.0, rho=0.0)

    d1, d2 = _d1_d2(spot, strike, t, r, q, sigma)
    disc_q, disc_r = math.exp(-q * t), math.exp(-r * t)
    pdf = norm_pdf(d1)

    gamma = disc_q * pdf / (spot * sigma * math.sqrt(t))
    vega = spot * disc_q * pdf * math.sqrt(t)
    decay = -spot * disc_q * pdf * sigma / (2.0 * math.sqrt(t))

    if right == "C":
        delta = disc_q * norm_cdf(d1)
        theta = decay - r * strike * disc_r * norm_cdf(d2) + q * spot * disc_q * norm_cdf(d1)
        rho = strike * t * disc_r * norm_cdf(d2)
    else:
        delta = -disc_q * norm_cdf(-d1)
        theta = decay + r * strike * disc_r * norm_cdf(-d2) - q * spot * disc_q * norm_cdf(-d1)
        rho = -strike * t * disc_r * norm_cdf(-d2)

    return Greeks(delta=delta, gamma=gamma, vega=vega, theta=theta, rho=rho)


def greeks(spot: float, strike: float, t: float, r: float, q: float,
           sigma: float, right: str) -> Greeks:
    """Greeks in the units a reader expects and the vendor reports.

    Vega per volatility *point*, theta per calendar *day*, rho per rate
    *point* -- so a vega of 0.03 means three cents per point of implied vol,
    which is how the chain table already displays it.
    """
    raw = raw_greeks(spot, strike, t, r, q, sigma, right)
    return Greeks(
        delta=raw.delta,
        gamma=raw.gamma,
        vega=raw.vega / 100.0,
        theta=raw.theta / 365.0,
        rho=raw.rho / 100.0,
    )


def implied_vol(target_price: float, spot: float, strike: float, t: float,
                r: float, q: float, right: str) -> float | None:
    """The volatility that reproduces `target_price`, or None.

    **Bisection, not Newton.** Newton needs vega in the denominator and vega
    goes to zero for deep out-of-the-money and deeply in-the-money options --
    which is most of a chain. It diverges exactly where the answer is hardest,
    while bisection cannot.

    Returns `None` when the price falls outside what any volatility can
    produce. That happens constantly with a stale last price or a crossed
    quote, and it is a **diagnostic, not a failure**: it says the price is
    unreachable, which is worth knowing. Matching `parse_option_symbol` and
    `underlying_overview`, absence is returned rather than raised.
    """
    right = _normalise_right(right)
    if target_price is None or target_price <= 0 or t <= 0:
        return None

    # No-arbitrage bounds. A price outside them is not a vol problem.
    low_bound = price(spot, strike, t, r, q, _IV_LOW, right)
    high_bound = price(spot, strike, t, r, q, _IV_HIGH, right)
    if not (low_bound - 1e-9 <= target_price <= high_bound + 1e-9):
        return None

    # **Convergence is measured on the volatility, not on the price.**
    # Stopping as soon as the price matches looks right and is not: for a
    # deep in-the-money option vega is nearly zero, so a whole band of
    # volatilities reproduces the price to within any price tolerance, and
    # the first one encountered gets returned. Narrowing the bracket instead
    # converges on the volatility itself, which is what was asked for.
    low, high = _IV_LOW, _IV_HIGH
    for _ in range(_IV_MAX_ITERATIONS):
        mid = 0.5 * (low + high)
        if high - low < _IV_TOLERANCE:
            return mid
        if price(spot, strike, t, r, q, mid, right) < target_price:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


def years_to(expiry, *, as_of=None) -> float:
    """Calendar years from `as_of` to `expiry`, ACT/365.

    Never negative: an expired contract is zero time, which `price` already
    treats as intrinsic.
    """
    import datetime as dt

    today = as_of or dt.date.today()
    days = (expiry - today).days
    return max(days, 0) / 365.0
