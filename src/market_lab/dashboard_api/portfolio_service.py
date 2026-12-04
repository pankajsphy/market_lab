"""Business logic for the dashboard's Portfolio tab: holdings, summary,
performance chart, and CRUD over trades/dividends/cash.

Thin orchestration over `portfolio.db.PortfolioDB` (raw storage),
`portfolio.ledger` (pure replay), and `portfolio.live_prices` (current +
historical prices) -- no persistence or replay logic lives here.

Every function takes the `PortfolioDB` instance to use explicitly (no
module-level global) so callers -- the FastAPI routes, or tests -- can
point at a throwaway `tmp_path` database instead of the real one.
"""

from __future__ import annotations

import datetime as dt
from typing import Optional

import pandas as pd
import plotly.graph_objects as go

from market_lab.core.plotly_charts import apply_crosshair
from market_lab.portfolio import ledger
from market_lab.portfolio.contracts import contract_multiplier, parse_option_symbol
from market_lab.portfolio.currency import currency_of, sort_key
from market_lab.portfolio.db import CASH_OWNERS, DEFAULT_CASH_OWNER, DEFAULT_OWNER, OWNERS, PortfolioDB
from market_lab.portfolio.live_prices import fetch_last_and_prev_close, fetch_price_history

# Matches the screenshot's range buttons. "Custom" is handled by the
# caller passing explicit `start`/`end` instead of a `range_key` here.
PERFORMANCE_RANGES = {"1D", "5D", "1M", "6M", "YTD", "1Y", "All"}

_RANGE_TO_LOOKBACK_DAYS = {"1D": 1, "5D": 5, "1M": 30, "6M": 182, "1Y": 365}


class TransactionNotFoundError(KeyError):
    """No trade/dividend/cash row exists with the given id."""


# Placeholder id used only to sort a not-yet-persisted candidate trade into
# its correct position during pre-write oversell validation (see
# `add_transaction`) -- larger than any real id, matching where SQLite's
# AUTOINCREMENT will actually place it once inserted, so the tie-break
# order used for validation matches the order used once persisted.
_NEW_ROW_SENTINEL_ID = 2**62


def _empty_or(value: Optional[float]) -> Optional[float]:
    return None if value is None else float(value)


# --------------------------------------------------------------- holdings
def replay_each_owner(df) -> None:
    """Replay every owner's book separately, raising on any oversell.

    Grouping by ticker alone would let one person's shares cover the other's
    sell -- both hold ASX names, and a household ledger that silently permits
    that is worse than no validation. Ownership partitions the book before
    the ticker does.
    """
    if df.empty:
        return
    for _, part in df.groupby("owner"):
        ledger.compute_holdings(ledger.group_trades_by_ticker(part))


