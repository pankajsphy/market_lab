"""The conversation under a swing plan: what a move means, asked while it happens.

A plan is written once, after a close. The questions come during the next
session -- "it fell to 2.31, now 2.36" -- and the answer depends on things
the plan could not know: what time it is on the exchange, how far the day
has run, whether the volume behind it is heavy for that time of day, and
which of the plan's bands the range has already traded through.

So every question carries a **NOW** block measured when it is asked, and the
first question of a thread also carries the plan and the profile it was
written from. Follow-ups carry NOW alone: the plan is already earlier in the
conversation, and repeating 3k tokens of it each turn buys nothing.

**The feed is late and the user is not.** ASX bars come from yfinance, about
20 minutes behind; NOW stamps its latest bar so the answer can say so, and
the prompt (`claude_bridge._SWING_CHAT_SHAPE`) treats a price the user types
as the most recent observation.
"""

from __future__ import annotations

import logging
from datetime import datetime, time

import pandas as pd

from market_lab.core import accumulation

logger = logging.getLogger(__name__)

_ZONE = {"AU": "Australia/Sydney", "US": "America/New_York"}
_LABEL = {"AU": "Sydney", "US": "New York"}

# Exchange clock, local time. ASX: orders queue from 07:00, the open is staggered
# alphabetically over 10:00-10:09, continuous trading ends at 16:00, and the
# closing single price auction matches at a random moment 16:10-16:12.
_ASX = [
    (time(0, 0), time(7, 0), "closed (pre-open starts 07:00)"),
    (time(7, 0), time(10, 0), "pre-open: orders queue, nothing trades until the staggered open from 10:00"),
    (time(10, 0), time(10, 10), "the staggered open (10:00-10:09, by ticker letter)"),
    (time(10, 10), time(16, 0), "continuous trading"),
    (time(16, 0), time(16, 12), "the closing single price auction: orders queue 16:00-16:10, the match lands 16:10-16:12"),
    (time(16, 12), time(23, 59, 59), "closed for the day"),
]
_US = [
    (time(0, 0), time(4, 0), "closed (pre-market from 04:00)"),
    (time(4, 0), time(9, 30), "pre-market (thin; the regular session opens 09:30)"),
    (time(9, 30), time(16, 0), "the regular session"),
    (time(16, 0), time(20, 0), "after-hours (thin)"),
    (time(20, 0), time(23, 59, 59), "closed for the day"),
]
_CLOSE = {"AU": time(16, 0), "US": time(16, 0)}
_OPEN = {"AU": time(10, 0), "US": time(9, 30)}

INTRADAY_KTYPE = "5min"
INTRADAY_LOOKBACK_DAYS = 8     # a week of sessions to compare today's volume-by-this-time against


def _local_now(market: str, now: datetime | None) -> pd.Timestamp:
    ts = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
    return ts.tz_convert(_ZONE[market])


def clock(symbol: str, now: datetime | None = None) -> dict:
    """Exchange-local time, the session phase, and minutes left to the close."""
    market = accumulation.market(symbol)
    local = _local_now(market, now)
    t = local.time()
    weekend = local.weekday() >= 5
    phase = "closed (weekend)" if weekend else next(
        (label for start, end, label in (_ASX if market == "AU" else _US) if start <= t < end), "closed")
    close = _CLOSE[market]
    minutes = None
    if not weekend and _OPEN[market] <= t < close:
        minutes = (datetime.combine(local.date(), close) - datetime.combine(local.date(), t)).seconds // 60
    return {
        "market": market,
        "local": local,
        "label": _LABEL[market],
        "phase": phase,
        "minutes_to_close": minutes,
        "friday": local.weekday() == 4,
    }


def _local_index(bars: pd.DataFrame, market: str) -> pd.DataFrame:
    """Bars re-indexed to naive exchange-local wall time (yfinance is tz-aware, OpenD naive local)."""
    index = pd.DatetimeIndex(bars.index)
    if index.tz is not None:
        index = index.tz_convert(_ZONE[market]).tz_localize(None)
    out = bars.copy()
    out.index = index
    return out.sort_index()


