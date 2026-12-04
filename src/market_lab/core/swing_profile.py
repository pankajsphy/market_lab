"""The numbers a daily swing plan is written around, computed from daily bars.

A swing plan names levels, a volatility budget for stops, and the trend the
trade sits inside. Every one of those is a measurement, so it is made here --
deterministically, from completed sessions -- and the Claude-written plan
(`dashboard_api.swing_routes`) is handed these numbers rather than asked to
find them. The plan may choose among the levels and explain them; it may not
invent one.

What is measured:

- **Volatility.** 14-session ATR (Wilder), in price and as a share of the
  close, and how often the stock *gaps* more than half an ATR at the open --
  the number behind "stops can be jumped overnight".
- **Trend.** The 5/20/50/100/200-session simple averages, each with its slope
  over the last ten sessions and which side of it price closed.
- **Momentum.** MACD(12, 26, 9) histogram and how many sessions ago it last
  changed sign; RSI(14).
- **Volume.** The last session against its 20- and 50-session averages.
- **Range.** The 52-week high and low with their dates, and the last 20
  sessions' box.
- **Beta.** Against the broad market (S&P/ASX 200 or SPY), from a year of
  daily returns -- not the five-year monthly figure quote sites print, so it
  can differ from theirs.
- **The ladder.** Swing pivots, the averages, the box edges and the 52-week
  extremes, merged into bands where they sit within a third of an ATR of one
  another, and split into the nearest bands above and below the close.

Nothing here predicts. A band is where something happened before, not where
price will turn.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from market_lab.core.indicators import atr, macd, rsi, sma
from market_lab.core.structure import find_swings

MA_WINDOWS = (5, 20, 50, 100, 200)
SLOPE_SESSIONS = 10
FLAT_SLOPE = 0.005          # under 0.5% over ten sessions reads as flat
BOX_SESSIONS = 20
SWING_SESSIONS = 120        # pivots older than ~six months are not swing levels
MERGE_ATR = 1 / 3           # levels closer than this many ATRs are one band
LADDER_EACH_SIDE = 4
GAP_ATR = 0.5
MIN_SESSIONS = 60


@dataclass
class Band:
    low: float
    high: float
    sources: list[str] = field(default_factory=list)

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2


def _fmt_date(d) -> str:
    return pd.Timestamp(d).strftime("%-d %b")


def decimals(price: float) -> int:
    """The precision the stock trades at: cents above 1, a tenth of a cent below, finer under 0.10."""
    return 2 if price >= 1 else 3 if price >= 0.1 else 4


def _round(v: float | None, price: float) -> float | None:
    if v is None or not math.isfinite(v):
        return None
    return round(float(v), decimals(price))


def _slope_word(change: float | None) -> str:
    if change is None:
        return "n/a"
    if abs(change) < FLAT_SLOPE:
        return "flat"
    return "rising" if change > 0 else "falling"


def _streak(close: pd.Series) -> int:
    """Consecutive higher (+n) or lower (-n) closes ending at the last session."""
    diff = close.diff().dropna()
    if diff.empty or diff.iloc[-1] == 0:
        return 0
    sign = 1 if diff.iloc[-1] > 0 else -1
    n = 0
    for d in reversed(diff.to_numpy()):
        if (d > 0 and sign > 0) or (d < 0 and sign < 0):
            n += 1
        else:
            break
    return n * sign


def _dates(index) -> pd.DatetimeIndex:
    """Calendar dates, so a Sydney-stamped stock and a UTC-stamped index line up."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx.normalize()


def beta(stock: pd.DataFrame, market: pd.DataFrame | None, sessions: int = 252) -> float | None:
    """Daily-return beta over the last `sessions` aligned dates; None with under 60 shared days."""
    if market is None or market.empty:
        return None
    s = stock["close"].copy()
    m = market["close"].copy()
    s.index, m.index = _dates(s.index), _dates(m.index)
    joined = pd.concat([s.pct_change(), m.pct_change()], axis=1, join="inner").dropna().iloc[-sessions:]
    if len(joined) < 60:
        return None
    var = joined.iloc[:, 1].var()
    if not var:
        return None
    return float(joined.iloc[:, 0].cov(joined.iloc[:, 1]) / var)


def _candidates(df: pd.DataFrame, mas: dict, price: float) -> list[tuple[float, str]]:
    out: list[tuple[float, str]] = []
    recent = df.iloc[-SWING_SESSIONS:]
    for sw in find_swings(recent, lookback=3):
        word = "swing high" if sw.type == "H" else "swing low"
        out.append((sw.price, f"{word} {_fmt_date(sw.date)}"))
    year = df.iloc[-252:]
    out.append((float(year["high"].max()), f"52-week high ({_fmt_date(year['high'].idxmax())})"))
    out.append((float(year["low"].min()), f"52-week low ({_fmt_date(year['low'].idxmin())})"))
    box = df.iloc[-BOX_SESSIONS:]
    out.append((float(box["high"].max()), f"{BOX_SESSIONS}-session high"))
    out.append((float(box["low"].min()), f"{BOX_SESSIONS}-session low"))
    last = df.iloc[-1]
    out.append((float(last["high"]), f"last session high ({_fmt_date(df.index[-1])})"))
    out.append((float(last["low"]), f"last session low ({_fmt_date(df.index[-1])})"))
    for w, m in mas.items():
        if w >= 20 and m["value"] is not None:
            out.append((m["value"], f"{w}-day SMA ({m['slope']})"))
    return [(p, s) for p, s in out if p and math.isfinite(p)]


