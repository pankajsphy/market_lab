"""Whether a moomoo dataset covers a symbol, and if not, why in plain words.

This account's gateway is entitled very differently per market -- `LV3` for US
quotes, `LV1` for HK, and **no AU quote right at all**, which is why ASX
already routes to yfinance (`data.router`). Several datasets are narrower
still: the consolidated short-interest report is a US/HK instrument, and the
extended-hours session flag is US-only in the SDK itself.

So "we don't have that here" is an ordinary answer, not an error, and this
module is where it is written down once rather than rediscovered per caller.
The repo already answers the same question three ways and this generalises
them rather than replacing them:

- `router.max_lookback_days(market, ktype)` returns a cap or None
- `horizons.resolve(key, market)` returns a degraded horizon carrying a `note`
- `shorts_routes` returns `{"covered": false, "detail": ...}` with a **200**

**Reasons are written for a person, not as error codes.** They are rendered
straight into the UI and into Ask Claude's context, so "ASIC's feed covers
ASX-listed products only" is the register, not `ERR_MARKET_UNSUPPORTED`.

Three consumption rules, matching what those three precedents already do:

1. **Routes** return 200 with `covered: false`. A 4xx would say the request
   was wrong; it was not, the data simply is not sold here.
2. **Claude blocks** return `[]` when uncovered -- a block announcing its own
   absence on every American name is noise. But a *failure* still returns a
   line, because "the gateway did not answer" and "this market has no such
   feed" must not look the same in a prompt.
3. **Router and horizons** degrade with a note rather than raising.
"""

from __future__ import annotations

from dataclasses import dataclass

from market_lab.data.router import market_of

# Datasets this module gates. Names match the module that fetches them, so a
# reader can get from a `covered: false` in the UI to the code in one hop.
SHORT_INTEREST = "short_interest"
DAILY_SHORT_VOLUME = "daily_short_volume"
CAPITAL_FLOW = "capital_flow"
OPTIONS = "options"
TAPE = "tape"
EXTENDED_HOURS = "extended_hours"
REFERENCE = "reference"
CALENDARS = "calendars"
INSTITUTIONAL_HOLDING_CHANGES = "institutional_holding_changes"

# Markets the OpenD gateway serves quotes for at all. AU is absent from this
# account's entitlement entirely -- `get_user_info` returns no AU quote right,
# which is the root cause of every AU row below.
_GATEWAY_MARKETS = {"US", "HK", "SH", "SZ"}

_NO_AU = (
    "this account's moomoo gateway has no AU quote entitlement at all, so ASX "
    "data comes from yfinance instead"
)

# (dataset, market) -> reason it is NOT covered. Absent means covered.
_NOT_COVERED: dict[tuple[str, str], str] = {
    **{(d, "AU"): _NO_AU for d in (
        SHORT_INTEREST, DAILY_SHORT_VOLUME, CAPITAL_FLOW, OPTIONS, TAPE,
        EXTENDED_HOURS, REFERENCE, CALENDARS,
    )},
    # The consolidated short report is a US/HK instrument in the SDK itself
    # (`get_short_interest` returns a US frame and an HK frame, nothing else).
    (SHORT_INTEREST, "SH"): "this is the US/HK short-interest report; mainland listings have no equivalent here",
    (SHORT_INTEREST, "SZ"): "this is the US/HK short-interest report; mainland listings have no equivalent here",
    (DAILY_SHORT_VOLUME, "SH"): "daily short volume is reported for US and HK listings only",
    (DAILY_SHORT_VOLUME, "SZ"): "daily short volume is reported for US and HK listings only",
    # `extended_time`/`session` are documented in the SDK as applying only to
    # US subscriptions and US history requests.
    (EXTENDED_HOURS, "HK"): "pre- and post-market bars are a US-only feed",
    (EXTENDED_HOURS, "SH"): "pre- and post-market bars are a US-only feed",
    (EXTENDED_HOURS, "SZ"): "pre- and post-market bars are a US-only feed",
    (OPTIONS, "SH"): "this gateway serves US and HK options only",
    (OPTIONS, "SZ"): "this gateway serves US and HK options only",
}

# Datasets that are gone everywhere, regardless of market. Recorded here so an
# absence stays documented rather than being rediscovered as a bug and retried.
_RETIRED: dict[str, str] = {
    INSTITUTIONAL_HOLDING_CHANGES: (
        "retired by moomoo's upstream data provider -- use the institutional "
        "holders list instead"
    ),
}


@dataclass(frozen=True)
class Coverage:
    dataset: str
    market: str
    covered: bool
    # Empty when covered; otherwise why not, in words meant for a reader.
    reason: str = ""

    def as_dict(self) -> dict:
        """The shape routes return. Mirrors `shorts_routes`' existing payload
        so the frontend contract does not fork."""
        out = {"dataset": self.dataset, "market": self.market, "covered": self.covered}
        if not self.covered:
            out["detail"] = self.reason
        return out


def coverage(dataset: str, symbol: str) -> Coverage:
    """Whether `dataset` is available for `symbol` on this account."""
    market = market_of(symbol)

    retired = _RETIRED.get(dataset)
    if retired:
        return Coverage(dataset=dataset, market=market, covered=False, reason=retired)

    reason = _NOT_COVERED.get((dataset, market))
    if reason:
        return Coverage(dataset=dataset, market=market, covered=False, reason=reason)

    if market not in _GATEWAY_MARKETS:
        # A market nobody has listed a rule for. Refusing is the safe default:
        # inventing coverage would send a request that quietly returns nothing
        # and read as "no short interest" rather than "never asked".
        return Coverage(
            dataset=dataset, market=market, covered=False,
            reason=f"this gateway serves no {market} data on this account",
        )

    return Coverage(dataset=dataset, market=market, covered=True)


def is_covered(dataset: str, symbol: str) -> bool:
    return coverage(dataset, symbol).covered