def intraday(bars: pd.DataFrame, symbol: str, now: datetime | None = None) -> dict | None:
    """Today's session so far from intraday bars: range with times, VWAP, volume against prior days by this time.

    None when the bars hold nothing for today (before the open, a holiday, the weekend).
    """
    if bars is None or bars.empty:
        return None
    market = accumulation.market(symbol)
    df = _local_index(bars.rename(columns=str.lower), market)[["open", "high", "low", "close", "volume"]].dropna()
    today = _local_now(market, now).date()
    day = df[df.index.date == today]
    if day.empty:
        return None

    stamp = day.index[-1]
    vol = float(day["volume"].sum())
    typical = (day["high"] + day["low"] + day["close"]) / 3
    vwap = float((typical * day["volume"]).sum() / vol) if vol > 0 else None

    # The same clock time on earlier sessions: "light afternoon volume" means
    # light against what usually trades by now, not against the full day.
    cutoff = stamp.time()
    prior = [float(part[part.index.time <= cutoff]["volume"].sum())
             for d, part in df[df.index.date < today].groupby(df[df.index.date < today].index.date)]
    prior = [v for v in prior if v > 0]
    typical_by_now = sum(prior) / len(prior) if prior else None

    return {
        "date": today.isoformat(),
        "bar_stamp": stamp.strftime("%H:%M"),
        "open": float(day["open"].iloc[0]),
        "high": float(day["high"].max()),
        "high_at": day["high"].idxmax().strftime("%H:%M"),
        "low": float(day["low"].min()),
        "low_at": day["low"].idxmin().strftime("%H:%M"),
        "last": float(day["close"].iloc[-1]),
        "vwap": vwap,
        "volume": vol,
        "volume_vs_typical": round(vol / typical_by_now, 2) if typical_by_now else None,
        "prior_sessions": len(prior),
    }


def _bands(profile: dict) -> list[dict]:
    ladder = profile.get("ladder") or {}
    bands = [*ladder.get("above", []), *ladder.get("at", []), *ladder.get("below", [])]
    return sorted(bands, key=lambda b: b["low"])


def _band_text(b: dict, f) -> str:
    span = f(b["low"]) if b["low"] == b["high"] else f"{f(b['low'])}-{f(b['high'])}"
    return f"{span} ({', '.join(b['sources'])})"


def ladder_position(profile: dict, price: float, day_low: float | None = None,
                    day_high: float | None = None) -> list[str]:
    """Where `price` sits on the plan's bands now, and which bands today's range has traded through."""
    bands = _bands(profile)
    if not bands:
        return []
    d = profile.get("decimals", 2)
    atr = profile.get("atr")

    def f(v: float) -> str:
        return f"{v:.{d}f}"

    def away(b: dict, edge: float) -> str:
        diff = edge - price
        out = f"{diff:+.{d}f}"
        if atr:
            out += f", {diff / atr:+.1f} ATR"
        return out

    lines: list[str] = []
    inside = [b for b in bands if b["low"] <= price <= b["high"]]
    above = [b for b in bands if b["low"] > price]
    below = [b for b in bands if b["high"] < price]
    if inside:
        lines.append(f"  inside the band {_band_text(inside[0], f)}")
    if above:
        lines.append(f"  nearest band above: {_band_text(above[0], f)} -- {away(above[0], above[0]['low'])} to its lower edge")
    if below:
        lines.append(f"  nearest band below: {_band_text(below[-1], f)} -- {away(below[-1], below[-1]['high'])} to its upper edge")
    if day_low is not None and day_high is not None:
        touched = [b for b in bands if b["low"] <= day_high and b["high"] >= day_low]
        if touched:
            lines.append("  today's range traded into: " + "; ".join(_band_text(b, f) for b in touched))
        else:
            lines.append("  today's range has not reached any of the plan's bands")
    return lines


def position_lines(symbol: str) -> list[str]:
    """The user's open holding in `symbol`, per owner, from the ledger (split-adjusted)."""
    from market_lab.portfolio import ledger
    from market_lab.portfolio.db import PortfolioDB

    try:
        trades = PortfolioDB().list_trades(ticker=symbol, adjusted=True)
    except Exception:
        logger.exception("swing chat: could not read the ledger for %s", symbol)
        return []
    if trades.empty:
        return ["holding: none in the portfolio ledger"]
    held: list[str] = []
    for owner, part in trades.groupby("owner"):
        for pos in ledger.compute_holdings(ledger.group_trades_by_ticker(part)):
            if pos.ticker.upper() == symbol.upper() and pos.status == "Open" and pos.shares > 0:
                held.append(f"{owner}: {pos.shares:g} shares at an average cost of {pos.avg_cost:.4g}")
    if not held:
        return ["holding: none open (traded before, closed now)"]
    return ["holding (portfolio ledger):"] + [f"  {h}" for h in held]


def _fetch_intraday(symbol: str) -> pd.DataFrame:
    from market_lab.data.router import get_ohlcv

    return get_ohlcv(symbol, ktype=INTRADAY_KTYPE, lookback_days=INTRADAY_LOOKBACK_DAYS)


