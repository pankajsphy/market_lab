"""Historical quote replay for call/put ratio spreads and backspreads.

All legs enter and exit as one package. Reference capital is an explicit return
normalizer, not a margin estimate or a loss limit. Standard 100-share US options
only; the caller verifies contract type, underlying, expiry and adjustments.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import numpy as np
import pandas as pd

from market_lab.forecasting.distribution.config import symbol as normalize_symbol
from .strangle import _positive, _timestamp, _Sessions, _prepare_quotes, _summarize_runs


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


@dataclass(frozen=True)
class SpreadRules:
    """Package net P&L targets/stops as fractions of reference capital."""
    take_profit: float = .10
    stop_loss: float | None = None
    fee_per_contract: float = .65
    slippage_per_share: float = 0.
    max_quote_age_seconds: float = 60.
    entry_window_seconds: float = 60.
    exit_window_seconds: float = 60.

    def __post_init__(self):
        _positive(self.take_profit, "take_profit")
        if self.stop_loss is not None:
            _positive(self.stop_loss, "stop_loss")
        for key in ("fee_per_contract", "slippage_per_share", "max_quote_age_seconds",
                    "entry_window_seconds", "exit_window_seconds"):
            _positive(getattr(self, key), key, zero=True)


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
    long_is_lower = (structure.option_type == "call") == (structure.strategy == "ratio_spread")
    if trade.long_strike == trade.short_strike or (trade.long_strike < trade.short_strike) != long_is_lower:
        order = "below" if long_is_lower else "above"
        raise ValueError(f"{trade.trade_id}: long strike must be {order} short strike for this strategy.")


def _expiry_risk(trade, structure, entry_cashflow):
    """Intact-contract expiry payoff only, including entry fees, not exit costs."""
    unlimited = structure.option_type == "call" and structure.strategy == "ratio_spread"
    if unlimited:
        return {"expiry_loss_type": "unlimited", "max_expiry_loss": None}
    def payoff(spot):
        sign = 1 if structure.option_type == "call" else -1
        long_value = max(0., sign * (spot - trade.long_strike))
        short_value = max(0., sign * (spot - trade.short_strike))
        return entry_cashflow + 100 * trade.quantity * (structure.long_count * long_value - structure.short_count * short_value)
    worst = min(payoff(s) for s in (0., trade.long_strike, trade.short_strike))
    return {"expiry_loss_type": "finite", "max_expiry_loss": max(0., -worst)}


def _replay(quotes, sessions, trade, structure, rules):
    _validate_strikes(trade, structure)
    bounds, exit_bounds = sessions.bounds(trade.entry_at), sessions.bounds(trade.exit_at)
    if bounds is None or exit_bounds is None:
        raise ValueError(f"{trade.trade_id}: planned entry and exit must fall inside supplied sessions.")
    entry_deadline = min(trade.entry_at + pd.Timedelta(seconds=rules.entry_window_seconds), bounds[1], trade.exit_at)
    exit_deadline = min(trade.exit_at + pd.Timedelta(seconds=rules.exit_window_seconds), exit_bounds[1],
                        trade.expiry_at - pd.Timedelta(nanoseconds=1))
    selected = quotes[quotes.contract.isin([trade.long_contract, trade.short_contract]) & quotes.timestamp.between(
        trade.entry_at - pd.Timedelta(seconds=rules.max_quote_age_seconds), exit_deadline)]
    events = {t: g.to_dict("records") for t, g in selected.groupby("timestamp", sort=False)}
    timeline = sorted(set(events) | {trade.entry_at, entry_deadline, trade.exit_at, exit_deadline})
    cache, legs = {}, {}
    entry_time = exit_time = reason = None
    counts = {"long": structure.long_count * trade.quantity, "short": structure.short_count * trade.quantity}
    capital = structure.capital_basis * trade.quantity
    total_fees = 2 * rules.fee_per_contract * sum(counts.values())

    def price(name, now, side):
        q = cache.get(getattr(trade, name + "_contract"))
        session = sessions.bounds(now)
        if q is None or not q["usable"] or session is None or q["quote_at"] < session[0]:
            return None
        if (now - q["quote_at"]).total_seconds() > rules.max_quote_age_seconds or q[side + "_size"] < counts[name] or q[side] <= 0:
            return None
        value = q[side] + (rules.slippage_per_share if side == "ask" else -rules.slippage_per_share)
        return float(value) if value > 0 else None

    for now in timeline:
        for q in events.get(now, []):
            cache[q["contract"]] = q
        if now < trade.entry_at:
            continue
        if entry_time is None:
            if now >= trade.exit_at:
                break
            long_price, short_price = price("long", now, "ask"), price("short", now, "bid")
            if now <= entry_deadline and long_price is not None and short_price is not None:
                entry_time = now
                legs = {"long": {"entry_price": long_price}, "short": {"entry_price": short_price}}
            elif now >= entry_deadline:
                break
            else:
                continue
        long_price, short_price = price("long", now, "bid"), price("short", now, "ask")
        if long_price is None or short_price is None:
            continue
        gross_long = (long_price - legs["long"]["entry_price"]) * 100 * counts["long"]
        gross_short = (legs["short"]["entry_price"] - short_price) * 100 * counts["short"]
        net = gross_long + gross_short - total_fees
        reason = ("time_exit" if now >= trade.exit_at else "stop_loss"
                  if rules.stop_loss is not None and net <= -capital * rules.stop_loss + 1e-10 else "take_profit"
                  if net + 1e-10 >= capital * rules.take_profit else None)
        if reason is not None:
            exit_time = now
            for name, value, gross in (("long", long_price, gross_long), ("short", short_price, gross_short)):
                legs[name].update(exit_at=now, exit_price=value, exit_reason=reason,
                                  gross_pnl=gross, net_pnl=gross - 2 * rules.fee_per_contract * counts[name])
            break
    closed = exit_time is not None
    result = {"trade_id": trade.trade_id, "symbol": trade.symbol, "strategy": structure.strategy,
              "option_type": structure.option_type, "take_profit": rules.take_profit,
              "status": "closed" if closed else "incomplete" if legs else "skipped",
              "planned_entry_at": trade.entry_at, "planned_exit_at": trade.exit_at, "planned_exit_deadline": exit_deadline,
              "entry_at": entry_time, "exit_at": exit_time, "expiry_at": trade.expiry_at, "quantity": trade.quantity,
              "capital_basis": capital, "entry_cashflow": None, "entry_credit_before_fees": None,
              "expiry_loss_type": None, "max_expiry_loss": None, "net_pnl": None, "net_return": None,
              "package_exit_reason": reason, "package_target_hit": reason == "take_profit",
              "earnings_group": ("unknown" if trade.earnings_at is None else "inside_planned_window"
                                 if trade.entry_at <= trade.earnings_at <= trade.exit_at else "outside_planned_window"),
              "issue": "" if closed else "missing_executable_exit" if legs else "no_executable_entry_pair"}
    for name in ("long", "short"):
        result[name + "_contract"] = getattr(trade, name + "_contract")
        result[name + "_strike"] = getattr(trade, name + "_strike")
        result[name + "_quantity"] = counts[name]
        for key in ("entry_price", "exit_at", "exit_price", "exit_reason", "gross_pnl", "net_pnl"):
            result[name + "_" + key] = legs.get(name, {}).get(key)
    if legs:
        credit = 100 * (counts["short"] * legs["short"]["entry_price"] - counts["long"] * legs["long"]["entry_price"])
        result["entry_credit_before_fees"] = credit
        result["entry_cashflow"] = credit - total_fees / 2
        result.update(_expiry_risk(trade, structure, result["entry_cashflow"]))
    if closed:
        result["net_pnl"] = sum(leg["net_pnl"] for leg in legs.values())
        result["net_return"] = result["net_pnl"] / capital
    return result


def replay_trade(quotes, sessions, trade: SpreadTrade, structure=None, rules=None):
    structure, rules = structure or SpreadStructure(), rules or SpreadRules()
    calendar = _Sessions(sessions)
    prepared, quality = _prepare_quotes(quotes, calendar, rules)
    return _replay(prepared, calendar, trade, structure, rules), quality


def compare_targets(quotes, trades, sessions, *, structure=None, targets=(.10, .15), rules=None,
                    validation_start=None, seed=42):
    structure, rules = structure or SpreadStructure(), rules or SpreadRules()
    targets = tuple(float(t) for t in targets)
    if not targets or len(set(targets)) != len(targets):
        raise ValueError("Supply nonempty, unique take-profit targets.")
    variants = [replace(rules, take_profit=t) for t in targets]
    trades = trades_from_frame(trades) if isinstance(trades, pd.DataFrame) else list(trades)
    if not trades or len({t.trade_id for t in trades}) != len(trades):
        raise ValueError("Supply nonempty trades with unique trade_id values.")
    cutoff = None if validation_start is None else _timestamp(validation_start, "validation_start")
    calendar = _Sessions(sessions)
    prepared, quality = _prepare_quotes(quotes, calendar, rules)
    rows = []
    for trade in sorted(trades, key=lambda t: (t.entry_at, t.trade_id)):
        split = "all" if cutoff is None else ("validation" if trade.entry_at >= cutoff else "training"
                if trade.exit_at + pd.Timedelta(seconds=rules.exit_window_seconds) < cutoff else "purged")
        for variant in variants:
            rows.append({**_replay(prepared, calendar, trade, structure, variant), "split": split})
    report, ledger = _summarize_runs(pd.DataFrame(rows), targets, seed)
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
