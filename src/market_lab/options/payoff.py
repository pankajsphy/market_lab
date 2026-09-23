"""What a position pays at expiry, and where it turns.

Everything here is **model-free**. Payoff at expiry is intrinsic value minus
what you paid: piecewise linear in the underlying, with a kink at every
strike. No Black-Scholes, no volatility, no interest rate, no distribution --
just arithmetic on the position you hold. That makes it the half of this
package that cannot be wrong for modelling reasons, which is why it ships
first and alone.

**Breakevens and extremes are solved, never sampled.** A payoff curve is
linear between consecutive strikes, so its extrema can only occur at a strike
or out in a tail, and it can only cross zero once per segment. Both are exact
from the kink list. Reading them off a sampled grid instead would miss a
turning point between two sample points and report "max loss $412" when the
real answer is $500 -- plausible, wrong, and invisible. The tests assert exact
values precisely so a sampled implementation fails them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from market_lab.options.positions import Leg, Position

# How far past the outermost strike the drawn curve runs, as a fraction of
# spot. Wide enough to show both tails turning over; not so wide that the
# interesting region is squeezed into the middle.
_TAIL_FRACTION = 0.35
_CURVE_POINTS = 201


def _leg_value_at_expiry(leg: Leg, spot: float | np.ndarray):
    """What one leg is worth at expiry, per share, at underlying `spot`."""
    if leg.contract is None:
        return spot  # stock is worth the stock
    strike = leg.contract.strike
    if leg.contract.right == "C":
        return np.maximum(spot - strike, 0.0)
    return np.maximum(strike - spot, 0.0)


def expiry_payoff(position: Position, prices) -> np.ndarray:
    """Profit or loss at expiry, in money, at each price in `prices`.

    Value of what you hold, minus what you paid for it. A short leg's
    quantity is negative, so it contributes negative value -- the obligation
    -- and its negative cost already added the credit received.
    """
    grid = np.asarray(prices, dtype=float)
    value = np.zeros_like(grid)
    for leg in position.legs:
        value += leg.quantity * leg.multiplier * _leg_value_at_expiry(leg, grid)
    return value - position.net_cost


def _tail_slope(position: Position, *, upward: bool) -> float:
    """Money gained per dollar of underlying, far above or below every strike.

    Out there every call is either certainly exercised or certainly not, so
    the slope is a constant: the signed share count of whatever still
    responds to price.
    """
    slope = 0.0
    for leg in position.legs:
        size = leg.quantity * leg.multiplier
        if leg.contract is None:
            slope += size
        elif leg.contract.right == "C":
            slope += size if upward else 0.0
        else:
            slope += 0.0 if upward else -size
    return slope


def _kinks(position: Position) -> list[float]:
    """The strikes, which is where the curve can change direction."""
    return position.strikes


def breakevens(position: Position) -> list[float]:
    """Every underlying price at which the position exactly breaks even.

    Exact. Within each segment the payoff is a straight line, so a sign
    change means one root, found by linear interpolation rather than search.
    """
    kinks = _kinks(position)
    if not kinks:
        return []

    # Points either side of the kinked region let the tails be tested too.
    span = max(kinks[-1] - kinks[0], kinks[0] * _TAIL_FRACTION, 1.0)
    points = [max(kinks[0] - span, 0.0)] + kinks + [kinks[-1] + span]
    values = expiry_payoff(position, points)

    found: list[float] = []
    for i in range(len(points) - 1):
        a, b = values[i], values[i + 1]
        if a == 0.0:
            found.append(points[i])
        if (a < 0 < b) or (b < 0 < a):
            # Linear within the segment, so this root is exact.
            found.append(points[i] + (points[i + 1] - points[i]) * (-a / (b - a)))
    if values[-1] == 0.0:
        found.append(points[-1])

    # Plain floats, not numpy scalars: these go straight into a JSON response
    # and `np.float64` serialises as an object in some encoders.
    return sorted({round(float(p), 6) for p in found})


@dataclass(frozen=True, kw_only=True)
class Extremes:
    max_gain: float | None       # None when unbounded
    max_loss: float | None       # None when unbounded; otherwise negative or zero
    unbounded_up: bool
    unbounded_down: bool
    max_gain_at: float | None = None
    max_loss_at: float | None = None


def extremes(position: Position) -> Extremes:
    """Best and worst outcome at expiry, exactly.

    A turning point can only be at a strike, so evaluating every strike plus
    checking both tail slopes is complete. An unbounded side reports `None`
    rather than a number from the edge of an arbitrary grid -- "max gain
    $9,400" on a long call is an artefact of where the chart stopped.
    """
    kinks = _kinks(position)
    up_slope = _tail_slope(position, upward=True)

    # **Only the upside is unbounded.** A share price cannot go below zero,
    # so everything to the downside terminates at spot 0 and is bounded --
    # which is why a short put's risk is the strike, not infinity, however
    # often it is described as unlimited. The downward slope therefore does
    # not produce an unbounded verdict; the value at zero is simply one more
    # candidate, and it is already in the list below.
    unbounded_up = up_slope > 1e-9
    loss_unbounded_up = up_slope < -1e-9

    candidates = list(kinks) if kinks else [position.spot or 0.0]
    # Zero matters and is not a strike: a long put's best case is the
    # underlying going to nothing, which only shows up if it is evaluated.
    candidates = sorted({0.0, *candidates})
    values = expiry_payoff(position, candidates)

    best_i = int(np.argmax(values))
    worst_i = int(np.argmin(values))

    return Extremes(
        max_gain=None if unbounded_up else float(values[best_i]),
        max_loss=None if loss_unbounded_up else float(values[worst_i]),
        unbounded_up=unbounded_up,
        # Kept in the shape for callers, and always False: see above.
        unbounded_down=False,
        max_gain_at=None if unbounded_up else float(candidates[best_i]),
        max_loss_at=None if loss_unbounded_up else float(candidates[worst_i]),
    )


def net_greeks(position: Position) -> dict:
    """Position Greeks, scaled by size, from the vendor's per-share values.

    No model: these are the broker's own numbers multiplied by how much is
    held. A leg missing a Greek contributes nothing and is counted in
    `missing`, so a partial total is visible as partial rather than passing
    for complete.
    """
    totals = {"delta": 0.0, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0}
    missing: list[str] = []

    for leg in position.legs:
        size = leg.quantity * leg.multiplier
        for name in totals:
            value = getattr(leg, name)
            if value is None:
                if leg.code not in missing:
                    missing.append(leg.code)
                continue
            totals[name] += size * float(value)

    totals["missing_greeks_for"] = missing
    return totals


def price_grid(position: Position, *, points: int = _CURVE_POINTS) -> np.ndarray:
    """Underlying prices to draw the curve over.

    Centred on the strikes and the spot, widened enough that both tails are
    visibly turning rather than cut off mid-bend.
    """
    anchors = [p for p in ([position.spot] if position.spot else []) + position.strikes if p]
    if not anchors:
        raise ValueError("a position needs a spot or at least one strike to draw")

    low, high = min(anchors), max(anchors)
    pad = max((high - low) * 0.5, high * _TAIL_FRACTION)
    return np.linspace(max(low - pad, 0.0), high + pad, points)


@dataclass(kw_only=True)
class PayoffProfile:
    prices: list[float]
    expiry_pnl: list[float]
    net_cost: float
    breakevens: list[float] = field(default_factory=list)
    max_gain: float | None = None
    max_loss: float | None = None
    unbounded_up: bool = False
    unbounded_down: bool = False
    greeks: dict = field(default_factory=dict)
    spot: float | None = None
    expiry: str | None = None
    warnings: list[str] = field(default_factory=list)


def profile(position: Position) -> PayoffProfile:
    """Everything the payoff view needs, in one pass."""
    warnings: list[str] = []

    expiry = position.single_expiry()
    if expiry is None and position.expiries:
        # Refused rather than drawn: see the module docstring on calendars.
        raise ValueError(
            "this position spans more than one expiry, which has no single "
            "payoff-at-expiry -- evaluate one expiry at a time"
        )

    grid = price_grid(position)
    pnl = expiry_payoff(position, grid)
    edges = extremes(position)

    quoted = [leg for leg in position.legs if leg.spread is not None and leg.price]
    if quoted:
        widest = max(quoted, key=lambda leg: (leg.spread or 0) / leg.price)
        relative = (widest.spread or 0) / widest.price
        if relative > 0.15:
            warnings.append(
                f"{widest.code} is quoted {widest.bid:g}/{widest.ask:g} -- a spread "
                f"of {relative:.0%} of its price, so what this position costs to "
                "open is not knowable to better than that"
            )
    untraded = [leg.code for leg in position.legs if leg.is_option and not leg.volume]
    if untraded:
        warnings.append(
            f"{', '.join(untraded)} has not traded today, so its quote may be "
            "indicative rather than live"
        )

    return PayoffProfile(
        prices=[float(p) for p in grid],
        expiry_pnl=[float(v) for v in pnl],
        net_cost=position.net_cost,
        breakevens=breakevens(position),
        max_gain=edges.max_gain,
        max_loss=edges.max_loss,
        unbounded_up=edges.unbounded_up,
        unbounded_down=edges.unbounded_down,
        greeks=net_greeks(position),
        spot=position.spot,
        expiry=expiry.isoformat() if expiry else None,
        warnings=warnings,
    )


def value_at(position: Position, prices, *, t: float, r: float = 0.04,
             q: float = 0.0, iv_shift: float = 0.0) -> list[float] | None:
    """Profit or loss at a date *before* expiry, at each price.

    Unlike `expiry_payoff` this needs a model, and it needs a volatility per
    leg. **Per-leg implied vol, held constant** -- the skew across strikes is
    what gives a spread its character, and flattening it to one chain-level
    number would make a vertical disagree with the market's own valuation of
    the same vertical.

    Returns **None** when any option leg has no usable volatility. An
    untraded strike reports a vendor IV of zero, and inheriting the chain's
    average for it would silently invent a price for the one contract nobody
    is willing to quote. The expiry curve is still exact in that case, which
    is why the caller keeps it and drops only this.

    `iv_shift` moves every leg's vol by that many points, so the assumption
    can be poked rather than merely disclosed.
    """
    from market_lab.options.binomial import option_price

    grid = np.asarray(prices, dtype=float)
    value = np.zeros_like(grid)

    for leg in position.legs:
        size = leg.quantity * leg.multiplier
        if leg.contract is None:
            value += size * grid
            continue
        sigma = (leg.iv or 0.0) + iv_shift
        if sigma <= 0:
            return None
        # Black-Scholes for calls; for puts, plus the early-exercise premium
        # these contracts are American and carry. Against the vendor's own
        # quotes the uncorrected price was 45 cents light on a deep in-the-
        # money put and exact on every call, which is what that correction is.
        value += size * option_price(
            grid, leg.contract.strike, t, r, q, sigma, leg.contract.right
        )

    return [float(v) for v in value - position.net_cost]