def now_lines(symbol: str, profile: dict, *, now: datetime | None = None, fetch=None) -> list[str]:
    """The NOW block: exchange clock, today's session so far, the ladder against the latest price, the holding."""
    d = profile.get("decimals", 2)

    def f(v: float | None) -> str:
        return "n/a" if v is None else f"{v:.{d}f}"

    c = clock(symbol, now)
    local = c["local"]
    sydney = local.tz_convert("Australia/Sydney")
    when = f"{local:%a %d %b %Y, %H:%M} {c['label']} time"
    if c["market"] == "US":
        when += f" ({sydney:%a %H:%M} Sydney)"
    out = [f"NOW (measured when this question was asked; {symbol}):", f"- clock: {when}; the market is in {c['phase']}"]
    if c["minutes_to_close"] is not None:
        h, m = divmod(c["minutes_to_close"], 60)
        out.append(f"- {h}h {m:02d}m until continuous trading ends at 16:00"
                   + (" (then the closing auction)" if c["market"] == "AU" else ""))
    if c["friday"]:
        out.append("- it is Friday: a position held over the close carries the weekend")

    feed_failed = False
    try:
        day = intraday((fetch or _fetch_intraday)(symbol), symbol, now)
    except Exception as exc:
        logger.exception("swing chat: intraday bars failed for %s", symbol)
        day, feed_failed = None, True
        out.append(f"- intraday bars unavailable ({type(exc).__name__}); only the plan's daily levels are known")

    # The prior close is the plan's own close when the plan predates today, and
    # its previous close when it was written from today's finished session.
    plan_session = profile.get("session")
    prev = profile.get("price") if day and plan_session and plan_session < day["date"] else profile.get("prev_close")
    if day:
        delay = " (yfinance, about 20 minutes behind the exchange)" if c["market"] == "AU" else " (OpenD)"
        out.append(f"- today so far, 5-minute bars to the {day['bar_stamp']} bar{delay}:")
        change = f" ({(day['last'] / prev - 1) * 100:+.2f}% on the prior close {f(prev)})" if prev else ""
        out.append(f"  open {f(day['open'])}, high {f(day['high'])} at {day['high_at']}, low {f(day['low'])} at"
                   f" {day['low_at']}, last {f(day['last'])}{change}")
        if day["vwap"] is not None:
            side = "above" if day["last"] > day["vwap"] else "below"
            out.append(f"  session VWAP {f(day['vwap'])}; last is {side} it")
        if day["high"] > day["low"]:
            out.append(f"  last sits {(day['last'] - day['low']) / (day['high'] - day['low']):.0%} of the way up today's range")
        if day["volume_vs_typical"] is not None:
            out.append(f"  volume so far {day['volume']:,.0f} = {day['volume_vs_typical']}x the average traded by"
                       f" {day['bar_stamp']} over the previous {day['prior_sessions']} sessions (same feed, same clock time)")
        atr = profile.get("atr")
        if atr:
            out.append(f"  today's range {f(day['high'] - day['low'])} = {(day['high'] - day['low']) / atr:.1f}x the plan's ATR {f(atr)}")
        out.append(f"- the plan's ladder against the last price {f(day['last'])}:")
        out += ladder_position(profile, day["last"], day["low"], day["high"])
    elif not feed_failed:
        out.append(f"- no intraday bars for today yet; the latest close is the plan's {f(profile.get('price'))}"
                   f" from {plan_session}")
        out.append(f"- the plan's ladder against {f(profile.get('price'))}:")
        out += ladder_position(profile, profile.get("price"))

    out += ["- " + line if not line.startswith("  ") else line for line in position_lines(symbol)]
    return out


def prompt(symbol: str, question: str, *, plan: dict | None, profile: dict, market_name: str,
           first_turn: bool, now: datetime | None = None, fetch=None) -> str:
    """One turn's message: the plan and its profile on the first turn, a fresh NOW block on every turn."""
    from market_lab.core import swing_profile

    now_block = now_lines(symbol, profile, now=now, fetch=fetch)
    if not first_turn:
        return "\n".join(now_block) + f"\n\n{question}"
    head = [f"CONTEXT (questions about the swing plan for {symbol}, gathered by market_lab)", ""]
    if plan:
        head += [f"THE PLAN the user is reading (written {plan['written_at']} from the {plan['session']} session):",
                 plan["text"].strip(), ""]
    else:
        head += ["THE PLAN: none written for this ticker yet -- the profile below was measured just now.", ""]
    head += swing_profile.lines(profile, market_name=market_name) + [""]
    return "\n".join(head + now_block) + f"\n\n{question}"