def list_holdings(db: PortfolioDB, owner: Optional[str] = None) -> list[dict]:
    """One row per (owner, ticker) ever traded -- the Holdings table.

    Positions are replayed per owner, never pooled. Two people holding the
    same ticker are two positions with their own cost bases; merging them
    would invent an average cost neither of them paid.
    """
    # Picks up a split or consolidation the ledger has not recorded yet; runs
    # off the request, at most twice a day, so this read never waits on it.
    from market_lab.portfolio.splits import sync_in_background

    sync_in_background(db)
    trades_df = db.list_trades(owner=owner, adjusted=True)
    positions = []
    for who, part in ([] if trades_df.empty else trades_df.groupby("owner")):
        for position in ledger.compute_holdings(ledger.group_trades_by_ticker(part)):
            positions.append((who, position))

    dividends_df = db.list_dividends(owner=owner)
    div_income_by_ticker = (
        dividends_df.groupby(["owner", "ticker"])["amount"].sum().to_dict()
        if not dividends_df.empty else {}
    )

    open_tickers = sorted({p.ticker for _, p in positions if p.status == "Open"})
    quotes = fetch_last_and_prev_close(open_tickers) if open_tickers else {}

    holdings = []
    for who, p in positions:
        quote = quotes.get(p.ticker)
        last_price = quote.last if quote else None
        prev_close = quote.prev_close if quote else None
        is_open = p.status == "Open"

        # An option's `shares` counts contracts, each over 100 underlying
        # shares, so quantity x price is exposure only after this. Prices
        # themselves stay per-share -- see `portfolio.contracts`.
        multiplier = contract_multiplier(p.ticker)

        market_value = p.shares * last_price * multiplier if (is_open and last_price is not None) else None
        day_gain_dollar = (
            p.shares * (last_price - prev_close) * multiplier
            if (is_open and last_price is not None and prev_close is not None)
            else None
        )
        day_gain_pct = (
            (last_price - prev_close) / prev_close * 100
            if (last_price is not None and prev_close is not None and prev_close != 0)
            else None
        )
        total_gain_dollar = market_value - p.total_cost if market_value is not None else None
        total_gain_pct = (
            total_gain_dollar / p.total_cost * 100
            if (total_gain_dollar is not None and p.total_cost != 0)
            else None
        )

        holdings.append(
            {
                "owner": who,
                "ticker": p.ticker,
                "status": p.status,
                "shares": p.shares if is_open else 0.0,
                # Lets the table say "2 contracts (x100)" rather than leave a
                # reader to wonder why 2 at 0.53 costs $106.
                "multiplier": multiplier,
                # Derived from the ticker -- see `portfolio.currency`. Every
                # money column on this row is in it, and rows in different
                # currencies are never added together.
                "currency": currency_of(p.ticker),
                "contract": option.describe() if (option := parse_option_symbol(p.ticker)) else None,
                "last_price": _empty_or(last_price),
                "avg_cost": _empty_or(p.avg_cost) if is_open else None,
                "total_cost": _empty_or(p.total_cost) if is_open else None,
                "market_value": _empty_or(market_value),
                "div_income": float(div_income_by_ticker.get((who, p.ticker), 0.0)),
                "day_gain_dollar": _empty_or(day_gain_dollar),
                "day_gain_pct": _empty_or(day_gain_pct),
                "total_gain_dollar": _empty_or(total_gain_dollar),
                "total_gain_pct": _empty_or(total_gain_pct),
                "realized_gain": float(p.realized_gain),
            }
        )
    return holdings


def get_summary(db: PortfolioDB, owner: Optional[str] = None) -> dict:
    """Portfolio totals **per currency**, for one owner or the household.

    Never one combined figure. An ASX holding and a US one are different
    money, and adding them produced a number that was not a balance in
    either currency -- A$49,554 plus US$88 reported as $49,643. Converting
    instead would make every total on the page depend on a fetched rate, so
    the currencies simply stay apart and the page shows a panel for each.

    `cash_balance` is not owner-scoped here: cash already has its own
    per-owner panel, and quietly filtering it would make one person's summary
    disagree with the cash table they are looking at.
    """
    holdings = list_holdings(db, owner=owner)
    cash_by_currency = db.cash_balance_by_currency()

    codes = {h["currency"] for h in holdings} | set(cash_by_currency)
    blocks = []
    for code in sorted(codes, key=sort_key):
        rows = [h for h in holdings if h["currency"] == code]

        market_value = sum(h["market_value"] or 0.0 for h in rows)
        day_change_dollar = sum(h["day_gain_dollar"] or 0.0 for h in rows)
        prior_market_value = market_value - day_change_dollar
        day_change_pct = (day_change_dollar / prior_market_value * 100) if prior_market_value else 0.0

        total_cost_open = sum(h["total_cost"] or 0.0 for h in rows if h["status"] == "Open")
        unrealized_dollar = market_value - total_cost_open
        unrealized_pct = (unrealized_dollar / total_cost_open * 100) if total_cost_open else 0.0

        blocks.append({
            "currency": code,
            "market_value": market_value,
            "cash": cash_by_currency.get(code, 0.0),
            "day_change_dollar": day_change_dollar,
            "day_change_pct": day_change_pct,
            "unrealized_gl_dollar": unrealized_dollar,
            "unrealized_gl_pct": unrealized_pct,
            "realized_gl_dollar": sum(h["realized_gain"] for h in rows),
            "div_income": sum(h["div_income"] for h in rows),
        })

    # No flat top-level totals on purpose: any caller reading them would be
    # reading a cross-currency sum, which is the bug this replaced.
    return {"by_currency": blocks}


# ------------------------------------------------------------ performance
def _resolve_range(
    range_key: Optional[str], start: Optional[str], end: Optional[str], earliest_trade_date: Optional[str]
) -> tuple[dt.date, dt.date]:
    today = dt.date.today()
    if start and end:
        return dt.date.fromisoformat(start), dt.date.fromisoformat(end)

    range_key = range_key or "1M"
    if range_key not in PERFORMANCE_RANGES:
        raise ValueError(f"Unknown range {range_key!r}; expected one of {sorted(PERFORMANCE_RANGES)}")

    if range_key == "YTD":
        return dt.date(today.year, 1, 1), today
    if range_key == "All":
        floor = dt.date.fromisoformat(earliest_trade_date) if earliest_trade_date else today
        return floor, today
    return today - dt.timedelta(days=_RANGE_TO_LOOKBACK_DAYS[range_key]), today


