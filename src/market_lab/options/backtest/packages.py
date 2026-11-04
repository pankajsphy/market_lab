"""Historical quote replay for multi-leg option packages.

Generalises the ratio-spread replay to any strategy in `catalog`: straddles,
short premium, verticals, butterflies, condors, calendars and diagonals. All
legs enter together on the first moment every leg has an executable quote, are
marked at the side they would close on, and exit together on the first time
exit, stop or target -- in that priority order, as the spreads engine always has.

Standard 100-share US options only. No exercise, assignment, dividends or
margin are simulated; a package still open at its exit deadline stays
"incomplete" rather than being settled at an invented price. Time spreads
close before the near expiry, which is as far as quotes can carry them.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace

import numpy as np
import pandas as pd

from market_lab.forecasting.distribution.config import symbol as normalize_symbol
from market_lab.options.payoff import extremes
from market_lab.options.positions import Leg, Position
from market_lab.portfolio.contracts import OptionContract

from . import catalog
from .strangle import _positive, _timestamp, _Sessions, _prepare_quotes, _summarize_runs

MULTIPLIER = 100


@dataclass(frozen=True)
class PackageStructure:
    strategy: str = "iron_condor"
    option_type: str | None = None     # ratio spreads and backspreads only
    long_count: int | None = None      # ditto
    short_count: int | None = None     # ditto
    capital_basis: float = 1000.       # per unit; used when the strategy's basis is "capital"

    def __post_init__(self):
        spec = catalog.get(self.strategy)
        if spec.typed:
            if self.option_type not in ("call", "put"):
                raise ValueError("option_type must be call or put.")
        elif self.option_type is not None:
            raise ValueError(f"A {spec.label.lower()} fixes its option types; leave option_type empty.")
        if spec.custom_counts:
            for key, default in (("long_count", 1 if self.strategy == "ratio_spread" else 2),
                                 ("short_count", 2 if self.strategy == "ratio_spread" else 1)):
                value = getattr(self, key)
                if value is None:
                    object.__setattr__(self, key, default)
                elif isinstance(value, bool) or not isinstance(value, (int, np.integer)) or value < 1:
                    raise ValueError(f"{key} must be a positive integer.")
        elif self.long_count is not None or self.short_count is not None:
            raise ValueError(f"A {spec.label.lower()} fixes its contract counts; scale with quantity instead.")
        _positive(self.capital_basis, "capital_basis")

    @property
    def spec(self) -> catalog.Strategy:
        return catalog.get(self.strategy)

    def legs(self) -> list[tuple[catalog.Role, str, int]]:
        """(role, option type, signed contracts per unit) for each leg."""
        out = []
        for role in self.spec.roles:
            count = role.count if role.count is not None else (self.long_count if role.side > 0 else self.short_count)
            out.append((role, role.option_type or self.option_type, role.side * count))
        return out


@dataclass(frozen=True)
class PackageRules:
    """Package net P&L targets/stops as fractions of the strategy's return basis."""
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
class PackageLeg:
    contract: str
    strike: float
    expiry_at: pd.Timestamp


@dataclass(frozen=True)
class PackageTrade:
    trade_id: str
    symbol: str
    entry_at: pd.Timestamp
    exit_at: pd.Timestamp
    spot: float
    legs: dict = field(default_factory=dict)   # role name -> PackageLeg
    quantity: int = 1
    earnings_at: pd.Timestamp | None = None

    def __post_init__(self):
        for key in ("trade_id", "symbol"):
            if not isinstance(getattr(self, key), str) or not getattr(self, key).strip():
                raise ValueError(f"{key} must be a nonempty string.")
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))
        for key in ("entry_at", "exit_at"):
            object.__setattr__(self, key, _timestamp(getattr(self, key), key))
        legs = {}
        for name, leg in self.legs.items():
            if not isinstance(leg.contract, str) or not leg.contract.strip():
                raise ValueError(f"{name}_contract must be a nonempty string.")
            _positive(leg.strike, f"{name}_strike")
            legs[name] = replace(leg, expiry_at=_timestamp(leg.expiry_at, f"{name}_expiry"))
        object.__setattr__(self, "legs", legs)
        if len({leg.contract for leg in legs.values()}) != len(legs):
            raise ValueError("Each leg must be a distinct contract.")
        if legs and not self.entry_at < self.exit_at < self.first_expiry:
            raise ValueError("Require entry_at < exit_at < the earliest expiry; exercise is not simulated.")
        _positive(self.spot, "spot")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, (int, np.integer)) or self.quantity < 1:
            raise ValueError("quantity must be a positive integer number of strategy units.")
        if self.earnings_at is not None:
            object.__setattr__(self, "earnings_at", _timestamp(self.earnings_at, "earnings_at"))

    @property
    def first_expiry(self) -> pd.Timestamp:
        return min(leg.expiry_at for leg in self.legs.values())


