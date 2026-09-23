"""Legs and positions, built from real chain rows rather than typed numbers.

A leg is one instrument held in some signed quantity. A position is a list of
them plus the spot they were priced against.

**Legs are built by picking a row off the live chain, not by entering a
strike.** That is not a UI preference -- it removes a whole class of error.
A typed strike can be one that is not listed, an expiry the contract does not
have, or a price nobody is quoting; a row off the chain carries its own code,
strike, expiry, right, multiplier, quote and Greeks, all mutually consistent
and all the broker's own. `stock_leg` is the one exception, because the
underlying has no chain row.

**Which price.** The vendor gives a bid, an ask and a last. Mid is the
default because it is the only one of the three that is a *current* statement
about value -- a last price can be hours old on a strike nobody has traded
today. But mid is not what you would pay, so `price_basis` records which was
used and the ask/bid basis exists for asking "what does this actually cost to
open".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from market_lab.portfolio.contracts import (
    STANDARD_OPTION_MULTIPLIER,
    OptionContract,
    parse_option_symbol,
)

# How a leg's price was chosen. `mid` values a position, `ask`/`bid` price
# what opening it would actually cost -- crossing the spread on every leg.
PRICE_BASES = ("mid", "last", "ask", "bid", "natural")

_RIGHT_FROM_VENDOR = {"CALL": "C", "PUT": "P"}


@dataclass(frozen=True, kw_only=True)
class Leg:
    """One instrument in a position, in a signed quantity.

    `quantity` is in contracts for an option and shares for stock; positive
    is long. `multiplier` converts a per-share price into what one unit of
    `quantity` is worth -- 100 for a standard option, 1 for stock.
    """

    kind: str                      # "option" | "stock"
    code: str                      # the gateway's code, e.g. US.NFLX261002P69000
    quantity: float                # signed: positive is long
    price: float                   # per share, in the basis named below
    price_basis: str = "mid"
    multiplier: int = STANDARD_OPTION_MULTIPLIER
    contract: OptionContract | None = None   # None for a stock leg
    # Vendor-supplied, per share. Kept so a position can report its Greeks
    # without a pricing model; `iv` is a **decimal** here, converted once on
    # the way in from the vendor's percent.
    iv: float | None = None
    delta: float | None = None
    gamma: float | None = None
    vega: float | None = None
    theta: float | None = None
    rho: float | None = None
    # What the quote looked like, for judging how much to trust `price`.
    bid: float | None = None
    ask: float | None = None
    volume: float | None = None
    open_interest: float | None = None
    commission: float = 0.0

    @property
    def is_option(self) -> bool:
        return self.kind == "option"

    @property
    def cost(self) -> float:
        """What this leg cost to open. Negative when it was sold."""
        return self.quantity * self.price * self.multiplier + self.commission

    @property
    def spread(self) -> float | None:
        """Ask minus bid, per share. None when the leg is not quoted."""
        if self.bid is None or self.ask is None:
            return None
        return self.ask - self.bid

    def describe(self) -> str:
        side = "long" if self.quantity > 0 else "short"
        size = abs(self.quantity)
        if self.contract is not None:
            return f"{side} {size:g} x {self.contract.describe()}"
        return f"{side} {size:g} shares"


@dataclass(kw_only=True)
class Position:
    """A set of legs, and the spot they were priced against."""

    symbol: str
    legs: list[Leg] = field(default_factory=list)
    spot: float | None = None
    as_of: date | None = None

    @property
    def net_cost(self) -> float:
        """What the whole position cost to open.

        Negative for a credit -- you were paid. Every other money figure in
        this package is measured against this one number.
        """
        return sum(leg.cost for leg in self.legs)

    @property
    def expiries(self) -> list[date]:
        return sorted({leg.contract.expiry for leg in self.legs if leg.contract})

    @property
    def strikes(self) -> list[float]:
        """The kinks in the payoff, which is where every exact answer comes
        from -- breakevens and extrema can only occur at a strike or in a
        tail."""
        return sorted({leg.contract.strike for leg in self.legs if leg.contract})

    def single_expiry(self) -> date | None:
        """The one expiry, or None when the legs span several.

        A calendar spread has no single "payoff at expiry", and drawing one
        anyway produces a straight line that looks plausible and is wrong --
        so callers check this rather than discovering it in the shape of a
        chart.
        """
        found = self.expiries
        return found[0] if len(found) == 1 else None


def _pick_price(row: dict, basis: str, quantity: float) -> tuple[float, str]:
    """The per-share price for a leg, and the basis actually used.

    Falls back when a quote is missing rather than failing: an untraded strike
    has no bid, and the caller still wants a number with an honest label
    attached. `natural` is what you would really pay -- buy the ask, sell the
    bid.
    """
    bid, ask, last = row.get("bid_price"), row.get("ask_price"), row.get("last_price")

    if basis == "natural":
        basis = "ask" if quantity > 0 else "bid"

    if basis == "mid" and bid is not None and ask is not None and ask >= bid > 0:
        return (bid + ask) / 2.0, "mid"
    if basis == "ask" and ask:
        return float(ask), "ask"
    if basis == "bid" and bid:
        return float(bid), "bid"
    if last is not None:
        # Named honestly: a last price is a record of someone else's trade at
        # an unknown time, not a current statement about value.
        return float(last), "last"
    if bid is not None and ask is not None:
        return (bid + ask) / 2.0, "mid"
    raise ValueError(f"{row.get('code')} has no usable price")


def leg_from_chain_row(row: dict, *, quantity: float, price_basis: str = "mid") -> Leg:
    """One leg from one row of `moomoo_options.chain`.

    Raises on a row that is not an option contract, rather than guessing --
    a code that does not parse is a bug upstream, not a stock leg.
    """
    if price_basis not in PRICE_BASES:
        raise ValueError(f"price_basis must be one of {PRICE_BASES}, not {price_basis!r}")
    if not quantity:
        raise ValueError("a leg needs a non-zero quantity")

    code = str(row.get("code", ""))
    # The gateway prefixes its market ("US.NFLX261002P69000"); the OCC body is
    # what `portfolio.contracts` parses, and is the same symbol the ledger
    # stores for a real holding.
    occ = code.split(".", 1)[-1]
    contract = parse_option_symbol(occ)
    if contract is None:
        raise ValueError(f"{code!r} is not an option contract code")

    price, used = _pick_price(row, price_basis, quantity)
    iv = row.get("option_implied_volatility")

    return Leg(
        kind="option",
        code=code,
        quantity=quantity,
        price=price,
        price_basis=used,
        multiplier=int(row.get("option_contract_multiplier") or STANDARD_OPTION_MULTIPLIER),
        contract=contract,
        # The vendor reports volatility as a percent. This is the one place
        # it becomes a decimal; nothing downstream converts again.
        iv=(float(iv) / 100.0) if iv else None,
        delta=row.get("option_delta"),
        gamma=row.get("option_gamma"),
        vega=row.get("option_vega"),
        theta=row.get("option_theta"),
        rho=row.get("option_rho"),
        bid=row.get("bid_price"),
        ask=row.get("ask_price"),
        volume=row.get("volume"),
        open_interest=row.get("option_open_interest"),
    )


def stock_leg(symbol: str, *, quantity: float, price: float) -> Leg:
    """The underlying as a leg, so covered calls and collars work.

    Delta is exactly 1 per share by definition, and every other Greek is
    zero -- stated rather than left None, because a covered call's net delta
    is wrong without it.
    """
    return Leg(
        kind="stock", code=symbol, quantity=quantity, price=price,
        price_basis="last", multiplier=1, contract=None,
        delta=1.0, gamma=0.0, vega=0.0, theta=0.0, rho=0.0,
    )
