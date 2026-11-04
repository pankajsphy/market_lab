"""Synthetic quotes for any package strategy -- for testing the mechanics only.

A seeded random walk for the stock, each contract priced with Black-Scholes at
a fixed implied volatility, and a fixed-width market around that price. Nothing
here resembles real option markets closely enough to say whether a strategy
works; it exists so every strategy can be run, and its ledger read, without
an OpenD recording or uploaded quotes.

The hand-typed demos for strangles and ratio spreads (`strangle_cli`,
`spreads_cli`) are kept as they are: their tests pin exact numbers.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from market_lab.options.pricing import price

from . import catalog
from .packages import PackageStructure, trade_columns

SYMBOL = "DEMO"
START_SPOT = 100.
IV = .30
RATE = .04
DAYS = 40                 # enough paired trades for the block intervals to appear
HOLD_MINUTES = 90
SPREAD = .05              # per share, bid to ask
SIZE = 50
WIDTH = 5.                # strike step between legs
FRONT_DAYS, BACK_DAYS = 14, 42

# Strike per role as a multiple of WIDTH from the at-the-money strike.
_OFFSETS = {
    "long_straddle": {"call": 0, "put": 0},
    "short_straddle": {"call": 0, "put": 0},
    "short_strangle": {"put": -1, "call": 1},
    "bull_call_spread": {"long": 0, "short": 1},
    "bear_call_spread": {"short": 0, "long": 1},
    "bull_put_spread": {"long": -1, "short": 0},
    "bear_put_spread": {"long": 0, "short": -1},
    "call_butterfly": {"lower": -1, "middle": 0, "upper": 1},
    "put_butterfly": {"lower": -1, "middle": 0, "upper": 1},
    "iron_butterfly": {"long_put": -1, "short_put": 0, "short_call": 0, "long_call": 1},
    "iron_condor": {"long_put": -2, "short_put": -1, "short_call": 1, "long_call": 2},
    "call_calendar": {"short_front": 0, "long_back": 0},
    "put_calendar": {"short_front": 0, "long_back": 0},
    "call_diagonal": {"short_front": 1, "long_back": 0},
    "put_diagonal": {"short_front": -1, "long_back": 0},
}


def _sessions(days):
    # January-February: New York is UTC-5, so the regular session is 14:30-21:00 UTC.
    return pd.DataFrame({"open_at": [d + pd.Timedelta(hours=14, minutes=30) for d in days],
                         "close_at": [d + pd.Timedelta(hours=21) for d in days]})


def synthetic_packages(structure: PackageStructure, *, seed: int = 7, days: int = DAYS):
    """(quotes, trades, sessions) for one trade per day of `structure`'s strategy."""
    spec = structure.spec
    if spec.key not in _OFFSETS:
        raise ValueError(f"No synthetic layout for {spec.label.lower()}; use its own demo.")
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2026-01-05", periods=days, tz="UTC")
    minute_vol = IV / np.sqrt(252 * 390)
    spot = START_SPOT
    quote_rows, trades = [], []
    for n, day in enumerate(dates):
        spot *= float(np.exp(rng.normal(0, IV / np.sqrt(252))))       # overnight move
        entry = day + pd.Timedelta(hours=15)
        steps = HOLD_MINUTES + 3
        path = spot * np.exp(np.cumsum(np.r_[0., rng.normal(-minute_vol ** 2 / 2, minute_vol, steps - 1)]))
        atm = WIDTH * round(spot / WIDTH)
        expiries = {"front": day + pd.Timedelta(days=FRONT_DAYS, hours=21),
                    "back": day + pd.Timedelta(days=BACK_DAYS, hours=21)}
        legs = {}
        for role, option_type, _ in structure.legs():
            strike = atm + WIDTH * _OFFSETS[spec.key][role.name]
            expiry = expiries[role.expiry]
            code = f"{SYMBOL}-{expiry:%y%m%d}{option_type[0].upper()}{strike:g}"
            legs[role.name] = (code, strike, expiry)
            for i, s in enumerate(path):
                at = entry + pd.Timedelta(minutes=i - 1)
                years = (expiry - at).total_seconds() / (365 * 86400)
                mid = price(float(s), strike, years, RATE, 0., IV, option_type)
                bid = max(round(mid - SPREAD / 2, 2), .01)
                quote_rows.append({"timestamp": at, "contract": code, "bid": bid, "ask": round(bid + SPREAD, 2),
                                   "bid_size": SIZE, "ask_size": SIZE})
        row = {"trade_id": f"demo-{n + 1:03d}", "symbol": SYMBOL, "entry_at": entry,
               "exit_at": entry + pd.Timedelta(minutes=HOLD_MINUTES), "spot": round(spot, 2),
               "quantity": 1, "earnings_at": ""}
        for name, (code, strike, expiry) in legs.items():
            row[f"{name}_contract"], row[f"{name}_strike"] = code, strike
            if spec.time_spread:
                row[f"{name}_expiry"] = expiry
            else:
                row["expiry_at"] = expiry
        trades.append(row)
        spot = float(path[-1])
    required, optional = trade_columns(spec.key)
    quotes = pd.DataFrame(quote_rows).drop_duplicates(["timestamp", "contract"])
    return quotes, pd.DataFrame(trades)[required + optional], _sessions(dates)


def has_layout(strategy: str) -> bool:
    return strategy in _OFFSETS and strategy in catalog.STRATEGIES