def trade_columns(strategy: str) -> tuple[list[str], list[str]]:
    """(required, optional) trade CSV columns for a strategy."""
    spec = catalog.get(strategy)
    required = ["trade_id", "symbol", "entry_at", "exit_at", "spot"]
    for role in spec.roles:
        required += [f"{role.name}_contract", f"{role.name}_strike"]
    if spec.time_spread:
        required += [f"{role.name}_expiry" for role in spec.roles]
    else:
        required.append("expiry_at")
    return required, ["quantity", "earnings_at"]


def trades_from_frame(frame, strategy: str):
    spec = catalog.get(strategy)
    required, _ = trade_columns(strategy)
    if not set(required).issubset(frame.columns):
        raise ValueError(f"Trades missing columns: {sorted(set(required) - set(frame.columns))}")
    trades = []
    for row in frame.to_dict("records"):
        earnings = row.get("earnings_at")
        if earnings is None or earnings == "" or (not isinstance(earnings, str) and pd.isna(earnings)):
            earnings = None
        quantity = 1
        if "quantity" in row:
            value = float(row["quantity"])
            if isinstance(row["quantity"], bool) or not np.isfinite(value) or not value.is_integer():
                raise ValueError("quantity must be a positive integer.")
            quantity = int(value)
        legs = {role.name: PackageLeg(row[f"{role.name}_contract"], row[f"{role.name}_strike"],
                                      row[f"{role.name}_expiry"] if spec.time_spread else row["expiry_at"])
                for role in spec.roles}
        trades.append(PackageTrade(row["trade_id"], row["symbol"], row["entry_at"], row["exit_at"], row["spot"],
                                   legs, quantity, earnings))
    return trades


def validate_trade(trade: PackageTrade, structure: PackageStructure) -> None:
    spec = structure.spec
    if set(trade.legs) != {r.name for r in spec.roles}:
        raise ValueError(f"{trade.trade_id}: a {spec.label.lower()} needs legs {[r.name for r in spec.roles]}.")
    catalog.check_strikes(spec, {k: v.strike for k, v in trade.legs.items()},
                          option_type=structure.option_type, trade_id=trade.trade_id)
    fronts = {trade.legs[r.name].expiry_at for r in spec.roles if r.expiry == "front"}
    backs = {trade.legs[r.name].expiry_at for r in spec.roles if r.expiry == "back"}
    if len(fronts) != 1 or len(backs) > 1:
        raise ValueError(f"{trade.trade_id}: legs of the same expiry group must share one expiry.")
    if backs and not min(backs) > max(fronts):
        raise ValueError(f"{trade.trade_id}: the later leg must expire after the near leg.")


def _expiry_risk(trade, structure, fills, counts, entry_fees):
    """Worst intact-contract payoff at expiry, from entry fills and entry fees only.

    None for time spreads, which have no single expiry payoff.
    """
    if structure.spec.time_spread:
        return {"expiry_loss_type": "not_single_expiry", "max_expiry_loss": None}
    legs = []
    for role, option_type, _ in structure.legs():
        leg = trade.legs[role.name]
        contract = OptionContract(root=trade.symbol, expiry=leg.expiry_at.date(),
                                  right="C" if option_type == "call" else "P", strike=float(leg.strike))
        legs.append(Leg(kind="option", code=leg.contract, quantity=counts[role.name], price=fills[role.name],
                        multiplier=MULTIPLIER, contract=contract))
    edge = extremes(Position(symbol=trade.symbol, legs=legs, spot=trade.spot))
    if edge.max_loss is None:
        return {"expiry_loss_type": "unlimited", "max_expiry_loss": None}
    return {"expiry_loss_type": "finite", "max_expiry_loss": max(0., entry_fees - edge.max_loss)}


def _basis(structure, trade, risk, entry_cashflow):
    """The positive amount targets, stops and net_return are fractions of, or None."""
    kind = structure.spec.return_basis
    if kind == "capital":
        return structure.capital_basis * trade.quantity
    if kind == "debit":
        return -entry_cashflow if entry_cashflow < 0 else None
    loss = risk["max_expiry_loss"]
    return loss if loss is not None and loss > 0 else None


