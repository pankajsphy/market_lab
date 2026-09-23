"""How likely a position is to make money, and what it makes on average.

**"Market-implied chance of profit", never "probability of profit".** The
distribution used here is the risk-neutral one -- the market's own pricing,
with no excess drift. It is not a forecast and does not become one by being
labelled like one. Under this measure a stock's expected return is the
risk-free rate, which nobody believes as a prediction; it is the measure
under which options are *priced*, which makes it the right one for asking
what a price implies and the wrong one for asking what will happen.

**The answer moves a great deal with the volatility you feed it**, and the
honest presentation is to report the spread as well as the number. Implied
vol, 30-day realised and one-year realised routinely disagree by ten points
on the same name, which can move a chance of profit by fifteen. Quoting one
figure to two decimals hides that; quoting the range does not.

**Closed form, no Monte Carlo.** Payoff at expiry is piecewise linear with
kinks at the strikes, so the profitable region is an exact union of
intervals found from sign changes at the kinks. The probability is then a
sum of normal CDF differences -- exact, instant and deterministic, where a
simulation would be approximate, slow and different every run.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from market_lab.options.payoff import expiry_payoff
from market_lab.options.positions import Position
from market_lab.options.pricing import norm_cdf

# Where the lognormal is integrated to. Eight standard deviations carries
# everything but a rounding error's worth of probability.
_INTEGRATION_SIGMAS = 8.0
_INTEGRATION_POINTS = 2001


@dataclass(frozen=True)
class ProfitRegion:
    """One stretch of underlying price where the position makes money."""

    low: float | None       # None means "from zero"
    high: float | None      # None means "without limit"
    probability: float


@dataclass(kw_only=True)
class Outlook:
    chance_of_profit: float
    expected_pnl: float
    regions: list[ProfitRegion] = field(default_factory=list)
    sigma: float = 0.0
    sigma_source: str = ""
    # The same question answered with each of the other plausible
    # volatilities, so the sensitivity is visible rather than implied.
    alternatives: dict[str, float] = field(default_factory=dict)
    measure: str = (
        "risk-neutral -- what the market's own pricing implies, not a forecast"
    )


def _log_z(price_level: float, spot: float, drift: float, sigma_t: float) -> float:
    """Standardised position of a price under the terminal lognormal."""
    return (math.log(price_level / spot) - drift) / sigma_t


def _terminal_cdf(price_level: float, spot: float, r: float, q: float,
                  sigma: float, t: float) -> float:
    """P(S_T <= price_level) under the risk-neutral measure."""
    if price_level <= 0:
        return 0.0
    sigma_t = sigma * math.sqrt(t)
    drift = (r - q - 0.5 * sigma * sigma) * t
    return norm_cdf(_log_z(price_level, spot, drift, sigma_t))


def profit_regions(position: Position) -> list[tuple[float | None, float | None]]:
    """The price ranges where the position profits at expiry, exactly.

    Between two consecutive strikes the payoff is a straight line, so it
    changes sign at most once and the crossing is found by interpolation
    rather than search. Outside the outermost strikes the sign is the sign
    of the tail slope, which is constant.
    """
    from market_lab.options.payoff import breakevens

    crossings = breakevens(position)
    strikes = position.strikes
    if not strikes:
        return []

    # Probe points between and beyond the breakevens tell us which side of
    # each boundary is the profitable one.
    span = max(strikes[-1] - strikes[0], strikes[0] * 0.5, 1.0)
    edges = [0.0] + crossings + [strikes[-1] + span]
    regions: list[tuple[float | None, float | None]] = []

    for i in range(len(edges) - 1):
        low, high = edges[i], edges[i + 1]
        probe = (low + high) / 2.0 if high > low else high
        if expiry_payoff(position, [probe])[0] > 0:
            regions.append((
                None if low <= 0 else low,
                None if i == len(edges) - 2 else high,
            ))
    return regions


def expected_pnl(position: Position, *, spot: float, sigma: float, t: float,
                 r: float = 0.04, q: float = 0.0) -> float:
    """Average profit or loss under the risk-neutral density.

    Integrated numerically on a log-spaced grid rather than solved in closed
    form: the payoff is a sum of kinked pieces, and integrating it directly
    is both easier to verify and impossible to get subtly wrong in the way a
    hand-derived formula can be. The test that matters holds it to the
    Black-Scholes price of a single call.
    """
    if t <= 0 or sigma <= 0 or spot <= 0:
        return float(expiry_payoff(position, [spot])[0])

    sigma_t = sigma * math.sqrt(t)
    drift = (r - q - 0.5 * sigma * sigma) * t

    log_low = math.log(spot) + drift - _INTEGRATION_SIGMAS * sigma_t
    log_high = math.log(spot) + drift + _INTEGRATION_SIGMAS * sigma_t
    log_grid = np.linspace(log_low, log_high, _INTEGRATION_POINTS)
    prices = np.exp(log_grid)

    # Density in log space, where the lognormal is just a normal.
    z = (log_grid - (math.log(spot) + drift)) / sigma_t
    density = np.exp(-0.5 * z * z) / (sigma_t * math.sqrt(2.0 * math.pi))

    payoff = expiry_payoff(position, prices)
    return float(np.trapezoid(payoff * density, log_grid))


def outlook(position: Position, *, spot: float, sigma: float, t: float,
            sigma_source: str = "implied", r: float = 0.04, q: float = 0.0,
            alternatives: dict[str, float] | None = None) -> Outlook:
    """Chance of profit and expected P&L, with the sensitivity alongside."""
    regions = profit_regions(position)

    def chance(with_sigma: float) -> float:
        if with_sigma <= 0 or t <= 0:
            # No dispersion: the outcome is whatever the forward implies.
            forward = spot * math.exp((r - q) * t)
            return 1.0 if expiry_payoff(position, [forward])[0] > 0 else 0.0
        total = 0.0
        for low, high in regions:
            upper = 1.0 if high is None else _terminal_cdf(high, spot, r, q, with_sigma, t)
            lower = 0.0 if low is None else _terminal_cdf(low, spot, r, q, with_sigma, t)
            total += max(upper - lower, 0.0)
        return min(max(total, 0.0), 1.0)

    return Outlook(
        chance_of_profit=chance(sigma),
        expected_pnl=expected_pnl(position, spot=spot, sigma=sigma, t=t, r=r, q=q),
        regions=[
            ProfitRegion(low=low, high=high, probability=chance_one(
                position, low, high, spot, r, q, sigma, t))
            for low, high in regions
        ],
        sigma=sigma,
        sigma_source=sigma_source,
        alternatives={name: chance(value) for name, value in (alternatives or {}).items()},
    )


def chance_one(position: Position, low, high, spot, r, q, sigma, t) -> float:
    """Probability of landing inside one profitable stretch."""
    if sigma <= 0 or t <= 0:
        return 0.0
    upper = 1.0 if high is None else _terminal_cdf(high, spot, r, q, sigma, t)
    lower = 0.0 if low is None else _terminal_cdf(low, spot, r, q, sigma, t)
    return max(upper - lower, 0.0)