def ladder(candidates: list[tuple[float, str]], price: float, atr_value: float) -> dict:
    """Merge levels into bands and pick the nearest on each side of `price`."""
    gap = max(atr_value * MERGE_ATR, price * 0.002)
    bands: list[Band] = []
    for p, src in sorted(candidates):
        if bands and p - bands[-1].high <= gap:
            bands[-1].high = max(bands[-1].high, p)
            if src not in bands[-1].sources:
                bands[-1].sources.append(src)
        else:
            bands.append(Band(p, p, [src]))

    def row(b: Band, side: str) -> dict:
        return {
            "low": _round(b.low, price), "high": _round(b.high, price), "side": side,
            "sources": b.sources, "families": len(b.sources),
            "distance_atr": round((b.mid - price) / atr_value, 1) if atr_value else None,
            "distance_pct": round((b.mid / price - 1) * 100, 1),
        }

    above = [b for b in bands if b.low > price]
    below = [b for b in bands if b.high < price]
    at = [b for b in bands if b.low <= price <= b.high]
    return {
        "above": [row(b, "resistance") for b in above[:LADDER_EACH_SIDE]],
        "below": [row(b, "support") for b in reversed(below[-LADDER_EACH_SIDE:])],
        "at": [row(b, "pivot") for b in at],
    }


def profile(df: pd.DataFrame, market: pd.DataFrame | None = None) -> dict:
    """Everything above for the last completed session in `df` (daily OHLCV, oldest first)."""
    df = df.rename(columns=str.lower)
    df = df.dropna(subset=["open", "high", "low", "close"])
    if len(df) < MIN_SESSIONS:
        raise ValueError(f"only {len(df)} completed sessions -- a swing profile needs {MIN_SESSIONS}")
    close = df["close"]
    price = float(close.iloc[-1])
    prev = float(close.iloc[-2])
    a = atr(df, 14)
    atr_value = float(a.iloc[-1])

    mas: dict[int, dict] = {}
    for w in MA_WINDOWS:
        series = sma(close, w)
        value = series.iloc[-1] if len(series.dropna()) else np.nan
        before = series.iloc[-1 - SLOPE_SESSIONS] if len(series.dropna()) > SLOPE_SESSIONS else np.nan
        change = float(value / before - 1) if math.isfinite(value) and math.isfinite(before) and before else None
        mas[w] = {
            "value": _round(float(value), price) if math.isfinite(value) else None,
            "slope": _slope_word(change),
            "slope_pct": round(change * 100, 1) if change is not None else None,
            "above": bool(price > value) if math.isfinite(value) else None,
        }

    m = macd(close)
    hist = m["histogram"].dropna()
    flip = None
    if len(hist) > 1:
        signs = np.sign(hist.to_numpy())
        for i in range(len(signs) - 1, 0, -1):
            if signs[i] != signs[i - 1]:
                flip = len(signs) - 1 - i
                break

    vol = df["volume"] if "volume" in df else pd.Series(dtype=float)
    vol_last = float(vol.iloc[-1]) if len(vol) else None
    avg20 = float(vol.iloc[-20:].mean()) if len(vol) >= 20 else None
    avg50 = float(vol.iloc[-50:].mean()) if len(vol) >= 50 else None

    year = df.iloc[-252:]
    hi, lo = float(year["high"].max()), float(year["low"].min())
    box = df.iloc[-BOX_SESSIONS:]

    gaps = ((df["open"] - close.shift(1)).abs() / a.shift(1)).iloc[-252:].dropna()
    gap_share = float((gaps > GAP_ATR).mean()) if len(gaps) else None

    return {
        "session": pd.Timestamp(df.index[-1]).strftime("%Y-%m-%d"),
        "sessions": len(df),
        "decimals": decimals(price),
        "price": _round(price, price),
        "prev_close": _round(prev, price),
        "change_pct": round((price / prev - 1) * 100, 2),
        "day_high": _round(float(df["high"].iloc[-1]), price),
        "day_low": _round(float(df["low"].iloc[-1]), price),
        "streak": _streak(close),
        "atr": _round(atr_value, price),
        "atr_pct": round(atr_value / price * 100, 1),
        "gap_share": round(gap_share, 3) if gap_share is not None else None,
        "mas": {str(k): v for k, v in mas.items()},
        "rsi": round(float(rsi(close, 14).iloc[-1]), 1),
        "macd": {
            "histogram": float(f"{hist.iloc[-1]:.4g}") if len(hist) else None,
            "sign": ("positive" if hist.iloc[-1] > 0 else "negative") if len(hist) else None,
            "sessions_since_flip": flip,
        },
        "volume": {
            "last": vol_last, "avg20": avg20, "avg50": avg50,
            "ratio20": round(vol_last / avg20, 2) if vol_last and avg20 else None,
        },
        "range_52w": {
            "high": _round(hi, price), "high_date": pd.Timestamp(year["high"].idxmax()).strftime("%Y-%m-%d"),
            "low": _round(lo, price), "low_date": pd.Timestamp(year["low"].idxmin()).strftime("%Y-%m-%d"),
            "position_pct": round((price - lo) / (hi - lo) * 100, 1) if hi > lo else None,
        },
        "box": {"high": _round(float(box["high"].max()), price), "low": _round(float(box["low"].min()), price),
                "sessions": BOX_SESSIONS},
        "beta": (lambda b: round(b, 2) if b is not None else None)(beta(df, market)),
        "ladder": ladder(_candidates(df, mas, price), price, atr_value),
    }