def replay_package(quotes, sessions, trade: PackageTrade, structure: PackageStructure, rules: PackageRules):
    """Replay one trade on prepared quotes and a `_Sessions` calendar."""
    validate_trade(trade, structure)
    bounds, exit_bounds = sessions.bounds(trade.entry_at), sessions.bounds(trade.exit_at)
    if bounds is None or exit_bounds is None:
        raise ValueError(f"{trade.trade_id}: planned entry and exit must fall inside supplied sessions.")
    entry_deadline = min(trade.entry_at + pd.Timedelta(seconds=rules.entry_window_seconds), bounds[1], trade.exit_at)
    exit_deadline = min(trade.exit_at + pd.Timedelta(seconds=rules.exit_window_seconds), exit_bounds[1],
                        trade.first_expiry - pd.Timedelta(nanoseconds=1))
    plan = structure.legs()
    counts = {role.name: signed * trade.quantity for role, _, signed in plan}
    contracts = {name: leg.contract for name, leg in trade.legs.items()}
    selected = quotes[quotes.contract.isin(list(contracts.values())) & quotes.timestamp.between(
        trade.entry_at - pd.Timedelta(seconds=rules.max_quote_age_seconds), exit_deadline)]
    events = {t: g.to_dict("records") for t, g in selected.groupby("timestamp", sort=False)}
    timeline = sorted(set(events) | {trade.entry_at, entry_deadline, trade.exit_at, exit_deadline})
    cache, legs = {}, {}
    entry_time = exit_time = reason = basis = None
    total_fees = 2 * rules.fee_per_contract * sum(abs(c) for c in counts.values())
    skip_issue = None

    def price(name, now, side):
        q = cache.get(contracts[name])
        session = sessions.bounds(now)
        if q is None or not q["usable"] or session is None or q["quote_at"] < session[0]:
            return None
        if (now - q["quote_at"]).total_seconds() > rules.max_quote_age_seconds \
                or q[side + "_size"] < abs(counts[name]) or q[side] <= 0:
            return None
        value = q[side] + (rules.slippage_per_share if side == "ask" else -rules.slippage_per_share)
        return float(value) if value > 0 else None

    def sides(opening):
        # Buy at the ask and sell at the bid, whichever way the trade goes.
        return {name: ("ask" if (c > 0) == opening else "bid") for name, c in counts.items()}

    risk = {"expiry_loss_type": None, "max_expiry_loss": None}
    entry_cashflow = credit = None
    for now in timeline:
        for q in events.get(now, []):
            cache[q["contract"]] = q
        if now < trade.entry_at:
            continue
        if entry_time is None:
            if now >= trade.exit_at:
                break
            fills = {name: price(name, now, side) for name, side in sides(True).items()}
            if now <= entry_deadline and all(v is not None for v in fills.values()):
                credit = -MULTIPLIER * sum(counts[n] * fills[n] for n in fills)
                entry_cashflow = credit - total_fees / 2
                risk = _expiry_risk(trade, structure, fills, counts, total_fees / 2)
                basis = _basis(structure, trade, risk, entry_cashflow)
                if basis is None:
                    skip_issue = "credit_entry" if structure.spec.return_basis == "debit" else "no_positive_loss_basis"
                    break
                entry_time = now
                legs = {name: {"entry_price": fills[name]} for name in fills}
            elif now >= entry_deadline:
                break
            else:
                continue
        marks = {name: price(name, now, side) for name, side in sides(False).items()}
        if any(v is None for v in marks.values()):
            continue   # one leg never exits alone
        gross = {n: (marks[n] - legs[n]["entry_price"]) * MULTIPLIER * counts[n] for n in marks}
        net = sum(gross.values()) - total_fees
        reason = ("time_exit" if now >= trade.exit_at else "stop_loss"
                  if rules.stop_loss is not None and net <= -basis * rules.stop_loss + 1e-10 else "take_profit"
                  if net + 1e-10 >= basis * rules.take_profit else None)
        if reason is not None:
            exit_time = now
            for n in marks:
                legs[n].update(exit_at=now, exit_price=marks[n], exit_reason=reason, gross_pnl=gross[n],
                               net_pnl=gross[n] - 2 * rules.fee_per_contract * abs(counts[n]))
            break
    closed = exit_time is not None
    issue = ("" if closed else "missing_executable_exit" if legs else skip_issue or "no_executable_entry_pair")
    result = {"trade_id": trade.trade_id, "symbol": trade.symbol, "strategy": structure.strategy,
              "option_type": structure.option_type, "take_profit": rules.take_profit,
              "status": "closed" if closed else "incomplete" if legs else "skipped",
              "planned_entry_at": trade.entry_at, "planned_exit_at": trade.exit_at, "planned_exit_deadline": exit_deadline,
              "entry_at": entry_time, "exit_at": exit_time, "expiry_at": trade.first_expiry, "quantity": trade.quantity,
              "return_basis": structure.spec.return_basis,
              "capital_basis": (structure.capital_basis * trade.quantity
                                if structure.spec.return_basis == "capital" else basis if legs else None),
              "entry_cashflow": None, "entry_credit_before_fees": None,
              "expiry_loss_type": None, "max_expiry_loss": None, "net_pnl": None, "net_return": None,
              "package_exit_reason": reason, "package_target_hit": reason == "take_profit",
              "earnings_group": ("unknown" if trade.earnings_at is None else "inside_planned_window"
                                 if trade.entry_at <= trade.earnings_at <= trade.exit_at else "outside_planned_window"),
              "issue": issue}
    for role, option_type, _ in plan:
        n = role.name
        result[n + "_contract"] = trade.legs[n].contract
        result[n + "_strike"] = trade.legs[n].strike
        result[n + "_quantity"] = abs(counts[n])
        if structure.spec.time_spread:
            result[n + "_expiry_at"] = trade.legs[n].expiry_at
        for key in ("entry_price", "exit_at", "exit_price", "exit_reason", "gross_pnl", "net_pnl"):
            result[n + "_" + key] = legs.get(n, {}).get(key)
    if legs:
        result["entry_credit_before_fees"] = credit
        result["entry_cashflow"] = entry_cashflow
        result.update(risk)
    if closed:
        result["net_pnl"] = sum(leg["net_pnl"] for leg in legs.values())
        result["net_return"] = result["net_pnl"] / basis
    return result


