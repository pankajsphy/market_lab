"""Stop-loss/Profit Target placement, Risk/Reward Ratio, and position
sizing -- mechanizes chapters from Dale ("Trader Dale"), *Volume Profile:
The Insider's Guide to Trading* (Golden Ticket Edition, 13.5.2024):
"Position management" (p.113-122) and "Money management" (p.124-129).

This module is pure price-level/sizing math -- it doesn't know about bars
or time. The one *stateful* management rule the book describes (the
"Alternative SL approach", p.118-120: don't exit on a touch, only when a
candle *closes* beyond the normal SL, backstopped by a catastrophic 150%
SL) needs bar-by-bar simulation and lives in `backtest.exit_rules` instead;
`catastrophic_stop` here only computes that backstop's *price*.
"""

from __future__ import annotations

from market_lab.core.volume_profile import VolumeProfile

# ---------------------------------------------------------------------------
# Fixed (ATR-based) SL/PT
# ---------------------------------------------------------------------------


def fixed_distance(atr_value: float, atr_fraction: float) -> float:
    """A Stop-loss or Profit Target distance as a fraction of ATR -- Dale's
    "SL and PT values around 10-20% of the average daily ATR" (intraday,
    p.81) / "50 to 400% of average daily ATR value" (swing, p.82) sizing
    rule, generalized to whatever ATR value/period you pass in.
    """
    return atr_value * atr_fraction


# ---------------------------------------------------------------------------
# Volume-based SL/PT
# ---------------------------------------------------------------------------


def _bin_index_for_price(profile: VolumeProfile, price: float) -> int:
    if profile.bin_size <= 0 or not profile.bins:
        return 0
    idx = int((price - profile.low) / profile.bin_size)
    return min(max(idx, 0), len(profile.bins) - 1)


def volume_based_stop(
    profile: VolumeProfile, entry_price: float, direction: str, *, buffer_frac_of_bin: float = 0.1
) -> float:
    """Place a Stop-loss just past the nearest *low-volume* bin behind the
    entry (against the trade direction) -- Dale, p.115: "significant
    volume zones are strong support/resistances... place your SL behind
    such support/resistance," in a low-volume area. Falls back to just
    beyond the profile's own extreme if every bin behind the entry is
    at/above the profile's average bin volume (no gap found).
    """
    if not profile.bins:
        return entry_price
    avg_volume = profile.total_volume / len(profile.bins)
    buffer = buffer_frac_of_bin * profile.bin_size
    step = -1 if direction == "long" else 1

    idx = _bin_index_for_price(profile, entry_price)
    while 0 <= idx < len(profile.bins):
        if profile.bins[idx].volume < avg_volume:
            edge = profile.bins[idx].low if direction == "long" else profile.bins[idx].high
            return edge - buffer if direction == "long" else edge + buffer
        idx += step

    return profile.low - buffer if direction == "long" else profile.high + buffer


def volume_based_target(
    profile: VolumeProfile, entry_price: float, direction: str, *, buffer_frac_of_bin: float = 0.1
) -> float:
    """Place a Profit Target a bin or two before the first significant
    volume area standing in the trade's way -- Dale, p.113: "place your
    Profit Target in front of such support/resistance, because there is a
    risk that the price will turn... and your Profit Target won't get
    reached." Falls back to the profile's own extreme (in the trade's
    direction) if no heavier-than-average bin is found ahead of the entry.
    """
    if not profile.bins:
        return entry_price
    avg_volume = profile.total_volume / len(profile.bins)
    buffer = buffer_frac_of_bin * profile.bin_size
    step = 1 if direction == "long" else -1

    idx = _bin_index_for_price(profile, entry_price) + step
    while 0 <= idx < len(profile.bins):
        if profile.bins[idx].volume >= avg_volume:
            edge = profile.bins[idx].low if direction == "long" else profile.bins[idx].high
            return edge - buffer if direction == "long" else edge + buffer
        idx += step

    return profile.high - buffer if direction == "long" else profile.low + buffer


def catastrophic_stop(entry_price: float, normal_stop_price: float, *, multiplier: float = 1.5) -> float:
    """Dale's "Alternative SL approach" hard backstop (p.118-119): a stop
    at `multiplier` (150% by default) times the normal SL's distance from
    entry, used when the *management* rule is "don't exit on a touch, only
    on a candle close beyond the normal SL" (see `backtest.exit_rules` for
    that stateful rule) -- this function only computes the backstop
    *price*.
    """
    distance = abs(entry_price - normal_stop_price) * multiplier
    return entry_price - distance if normal_stop_price < entry_price else entry_price + distance


# ---------------------------------------------------------------------------
# Risk/Reward Ratio and position sizing
# ---------------------------------------------------------------------------


def risk_reward_ratio(entry_price: float, stop_price: float, target_price: float) -> float:
    """Reward/risk expressed as a ratio (e.g. 2.0 means a 1:2 RRR)."""
    risk = abs(entry_price - stop_price)
    reward = abs(target_price - entry_price)
    return reward / risk if risk else float("inf")


def position_size(account_balance: float, risk_pct: float, entry_price: float, stop_price: float) -> float:
    """Position size (in the same units as your price data -- shares,
    lots, contracts) such that hitting the stop loses exactly `risk_pct`
    of `account_balance`.
    """
    stop_distance = abs(entry_price - stop_price)
    if stop_distance == 0:
        return 0.0
    return (account_balance * risk_pct) / stop_distance


def risk_pct_from_drawdown_tolerance(
    max_consecutive_losses: int, max_drawdown_tolerance_pct: float, *, safety_factor: float = 1.2
) -> float:
    """Dale's own worked "how much to risk per trade" example (p.124): take
    your backtest's worst losing streak, pad it by `safety_factor` (Dale
    uses 1.2 -- a 20% margin of safety on top of the worst historical
    streak), and divide the account drawdown you can psychologically
    tolerate by that padded streak length.
    """
    padded_losses = max_consecutive_losses * safety_factor
    return max_drawdown_tolerance_pct / padded_losses if padded_losses else 0.0
