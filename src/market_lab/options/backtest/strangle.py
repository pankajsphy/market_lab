"""Quote-replay research for independently exited long US equity strangles.

Inputs are point-in-time contract quotes and an explicit exchange-session calendar.
This module never infers fills from stock OHLC, interpolates a target touch, places
broker orders, or assigns an expiry payoff to a position with a missing exit.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import heapq
from math import ceil

import numpy as np
import pandas as pd

from market_lab.forecasting.distribution.config import symbol as normalize_symbol


def _timestamp(value, name):
    value = pd.Timestamp(value)
    if pd.isna(value) or value.tzinfo is None:
        raise ValueError(f"{name} must be a timezone-aware timestamp.")
    return value.tz_convert("UTC")


def _timestamps(values, name):
    return pd.DatetimeIndex([_timestamp(v, name) for v in values], dtype="datetime64[ns, UTC]")


def _positive(value, name, *, zero=False):
    if isinstance(value, bool) or not np.isfinite(value) or (value < 0 if zero else value <= 0):
        raise ValueError(f"{name} must be finite and {'nonnegative' if zero else 'positive'}.")


@dataclass(frozen=True)
class StrangleRules:
    """Targets/stops are gross premium returns; fees enter net position P&L.

    Remaining-leg rules activate after either first exit. Targets are standing
    limits; stops/time exits assume immediate execution at an available bid.
    Slippage is in dollars per share, fees in dollars per contract per side.
    """

    take_profit: float = .10
    stop_loss: float | None = None
    remaining_leg: str = "hold"  # hold, close, or breakeven
    remaining_max_minutes: float | None = None
    fee_per_contract: float = .65
    slippage_per_share: float = 0.
    max_quote_age_seconds: float = 60.
    entry_window_seconds: float = 60.
    exit_window_seconds: float = 60.

    def __post_init__(self):
        _positive(self.take_profit, "take_profit")
        if self.stop_loss is not None:
            _positive(self.stop_loss, "stop_loss")
            if self.stop_loss >= 1:
                raise ValueError("stop_loss must be below 1.")
        if self.remaining_leg not in {"hold", "close", "breakeven"}:
            raise ValueError("remaining_leg must be hold, close, or breakeven.")
        if self.remaining_max_minutes is not None:
            _positive(self.remaining_max_minutes, "remaining_max_minutes")
        for key in ("fee_per_contract", "slippage_per_share", "max_quote_age_seconds",
                    "entry_window_seconds", "exit_window_seconds"):
            _positive(getattr(self, key), key, zero=True)


@dataclass(frozen=True)
class StrangleTrade:
    """An ex-ante trade instruction; use unadjusted standard 100-share contracts.

    The caller selects listed contracts using information available at entry.
    All times need UTC offsets. exit_at is mandatory and must precede expiry_at.
    An absent earnings_at means unknown, not a confirmed absence of earnings.
    """

    trade_id: str
    symbol: str
    entry_at: pd.Timestamp
    exit_at: pd.Timestamp
    expiry_at: pd.Timestamp
    spot: float
    call_contract: str
    put_contract: str
    call_strike: float
    put_strike: float
    quantity: int = 1
    earnings_at: pd.Timestamp | None = None

    def __post_init__(self):
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("symbol must be a nonempty US ticker string.")
        for key in ("trade_id", "call_contract", "put_contract"):
            if not isinstance(getattr(self, key), str) or not getattr(self, key).strip():
                raise ValueError(f"{key} must be a nonempty string.")
        if self.call_contract == self.put_contract:
            raise ValueError("Call and put must have distinct contract identifiers.")
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))
        for key in ("entry_at", "exit_at", "expiry_at"):
            object.__setattr__(self, key, _timestamp(getattr(self, key), key))
        if not self.entry_at < self.exit_at < self.expiry_at:
            raise ValueError("Require entry_at < exit_at < expiry_at; expiry exercise is not simulated.")
        for key in ("spot", "call_strike", "put_strike"):
            _positive(getattr(self, key), key)
        if not self.put_strike < self.spot < self.call_strike:
            raise ValueError("Both contracts must be out of the money at the supplied entry spot.")
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, (int, np.integer)) or self.quantity < 1:
            raise ValueError("quantity must be a positive integer number of contracts per leg.")
        if self.earnings_at is not None:
            object.__setattr__(self, "earnings_at", _timestamp(self.earnings_at, "earnings_at"))


def trades_from_frame(frame):
    """Load the documented trade CSV schema without silently coercing quantities."""
    columns = set(StrangleTrade.__dataclass_fields__)
    required = columns - {"quantity", "earnings_at"}
    if not required.issubset(frame.columns):
        raise ValueError(f"Trades missing columns: {sorted(required - set(frame.columns))}")
    trades = []
    for row in frame.to_dict("records"):
        row = {k: v for k, v in row.items() if k in columns}
        if pd.isna(row.get("earnings_at")) or row.get("earnings_at") == "":
            row["earnings_at"] = None
        if "quantity" in row:
            quantity = float(row["quantity"])
            if not np.isfinite(quantity) or not quantity.is_integer():
                raise ValueError("quantity must be a positive integer.")
            row["quantity"] = int(quantity)
        trades.append(StrangleTrade(**row))
    return trades


class _Sessions:
    def __init__(self, frame):
        if not {"open_at", "close_at"}.issubset(frame.columns) or frame.empty:
            raise ValueError("Sessions require nonempty open_at and close_at columns.")
        self.opens = _timestamps(frame.open_at, "open_at").sort_values()
        ordered = frame.assign(_open=_timestamps(frame.open_at, "open_at")).sort_values("_open")
        self.closes = _timestamps(ordered.close_at, "close_at")
        if np.any(self.opens >= self.closes) or np.any(self.opens[1:] <= self.closes[:-1]):
            raise ValueError("Sessions must have positive duration and must not overlap.")

    def bounds(self, timestamp):
        i = self.opens.searchsorted(timestamp, side="right") - 1
        if i < 0 or timestamp > self.closes[i]:
            return None
        return self.opens[i], self.closes[i]

    def contains(self, timestamps):
        indices = self.opens.searchsorted(timestamps, side="right") - 1
        return (indices >= 0) & (timestamps <= self.closes.take(np.maximum(indices, 0)))


def _prepare_quotes(frame, sessions, rules):
    required = {"timestamp", "contract", "bid", "ask", "bid_size", "ask_size"}
    if not required.issubset(frame.columns):
        raise ValueError(f"Quotes missing columns: {sorted(required - set(frame.columns))}")
    quotes = frame.copy()
    quotes["timestamp"] = _timestamps(quotes.timestamp, "timestamp")
    quotes["quote_at"] = _timestamps(quotes.get("quote_at", quotes.timestamp), "quote_at")
    if not quotes.contract.map(lambda v: isinstance(v, str) and bool(v.strip())).all():
        raise ValueError("Quote contract identifiers must be nonempty strings.")
    if quotes.duplicated(["timestamp", "contract"]).any():
        raise ValueError("Duplicate contract/timestamp quotes: resolve feed sequence order first.")
    if (quotes.quote_at > quotes.timestamp).any():
        raise ValueError("A quote cannot be observed before its quote_at timestamp.")
    prices = ["bid", "ask", "bid_size", "ask_size"]
    quotes[prices] = quotes[prices].apply(pd.to_numeric, errors="coerce")
    valid = (np.isfinite(quotes[prices]).all(axis=1) & (quotes.bid >= 0) & (quotes.ask > 0)
             & (quotes.bid <= quotes.ask) & (quotes.bid_size >= 0) & (quotes.ask_size >= 0)
             & (quotes.bid_size % 1 == 0) & (quotes.ask_size % 1 == 0))
    in_session = sessions.contains(pd.DatetimeIndex(quotes.timestamp))
    fresh = (quotes.timestamp - quotes.quote_at).dt.total_seconds() <= rules.max_quote_age_seconds
    # Retain invalid/stale in-session updates as cache invalidations. Otherwise an
    # old valid bid could survive a later crossed or stale update and invent a fill.
    quotes["usable"] = valid & fresh
    quality = {"input_rows": len(quotes), "invalid_price_or_size_rows": int((~valid).sum()),
               "outside_session_rows": int((~in_session).sum()), "stale_rows": int((~fresh).sum()),
               "usable_session_rows": int((valid & fresh & in_session).sum())}
    return quotes.loc[in_session].sort_values("timestamp"), quality


def _replay(quotes, sessions, trade, rules):
    bounds = sessions.bounds(trade.entry_at)
    exit_bounds = sessions.bounds(trade.exit_at)
    if bounds is None or exit_bounds is None:
        raise ValueError(f"{trade.trade_id}: planned entry and exit must fall inside supplied sessions.")
    entry_deadline = min(trade.entry_at + pd.Timedelta(seconds=rules.entry_window_seconds),
                         bounds[1], trade.exit_at)
    exit_deadline = min(trade.exit_at + pd.Timedelta(seconds=rules.exit_window_seconds),
                        exit_bounds[1], trade.expiry_at - pd.Timedelta(nanoseconds=1))
    first = trade.entry_at - pd.Timedelta(seconds=rules.max_quote_age_seconds)
    selected = quotes[quotes.contract.isin([trade.call_contract, trade.put_contract])
                      & quotes.timestamp.between(first, exit_deadline)]
    events = {t: g.to_dict("records") for t, g in selected.groupby("timestamp", sort=False)}
    scheduled = set(events) | {trade.entry_at, entry_deadline, trade.exit_at, exit_deadline}
    timeline = list(scheduled)
    heapq.heapify(timeline)
    cache, legs = {}, {}
    entry_time = first_exit = remaining_deadline = None

    def current(contract, now, side):
        q = cache.get(contract)
        session = sessions.bounds(now)
        if q is None or not q["usable"] or session is None or q["quote_at"] < session[0]:
            return None
        if (now - q["quote_at"]).total_seconds() > rules.max_quote_age_seconds:
            return None
        if q[f"{side}_size"] < trade.quantity or q[side] <= 0:
            return None
        return q

    def exit_reason(leg, price, now):
        if now >= trade.exit_at:
            return "time_exit"
        if first_exit is not None:
            if remaining_deadline is not None and now >= remaining_deadline:
                return "remaining_time_exit"
            if rules.remaining_leg == "close":
                return "remaining_close"
            if rules.remaining_leg == "breakeven" and price <= leg["entry_price"]:
                return "breakeven_stop"
        if rules.stop_loss is not None and price <= leg["entry_price"] * (1 - rules.stop_loss) + 1e-10:
            return "stop_loss"
        if price + 1e-10 >= leg["entry_price"] * (1 + rules.take_profit):
            return "take_profit"
        return None

    def sell(name, now):
        leg = legs[name]
        q = current(leg["contract"], now, "bid")
        if q is None:
            return False
        price = q["bid"] - rules.slippage_per_share
        if price <= 0:
            return False
        reason = exit_reason(leg, price, now)
        if reason is None:
            return False
        gross = (price - leg["entry_price"]) * trade.quantity * 100
        leg.update(exit_at=now, exit_price=float(price), exit_reason=reason,
                   gross_pnl=gross, net_pnl=gross - 2 * rules.fee_per_contract * trade.quantity)
        return True

    while timeline:
        now = heapq.heappop(timeline)
        for q in events.get(now, []):
            cache[q["contract"]] = q
        if now < trade.entry_at:
            continue
        if entry_time is None:
            if now >= trade.exit_at:
                break
            call = current(trade.call_contract, now, "ask")
            put = current(trade.put_contract, now, "ask")
            if now <= entry_deadline and call is not None and put is not None:
                entry_time = now
                for name, q in (("call", call), ("put", put)):
                    legs[name] = {"contract": q["contract"], "entry_price": float(q["ask"] + rules.slippage_per_share)}
            elif now >= entry_deadline:
                break
            else:
                continue
        # Evaluate both legs against the same information before activating the
        # remaining-leg policy. Simultaneous TP hits therefore remain two TPs.
        exited = [name for name in ("call", "put") if "exit_at" not in legs[name] and sell(name, now)]
        if exited and first_exit is None:
            first_exit = now
            if rules.remaining_max_minutes is not None:
                remaining_deadline = now + pd.Timedelta(minutes=rules.remaining_max_minutes)
                if remaining_deadline <= exit_deadline and remaining_deadline not in scheduled:
                    scheduled.add(remaining_deadline)
                    heapq.heappush(timeline, remaining_deadline)
            for name in ("call", "put"):
                if "exit_at" not in legs[name]:
                    sell(name, now)
        if all("exit_at" in leg for leg in legs.values()):
            break

    closed = bool(legs) and all("exit_at" in leg for leg in legs.values())
    status = "closed" if closed else "incomplete" if legs else "skipped"
    result = {"trade_id": trade.trade_id, "symbol": trade.symbol, "take_profit": rules.take_profit,
              "status": status, "planned_entry_at": trade.entry_at, "planned_exit_at": trade.exit_at,
              "planned_exit_deadline": exit_deadline,
              "entry_at": entry_time, "exit_at": max(leg["exit_at"] for leg in legs.values()) if closed else None,
              "expiry_at": trade.expiry_at, "quantity": trade.quantity,
              "earnings_group": ("unknown" if trade.earnings_at is None else
                                 "inside_planned_window" if trade.entry_at <= trade.earnings_at <= trade.exit_at
                                 else "outside_planned_window"),
              "entry_debit": None, "net_pnl": None, "net_return": None,
              "both_targets_hit": closed and all(leg.get("exit_reason") == "take_profit" for leg in legs.values()),
              "realized_closed_leg_pnl": sum(leg.get("net_pnl", 0.) for leg in legs.values()),
              "issue": "" if closed else "missing_executable_exit" if legs else "no_executable_entry_pair"}
    for name, contract in (("call", trade.call_contract), ("put", trade.put_contract)):
        result[f"{name}_contract"] = contract
        for key in ("entry_price", "exit_at", "exit_price", "exit_reason", "gross_pnl", "net_pnl"):
            result[f"{name}_{key}"] = legs.get(name, {}).get(key)
    if legs:
        result["entry_debit"] = sum(leg["entry_price"] * 100 * trade.quantity for leg in legs.values()) + 2 * rules.fee_per_contract * trade.quantity
    if closed:
        result["net_pnl"] = sum(leg["net_pnl"] for leg in legs.values())
        result["net_return"] = result["net_pnl"] / result["entry_debit"]
    return result


def replay_trade(quotes, sessions, trade: StrangleTrade, rules: StrangleRules | None = None):
    """Replay one trade, returning a flat ledger record and quality counts."""
    rules = rules or StrangleRules()
    calendar = _Sessions(sessions)
    prepared, quality = _prepare_quotes(quotes, calendar, rules)
    return _replay(prepared, calendar, trade, rules), quality


def _overlap(frame):
    """Conservative dependence span based on the planned holding windows."""
    if frame.empty:
        return 0, 0
    ordered = frame.sort_values("planned_entry_at")
    starts = pd.DatetimeIndex(ordered.planned_entry_at)
    ends = pd.DatetimeIndex(ordered.planned_exit_deadline)
    span = max(1, int(np.max(starts.searchsorted(ends, side="right") - np.arange(len(starts)))))
    last_end, disjoint = None, 0
    for row in ordered.sort_values("planned_exit_deadline").itertuples():
        if last_end is None or row.planned_entry_at > last_end:
            last_end = row.planned_exit_deadline
            disjoint += 1
    return span, disjoint


def _metrics(frame):
    if frame.empty:
        return {"trades": 0}
    ordered = frame.sort_values(["planned_entry_at", "trade_id"])
    pnl = ordered.net_pnl.to_numpy(float)
    returns = ordered.net_return.to_numpy(float)
    span, disjoint = _overlap(ordered)
    tail_mass = .05 * len(returns)
    tail_weights = np.clip(tail_mass - np.arange(len(returns)), 0, 1)
    equity = np.r_[0., np.cumsum(pnl)]
    return {"trades": len(frame), "disjoint_planned_windows": disjoint,
            "overlapping_planned_windows": span > 1,
            "mean_net_pnl": float(pnl.mean()), "total_net_pnl": float(pnl.sum()),
            "mean_net_return": float(returns.mean()), "median_net_return": float(np.median(returns)),
            "position_win_rate": float(np.mean(pnl > 0)),
            **({"both_targets_hit_rate": float(frame.both_targets_hit.mean())} if "both_targets_hit" in frame
               else {"package_target_hit_rate": float(frame.package_target_hit.mean())}),
            "average_win_pnl": float(pnl[pnl > 0].mean()) if np.any(pnl > 0) else None,
            "average_loss_pnl": float(pnl[pnl < 0].mean()) if np.any(pnl < 0) else None,
            "worst_5pct_mean_return": float(np.sort(returns) @ tail_weights / tail_mass),
            "closed_trade_drawdown_dollars": float(np.max(np.maximum.accumulate(equity) - equity)) if span == 1 else None}


def _paired_intervals(frame, targets, seed):
    if frame.empty:
        return []
    baseline = frame[frame.take_profit == targets[0]].sort_values(["planned_entry_at", "trade_id"])
    span, _ = _overlap(baseline)
    block = max(5, span)
    n = len(baseline)
    indices = None
    if n >= 30 and n // block >= 5:
        rng = np.random.default_rng(seed)
        starts = rng.integers(0, n - block + 1, size=(1000, ceil(n / block)))
        indices = (starts[:, :, None] + np.arange(block)).reshape(1000, -1)[:, :n]
    comparisons = []
    for target in targets[1:]:
        other = frame[frame.take_profit == target].set_index("trade_id").loc[baseline.trade_id]
        delta = other.net_return.to_numpy(float) - baseline.net_return.to_numpy(float)
        comparisons.append({"target": target, "baseline_target": targets[0], "paired_trades": n,
                            "mean_net_return_difference": float(delta.mean()), "block_trades": block,
                            "interval_95": None if indices is None else np.quantile(delta[indices].mean(axis=1), [.025, .975]).tolist()})
    return comparisons


def compare_targets(quotes, trades, sessions, *, targets=(.10, .15), rules=None,
                    validation_start=None, seed=42):
    """Compare targets on identical entries, optionally with a purged time split.

    Returns (summary_dict, ledger_dataframe). Selection uses training mean net
    return only. Paired metrics exclude any trade incomplete for any target;
    exclusions and all individually completed trades remain visible in the report.
    """
    rules = rules or StrangleRules()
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
        split = "all"
        if cutoff is not None:
            split = ("validation" if trade.entry_at >= cutoff else "training"
                     if trade.exit_at + pd.Timedelta(seconds=rules.exit_window_seconds) < cutoff else "purged")
        for variant in variants:
            rows.append({**_replay(prepared, calendar, trade, variant), "split": split})
    ledger = pd.DataFrame(rows)
    report, ledger = _summarize_runs(ledger, targets, seed)
    summary = {"schema_version": 1, "strategy": "independent_leg_long_strangle", "targets": list(targets), "seed": seed,
               "rules": {k: v for k, v in asdict(rules).items() if k != "take_profit"},
               "data_quality": quality, "input_trades": len(trades), "validation_start": cutoff, **report,
               "notes": [
                   "Quote replay, not a forecast of future profitability. No stock-price interpolation or constant-IV pricing.",
                   "Buy ask plus slippage; sell bid minus slippage with sufficient displayed contracts. No partial fills, queue or latency simulation.",
                   "Targets/stops use gross premium returns; net P&L includes entry and exit fees. Gap fills use observed prices, not target/stop prices.",
                   "Explicit sessions control holidays/early closes. Fresh quotes may persist only within their session; no after-hours fills.",
                   "Standard US 100-share contracts only. Caller must provide correct unadjusted contracts, corporate-action handling and point-in-time selections.",
                   "Missing exits remain incomplete. Completed-only and paired samples can have selection bias; inspect exclusions before interpreting scores.",
                   "Drawdown uses closed-trade P&L only, excludes intra-trade risk, and is suppressed for overlapping planned windows. No portfolio capital constraints.",
                   "Block intervals are approximate, require at least 30 paired trades and five blocks, and do not prove significance or independence.",
                   "Validation selection uses only training mean net return; windows crossing the cutoff are purged. No target is selected without a cutoff.",
                   "An omitted earnings timestamp is unknown. Earnings groups use the planned holding window, not the eventual exit.",
               ]}
    return summary, ledger


def _summarize_runs(ledger, targets, seed):
    """Shared paired comparison and training-only target selection."""
    complete = ledger.assign(_closed=ledger.status == "closed").groupby("trade_id")._closed.all()
    common = set(complete[complete].index)
    ledger["paired_eligible"] = ledger.trade_id.isin(common)
    reports = []
    comparisons = {}
    for split in ledger.split.unique():
        subset = ledger[ledger.split == split]
        paired = subset[subset.paired_eligible]
        comparisons[split] = _paired_intervals(paired, targets, seed)
        for target in targets:
            group = subset[subset.take_profit == target]
            matched = group[group.paired_eligible]
            reports.append({"split": split, "take_profit": target,
                            "status_counts": {str(k): int(v) for k, v in group.status.value_counts().items()},
                            "completed_metrics": _metrics(group[group.status == "closed"]),
                            "paired_metrics": _metrics(matched),
                            "by_symbol": {str(k): _metrics(g) for k, g in matched.groupby("symbol")},
                            "by_earnings": {str(k): _metrics(g) for k, g in matched.groupby("earnings_group")}})
    training = [r for r in reports if r["split"] == "training" and r["paired_metrics"]["trades"]]
    selected = max(training, key=lambda r: r["paired_metrics"]["mean_net_return"])["take_profit"] if training else None
    validation = next((r for r in reports if r["split"] == "validation" and r["take_profit"] == selected), None)
    return {"paired_complete_trades": len(common),
            "excluded_from_paired_comparison": sorted(set(ledger.trade_id) - common),
            "selected_target_from_training": selected, "selected_target_validation": validation,
            "scores": reports, "paired_differences": comparisons}, ledger