def replay_trade(quotes, sessions, trade: PackageTrade, structure: PackageStructure, rules=None):
    rules = rules or PackageRules()
    calendar = _Sessions(sessions)
    prepared, quality = _prepare_quotes(quotes, calendar, rules)
    return replay_package(prepared, calendar, trade, structure, rules), quality


def run_targets(quotes, trades, sessions, *, replay, targets, rules, validation_start, seed):
    """Replay every trade under every target, split, and summarise the paired runs."""
    targets = tuple(float(t) for t in targets)
    if not targets or len(set(targets)) != len(targets):
        raise ValueError("Supply nonempty, unique take-profit targets.")
    variants = [replace(rules, take_profit=t) for t in targets]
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
            rows.append({**replay(prepared, calendar, trade, variant), "split": split})
    report, ledger = _summarize_runs(pd.DataFrame(rows), targets, seed)
    return targets, cutoff, quality, report, ledger


_BASIS_TEXT = {
    "max_loss": "Net package P&L / the trade's maximum loss at expiry, from its own entry fills and entry fees.",
    "capital": "Net package P&L / (reference capital per unit × units). Not margin or maximum loss.",
    "debit": "Net package P&L / net debit paid at entry. Credit entries have no positive basis and are skipped.",
}


def compare_targets(quotes, trades, sessions, *, structure: PackageStructure, targets=(.10, .15), rules=None,
                    validation_start=None, seed=42):
    rules = rules or PackageRules()
    spec = structure.spec
    if isinstance(trades, pd.DataFrame):
        trades = trades_from_frame(trades, structure.strategy)
    targets, cutoff, quality, report, ledger = run_targets(
        quotes, list(trades), sessions, replay=lambda q, c, t, r: replay_package(q, c, t, structure, r),
        targets=targets, rules=rules, validation_start=validation_start, seed=seed)
    notes = [
        "Historical quote replay, not a forecast. Synthetic examples test mechanics only.",
        "Every bought leg fills at ask plus slippage and every sold leg at bid minus slippage, on entry and exit alike; fees apply to every contract on both sides.",
        "All legs enter and exit together with sufficient displayed size. This assumes package execution at leg quotes, without complex-order liquidity, partial fills, latency or queue modeling.",
        _BASIS_TEXT[spec.return_basis] + " Losses can exceed the basis on gaps.",
        "No early assignment, exercise, dividend, borrowing, margin or forced-liquidation model. This can materially affect American options with short legs.",
        "Fresh quotes persist only within explicit sessions. Missing exits stay incomplete, with no fabricated expiry settlement. Gap fills use observed prices, not stop/target levels.",
        "Paired results use only entries completed for every target; inspect exclusions for selection bias. No portfolio capital constraints; closed-trade drawdown excludes open risk and is suppressed for overlapping windows.",
        "Selection uses earlier training returns only; crossing windows are purged. Approximate block intervals need at least 30 paired trades and five blocks. Missing earnings dates are unknown.",
    ]
    if spec.time_spread:
        notes.append("Calendars and diagonals close before the near expiry; their value then depends on the later option's "
                     "remaining time value, which the replay observes from quotes rather than models.")
    if any(r.side < 0 for r in spec.roles) and spec.return_basis == "capital":
        notes.append("Selling calls without owning more calls above them has unlimited upside loss.")
    summary = {"schema_version": 1, "strategy": structure.strategy, "structure": asdict(structure),
               "targets": list(targets), "seed": seed,
               "rules": {k: v for k, v in asdict(rules).items() if k != "take_profit"},
               "return_basis": _BASIS_TEXT[spec.return_basis], "return_basis_kind": spec.return_basis,
               "roles": [r.name for r in spec.roles],
               "data_quality": quality, "input_trades": len(trades), "validation_start": cutoff, **report,
               "notes": notes}
    return summary, ledger

