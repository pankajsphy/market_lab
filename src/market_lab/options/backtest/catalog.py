"""The option strategies a package backtest can replay, as data.

Each strategy is a fixed set of named legs ("roles"): which option type, bought
or sold, how many per unit, and which expiry. Strike rules are stated as
comparisons between roles, so a trade whose strikes do not make the named
strategy is refused rather than replayed as something else -- a "bull call
spread" with the strikes the wrong way round is a bear call spread, and its
results would be filed under the wrong name.

The return basis says what targets, stops and `net_return` are fractions of:

- ``max_loss``: the exact worst payoff at expiry from the trade's own entry
  fills and entry fees (`options.payoff.extremes`). Only for single-expiry
  strategies whose loss is bounded.
- ``capital``: an explicit reference capital per unit, for strategies whose
  loss is unbounded (or, for ratio spreads and backspreads, as they always
  have been).
- ``debit``: the net debit paid, for calendars and diagonals, which have no
  single payoff at expiry. A credit entry has no positive basis and is skipped.

The long strangle is not here: its legs exit independently, which is its own
engine (`strangle.py`).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Role:
    name: str
    label: str
    option_type: str | None   # None: the structure's option type (ratio spreads, backspreads)
    side: int                 # +1 bought, -1 sold
    count: int | None = 1     # per unit; None: the structure's long/short count
    expiry: str = "front"     # "front" or "back"; only time spreads use "back"


@dataclass(frozen=True)
class Strategy:
    key: str
    label: str
    group: str
    description: str
    roles: tuple[Role, ...]
    strikes: tuple[tuple[str, str, str], ...]   # (role, "<" | "=" | "!=", role)
    return_basis: str                            # "max_loss" | "capital" | "debit"
    typed: bool = False                          # option type chosen by the user
    custom_counts: bool = False                  # long/short counts chosen by the user

    @property
    def time_spread(self) -> bool:
        return any(r.expiry == "back" for r in self.roles)

    def describe(self) -> dict:
        out = asdict(self)
        out["time_spread"] = self.time_spread
        return out


GROUPS = ("Straddles & short premium", "Vertical spreads", "Ratio spreads",
          "Butterflies & condors", "Calendars & diagonals")

_call, _put = "call", "put"
_BUY, _SELL = 1, -1


def _vertical(key, label, option_type, side_of_lower, description, basis="max_loss"):
    lower_role = "long" if side_of_lower == _BUY else "short"
    upper_role = "short" if lower_role == "long" else "long"
    return Strategy(
        key, label, GROUPS[1], description,
        (Role("long", f"Buy {option_type}", option_type, _BUY), Role("short", f"Sell {option_type}", option_type, _SELL)),
        ((lower_role, "<", upper_role),), basis)


STRATEGIES: dict[str, Strategy] = {s.key: s for s in (
    Strategy("long_straddle", "Long straddle", GROUPS[0],
             "Buy a call and a put at the same strike; profits from a large move either way.",
             (Role("call", "Buy call", _call, _BUY), Role("put", "Buy put", _put, _BUY)),
             (("call", "=", "put"),), "max_loss"),
    Strategy("short_straddle", "Short straddle", GROUPS[0],
             "Sell a call and a put at the same strike; collects premium if the stock stays put. Upside loss is unlimited.",
             (Role("call", "Sell call", _call, _SELL), Role("put", "Sell put", _put, _SELL)),
             (("call", "=", "put"),), "capital"),
    Strategy("short_strangle", "Short strangle", GROUPS[0],
             "Sell a put below and a call above; collects premium inside the range. Upside loss is unlimited.",
             (Role("put", "Sell put", _put, _SELL), Role("call", "Sell call", _call, _SELL)),
             (("put", "<", "call"),), "capital"),
    _vertical("bull_call_spread", "Bull call spread", _call, _BUY,
              "Buy a lower-strike call, sell a higher one; a debit spread that gains as the stock rises."),
    _vertical("bear_call_spread", "Bear call spread", _call, _SELL,
              "Sell a lower-strike call, buy a higher one; a credit spread that gains if the stock stays below."),
    _vertical("bull_put_spread", "Bull put spread", _put, _BUY,
              "Buy a lower-strike put, sell a higher one; a credit spread that gains if the stock stays above."),
    _vertical("bear_put_spread", "Bear put spread", _put, _SELL,
              "Buy a higher-strike put, sell a lower one; a debit spread that gains as the stock falls."),
    Strategy("ratio_spread", "Ratio spread", GROUPS[2],
             "Buy fewer options than you sell, of one type; a call ratio spread has unlimited upside loss.",
             (Role("long", "Buy", None, _BUY, None), Role("short", "Sell", None, _SELL, None)),
             (), "capital", typed=True, custom_counts=True),
    Strategy("backspread", "Backspread", GROUPS[2],
             "Sell fewer options than you buy, of one type; profits from a large move in its direction.",
             (Role("long", "Buy", None, _BUY, None), Role("short", "Sell", None, _SELL, None)),
             (), "capital", typed=True, custom_counts=True),
    Strategy("call_butterfly", "Call butterfly", GROUPS[3],
             "Buy a low and a high call, sell two in the middle; pays most if the stock finishes at the middle strike.",
             (Role("lower", "Buy lower call", _call, _BUY), Role("middle", "Sell middle calls", _call, _SELL, 2),
              Role("upper", "Buy upper call", _call, _BUY)),
             (("lower", "<", "middle"), ("middle", "<", "upper")), "max_loss"),
    Strategy("put_butterfly", "Put butterfly", GROUPS[3],
             "Buy a low and a high put, sell two in the middle; pays most if the stock finishes at the middle strike.",
             (Role("lower", "Buy lower put", _put, _BUY), Role("middle", "Sell middle puts", _put, _SELL, 2),
              Role("upper", "Buy upper put", _put, _BUY)),
             (("lower", "<", "middle"), ("middle", "<", "upper")), "max_loss"),
    Strategy("iron_butterfly", "Iron butterfly", GROUPS[3],
             "Sell a put and a call at the same strike, buy wings either side; defined-risk short straddle.",
             (Role("long_put", "Buy put wing", _put, _BUY), Role("short_put", "Sell put", _put, _SELL),
              Role("short_call", "Sell call", _call, _SELL), Role("long_call", "Buy call wing", _call, _BUY)),
             (("long_put", "<", "short_put"), ("short_put", "=", "short_call"), ("short_call", "<", "long_call")),
             "max_loss"),
    Strategy("iron_condor", "Iron condor", GROUPS[3],
             "Sell a put spread below and a call spread above; defined-risk short strangle.",
             (Role("long_put", "Buy put wing", _put, _BUY), Role("short_put", "Sell put", _put, _SELL),
              Role("short_call", "Sell call", _call, _SELL), Role("long_call", "Buy call wing", _call, _BUY)),
             (("long_put", "<", "short_put"), ("short_put", "<", "short_call"), ("short_call", "<", "long_call")),
             "max_loss"),
    Strategy("call_calendar", "Call calendar", GROUPS[4],
             "Sell a near-dated call, buy a later-dated call at the same strike; closed before the near expiry.",
             (Role("short_front", "Sell near call", _call, _SELL), Role("long_back", "Buy later call", _call, _BUY, 1, "back")),
             (("short_front", "=", "long_back"),), "debit"),
    Strategy("put_calendar", "Put calendar", GROUPS[4],
             "Sell a near-dated put, buy a later-dated put at the same strike; closed before the near expiry.",
             (Role("short_front", "Sell near put", _put, _SELL), Role("long_back", "Buy later put", _put, _BUY, 1, "back")),
             (("short_front", "=", "long_back"),), "debit"),
    Strategy("call_diagonal", "Call diagonal", GROUPS[4],
             "Sell a near-dated call, buy a later-dated call at a different strike; closed before the near expiry.",
             (Role("short_front", "Sell near call", _call, _SELL), Role("long_back", "Buy later call", _call, _BUY, 1, "back")),
             (("short_front", "!=", "long_back"),), "debit"),
    Strategy("put_diagonal", "Put diagonal", GROUPS[4],
             "Sell a near-dated put, buy a later-dated put at a different strike; closed before the near expiry.",
             (Role("short_front", "Sell near put", _put, _SELL), Role("long_back", "Buy later put", _put, _BUY, 1, "back")),
             (("short_front", "!=", "long_back"),), "debit"),
)}


def get(key: str) -> Strategy:
    try:
        return STRATEGIES[key]
    except KeyError:
        raise ValueError(f"Unknown strategy {key!r}. Choose one of: {', '.join(STRATEGIES)}.") from None


def check_strikes(strategy: Strategy, strikes: dict[str, float], *, option_type: str | None = None,
                  trade_id: str = "") -> None:
    """Refuse strikes that do not make this strategy."""
    prefix = f"{trade_id}: " if trade_id else ""
    for a, op, b in strategy.strikes:
        x, y = strikes[a], strikes[b]
        ok = x < y if op == "<" else x == y if op == "=" else x != y
        if not ok:
            words = {"<": "below", "=": "equal to", "!=": "different from"}[op]
            raise ValueError(f"{prefix}{a} strike must be {words} {b} strike for a {strategy.label.lower()}.")
    if strategy.key in ("ratio_spread", "backspread"):
        # The bought leg sits nearer the money in a ratio spread and further out in a backspread.
        long_is_lower = (option_type == "call") == (strategy.key == "ratio_spread")
        if strikes["long"] == strikes["short"] or (strikes["long"] < strikes["short"]) != long_is_lower:
            order = "below" if long_is_lower else "above"
            raise ValueError(f"{prefix}long strike must be {order} short strike for this strategy.")


# The long strangle is listed with the others, though its own engine replays it.
STRANGLE = Strategy("strangle", "Long strangle", GROUPS[0],
                    "Buy a call above and a put below; each leg exits on its own target.",
                    (Role("call", "Buy call", _call, _BUY), Role("put", "Buy put", _put, _BUY)),
                    (("put", "<", "call"),), "debit")


def listing() -> list[dict]:
    """Every strategy the page offers, in group order, as plain data."""
    entries = [{**STRANGLE.describe(), "independent_exits": True}]
    entries += [{**s.describe(), "independent_exits": False} for s in STRATEGIES.values()]
    return sorted(entries, key=lambda e: GROUPS.index(e["group"]))
