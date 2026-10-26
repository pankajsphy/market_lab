"""Historical quote replay for call/put ratio spreads and backspreads.

All legs enter and exit as one package. Reference capital is an explicit return
normalizer, not a margin estimate or a loss limit. Standard 100-share US options
only; the caller verifies contract type, underlying, expiry and adjustments.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from market_lab.forecasting.distribution.config import symbol as normalize_symbol
from . import catalog
from .packages import PackageLeg, PackageRules, PackageStructure, PackageTrade, replay_package, run_targets
from .strangle import _positive, _timestamp, _Sessions, _prepare_quotes


@dataclass(frozen=True)
class SpreadStructure:
    strategy: str = "ratio_spread"
    option_type: str = "call"
    long_count: int | None = None
    short_count: int | None = None
    capital_basis: float = 1000.

    def __post_init__(self):
        if self.strategy not in ("ratio_spread", "backspread"):
            raise ValueError("strategy must be ratio_spread or backspread.")
        if self.option_type not in ("call", "put"):
            raise ValueError("option_type must be call or put.")
        for key, default in (("long_count", 1 if self.strategy == "ratio_spread" else 2),
                             ("short_count", 2 if self.strategy == "ratio_spread" else 1)):
            value = getattr(self, key)
            if value is None:
                object.__setattr__(self, key, default)
            elif isinstance(value, bool) or not isinstance(value, (int, np.integer)) or value < 1:
                raise ValueError(f"{key} must be a positive integer.")
        if (self.short_count > self.long_count) != (self.strategy == "ratio_spread") or self.long_count == self.short_count:
            raise ValueError("Ratio spreads sell more contracts than they buy; backspreads buy more than they sell.")
        _positive(self.capital_basis, "capital_basis")


# Same rules as every package strategy: targets and stops are fractions of reference capital here.
SpreadRules = PackageRules


@dataclass(frozen=True)
class SpreadTrade:
    trade_id: str
    symbol: str
    entry_at: pd.Timestamp
    exit_at: pd.Timestamp
    expiry_at: pd.Timestamp
    spot: float
    long_contract: str
    short_contract: str
    long_strike: float
    short_strike: float
    quantity: int = 1
    earnings_at: pd.Timestamp | None = None

    def __post_init__(self):
        for key in ("trade_id", "symbol", "long_contract", "short_contract"):
            if not isinstance(getattr(self, key), str) or not getattr(self, key).strip():
                raise ValueError(f"{key} must be a nonempty string.")
        if self.long_contract == self.short_contract:
            raise ValueError("Long and short legs must have distinct contracts.")
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))
        for key in ("entry_at", "exit_at", "expiry_at"):
            object.__setattr__(self, key, _timestamp(getattr(self, key), key))
        if not self.entry_at < self.exit_at < self.expiry_at:
            raise ValueError("Require entry_at < exit_at < expiry_at; exercise is not simulated.")
        for key in ("spot", "long_strike", "short_strike"):
            _positive(getattr(self, key), key)
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, (int, np.integer)) or self.quantity < 1:
            raise ValueError("quantity must be a positive integer number of spread units.")
        if self.earnings_at is not None:
            object.__setattr__(self, "earnings_at", _timestamp(self.earnings_at, "earnings_at"))


def trades_from_frame(frame):
    columns = set(SpreadTrade.__dataclass_fields__)
    required = columns - {"quantity", "earnings_at"}
    if not required.issubset(frame.columns):
        raise ValueError(f"Trades missing columns: {sorted(required - set(frame.columns))}")
    trades = []
    for source in frame.to_dict("records"):
        row = {k: v for k, v in source.items() if k in columns}
        if pd.isna(row.get("earnings_at")) or row.get("earnings_at") == "":
            row["earnings_at"] = None
        if "quantity" in row:
            value = float(row["quantity"])
            if isinstance(row["quantity"], bool) or not np.isfinite(value) or not value.is_integer():
                raise ValueError("quantity must be a positive integer.")
            row["quantity"] = int(value)
        trades.append(SpreadTrade(**row))
    return trades


def _validate_strikes(trade, structure):
    catalog.check_strikes(catalog.get(structure.strategy), {"long": trade.long_strike, "short": trade.short_strike},
                          option_type=structure.option_type, trade_id=trade.trade_id)


def _as_package(trade: SpreadTrade, structure: SpreadStructure):
    package = PackageStructure(structure.strategy, structure.option_type, structure.long_count,
                               structure.short_count, structure.capital_basis)
    legs = {"long": PackageLeg(trade.long_contract, trade.long_strike, trade.expiry_at),
            "short": PackageLeg(trade.short_contract, trade.short_strike, trade.expiry_at)}
    return PackageTrade(trade.trade_id, trade.symbol, trade.entry_at, trade.exit_at, trade.spot, legs,
                        trade.quantity, trade.earnings_at), package


def _replay(quotes, sessions, trade, structure, rules):
    """The package engine, with the two legs named long and short."""
    _validate_strikes(trade, structure)
    package_trade, package = _as_package(trade, structure)
    row = replay_package(quotes, sessions, package_trade, package, rules)
    row.pop("return_basis", None)
    return row


def replay_trade(quotes, sessions, trade: SpreadTrade, structure=None, rules=None):
    structure, rules = structure or SpreadStructure(), rules or SpreadRules()
    calendar = _Sessions(sessions)
    prepared, quality = _prepare_quotes(quotes, calendar, rules)
    return _replay(prepared, calendar, trade, structure, rules), quality


def compare_targets(quotes, trades, sessions, *, structure=None, targets=(.10, .15), rules=None,
                    validation_start=None, seed=42):
    structure, rules = structure or SpreadStructure(), rules or SpreadRules()
    trades = trades_from_frame(trades) if isinstance(trades, pd.DataFrame) else list(trades)
    targets, cutoff, quality, report, ledger = run_targets(
        quotes, trades, sessions, replay=lambda q, c, t, r: _replay(q, c, t, structure, r),
        targets=targets, rules=rules, validation_start=validation_start, seed=seed)
    summary = {"schema_version": 1, "strategy": structure.strategy, "structure": asdict(structure),
               "targets": list(targets), "seed": seed, "rules": {k: v for k, v in asdict(rules).items() if k != "take_profit"},
               "return_basis": "Net package P&L / (reference capital per spread unit × units). Not margin or maximum loss.",
               "data_quality": quality, "input_trades": len(trades), "validation_start": cutoff, **report,
               "notes": [
                   "Historical quote replay, not a forecast. Synthetic examples test mechanics only.",
                   "Buy longs at ask plus slippage; sell shorts at bid minus slippage. Exit at the opposite sides; fees apply to every contract on both sides.",
                   "All legs enter and exit together with sufficient displayed size. This assumes package execution at leg quotes, without complex-order liquidity, partial fills, latency or queue modeling.",
                   "Targets and stops use whole-position net P&L divided by explicit reference capital. Credit and near-zero entries use the same positive denominator; losses may exceed reference capital.",
                   "Calls sold in excess of calls bought have unlimited upside loss. Put ratio spreads can have large finite downside losses. Backspread expiry loss is finite for intact same-expiry contracts.",
                   "Expiry loss figures use intrinsic payoffs, entry fills and entry fees only; exclude exit, exercise and assignment costs. They are not stop guarantees or broker margin estimates.",
                   "No early assignment, exercise, dividend, borrowing, margin or forced-liquidation model. This can materially affect American options with short legs.",
                   "Only standard unadjusted 100-share contracts on the same stock, option type and expiry. Caller verifies contract metadata and point-in-time selections.",
                   "Fresh quotes persist only within explicit sessions. Missing exits stay incomplete, with no fabricated expiry settlement. Gap fills use observed prices, not stop/target levels.",
                   "Paired results use only entries completed for every target; inspect exclusions for selection bias. No portfolio capital constraints; closed-trade drawdown excludes open risk and is suppressed for overlapping windows.",
                   "Selection uses earlier training returns only; crossing windows are purged. Approximate block intervals need at least 30 paired trades and five blocks. Missing earnings dates are unknown.",
               ]}
    return summary, ledger
