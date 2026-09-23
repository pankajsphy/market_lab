"""Pure functions replaying an immutable trade ledger into derived
portfolio state (positions, realized gains, historical value series).

No I/O here -- everything takes plain data in, returns plain data out, so
it's cheap to test and safe to call on every read. That's what makes
editing/deleting a past transaction safe: there's no stored running total
(avg cost, realized P&L) anywhere that could desync from an edit -- every
number is recomputed from the full trade history each time it's needed.

Uses the weighted-average-cost method throughout (matching the original
`PortfolioDB.add_stock`/`sell_stock` math), not FIFO lot tracking.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from market_lab.portfolio.contracts import contract_multiplier

# Below this many shares, a position is treated as fully closed -- guards
# against float accumulation noise (e.g. selling "all" shares across a few
# partial sells) leaving a position open with a dust amount of shares.
_SHARE_EPSILON = 1e-6


@dataclass(kw_only=True)
class Trade:
    id: int
    ticker: str
    side: str  # "BUY" | "SELL"
    trade_date: str  # ISO "YYYY-MM-DD" -- string-sortable, which is all replay needs
    shares: float
    price: float
    commission: float = 0.0
    note: str | None = None


class OversellError(ValueError):
    """A SELL's shares exceed what the ledger shows as held at that point
    in the replay -- either a bad manual entry or a trade dated before an
    earlier BUY it depends on."""


@dataclass(kw_only=True)
class ReplayedTrade:
    """One input `Trade`, annotated with the running position state
    immediately after it during replay -- what the Transactions table
    needs per row (e.g. a SELL's own realized gain)."""

    trade: Trade
    shares_after: float
    avg_cost_after: float
    total_value: float  # this trade's own cash flow: BUY = shares*price+commission spent, SELL = shares*price-commission received
    realized_gain: float | None  # None for BUY
    realized_gain_pct: float | None  # None for BUY


@dataclass(kw_only=True)
class PositionState:
    ticker: str
    shares: float
    avg_cost: float
    total_cost: float
    realized_gain: float  # cumulative across this ticker's whole history
    status: str  # "Open" | "Closed"


def trades_from_dataframe(df: pd.DataFrame) -> list[Trade]:
    """`PortfolioDB.list_trades()`'s DataFrame -> `Trade` objects."""
    return [
        Trade(
            id=int(row.id), ticker=row.ticker, side=row.side, trade_date=str(row.trade_date),
            shares=float(row.shares), price=float(row.price), commission=float(row.commission),
            note=row.note if pd.notna(row.note) else None,
        )
        for row in df.itertuples()
    ]


def group_trades_by_ticker(trades: list[Trade] | pd.DataFrame) -> dict[str, list[Trade]]:
    if isinstance(trades, pd.DataFrame):
        trades = trades_from_dataframe(trades)
    grouped: dict[str, list[Trade]] = {}
    for t in trades:
        grouped.setdefault(t.ticker, []).append(t)
    return grouped


def _chronological(trades: list[Trade]) -> list[Trade]:
    # trade_date first (user-editable, the economically meaningful order),
    # id as a tiebreak for same-day trades (insertion order).
    return sorted(trades, key=lambda t: (t.trade_date, t.id))


def replay_ticker(trades: list[Trade]) -> tuple[list[ReplayedTrade], PositionState]:
    """Replay one ticker's trades in chronological order using
    weighted-average cost.

    Raises:
        OversellError: a SELL's shares exceed what's held at that point.
    """
    ordered = _chronological(trades)
    # 100 for an option, 1 for a share. Quantity x price is exposure only
    # after this is applied; see `portfolio.contracts`. Constant per ticker,
    # and `replay_ticker` is per ticker, so it is resolved once here.
    multiplier = contract_multiplier(ordered[0].ticker) if ordered else 1
    shares = 0.0
    total_cost = 0.0
    avg_cost = 0.0
    cumulative_realized = 0.0
    replayed: list[ReplayedTrade] = []

    for t in ordered:
        if t.side == "BUY":
            total_cost += t.shares * t.price * multiplier + t.commission
            shares += t.shares
            # Divided by the contract-adjusted quantity, so `avg_cost` stays
            # in quote units -- the premium per underlying share, directly
            # comparable to the `last_price` shown beside it. Commission is
            # already money and is not multiplied.
            avg_cost = total_cost / (shares * multiplier) if shares > _SHARE_EPSILON else 0.0
            replayed.append(ReplayedTrade(
                trade=t, shares_after=shares, avg_cost_after=avg_cost,
                total_value=t.shares * t.price * multiplier + t.commission,
                realized_gain=None, realized_gain_pct=None,
            ))
        else:
            if t.shares > shares + _SHARE_EPSILON:
                raise OversellError(
                    f"Cannot sell {t.shares} shares of {t.ticker} on {t.trade_date}; "
                    f"only {shares} held at that point in the trade history"
                )
            cost_basis = avg_cost * t.shares * multiplier
            proceeds = t.shares * t.price * multiplier - t.commission
            realized = proceeds - cost_basis
            realized_pct = (realized / cost_basis * 100) if cost_basis > _SHARE_EPSILON else 0.0

            shares -= t.shares
            total_cost -= cost_basis
            if shares < _SHARE_EPSILON:
                shares, total_cost = 0.0, 0.0
            cumulative_realized += realized

            replayed.append(ReplayedTrade(
                trade=t, shares_after=shares, avg_cost_after=avg_cost,
                total_value=proceeds, realized_gain=realized, realized_gain_pct=realized_pct,
            ))

    status = "Open" if shares > _SHARE_EPSILON else "Closed"
    position = PositionState(
        ticker=ordered[0].ticker if ordered else "",
        shares=shares, avg_cost=avg_cost if shares > _SHARE_EPSILON else 0.0,
        total_cost=total_cost, realized_gain=cumulative_realized, status=status,
    )
    return replayed, position


def compute_holdings(trades_by_ticker: dict[str, list[Trade]]) -> list[PositionState]:
    """One `PositionState` per ticker that has ever been traded."""
    return [replay_ticker(trades)[1] for trades in trades_by_ticker.values()]


def compute_portfolio_value_series(
    trades_by_ticker: dict[str, list[Trade]],
    price_history: dict[str, pd.Series],
    as_of_dates: list,
) -> pd.Series:
    """Portfolio market value on each date in `as_of_dates` -- the
    performance chart's underlying series.

    For each date, replays every ticker's trades strictly up to and
    including that date to get shares held as of then, prices them at
    that ticker's most recent available close on/before that date (via
    `pd.Series.asof`, so weekends/holidays fall back to the last trading
    day), and sums across tickers. A ticker with no price data, or that
    isn't held yet as of a given date, simply contributes 0 for that date.

    Args:
        price_history: ticker -> daily close series, indexed by date
            (`pd.DatetimeIndex` or coercible), covering at least the full
            `as_of_dates` range.
        as_of_dates: dates to evaluate, ascending.

    Returns:
        `pd.Series` indexed by `as_of_dates` (as a DatetimeIndex).
    """
    # `price_history` series can come back tz-aware (e.g. yfinance indexes
    # by the listing exchange's local midnight) while `as_of_dates` are
    # plain calendar dates -- `Series.asof` can't compare tz-aware and
    # tz-naive timestamps, so normalize every series to tz-naive first.
    # Dropping the tz label (not converting) is correct here: these are
    # daily bars, so the calendar date is what matters, not the instant.
    normalized_history = {
        ticker: (series.tz_localize(None) if series.index.tz is not None else series)
        for ticker, series in price_history.items()
    }

    values = []
    for as_of in as_of_dates:
        as_of_str = str(as_of)
        total = 0.0
        for ticker, trades in trades_by_ticker.items():
            relevant = [t for t in trades if t.trade_date <= as_of_str]
            if not relevant:
                continue
            _, position = replay_ticker(relevant)
            if position.shares <= _SHARE_EPSILON:
                continue
            series = normalized_history.get(ticker)
            if series is None or series.empty:
                continue
            price = series.asof(pd.Timestamp(as_of))
            if pd.isna(price):
                continue
            total += position.shares * float(price) * contract_multiplier(ticker)
        values.append(total)
    return pd.Series(values, index=pd.to_datetime(list(as_of_dates)))
