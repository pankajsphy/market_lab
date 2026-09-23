"""The assumptions a value-before-expiry needs, each with its source named.

Nothing here is a fact about the world; it is a set of choices that move the
answer, so every one of them travels with a label saying where it came from
and is rendered on screen rather than buried.

**The rate.** Measured rather than guessed: fitting our Greeks against the
broker's own at several rates, 4% minimises the theta deviation by an order
of magnitude, and there is a test asserting a wrong rate fits worse
(`tests/options/test_vendor_greeks.py`). The broker does not publish the rate
it uses, so this is inference from its output -- which is better than a
constant nobody checked, and worse than a number they told us.

The gateway also serves `get_fed_watch_target_rate`, but that is the market's
expectation of the *overnight policy rate* across future meetings, not a term
rate matched to an expiry. Reducing 59 meeting rows to one number would be an
undocumented modelling decision hiding inside the word "fetched", so it is
deliberately not used until someone writes that rule down.

**Dividends** default to zero, which is exactly right for a non-payer and
wrong for anything else. A dividend yield belongs here once it is fetched
from `get_rehab`; until then the assumption is stated rather than silently
applied.
"""

from __future__ import annotations

from dataclasses import dataclass

# Fitted to the vendor's own Greeks; see the module docstring.
FITTED_RATE = 0.04


@dataclass(frozen=True)
class Assumptions:
    rate: float
    rate_source: str
    dividend_yield: float
    dividend_source: str
    sigma_source: str
    iv_shift: float = 0.0

    def as_dict(self) -> dict:
        return {
            "rate": self.rate,
            "rate_source": self.rate_source,
            "dividend_yield": self.dividend_yield,
            "dividend_source": self.dividend_source,
            "volatility": self.sigma_source,
            "iv_shift": self.iv_shift,
            "model": (
                "Black-Scholes for calls; for puts, plus the early-exercise "
                "premium from a binomial tree, because US equity options are "
                "American. Uncorrected, the put price was measured 45 cents "
                "light on a deep in-the-money NFLX contract; calls need no "
                "correction and get none"
            ),
            "measure": (
                "risk-neutral -- what the market's pricing implies, not a "
                "forecast of where the stock will go"
            ),
        }


def default_assumptions(*, sigma_source: str = "each contract's own implied vol",
                        iv_shift: float = 0.0) -> Assumptions:
    return Assumptions(
        rate=FITTED_RATE,
        rate_source="fitted to the broker's own Greeks, not published by them",
        dividend_yield=0.0,
        dividend_source="assumed none -- correct for a non-payer, wrong otherwise",
        sigma_source=sigma_source,
        iv_shift=iv_shift,
    )
