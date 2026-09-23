"""Telling an option contract apart from a share, and what one contract controls.

The ledger stores every position as a `ticker` and a `shares` count, which is
true enough for equities and quietly wrong for options: `NFLX261002P69000`
bought at 0.53 is not $1.06 of exposure, it is **2 contracts over 100 shares
each**, so $106. Every money figure derived from quantity x price -- cost
basis, market value, realized gain, the performance series -- is off by the
contract multiplier until something applies it.

Prices stay in quote units. An option is quoted per underlying share (the
premium, 0.53), which is what the broker feed returns and what sits next to
`last_price` in the holdings table, so multiplying the *price* would make the
two columns incomparable. The multiplier belongs on the aggregates alone:

    total_cost   = shares x price x multiplier + commission
    avg_cost     = total_cost / (shares x multiplier)   # back in quote units
    market_value = shares x last_price x multiplier

Symbols follow the OCC layout the broker exports:

    NFLX  261002  P  69000
    root  YYMMDD  C/P  strike in thousandths -> $69.00

with the strike's leading zeros stripped (OCC pads it to 8 digits; moomoo does
not), so the strike is parsed by value rather than by width.

**Limit worth knowing:** the multiplier is assumed to be the standard 100.
A symbol cannot tell you otherwise -- mini contracts and contracts adjusted
for a split or spin-off carry their own deliverable, and conventionally a
mangled root (`NFLX1`) that this parser would simply read as a different
underlying. Nothing here detects that; a corporate action on an open option
position needs checking by hand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

# Shares of the underlying delivered by one standard equity option contract.
STANDARD_OPTION_MULTIPLIER = 100

# Root, then the two things that make it an option rather than a ticker that
# merely ends in digits: a real calendar date, and a C/P right. Anchored, so a
# partial match cannot promote an equity to an option.
_OCC_RE = re.compile(r"^(?P<root>[A-Z][A-Z0-9.]{0,5})(?P<date>\d{6})(?P<right>[CP])(?P<strike>\d{1,8})$")


@dataclass(frozen=True)
class OptionContract:
    root: str
    expiry: date
    right: str  # "C" | "P"
    strike: float

    def describe(self) -> str:
        kind = "call" if self.right == "C" else "put"
        return f"{self.root} {self.expiry:%d %b %Y} {self.strike:g} {kind}"


def parse_option_symbol(ticker: str) -> OptionContract | None:
    """An `OptionContract` if `ticker` is an OCC option symbol, else None.

    Returns None rather than raising: most tickers are equities, and "not an
    option" is the ordinary answer, not an error.
    """
    match = _OCC_RE.match((ticker or "").strip().upper())
    if match is None:
        return None

    raw = match.group("date")
    try:
        expiry = date(2000 + int(raw[:2]), int(raw[2:4]), int(raw[4:6]))
    except ValueError:
        # Six digits that are not a date -- an equity ticker that happens to
        # end in a digit run, not an option.
        return None

    return OptionContract(
        root=match.group("root"),
        expiry=expiry,
        right=match.group("right"),
        # OCC encodes the strike in thousandths of a dollar.
        strike=int(match.group("strike")) / 1000.0,
    )


def contract_multiplier(ticker: str) -> int:
    """Underlying shares per unit of `shares` for `ticker` -- 100 for an
    option, 1 for anything else.

    The one place the option/equity distinction turns into arithmetic, so
    every caller that multiplies a quantity by a price goes through here.
    """
    return STANDARD_OPTION_MULTIPLIER if parse_option_symbol(ticker) else 1
