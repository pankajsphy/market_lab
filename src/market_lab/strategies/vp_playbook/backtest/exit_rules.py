"""Position-management rules: how a trade's Stop-loss/Profit Target get
checked (and, for the trailing variants, adjusted) bar by bar, mechanizing
the book's "Stop-loss management" chapter's three styles (Aggressive/
Neutral/Conservative) plus the "Alternative SL approach".

Every rule shares the same shape: a `check(state, bar) -> str | None`
method, called once per bar from the trade's entry bar onward, returning
"stop", "target", or None (still open) -- and, for the trailing rules,
mutating `state.stop_price` in place as the trade progresses.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from market_lab.scanning.risk import catastrophic_stop


@dataclass(kw_only=True)
class ExitState:
    entry_price: float
    direction: str  # "long" | "short"
    stop_price: float
    target_price: float
    extra: dict = field(default_factory=dict)


class FixedExitRule:
    """Aggressive approach: no management at all -- exit only on a plain
    touch of the (unmoving) Stop-loss or Profit Target. If both would be
    hit within the same bar, the Stop-loss wins the tie (the conservative
    assumption, since intrabar order is unknown from OHLC alone).
    """

    def check(self, state: ExitState, bar: pd.Series) -> str | None:
        if state.direction == "long":
            if bar["low"] <= state.stop_price:
                return "stop"
            if bar["high"] >= state.target_price:
                return "target"
        else:
            if bar["high"] >= state.stop_price:
                return "stop"
            if bar["low"] <= state.target_price:
                return "target"
        return None


class AlternativeStopRule:
    """The book's "Alternative SL approach": don't exit on a mere touch of
    the normal Stop-loss -- only once a bar's *close* is beyond it (an
    overshoot that reverses back inside the normal SL within the same bar
    doesn't count). Backstopped by a catastrophic Stop-loss
    (`risk.catastrophic_stop`, `multiplier` * the normal SL's distance)
    that still exits on a plain touch, so a single worst-case scenario is
    always bounded. The Profit Target is unaffected -- still a plain touch.
    """

    def __init__(self, *, catastrophic_multiplier: float = 1.5):
        self.catastrophic_multiplier = catastrophic_multiplier

    def check(self, state: ExitState, bar: pd.Series) -> str | None:
        catastrophic_price = state.extra.setdefault(
            "catastrophic_price",
            catastrophic_stop(state.entry_price, state.stop_price, multiplier=self.catastrophic_multiplier),
        )

        if state.direction == "long":
            if bar["low"] <= catastrophic_price:
                return "stop"
            if bar["close"] <= state.stop_price:
                return "stop"
            if bar["high"] >= state.target_price:
                return "target"
        else:
            if bar["high"] >= catastrophic_price:
                return "stop"
            if bar["close"] >= state.stop_price:
                return "stop"
            if bar["low"] <= state.target_price:
                return "target"
        return None


class BreakevenAtProgressRule:
    """Conservative approach: once price reaches `trigger_frac` of the
    distance from entry to target, move the Stop-loss to breakeven (the
    entry price) so the trade can no longer end as a loss.
    """

    def __init__(self, *, trigger_frac: float = 0.75):
        self.trigger_frac = trigger_frac

    def check(self, state: ExitState, bar: pd.Series) -> str | None:
        distance = state.target_price - state.entry_price  # signed: + for long, - for short
        trigger_price = state.entry_price + distance * self.trigger_frac
        progress_price = bar["high"] if state.direction == "long" else bar["low"]
        reached = progress_price >= trigger_price if state.direction == "long" else progress_price <= trigger_price

        if reached and not state.extra.get("moved_to_breakeven"):
            state.stop_price = state.entry_price
            state.extra["moved_to_breakeven"] = True

        if state.direction == "long":
            if bar["low"] <= state.stop_price:
                return "stop"
            if bar["high"] >= state.target_price:
                return "target"
        else:
            if bar["high"] >= state.stop_price:
                return "stop"
            if bar["low"] <= state.target_price:
                return "target"
        return None


class LockInProfitAtProgressRule:
    """Neutral approach: once price reaches `trigger_frac` of the distance
    to target, move the Stop-loss to lock in `lock_in_frac` of that
    distance. A simplified stand-in for the book's "move SL to the
    reaction point (the place where price actually turned)" -- finding
    that exact point would mean re-running swing detection mid-trade;
    locking in a smaller, fixed fraction of the planned move captures the
    same "secure some of it, but not full breakeven" intent with a rule
    that's simple to reason about and test.
    """

    def __init__(self, *, trigger_frac: float = 0.75, lock_in_frac: float = 0.3):
        self.trigger_frac = trigger_frac
        self.lock_in_frac = lock_in_frac

    def check(self, state: ExitState, bar: pd.Series) -> str | None:
        distance = state.target_price - state.entry_price
        trigger_price = state.entry_price + distance * self.trigger_frac
        progress_price = bar["high"] if state.direction == "long" else bar["low"]
        reached = progress_price >= trigger_price if state.direction == "long" else progress_price <= trigger_price

        if reached and not state.extra.get("locked_in"):
            state.stop_price = state.entry_price + distance * self.lock_in_frac
            state.extra["locked_in"] = True

        if state.direction == "long":
            if bar["low"] <= state.stop_price:
                return "stop"
            if bar["high"] >= state.target_price:
                return "target"
        else:
            if bar["high"] >= state.stop_price:
                return "stop"
            if bar["low"] <= state.target_price:
                return "target"
        return None
