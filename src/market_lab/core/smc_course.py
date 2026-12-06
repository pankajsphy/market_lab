"""Structure and liquidity as BigBeluga's SMC Course defines them (Lessons 01-11).

The course asks three questions in a fixed order -- structure (direction),
liquidity (target), zone (entry and stop) -- and Lessons 02-11 define the
first two precisely enough to code. `docs/bigbeluga_smc_course_lessons.md`
records the lessons; `docs/smc_course_gap_analysis.md` what was measured.

**Why a second structure module.** `core.structure.detect_structure_events`
moves its active levels on every new pivot, and `break_retest._protected_level`
calls the latest strong swing "protected". The course means something
narrower, and the difference decides when a trend has changed:

- **Protected low (Lesson 03):** the lowest point between the swing high that
  was broken and the candle that broke it -- the low the breaking move started
  from. It moves *only on a new BOS*. A higher low without a BOS does not move
  it, and neither does a rally while the weak high stands.
- **CHoCH:** a *close* beyond the protected level. A wick, however deep, is a
  warning, not a change.
- **Unconfirmed until a BOS:** after a CHoCH the new trend is a hypothesis. A
  close back beyond the new protected level before any BOS is a failed CHoCH
  and flips the bias back (the June-July 2025 BTC example).
- **Swing and internal are separate layers (Lesson 02):** 20 bars each side
  for swing points, 3 for internal. An internal break never changes the swing
  bias; it times entries inside it.

**No look-ahead.** A pivot at bar i needs `lookback` bars on its right, so it
exists from bar i + lookback. The state machine adds each pivot only at its
confirmation bar, so the state at bar t is the same whether or not later bars
exist -- which the setup backtest depends on. The pivot window is
`core.structure.find_swings`'s (a bar whose high is the max of the centred
2*lookback+1 window); its back-to-back collapsing is not used, because that
step reads bars to the right of the pivot it replaces.

Thresholds the course does not give are ours and are named as such:
`EXPANSION_ER`/`RANGE_ER` (Lesson 04 shows 48-55% for expansions, 8% for a
pullback and 1% for a range on BTC 4h but sets no cut-offs) and
`EQUAL_TOLERANCE_ATR` (Lesson 07's example equal lows are ~0.1% apart; the
course calls it "a small fraction of a percent").
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

SWING_LOOKBACK = 20      # Lessons 02, 09, 10: "20 candles on each side"
INTERNAL_LOOKBACK = 3    # Lesson 02: 3 for internal points

# Ours -- the course shows values, not thresholds.
PHASE_WINDOW = 10        # bars the current phase's efficiency is read over
RANGE_WINDOW = 30        # bars without a swing event, at low efficiency, that make a range
EXPANSION_ER = 0.40
RANGE_ER = 0.10
EQUAL_TOLERANCE_ATR = 0.10   # the tolerance `core.liquidity` pools equal swings with


# --------------------------------------------------------------------- pivots


def pivot_masks(df: pd.DataFrame, lookback: int) -> tuple[np.ndarray, np.ndarray]:
    """Bars that are swing highs / lows under `find_swings`'s centred-window rule.

    A True at index i is only *known* at bar i + lookback.
    """
    window = 2 * lookback + 1
    high, low = df["high"], df["low"]
    is_high = (high == high.rolling(window, center=True).max()).to_numpy()
    is_low = (low == low.rolling(window, center=True).min()).to_numpy()
    return is_high, is_low


# ------------------------------------------------------------ structure state


@dataclass(kw_only=True)
class StructureEvent:
    bar: int
    date: object
    layer: str            # "swing" | "internal"
    kind: str             # "BOS" | "CHoCH" | "CHoCH_failed"
    direction: str        # "up" | "down"
    level: float          # the level the close broke
    level_date: object
    protected: float      # the protected level after this event
    protected_date: object


@dataclass(kw_only=True)
class Layer:
    """One structure layer run over a frame: the state after every bar, and its events.

    `frame` columns, per bar (the state at that bar's close):
    bias (1 up / -1 down / 0 none yet), confirmed (a BOS has followed the last
    CHoCH), protected, protected_bar, weak (the extreme since the last event --
    the latest high not yet broken in an uptrend), weak_bar, event_bar.
    """

    layer: str
    lookback: int
    frame: pd.DataFrame
    events: list[StructureEvent] = field(default_factory=list)


def run_layer(df: pd.DataFrame, lookback: int = SWING_LOOKBACK, layer: str = "swing") -> Layer:
    """The Lesson 02/03 state machine over `df` (oldest first), close-based throughout."""
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    dates = df.index
    n = len(df)
    is_high, is_low = pivot_masks(df, lookback)

    bias, confirmed = 0, False
    protected, prot_bar = np.nan, -1
    piv_high: list | None = None   # [price, bar, broken]
    piv_low: list | None = None
    event_bar = -1
    events: list[StructureEvent] = []
    out = {k: np.full(n, np.nan) for k in ("bias", "protected", "protected_bar", "weak", "weak_bar", "event_bar")}
    conf = np.zeros(n, dtype=bool)

    def emit(t: int, kind: str, direction: str, level: float, level_bar: int) -> None:
        events.append(StructureEvent(
            bar=t, date=dates[t], layer=layer, kind=kind, direction=direction,
            level=float(level), level_date=dates[level_bar],
            protected=float(protected), protected_date=dates[prot_bar],
        ))

    for t in range(n):
        j = t - lookback
        if j >= 0:
            if is_high[j]:
                piv_high = [high[j], j, False]
            if is_low[j]:
                piv_low = [low[j], j, False]
        c = close[t]

        if bias == 1 and c < protected:
            # A close below the protected low: a CHoCH -- or a failed CHoCH
            # when this up bias never got its confirming BOS. The new
            # protected high is the highest point between the old protected
            # low and this candle.
            kind = "CHoCH" if confirmed else "CHoCH_failed"
            broken, broken_bar = protected, prot_bar
            prot_bar = prot_bar + int(np.argmax(high[prot_bar:t + 1]))
            protected = high[prot_bar]
            bias, confirmed, event_bar = -1, False, t
            if piv_low is not None and c < piv_low[0]:
                piv_low[2] = True
            emit(t, kind, "down", broken, broken_bar)
        elif bias == -1 and c > protected:
            kind = "CHoCH" if confirmed else "CHoCH_failed"
            broken, broken_bar = protected, prot_bar
            prot_bar = prot_bar + int(np.argmin(low[prot_bar:t + 1]))
            protected = low[prot_bar]
            bias, confirmed, event_bar = 1, False, t
            if piv_high is not None and c > piv_high[0]:
                piv_high[2] = True
            emit(t, kind, "up", broken, broken_bar)
        elif bias >= 0 and piv_high is not None and not piv_high[2] and c > piv_high[0]:
            # BOS up (or the series' first break). Protected low = the lowest
            # point between the broken swing high and this candle.
            prot_bar = piv_high[1] + int(np.argmin(low[piv_high[1]:t + 1]))
            protected = low[prot_bar]
            bias, confirmed, event_bar = 1, True, t
            piv_high[2] = True
            emit(t, "BOS", "up", piv_high[0], piv_high[1])
        elif bias <= 0 and piv_low is not None and not piv_low[2] and c < piv_low[0]:
            prot_bar = piv_low[1] + int(np.argmax(high[piv_low[1]:t + 1]))
            protected = high[prot_bar]
            bias, confirmed, event_bar = -1, True, t
            piv_low[2] = True
            emit(t, "BOS", "down", piv_low[0], piv_low[1])

        if bias != 0:
            seg = high[event_bar:t + 1] if bias == 1 else low[event_bar:t + 1]
            k = event_bar + int(np.argmax(seg) if bias == 1 else np.argmin(seg))
            out["weak"][t], out["weak_bar"][t] = (high[k] if bias == 1 else low[k]), k
        out["bias"][t], out["protected"][t] = bias, protected
        out["protected_bar"][t], out["event_bar"][t] = prot_bar, event_bar
        conf[t] = confirmed

    frame = pd.DataFrame(out, index=dates)
    frame["confirmed"] = conf
    for col in ("bias", "protected_bar", "weak_bar", "event_bar"):
        frame[col] = frame[col].fillna(-1).astype(int)
    return Layer(layer=layer, lookback=lookback, frame=frame, events=events)


# ---------------------------------------------------------------- phase (L04)


def efficiency(close: np.ndarray | pd.Series, start: int, end: int) -> float | None:
    """Lesson 04's efficiency ratio: |net close-to-close move| / total path, over bars start..end."""
    c = np.asarray(close, dtype=float)[start:end + 1]
    if len(c) < 2:
        return None
    path = float(np.abs(np.diff(c)).sum())
    return abs(float(c[-1] - c[0])) / path if path > 0 else 0.0


def phase(df: pd.DataFrame, swing: Layer, t: int | None = None) -> dict:
    """Expansion, pullback or range at bar t (default: the last bar), with the numbers behind it.

    - range: no swing event for `RANGE_WINDOW` bars and efficiency over them <= `RANGE_ER`.
    - expansion: efficiency over the last `PHASE_WINDOW` bars >= `EXPANSION_ER`, moving
      in the bias direction, with the weak extreme set within the last three bars.
    - pullback: otherwise, while the swing bias stands (price is off its extreme).
    `giveback` is the share of the leg from the protected level to the extreme that
    price has handed back -- Lesson 04's measure of a pullback's health.
    """
    close = df["close"].to_numpy(dtype=float)
    t = len(df) - 1 if t is None else t
    row = swing.frame.iloc[t]
    bias = int(row["bias"])
    er_now = efficiency(close, max(0, t - PHASE_WINDOW), t)
    er_range = efficiency(close, max(0, t - RANGE_WINDOW), t)
    out = {"phase": "undefined", "efficiency": er_now, "efficiency_range": er_range, "giveback": None}
    if bias == 0:
        return out

    extreme, protected = float(row["weak"]), float(row["protected"])
    if extreme != protected:
        out["giveback"] = round((extreme - close[t]) / (extreme - protected), 3)
    since_event = t - int(row["event_bar"])
    direction = np.sign(close[t] - close[max(0, t - PHASE_WINDOW)])
    if since_event >= RANGE_WINDOW and er_range is not None and er_range <= RANGE_ER:
        out["phase"] = "range"
    elif (er_now is not None and er_now >= EXPANSION_ER and direction == bias
          and t - int(row["weak_bar"]) <= 2):
        out["phase"] = "expansion"
    else:
        out["phase"] = "pullback"
    return out


# ----------------------------------------------------------- inducement (L05)


@dataclass(kw_only=True)
class Inducement:
    price: float
    bar: int              # the internal pivot's bar
    known_bar: int        # when the pivot was confirmed
    equal_count: int      # other internal pivots within tolerance -- equal lows/highs
    taken_bar: int | None
    status: str           # "resting" | "taken"


def inducement_at(df: pd.DataFrame, swing: Layer, internal_lookback: int = INTERNAL_LOOKBACK,
                  t: int | None = None, *, tol: float | None = None,
                  masks: tuple[np.ndarray, np.ndarray] | None = None) -> Inducement | None:
    """The first internal pullback pivot after the latest swing break in the bias direction (Lesson 05).

    In an uptrend: the first internal low after the BOS/CHoCH that set the
    bias, above the protected low. None when there is none yet -- the trend
    has not pulled back (an expansion), which the lesson says to accept as a
    missed entry rather than wait out. "Taken" means traded through, which is
    what the lesson says (a wick counts).
    """
    t = len(df) - 1 if t is None else t
    row = swing.frame.iloc[t]
    bias = int(row["bias"])
    if bias == 0:
        return None
    event_bar, protected = int(row["event_bar"]), float(row["protected"])
    is_high, is_low = masks if masks is not None else pivot_masks(df, internal_lookback)
    mask = is_low if bias == 1 else is_high
    prices = (df["low"] if bias == 1 else df["high"]).to_numpy(dtype=float)
    last_known = t - internal_lookback
    candidates = [i for i in range(event_bar + 1, last_known + 1) if mask[i]
                  and (prices[i] > protected if bias == 1 else prices[i] < protected)]
    if not candidates:
        return None
    first = candidates[0]
    level = prices[first]
    if tol is None:
        from .indicators import median_atr

        tol = median_atr(df, EQUAL_TOLERANCE_ATR)
    # A flat bottom marks neighbouring bars as pivots too; only a separate
    # swing (more than `lookback` bars on) makes an equal low.
    equal = sum(1 for i in candidates[1:] if i - first > internal_lookback and abs(prices[i] - level) <= tol)
    after = prices[first + 1:t + 1]
    hit = np.nonzero(after < level if bias == 1 else after > level)[0]
    taken = first + 1 + int(hit[0]) if len(hit) else None
    return Inducement(price=float(level), bar=first, known_bar=first + internal_lookback,
                      equal_count=equal, taken_bar=taken, status="taken" if taken is not None else "resting")


# ------------------------------------------------------- dealing range (L09/11)


def dealing_range(swing: Layer, close: float, t: int = -1) -> dict | None:
    """Protected level to the weak extreme, and where `close` sits in it (Lessons 09 and 11).

    `position_pct` is measured from the range's low end (0 = its low, 100 = its
    high) whatever the trend, so premium is always above 50. `favourable` is the
    side Lesson 11 prefers to trade from: discount in an uptrend, premium in a
    downtrend -- which its own measurement found to be entry quality, not a
    prediction of continuation.
    """
    row = swing.frame.iloc[t]
    bias = int(row["bias"])
    if bias == 0:
        return None
    lo, hi = sorted((float(row["protected"]), float(row["weak"])))
    if hi <= lo:
        return None
    pct = (close - lo) / (hi - lo) * 100
    zone = "premium" if pct > 50 else "discount"
    return {"low": lo, "high": hi, "equilibrium": (lo + hi) / 2, "position_pct": round(pct, 1),
            "zone": zone, "favourable": (bias == 1 and zone == "discount") or (bias == -1 and zone == "premium")}


# ---------------------------------------------- internal vs external pools (L09)


def pools(df: pd.DataFrame, swing: Layer, *, internal_lookback: int = INTERNAL_LOOKBACK,
          swing_lookback: int = SWING_LOOKBACK) -> dict:
    """Resting pools split as Lesson 09 does: external at or beyond the dealing range, internal inside it.

    External pools come from swing (20-bar) points, internal ones from internal
    (3-bar) points; both use `core.liquidity.find_liquidity_levels`, so equal
    highs/lows collapse into one pool with `pool_size > 1`.
    """
    from .liquidity import find_liquidity_levels
    from .structure import find_swings

    rng = dealing_range(swing, float(df["close"].iloc[-1]))
    if rng is None:
        return {"external": [], "internal": []}
    lo, hi = rng["low"], rng["high"]
    external = [p for p in find_liquidity_levels(df, find_swings(df, lookback=swing_lookback))
                if not p.swept and (p.price >= hi or p.price <= lo)]
    internal = [p for p in find_liquidity_levels(df, find_swings(df, lookback=internal_lookback))
                if not p.swept and lo < p.price < hi]
    return {"external": external, "internal": internal}


# --------------------------------------------------- sweep or breakout (L10)


@dataclass(kw_only=True)
class BreakRead:
    kind: str             # "sweep" | "breakout" | "failed_breakout" | "pending" | "untouched"
    bar: int | None       # the first bar that traded beyond the level
    back_bar: int | None = None   # failed_breakout: the close back inside


def classify_break(df: pd.DataFrame, level: float, side: str, start: int, *,
                   accept_bars: int = 2, end: int | None = None) -> BreakRead:
    """How a level ended, by Lesson 10's rules, read on the level's own timeframe.

    side "above" (buy-side, a high) or "below" (sell-side, a low). Scans from
    bar `start`:
    - sweep: the first bar beyond it closes back inside.
    - breakout: it closes beyond, and the next `accept_bars` closes stay beyond.
    - failed_breakout: it closes beyond, then a close back inside within `accept_bars`.
    - pending: closed beyond, too few bars since to judge; untouched: never traded beyond.
    The lesson gives no fixed bar count; its examples fail one to two candles later.
    """
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    end = len(df) - 1 if end is None else end
    beyond = (lambda x: x > level) if side == "above" else (lambda x: x < level)
    for i in range(start, end + 1):
        if not beyond(high[i] if side == "above" else low[i]):
            continue
        if not beyond(close[i]):
            return BreakRead(kind="sweep", bar=i)
        for k in range(i + 1, min(i + accept_bars, end) + 1):
            if not beyond(close[k]):
                return BreakRead(kind="failed_breakout", bar=i, back_bar=k)
        return BreakRead(kind="breakout" if i + accept_bars <= end else "pending", bar=i)
    return BreakRead(kind="untouched", bar=None)


# ------------------------------------------------------------------- read


@dataclass(kw_only=True)
class SmcRead:
    swing: Layer
    internal: Layer
    phase: dict
    inducement: Inducement | None
    dealing_range: dict | None
    pools: dict


def read(df: pd.DataFrame, *, swing_lookback: int = SWING_LOOKBACK,
         internal_lookback: int = INTERNAL_LOOKBACK) -> SmcRead:
    """Everything above, at the last bar of `df`."""
    df = df.rename(columns=str.lower)
    swing = run_layer(df, swing_lookback, "swing")
    internal = run_layer(df, internal_lookback, "internal")
    close = float(df["close"].iloc[-1])
    return SmcRead(
        swing=swing, internal=internal, phase=phase(df, swing),
        inducement=inducement_at(df, swing, internal_lookback),
        dealing_range=dealing_range(swing, close),
        pools=pools(df, swing, internal_lookback=internal_lookback, swing_lookback=swing_lookback),
    )