def _shares(v: float | None) -> str:
    if v is None:
        return "n/a"
    return f"{v / 1e6:.1f}M" if v >= 1e6 else f"{v / 1e3:.0f}k"


def lines(p: dict, *, market_name: str = "the broad market") -> list[str]:
    """`profile` as CONTEXT text for the plan."""
    d = p.get("decimals", 2)

    def f(v) -> str:
        return "n/a" if v is None else f"{v:.{d}f}"

    out = [f"swing profile (daily, completed sessions through {p['session']}):"]
    streak = p["streak"]
    run = (f"{abs(streak)} straight {'higher' if streak > 0 else 'lower'} close{'s' if abs(streak) != 1 else ''}"
           if streak else "unchanged close")
    out.append(f"- last close {f(p['price'])} ({p['change_pct']:+.2f}%), session range {f(p['day_low'])}-{f(p['day_high'])}; {run}")
    out.append(f"- ATR(14) {f(p['atr'])} = {p['atr_pct']}% of price per session")
    if p["gap_share"] is not None:
        out.append(f"- opened more than half an ATR away from the prior close on {p['gap_share'] * 100:.0f}% "
                   "of sessions in the past year (measured gap risk)")
    if p["beta"] is not None:
        out.append(f"- beta {p['beta']} against {market_name} (one year of daily returns)")
    def ma(w: str, m: dict) -> str:
        slope = m["slope"] + (f" {m['slope_pct']:+.1f}% over 10 sessions" if m["slope_pct"] is not None else "")
        return f"{w}-day {f(m['value'])} ({slope}, price {'above' if m['above'] else 'below'})"

    mas = "; ".join(ma(w, m) for w, m in p["mas"].items() if m["value"] is not None)
    out.append(f"- simple moving averages: {mas}")
    mc = p["macd"]
    if mc["sign"]:
        since = (f", turned {mc['sign']} {mc['sessions_since_flip']} session{'s' if mc['sessions_since_flip'] != 1 else ''} ago"
                 if mc["sessions_since_flip"] is not None else "")
        out.append(f"- MACD(12,26,9) histogram {mc['histogram']} ({mc['sign']}{since}); RSI(14) {p['rsi']}")
    v = p["volume"]
    if v["last"] is not None:
        out.append(f"- volume last session {_shares(v['last'])} against 20-session average {_shares(v['avg20'])} "
                   f"(x{v['ratio20']}) and 50-session {_shares(v['avg50'])}")
    r = p["range_52w"]
    out.append(f"- 52-week range {f(r['low'])} ({r['low_date']}) to {f(r['high'])} ({r['high_date']}); price at "
               f"{r['position_pct']}% of it")
    out.append(f"- last {p['box']['sessions']} sessions' box: {f(p['box']['low'])}-{f(p['box']['high'])}")
    out.append("- level ladder (bands merge levels within a third of an ATR; distance from the last close):")
    lad = p["ladder"]
    def band(b: dict) -> str:
        return f(b["low"]) if b["low"] == b["high"] else f"{f(b['low'])}-{f(b['high'])}"

    for b in reversed(lad["above"]):
        out.append(f"  resistance {band(b)} ({b['distance_atr']:+} ATR, {b['distance_pct']:+}%): "
                   + "; ".join(b["sources"]))
    for b in lad["at"]:
        out.append(f"  AT PRICE {band(b)}: " + "; ".join(b["sources"]))
    out.append(f"  last close {f(p['price'])}")
    for b in lad["below"]:
        out.append(f"  support {band(b)} ({b['distance_atr']:+} ATR, {b['distance_pct']:+}%): "
                   + "; ".join(b["sources"]))
    return out
