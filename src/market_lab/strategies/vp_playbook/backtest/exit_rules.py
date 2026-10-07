"""Position-management rules: how a trade's Stop-loss/Profit Target get
checked (and, for the trailing variants, adjusted) bar by bar, mechanizing
the book's "Stop-loss management" chapter's three styles (Aggressive/
Neutral/Conservative) plus the "Alternative SL approach".

Every rule shares the same shape: a `check(state, bar) -> Exit | None`
method, called once per bar from the trade's entry bar onward, returning
where the trade came out or None (still open) -- and, for the trailing
rules, mutating `state.stop_price` in place as the trade progresses.

**A rule returns the price, not just the reason.** It used to return the
bare string "stop", and the engine then priced every stop at
`state.stop_price`. That silently understated the catastrophic stop, whose
whole purpose is to exit *further* out than the ordinary one: a long stopped
catastrophically at 98.5 was booked at the ordinary 99. The same loss of
information understated an AlternativeStopRule exit triggered by a close --
a bar closing at 97 through a 99 stop was booked at 99. A reason without its
price cannot express either, so the reason now carries one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from market_lab.scanning.risk import catastrophic_stop


@dataclass(frozen=True)
class Exit:
    """Where a trade came out, and at what price.

    `on_touch` says whether the level was hit intrabar or established by the
    bar's close. Only a touch can be gapped through -- a bar that opens
    already beyond a stop fills at the open, not at the stop -- and the
    engine applies that; a close-triggered exit fills at the close it
    reacted to, which no gap can improve or worsen.
    """

    reason: str          # "stop" | "target"
    price: float
    on_touch: bool = True


@dataclass(kw_only=True)
class ExitState:
    entry_price: float
    direction: str  # "long" | "short"
    stop_price: float
    target_price: float
    extra: dict = field(default_factory=dict)


def plain_stop(state: ExitState, bar: pd.Series) -> Exit | None:
    """A touch of the stop as it currently stands, and nothing else.

    This is the entry bar's whole vocabulary. See `entry_bar_exit`.
    """
    if state.direction == "long":
        if bar["low"] <= state.stop_price:
            return Exit("stop", state.stop_price)
    elif bar["high"] >= state.stop_price:
        return Exit("stop", state.stop_price)
    return None


def entry_bar_exit(rule, state: ExitState, bar: pd.Series) -> Exit | None:
    """Adverse-only evaluation of the bar the entry filled on.

    **Not `rule.check`.** Two things must not happen on this bar, and both are
    favourable-to-us readings of an ordering we cannot establish from OHLC:

    - A target inside the bar's range must not be booked. A long filled at 100
      on a bar whose high was 103 may have printed that high on the way down,
      before the fill.
    - A trailing rule must not advance the stop. `check` moves the stop *and
      then* tests it in one call, so the movement cannot be rolled back
      afterwards -- the returned exit already carries the advanced price. It
      has to be prevented, which means not calling `check` at all here.

    A rule with its own adverse conditions -- `AlternativeStopRule`, whose
    catastrophic backstop and close-beyond-stop both belong on this bar --
    provides `check_entry_bar`. Everything else gets a plain stop touch
    against the stop as it stood at entry.
    """
    own = getattr(rule, "check_entry_bar", None)
    return own(state, bar) if own is not None else plain_stop(state, bar)


class FixedExitRule:
    """Aggressive approach: no management at all -- exit only on a plain
    touch of the (unmoving) Stop-loss or Profit Target. If both would be
    hit within the same bar, the Stop-loss wins the tie (the conservative
    assumption, since intrabar order is unknown from OHLC alone).
    """

    def check(self, state: ExitState, bar: pd.Series) -> Exit | None:
        if state.direction == "long":
            if bar["low"] <= state.stop_price:
                return Exit("stop", state.stop_price)
            if bar["high"] >= state.target_price:
                return Exit("target", state.target_price)
        else:
            if bar["high"] >= state.stop_price:
                return Exit("stop", state.stop_price)
            if bar["low"] <= state.target_price:
                return Exit("target", state.target_price)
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

    def check_entry_bar(self, state: ExitState, bar: pd.Series) -> Exit | None:
        """Both adverse triggers apply on the entry bar, for different reasons.

        The catastrophic touch is ambiguous in timing but adverse, so the safe
        reading is to take it. The close beyond the stop is not ambiguous at
        all -- the close is the last thing in the bar, so it is unarguably
        after the fill.
        """
        catastrophic_price = catastrophic_stop(
            state.entry_price, state.stop_price, multiplier=self.catastrophic_multiplier)

        if state.direction == "long":
            if bar["low"] <= catastrophic_price:
                return Exit("stop", catastrophic_price)
            if bar["close"] <= state.stop_price:
                return Exit("stop", float(bar["close"]), on_touch=False)
        else:
            if bar["high"] >= catastrophic_price:
                return Exit("stop", catastrophic_price)
            if bar["close"] >= state.stop_price:
                return Exit("stop", float(bar["close"]), on_touch=False)
        return None

    def check(self, state: ExitState, bar: pd.Series) -> Exit | None:
        catastrophic_price = state.extra.setdefault(
            "catastrophic_price",
            catastrophic_stop(state.entry_price, state.stop_price, multiplier=self.catastrophic_multiplier),
        )

        if state.direction == "long":
            if bar["low"] <= catastrophic_price:
                return Exit("stop", catastrophic_price)
            # Triggered by the close, so that is the fill -- booking it at the
            # untouched stop would report a 3R loss as a 1R one.
            if bar["close"] <= state.stop_price:
                return Exit("stop", float(bar["close"]), on_touch=False)
            if bar["high"] >= state.target_price:
                return Exit("target", state.target_price)
        else:
            if bar["high"] >= catastrophic_price:
                return Exit("stop", catastrophic_price)
            if bar["close"] >= state.stop_price:
                return Exit("stop", float(bar["close"]), on_touch=False)
            if bar["low"] <= state.target_price:
                return Exit("target", state.target_price)
        return None


class BreakevenAtProgressRule:
    """Conservative approach: once price reaches `trigger_frac` of the
    distance from entry to target, move the Stop-loss to breakeven (the
    entry price) so the trade can no longer end as a loss.
    """

    def __init__(self, *, trigger_frac: float = 0.75):
        self.trigger_frac = trigger_frac

    def check(self, state: ExitState, bar: pd.Series) -> Exit | None:
        distance = state.target_price - state.entry_price  # signed: + for long, - for short
        trigger_price = state.entry_price + distance * self.trigger_frac
        progress_price = bar["high"] if state.direction == "long" else bar["low"]
        reached = progress_price >= trigger_price if state.direction == "long" else progress_price <= trigger_price

        if reached and not state.extra.get("moved_to_breakeven"):
            state.stop_price = state.entry_price
            state.extra["moved_to_breakeven"] = True

        if state.direction == "long":
            if bar["low"] <= state.stop_price:
                return Exit("stop", state.stop_price)
            if bar["high"] >= state.target_price:
                return Exit("target", state.target_price)
        else:
            if bar["high"] >= state.stop_price:
                return Exit("stop", state.stop_price)
            if bar["low"] <= state.target_price:
                return Exit("target", state.target_price)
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

    def check(self, state: ExitState, bar: pd.Series) -> Exit | None:
        distance = state.target_price - state.entry_price
        trigger_price = state.entry_price + distance * self.trigger_frac
        progress_price = bar["high"] if state.direction == "long" else bar["low"]
        reached = progress_price >= trigger_price if state.direction == "long" else progress_price <= trigger_price

        if reached and not state.extra.get("locked_in"):
            state.stop_price = state.entry_price + distance * self.lock_in_frac
            state.extra["locked_in"] = True

        if state.direction == "long":
            if bar["low"] <= state.stop_price:
                return Exit("stop", state.stop_price)
            if bar["high"] >= state.target_price:
                return Exit("target", state.target_price)
        else:
            if bar["high"] >= state.stop_price:
                return Exit("stop", state.stop_price)
            if bar["low"] <= state.target_price:
                return Exit("target", state.target_price)
        return None
