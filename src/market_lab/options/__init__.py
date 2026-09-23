"""Option position modelling: what a trade would make, and how likely.

`data.moomoo_options` is the vendor feed. This is the model built on it --
positions made of legs, what they pay at expiry, and (later) what they are
worth before it.

**Conventions, fixed here and pinned by tests, because every silent error in
this domain comes from one of them disagreeing across a boundary:**

- **Volatility is a decimal here** (0.32). The vendor reports a percent
  (31.778). There is exactly one conversion, at the boundary in
  `positions.py`, and never inside the pricing maths.
- **Time is in years, ACT/365 on calendar days**, with expiry at the close of
  the expiry date.
- **Greeks are per share, never per contract.** The 100 multiplier is applied
  only at the position layer, through `portfolio.contracts.contract_multiplier`
  -- the same discipline `contracts.py` already documents for cost basis. A
  delta of -0.18 means the *contract* moves 18 cents per dollar of underlying;
  what the *position* does depends on how many you hold.
- **Vega is per volatility point, theta per calendar day, rho per rate point**,
  matching what the chain table already renders and what the vendor supplies.
- **`quantity > 0` is long and you paid.** `net_cost = sum(q * price *
  multiplier) + commission`, so a credit spread has a negative net cost. Every
  money figure in this package derives from that one rule.

**What is model-free and what is not.** Payoff *at expiry* is intrinsic value
minus what you paid: piecewise linear, exact, and needing no pricing model at
all. Breakevens, maximum gain and maximum loss all follow from it. Only the
value *before* expiry needs Black-Scholes, and only the probability of profit
needs a distribution. That split is deliberate -- the most useful half of this
package makes no modelling assumptions whatsoever, and says so.
"""

from market_lab.options.payoff import (
    PayoffProfile,
    breakevens,
    expiry_payoff,
    extremes,
    net_greeks,
    profile,
)
from market_lab.options.positions import (
    Leg,
    Position,
    leg_from_chain_row,
    stock_leg,
)

__all__ = [
    "Leg",
    "Position",
    "PayoffProfile",
    "breakevens",
    "expiry_payoff",
    "extremes",
    "leg_from_chain_row",
    "net_greeks",
    "profile",
    "stock_leg",
]