def get_performance_figure(
    db: PortfolioDB, *, range_key: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None
) -> go.Figure:
    """A complete Plotly figure of portfolio market value over the
    requested range -- day-by-day replay of actual trade history against
    historical closes (see `ledger.compute_portfolio_value_series`).

    Uses simple return internally has no bearing here (the figure plots
    raw dollar value, not return) -- callers wanting % return can compute
    it client-side from the first point if needed.
    """
    trades_df = db.list_trades(adjusted=True)
    by_ticker = ledger.group_trades_by_ticker(trades_df)
    earliest_trade_date = trades_df["trade_date"].min() if not trades_df.empty else None

    start_date, end_date = _resolve_range(range_key, start, end, earliest_trade_date)
    if start_date > end_date:
        raise ValueError(f"start ({start_date}) must be on or before end ({end_date})")

    as_of_dates = [d.date() for d in pd.date_range(start_date, end_date, freq="D")]

    fig = go.Figure()
    if not by_ticker or not as_of_dates:
        fig.update_layout(template="plotly_white", height=300, margin=dict(l=40, r=20, t=30, b=30))
        return fig

    tickers = list(by_ticker.keys())
    # Fetch a little before `start_date`: if the range's own first day
    # lands on a weekend/holiday with no bar of its own, `asof` still
    # needs an earlier close within the fetched window to fall back to --
    # otherwise the chart's first few points read as $0 instead of
    # holding the last known value.
    fetch_start = start_date - dt.timedelta(days=10)
    price_history = fetch_price_history(tickers, start=fetch_start.isoformat(), end=end_date.isoformat())
    series = ledger.compute_portfolio_value_series(by_ticker, price_history, as_of_dates)

    fig.add_trace(
        go.Scatter(
            x=series.index,
            y=series.values,
            mode="lines",
            line=dict(width=2, color="#2563eb"),
            fill="tozeroy",
            fillcolor="rgba(37, 99, 235, 0.08)",
            hovertemplate="%{x|%Y-%m-%d}: $%{y:,.2f}<extra></extra>",
            name="Portfolio value",
        )
    )
    fig.update_layout(
        template="plotly_white",
        height=300,
        margin=dict(l=40, r=20, t=30, b=30),
        showlegend=False,
        yaxis=dict(tickprefix="$", separatethousands=True),
        hovermode="x",
    )
    apply_crosshair(fig)
    return fig


# ------------------------------------------------------------- trades CRUD
def list_transactions(
    db: PortfolioDB, ticker: Optional[str] = None, owner: Optional[str] = None
) -> list[dict]:
    # Shown as recorded, so an edit starts from what was executed; replayed
    # split-adjusted, so a sell after a consolidation is not an oversell.
    df = db.list_trades(ticker=ticker, owner=owner)
    if df.empty:
        return []
    adjusted = db.apply_splits(df)
    factor_by_id = dict(zip(adjusted["id"], adjusted["split_factor"]))
    by_ticker = ledger.group_trades_by_ticker(adjusted)
    replayed_by_id = {}
    for trades in by_ticker.values():
        rows, _ = ledger.replay_ticker(trades)
        for row in rows:
            replayed_by_id[row.trade.id] = row

    result = []
    for record in df.to_dict(orient="records"):
        replayed = replayed_by_id[record["id"]]
        result.append(
            {
                **record,
                "total_value": replayed.total_value,
                "realized_gain": replayed.realized_gain,
                "realized_gain_pct": replayed.realized_gain_pct,
                "split_factor": float(factor_by_id.get(record["id"], 1.0)),
            }
        )
    return result


