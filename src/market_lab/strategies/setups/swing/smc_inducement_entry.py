"""The entry BigBeluga's SMC Course builds to in Lessons 02-05: wait for the inducement.

In a confirmed swing uptrend (`core.smc_course`, 20-bar swings), the first
pullback low after the BOS is the *inducement*: obvious support, with the
early buyers' stops just under it. Lesson 05's claim is that the better long
comes after that low is traded through -- a reaction deeper in the pullback
that holds above the protected low, then an internal (3-bar) break back up.
Its "Entry A" buys the first pullback low and is stopped out; "Entry B" waits
and works.

Both are detected here so the claim can be measured rather than repeated:

- ``mode="after_inducement"`` (Entry B, the course's entry): the internal BOS
  or CHoCH back in the swing direction, after the inducement was taken, with
  the reaction extreme still beyond the protected level. Level = that bar's
  close; stop just beyond the reaction extreme; target the weak high.
- ``mode="at_inducement"`` (Entry A, the baseline): a limit at the first
  pullback low once it is confirmed. Stop just beyond it, target the weak high.

Shorts mirror both. The structural stop and target ride in `metadata` and are
used by `structural_stop_fn` / `structural_target_fn`; the probability sweep's
default is its usual 1 ATR : 1 ATR, so its rows are comparable with every
other setup's.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core import smc_course as smc
from market_lab.strategies.trade_level import TradeLevel

STOP_BUFFER_ATR = 0.1   # "just below" the low, as the lesson's stops sit


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    mode: str = "after_inducement",
    swing_lookback: int = smc.SWING_LOOKBACK,
    internal_lookback: int = smc.INTERNAL_LOOKBACK,
    stop_buffer_atr: float = STOP_BUFFER_ATR,
) -> list[TradeLevel]:
    if mode not in ("after_inducement", "at_inducement"):
        raise ValueError(f"mode must be after_inducement or at_inducement, got {mode!r}")
    df = df.rename(columns=str.lower)
    if len(df) < 2 * swing_lookback + 2:
        return []
    swing = smc.run_layer(df, swing_lookback, "swing")
    masks = smc.pivot_masks(df, internal_lookback)
    from market_lab.core.indicators import median_atr

    tol = median_atr(df, smc.EQUAL_TOLERANCE_ATR)
    if mode == "after_inducement":
        return _after(df, atr, swing, smc.run_layer(df, internal_lookback, "internal"),
                      masks, tol, internal_lookback, stop_buffer_atr)
    return _at(df, atr, swing, masks, tol, internal_lookback, stop_buffer_atr)


def _level(df, atr, t, price, bias, stop, target, kind, meta, swing, ctx: int | None = None) -> TradeLevel | None:
    """A TradeLevel dated at bar t, described with the swing state at bar `ctx` (default t)."""
    ctx = t if ctx is None else ctx
    a = atr.iloc[t]
    if pd.isna(a) or a <= 0:
        return None
    if bias == 1 and not (stop < price < target):
        return None
    if bias == -1 and not (target < price < stop):
        return None
    close = float(df["close"].iloc[t])
    rng = smc.dealing_range(swing, close, ctx)
    confluences = [smc.phase(df, swing, ctx)["phase"]]
    if rng is not None:
        confluences.append(rng["zone"])
    return TradeLevel(
        timestamp=df.index[t], price=float(price), direction="long" if bias == 1 else "short",
        setup_kind=kind, window_start=df.index[int(swing.frame["event_bar"].iloc[ctx])], window_end=df.index[t],
        confluences=confluences,
        metadata={**meta, "stop": float(stop), "target": float(target),
                  "protected": float(swing.frame["protected"].iloc[ctx]),
                  "position_pct": rng["position_pct"] if rng else None,
                  "rr": round(float(abs(target - price) / abs(price - stop)), 2)},
    )


def _after(df, atr, swing, internal, masks, tol, lb, buf) -> list[TradeLevel]:
    high, low, close = (df[c].to_numpy(dtype=float) for c in ("high", "low", "close"))
    frame = swing.frame
    used: set[tuple[int, int]] = set()
    out: list[TradeLevel] = []
    for e in internal.events:
        t = e.bar
        # The swing context the break is judged against is the one standing
        # *before* this candle: when the internal break is also a swing BOS, the
        # BOS has already moved the protected level and reset the inducement.
        c = t - 1
        if c < 0:
            continue
        bias = int(frame["bias"].iloc[c])
        if bias == 0 or not frame["confirmed"].iloc[c] or e.direction != ("up" if bias == 1 else "down"):
            continue
        ind = smc.inducement_at(df, swing, lb, c, tol=tol, masks=masks)
        if ind is None or ind.taken_bar is None:
            continue
        key = (int(frame["event_bar"].iloc[c]), ind.bar)
        if key in used:
            continue
        protected = float(frame["protected"].iloc[c])
        a = float(atr.iloc[t]) if not pd.isna(atr.iloc[t]) else 0.0
        if bias == 1:
            reaction = float(low[ind.taken_bar:t + 1].min())
            if reaction <= protected:
                continue
            stop = reaction - buf * a
        else:
            reaction = float(high[ind.taken_bar:t + 1].max())
            if reaction >= protected:
                continue
            stop = reaction + buf * a
        level = _level(df, atr, t, close[t], bias, stop, float(frame["weak"].iloc[c]), "smc_inducement_entry",
                       {"inducement": ind.price, "equal_count": ind.equal_count, "reaction": reaction,
                        "internal_event": e.kind}, swing, ctx=c)
        if level is not None:
            used.add(key)
            out.append(level)
    return out


def _at(df, atr, swing, masks, tol, lb, buf) -> list[TradeLevel]:
    frame = swing.frame
    is_high, is_low = masks
    seen: set[tuple[int, int]] = set()
    out: list[TradeLevel] = []
    for i in range(len(df) - lb):
        k = i + lb
        bias = int(frame["bias"].iloc[k])
        if bias == 0 or not frame["confirmed"].iloc[k] or not (is_low[i] if bias == 1 else is_high[i]):
            continue
        ind = smc.inducement_at(df, swing, lb, k, tol=tol, masks=masks)
        if ind is None or ind.bar != i:
            continue
        key = (int(frame["event_bar"].iloc[k]), i)
        if key in seen:
            continue
        seen.add(key)
        a = float(atr.iloc[k]) if not pd.isna(atr.iloc[k]) else 0.0
        stop = ind.price - buf * a if bias == 1 else ind.price + buf * a
        level = _level(df, atr, k, ind.price, bias, stop, float(frame["weak"].iloc[k]), "smc_first_pullback_entry",
                       {"inducement": ind.price, "equal_count": ind.equal_count}, swing)
        if level is not None:
            out.append(level)
    return out


def detect_first_pullback(df: pd.DataFrame, atr: pd.Series, **kwargs) -> list[TradeLevel]:
    """Lesson 05's "Entry A": a limit at the first pullback low -- the baseline the course's entry must beat."""
    return detect(df, atr, mode="at_inducement", **kwargs)


def structural_stop_fn(df: pd.DataFrame, atr: pd.Series, level: TradeLevel, entry_price: float) -> float:
    """The stop the course places: just beyond the reaction (or the inducement, for Entry A)."""
    return level.metadata["stop"]


def structural_target_fn(df: pd.DataFrame, atr: pd.Series, level: TradeLevel, entry_price: float) -> float:
    """The course's first target: the weak high (weak low for shorts)."""
    return level.metadata["target"]