def add_transaction(
    db: PortfolioDB,
    *,
    ticker: str,
    side: str,
    trade_date: str,
    shares: float,
    price: float,
    commission: float = 0.0,
    note: Optional[str] = None,
    owner: str = DEFAULT_OWNER,
    broker: str = "",
) -> int:
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be 'BUY' or 'SELL'")
    ticker_norm = ticker.strip().upper()

    # Validate BEFORE writing anything: replay this ticker's existing
    # trades plus the not-yet-persisted candidate, so an oversell is
    # rejected as a 400 rather than silently written and only discovered
    # on a later read.
    # Scoped to this owner: the other person's shares in the same ticker
    # must not be able to cover this sell.
    existing = db.list_trades(ticker=ticker_norm, owner=owner)
    candidate = pd.DataFrame(
        [
            {
                "id": _NEW_ROW_SENTINEL_ID, "ticker": ticker_norm, "side": side, "trade_date": trade_date,
                "shares": shares, "price": price, "commission": commission, "note": note,
                "owner": owner, "broker": broker,
            }
        ]
    )
    ledger.replay_ticker(ledger.trades_from_dataframe(db.apply_splits(pd.concat([existing, candidate], ignore_index=True))))

    return db.insert_trade(
        ticker=ticker, side=side, trade_date=trade_date, shares=shares, price=price,
        commission=commission, note=note, owner=owner, broker=broker,
    )


def update_transaction(db: PortfolioDB, trade_id: int, **fields) -> None:
    all_trades = db.list_trades()
    if trade_id not in set(all_trades["id"]):
        raise TransactionNotFoundError(f"No trade with id {trade_id}")
    if fields.get("side") is not None and fields["side"] not in ("BUY", "SELL"):
        raise ValueError("side must be 'BUY' or 'SELL'")
    if "ticker" in fields and fields["ticker"] is not None:
        fields = {**fields, "ticker": fields["ticker"].strip().upper()}

    # Validate BEFORE writing: apply the edit in-memory across the FULL
    # trade set (not just this ticker, since an edited `ticker` field
    # moves the row between two tickers' histories) and replay every
    # affected ticker so an oversell is rejected before anything persists.
    hypothetical = all_trades.copy()
    row_mask = hypothetical["id"] == trade_id
    for key, value in fields.items():
        hypothetical.loc[row_mask, key] = value
    # Per owner, so reassigning a row between people is validated on both
    # books -- the move can strand a sell in the book it left.
    replay_each_owner(db.apply_splits(hypothetical))

    db.update_trade(trade_id, **fields)


def delete_transaction(db: PortfolioDB, trade_id: int) -> None:
    all_trades = db.list_trades()
    if trade_id not in set(all_trades["id"]):
        raise TransactionNotFoundError(f"No trade with id {trade_id}")

    # Deleting an old BUY can strand a later SELL as an oversell (it no
    # longer has the shares it needs) -- validate the deletion the same
    # way an edit is validated, before it's persisted.
    remaining = all_trades[all_trades["id"] != trade_id]
    replay_each_owner(db.apply_splits(remaining))

    db.delete_trade(trade_id)


# ---------------------------------------------------------- dividends CRUD
def list_dividends(
    db: PortfolioDB, ticker: Optional[str] = None, owner: Optional[str] = None
) -> list[dict]:
    return db.list_dividends(ticker=ticker, owner=owner).to_dict(orient="records")


def add_dividend(
    db: PortfolioDB, *, ticker: str, pay_date: str, amount: float, note: Optional[str] = None,
    owner: str = DEFAULT_OWNER,
) -> int:
    return db.insert_dividend(
        ticker=ticker, pay_date=pay_date, amount=amount, note=note, owner=owner
    )


def update_dividend(db: PortfolioDB, dividend_id: int, **fields) -> None:
    try:
        db.update_dividend(dividend_id, **fields)
    except KeyError as exc:
        raise TransactionNotFoundError(str(exc)) from exc


def delete_dividend(db: PortfolioDB, dividend_id: int) -> None:
    try:
        db.delete_dividend(dividend_id)
    except KeyError as exc:
        raise TransactionNotFoundError(str(exc)) from exc


# --------------------------------------------------------------- cash CRUD
def list_cash(db: PortfolioDB) -> list[dict]:
    return db.list_cash().to_dict(orient="records")


def add_cash(
    db: PortfolioDB, *, type: str, txn_date: str, amount: float,  # noqa: A002
    note: Optional[str] = None, owner: str = DEFAULT_CASH_OWNER,
) -> int:
    return db.insert_cash(type=type, txn_date=txn_date, amount=amount, note=note, owner=owner)


def update_cash(db: PortfolioDB, cash_id: int, **fields) -> None:
    try:
        db.update_cash(cash_id, **fields)
    except KeyError as exc:
        raise TransactionNotFoundError(str(exc)) from exc


def delete_cash(db: PortfolioDB, cash_id: int) -> None:
    try:
        db.delete_cash(cash_id)
    except KeyError as exc:
        raise TransactionNotFoundError(str(exc)) from exc
