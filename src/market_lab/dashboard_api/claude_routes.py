"""FastAPI routes over the Claude Code bridge.

Answers stream as Server-Sent Events rather than arriving in one response: a
turn takes ~2s when Claude just answers and minutes when it decides to run a
backtest, and a chat panel that shows nothing for two minutes is
indistinguishable from a broken one. The `tool` events are forwarded for the
same reason -- they are what the panel shows during the long pause.

The chart context is assembled here rather than in the browser so the prompt
shape stays server-side, next to the code that knows what a card is.
"""

from __future__ import annotations

from dataclasses import dataclass

import json
from collections.abc import Iterator
from typing import Optional

import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .claude_bridge import ClaudeUnavailableError, bridge, cli_available

logger = logging.getLogger(__name__)

from .research_db import CONTEXT_NOTE_LIMIT, ResearchDB, format_for_context

router = APIRouter(prefix="/api/claude")

# One instance: SQLite handles concurrent readers and the routes are
# short-lived, so a connection pool would be ceremony.
research_db = ResearchDB()


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    # "chart" answers about the one chart on screen. "research" is the
    # Analysis page: the whole timeframe ladder, the measured setup edges from
    # the probability sweep, and recent news -- the questions you'd ask before
    # opening a position rather than about the candles in front of you.
    # "brief" gathers the same context as research but returns the standing
    # structured read instead of a conversational answer.
    mode: str = "chart"
    # Omitted on the first question; the browser echoes back whatever the
    # `session` event gave it, which is what keeps the conversation going.
    session_id: Optional[str] = None
    # The chart the question is about. All optional -- the Analysis page can
    # ask about a ticker with no card behind it.
    symbol: Optional[str] = None
    ktype: Optional[str] = None
    lookback_days: Optional[int] = None
    indicators: Optional[list[str]] = None
    # "swing_chat" only: the plan the conversation is about. Without one the
    # latest plan for `symbol` is used.
    plan_id: Optional[int] = None


# The digest costs ~10s, nearly all of it in `build_sr_map` (it resamples the
# frame into tiers and runs the detector on each). That is per *chart*, not
# per question -- the chart does not change while someone asks three questions
# about it -- so it is cached briefly. Short enough that a refreshed chart
# doesn't answer from stale levels.
_DIGEST_TTL_SECONDS = 180.0
_digest_cache: dict[tuple, tuple[float, list[str]]] = {}


def _measured(symbol: str, ktype: str, lookback_days: int) -> list[str]:
    """What the chart actually measures, computed here rather than by Claude.

    Claude runs `--restricted` and has no shell, so it cannot run the analysis
    scripts. Computing the numbers here is the better split regardless: it is
    the same `core/` code that drew the chart, so the answer cannot disagree
    with what the user is looking at.

    Every block is individually guarded -- a detector that fails costs its own
    line, never the whole answer.
    """
    import time

    key = (symbol, ktype, lookback_days)
    hit = _digest_cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < _DIGEST_TTL_SECONDS:
        return hit[1]
    from market_lab.core.indicators import atr as compute_atr
    from market_lab.core.indicators import ema, rsi
    from market_lab.core.sr_map import build_sr_map, frames_from_single
    from market_lab.core.structure import analyze_structure, current_bias

    from .chart_service import _fetch_ohlcv_with_timeout

    df = _fetch_ohlcv_with_timeout(symbol, ktype, lookback_days)
    if df is None or df.empty:
        return ["(no bars available for this symbol/timeframe)"]
    df.columns = [str(c).lower() for c in df.columns]

    last = float(df["close"].iloc[-1])
    out = [
        f"bars: {len(df)} from {df.index[0]:%Y-%m-%d} to {df.index[-1]:%Y-%m-%d}",
        f"last close: {last:.4f}",
    ]

    try:
        # `rsi`/`ema` take a Series; only `atr` takes the frame.
        r = rsi(df["close"]).iloc[-1]
        a = compute_atr(df).iloc[-1]
        out.append(f"RSI(14): {r:.1f}   ATR(14): {a:.4f} ({a / last * 100:.2f}% of price)")
        e10, e30 = ema(df["close"], 10).iloc[-1], ema(df["close"], 30).iloc[-1]
        stack = "10>30 (up)" if e10 > e30 else "10<30 (down)"
        out.append(f"EMA10 {e10:.4f} / EMA30 {e30:.4f} -- {stack}")
    except Exception:
        logger.exception("claude digest: indicators failed for %s", symbol)

    # Hoisted out of the try below so the wave block can reuse it -- the
    # swings are the expensive half of a wave count, and recomputing them
    # would double that cost for nothing.
    swings = []
    try:
        swings, events = analyze_structure(df, lookback=3)
        bias = current_bias(events) or "unclear"
        recent = " ".join(f"{e.label}({e.direction})" for e in events[-4:])
        out.append(f"structure bias: {bias}; last events: {recent or 'none'}")
    except Exception:
        logger.exception("claude digest: structure failed for %s", symbol)

    try:
        if swings:
            out.extend(_wave_lines(df, swings))
    except Exception:
        logger.exception("claude digest: wave count failed for %s", symbol)

    try:
        if swings:
            out.extend(_combo_lines(df, swings))
    except Exception:
        logger.exception("claude digest: sfp/liquidity combos failed for %s", symbol)

    try:
        if swings:
            out.extend(_divergence_lines(df, swings))
    except Exception:
        logger.exception("claude digest: divergences failed for %s", symbol)

    try:
        levels = build_sr_map(frames_from_single(df))
        if levels:
            out.append("S/R map (BigBeluga lesson 14), nearest first:")
            for lv in sorted(levels, key=lambda x: abs(x.price - last))[:6]:
                away = (lv.price - last) / last * 100
                flag = " FLIPPED" if lv.flipped else ""
                out.append(
                    f"  {lv.price:.4f} [{lv.low:.4f}-{lv.high:.4f}] {lv.role}"
                    f" tf={lv.timeframe} tests={lv.test_count} score={lv.score:.2f}"
                    f" {away:+.1f}% away{flag}"
                )
    except Exception:
        logger.exception("claude digest: sr_map failed for %s", symbol)

    try:
        out.extend(_profile_lines(df, last))
    except Exception:
        logger.exception("claude digest: volume profile failed for %s", symbol)

    try:
        out.extend(_vwap_band_profile_lines(df, last))
    except Exception:
        logger.exception("claude digest: vwap band profile failed for %s", symbol)

    try:
        if swings:
            out.extend(_key_level_lines(df, swings))
    except Exception:
        logger.exception("claude digest: key levels failed for %s", symbol)

    try:
        if swings:
            out.extend(_wave_entry_lines(df, swings))
    except Exception:
        logger.exception("claude digest: wave entries failed for %s", symbol)

    try:
        out.extend(_opening_range_lines(df))
    except Exception:
        logger.exception("claude digest: opening range failed for %s", symbol)

    try:
        if swings:
            out.extend(_channel_lines(df, swings))
    except Exception:
        logger.exception("claude digest: channel failed for %s", symbol)

    try:
        out.extend(_nwo_lines(df))
    except Exception:
        logger.exception("claude digest: nwo failed for %s", symbol)

    try:
        if swings:
            out.extend(_liquidity_pool_lines(df, swings))
    except Exception:
        logger.exception("claude digest: liquidity pools failed for %s", symbol)

    try:
        # On the chart's own timeframe: Lesson 10 judges a level with closes
        # from the timeframe it was drawn on.
        out.extend(_smc_read_lines(df, label=f", {ktype}"))
    except Exception:
        logger.exception("claude digest: SMC course read failed for %s", symbol)

    try:
        out.extend(_quote_and_estimates_lines(symbol))
    except Exception:
        logger.exception("claude digest: quote/estimates failed for %s", symbol)

    _digest_cache[key] = (time.monotonic(), out)
    if len(_digest_cache) > 32:
        oldest = min(_digest_cache, key=lambda k: _digest_cache[k][0])
        del _digest_cache[oldest]
    return out



def _profile_lines(df, last: float, *, label: str = "") -> list[str]:
    """Volume profile for one frame: POC, value area, shape, and where price
    sits in it.

    The shape is the part worth having. A D-shaped profile says the market
    agreed on value and the edges are fade candidates; a thin or skewed one
    says it did not, and the same edge means something different. Quoting POC
    without it invites reading every value-area edge as a fade.
    """
    from market_lab.core.volume_profile import classify_relative_to_profile, compute_volume_profile
    from market_lab.scanning.profile_shapes import classify_profile_shape

    profile = compute_volume_profile(df)
    if profile is None:
        return [f"volume profile{label}: not computable (no range or no volume)"]

    where = classify_relative_to_profile(last, profile)
    out = [
        f"volume profile{label}: POC {profile.poc_price:.4f}"
        # `va_volume_pct` is already scaled to percent by compute_volume_profile
        # (it multiplies by 100), so `:.0%` would multiply again -- 7379%.
        f"  VA {profile.val:.4f}-{profile.vah:.4f} ({profile.va_volume_pct:.0f}% of volume)"
        f"  price is {where}"
    ]
    try:
        shape = classify_profile_shape(profile)
        out.append(
            f"  shape {shape.shape} (POC sits {shape.poc_position:.0%} up the range,"
            f" VA spans {shape.value_area_width_frac:.0%} of it,"
            f" {shape.upper_volume_frac:.0%} of volume above POC)"
        )
    except Exception:
        logger.exception("volume profile: shape classification failed")
    return out


def _vwap_band_profile_lines(df, last: float, *, label: str = "") -> list[str]:
    """BigBeluga's VWAP band profile for one frame.

    Reports the anchor it chose, because "session" is misleading here -- the
    script's auto table picks seven months on daily bars, so the bands are a
    multi-month mean, not a day's. Also reports the share of volume that fell
    *outside* the bands: the profile only bins what closed inside, and a low
    share means most of the period's trade happened where this profile says
    nothing.

    The newest period is flagged as still filling. Its POC moves as bars
    arrive, so it is not a level to act on, and saying so is the difference
    between a reference level and a guess.
    """
    from market_lab.core.vwap_band_profile import compute_vwap_band_profile

    result = compute_vwap_band_profile(df)
    if not result.periods:
        return [f"vwap band profile{label}: not computable (too few bars)"]

    period = result.periods[-1]
    state = "still filling -- its POC will move" if not period.complete else "complete"
    out = [
        f"vwap band profile{label}: anchor {result.anchor_timeframe}"
        f" ({period.bars} bars, {state})"
    ]
    if not period.bins:
        out.append("  no profile for this period (band span too narrow to bin)")
        return out

    inside = period.binned_volume / period.period_volume if period.period_volume else 0.0
    out.append(
        f"  VWAP {period.vwap:.4f}  band {period.lower:.4f}-{period.upper:.4f}"
        f"  ({period.bin_count} bins, {inside:.0%} of volume closed inside it)"
    )
    if period.poc_price is not None:
        drift = (last - period.poc_price) / period.poc_price * 100 if period.poc_price else 0.0
        out.append(f"  POC {period.poc_price:.4f}, price is {drift:+.1f}% from it")

    heaviest = max(period.bins, key=lambda b: b.volume)
    out.append(
        f"  heaviest bin {heaviest.low:.4f}-{heaviest.high:.4f}"
        f" closed +{heaviest.bull_count} / -{heaviest.bear_count} candles"
    )

    if result.signals:
        recent = result.signals[-1]
        age = len(df.index) - 1 - df.index.get_loc(recent.date)
        out.append(
            f"  last failed probe of the {recent.side} band: {recent.direction}"
            f" at {recent.price:.4f}, {age} bars ago"
        )
    else:
        out.append("  no failed-probe signals in this window")
    return out


def _wave_lines(df, swings, *, label: str = "") -> list[str]:
    """The best Elliott count over one frame, with the evidence behind it.

    Carries *why* rather than only the verdict. A wave count is the most
    seductive thing in the digest -- a label like "truncated" reads as a
    fact -- so the pivots, the fit score, the shortfall and the sub-count
    all travel with it, and Claude can qualify the read instead of
    repeating a word.

    Says so explicitly when nothing counted, rather than returning nothing:
    an absent block would leave the answer unable to tell "no valid count"
    from "waves weren't looked at".
    """
    from market_lab.core.waves import find_wave_counts

    found = find_wave_counts(swings, bars=df)
    if not found:
        return [f"Elliott count{label}: no valid five-wave count over these swings"]

    c = found[0]
    out = [f"Elliott count{label}: {c.direction} {c.kind}, fit {c.score:.2f}"]
    out.append(
        "  " + " -> ".join(f"{p.label} {p.price:.4f}" for p in c.points)
        + f"  ({c.points[0].date:%Y-%m-%d} to {c.points[-1].date:%Y-%m-%d})"
    )

    notes = []
    if c.extended_wave:
        notes.append(f"wave {c.extended_wave} extended")
    r = c.ratios
    notes.append(f"w3 = {r['w3_projection']:.2f}x w1, w5 = {r['w5_projection']:.2f}x w1")
    out.append("  " + "; ".join(notes))

    if c.kind == "truncated":
        out.append(
            f"  wave 5 fell short of wave 3's extreme by {r['w5_shortfall']:.0%} of wave 3;"
            " its own five sub-waves are confirmed complete (this is what makes it a"
            " truncation rather than an unfinished fifth)"
        )
        out.append(
            "  truncation evidence: "
            + ", ".join(f"{k} {v:.2f}" for k, v in sorted(c.evidence.items()))
        )
    return out


def _combo_lines(df, swings, *, label: str = "", limit: int = 4) -> list[str]:
    """Recent SFP-at-liquidity combos, and what the setup would take.

    Two numbers rather than one, because the gap between them *is* Lesson
    13's argument: how many sweeps landed on a resting pool, and how many of
    those survived the confirmation and trend rules the lesson insists on.
    Reporting only the first would let a wall of unconfirmed sweeps read as
    signal.
    """
    from market_lab.core import pd_array
    from market_lab.core.indicators import atr as compute_atr
    from market_lab.core.sfp_liquidity import find_sfp_liquidity_combos
    from market_lab.core.structure import analyze_structure
    from market_lab.strategies.setups.swing import sfp_liquidity_combo

    _, events = analyze_structure(df, lookback=3)
    zones = list(pd_array.find_order_blocks(df, events)) + list(
        pd_array.find_fair_value_gaps(df, max_gaps_per_side=len(df))
    )
    combos = find_sfp_liquidity_combos(df, swings, zones=zones)
    if not combos:
        return [f"SFP at liquidity{label} (BigBeluga lesson 13): none on this frame"]

    tradeable = sfp_liquidity_combo.detect(df, compute_atr(df))
    verb = "passes" if len(tradeable) == 1 else "pass"
    out = [
        f"SFP at liquidity{label} (BigBeluga lesson 13): {len(combos)} sweeps landed on a"
        f" resting pool; {len(tradeable)} {verb} the lesson's confirmation + higher-timeframe"
        " rules and are what the sfp_liquidity_combo setup would trade. Most recent:"
    ]
    for c in combos[-limit:]:
        out.append(
            f"  {c.date:%Y-%m-%d} {c.side} {c.level:.4f} -> {c.direction}"
            f"  wick to {c.wick_extreme:.4f}, pool x{c.pool_size},"
            f" closed {c.close_back_ratio:.0%} back inside,"
            f" {'confirmed' if c.confirmed else 'UNCONFIRMED'}, {c.conviction}"
            + (f" ({c.confluence_kind})" if c.confluence_kind else "")
        )
    return out


def _divergence_lines(df, swings=None, *, label: str = "", recent_bars: int = 30) -> list[str]:
    """Divergences across all six oscillators, reported by agreement.

    **Agreement is rarity, not edge, and the block must say so.** Measured
    across the watchlist, 38% of divergences appear on a single oscillator and
    only 9% on five or more, while every one of 63 tickers had one somewhere
    -- so bare presence is close to always true and worth nothing. But raising
    the agreement bar does not raise the hit rate either (48.8% at one
    oscillator against 50.6% at five, on a 72% smaller sample), so the header
    states that measurement rather than letting a narrator read confluence as
    confidence.

    Only recent pairs, and always with the confirmation lag: `find_swings`
    centres its window, so a divergence is knowable only some bars after its
    second pivot printed.
    """
    from market_lab.core.divergence import (
        OSCILLATORS,
        cluster_divergences,
        find_divergences,
        oscillator_series,
    )

    found = []
    for name in OSCILLATORS:
        series = oscillator_series(df, name)
        if series is None:
            continue
        found += find_divergences(df, series, name=name, swings=swings)

    clusters = [c for c in cluster_divergences(found) if c.bars_since <= recent_bars]
    if not clusters:
        return [
            f"divergence{label}: none across RSI/MACD/CVD/OBV/Stochastic/MFI in the"
            f" last {recent_bars} bars"
        ]

    out = [
        f"divergence{label} (six oscillators). Agreement says how UNUSUAL a"
        " divergence is, not whether it works: measured on this watchlist the"
        " hit rate goes 48.8% at one oscillator to 50.6% at five, on a sample"
        " 72% smaller -- inside noise. Read it as rarity, not edge:"
    ]
    for c in clusters[:4]:
        out.append(
            f"  {c.recent_date:%Y-%m-%d} {c.kind} {c.direction} -> {c.reading};"
            f" {c.agreement}/6 agree ({', '.join(c.oscillators)});"
            f" price {c.price_change_pct:+.1f}% between the pivots;"
            f" knowable {c.bars_since} bars ago"
        )
    if len(clusters) > 4:
        out.append(f"  ...and {len(clusters) - 4} more in the window")
    return out


def _channel_lines(df, swings=None, *, label: str = "") -> list[str]:
    """The channel or wedge on this frame, with the measured read of it.

    Returns `[]` when no pattern qualifies -- a chart with no clean channel is
    the ordinary case, and the lesson's own advice is that "the cleanest
    patterns are the ones you can spot in three seconds".

    **The lesson's bias is reported with its correction.** Walk-forward over
    63 tickers the wedge claim holds -- rising wedges broke down 65.9% of 179,
    falling broke up 74.1% of 112 -- but plain ascending and descending
    channels did it harder (69.5%, 83.8%) and a symmetrical triangle not at
    all (53%). The slope predicts the break, not the convergence the lesson
    credits, and a block quoting the bias alone would pass on the
    misattribution.
    """
    from market_lab.core.channels import find_channel, find_channel_break

    if df is None or df.empty:
        return []

    try:
        channel = find_channel(df, swings=swings)
    except Exception:
        logger.exception("channel failed")
        return []
    if channel is None:
        return [f"channel/wedge{label} (lesson 18): none -- no pattern with three clean touches a side"]

    # The detector's `kind` is a bare adjective, and this block is headed
    # "channel/wedge" -- so "symmetrical" read as "symmetrical channel", which
    # is the wrong figure. It converges without travelling, which makes it a
    # triangle; `channels.py` says so in its own comment. Naming the shape
    # here is cheaper than asking every reader to infer it.
    shape = {
        "symmetrical": "symmetrical triangle",
        "ascending": "ascending channel",
        "descending": "descending channel",
        "horizontal": "horizontal channel",
    }.get(channel.kind, channel.kind.replace("_", " "))

    out = [
        f"channel/wedge{label} (lesson 18): {shape},"
        f" {channel.touches} touches, height {channel.height_atr:.1f} ATR,"
        f" convergence {channel.convergence:+.0%}; drawable from {channel.knowable_at}"
    ]
    if channel.bias:
        out.append(
            f"  the lesson calls this {channel.bias} -- MEASURED: it breaks that way"
            " 66-74% of the time, but plain ascending/descending channels do it"
            " harder (70%/84%) and symmetrical triangles not at all. The SLOPE"
            " predicts the break, not the wedge's convergence."
        )
    else:
        out.append(
            "  the lesson gives channels no bias, but measured they have the"
            " stronger one: ascending broke down 69.5%, descending broke up 83.8%."
        )

    try:
        brk = find_channel_break(df, channel)
    except Exception:
        brk = None
    if brk is not None:
        out.append(
            f"  broke {brk.direction} on {brk.date} at {brk.price:.4f};"
            f" measured-move target {brk.target:.4f}"
            f" ({'reached' if brk.target_hit else 'not reached'} --"
            " only 40.5% of breaks reach a full channel height, so it is not"
            " the typical outcome the lesson implies)"
            + ("; closed back inside within 10 bars" if brk.failed else "")
        )
    else:
        out.append("  unbroken so far -- the lesson's rule is to trade the break, not the pattern")
    return out


def _nwo_lines(df, *, label: str = "", recent_bars: int = 40) -> list[str]:
    """The Neural Weight Oscillator's reading, with what it is qualified by.

    Reported with the adaptive layer **off**, because with it on the
    oscillator's value on a date depends on how much history was loaded --
    measured, the same dates from a shorter frame differ by a median of 3.4
    points. A number that moves when you change the lookback cannot be quoted.

    **The block states the ablation, because the indicator's own description
    invites the opposite reading.** Measured across 63 tickers on daily bars,
    every configuration is a coin flip (44.5%-50.0%, all at or below zero
    expectancy), and the shipped one -- all three conditions -- does *worse*
    than the bare crossover. The oscillator is also two-thirds trend at its
    default weights, so it is not the reversal tool its name suggests.
    """
    from market_lab.core.neural_weight_oscillator import compute_nwo

    if df is None or df.empty:
        return []

    try:
        result = compute_nwo(df, use_training=False)
    except Exception:
        logger.exception("nwo failed")
        return []
    if result is None:
        return [f"neural weight oscillator{label}: not computable on this frame"]

    osc = result.oscillator.dropna()
    if osc.empty:
        return []

    last = float(osc.iloc[-1])
    where = (
        "overbought extreme" if last >= 80 else
        "overbought" if last >= 70 else
        "oversold extreme" if last <= 20 else
        "oversold" if last <= 30 else
        "mid-range"
    )
    w = result.weights
    recent = result.bull_signal.tail(recent_bars).sum() + result.bear_signal.tail(recent_bars).sum()

    out = [
        f"neural weight oscillator{label} (Zeiierman, ported): {last:.1f} -- {where}."
        f" Weighted trend {w.trend:.0%} / mean-reversion {w.mean_reversion:.0%} /"
        f" momentum {w.momentum:.0%}, so this is mostly a TREND oscillator despite"
        " the name; its reversal character is only the 30/70 gate on the dots.",
        f"  MEASURED AS NO EDGE: across 63 tickers every configuration is a coin flip"
        f" (44.5%-50.0% win, expectancy at or below zero), and the shipped three-condition"
        f" signal does worse than the bare crossover. Do not present a dot as an edge.",
        f"  {int(recent)} signal dots in the last {recent_bars} bars"
        f"; signal line {float(result.signal_line.iloc[-1]):.1f},"
        f" histogram {float(result.histogram.iloc[-1]):+.2f}",
    ]
    if w.consistency_error > 1.0:
        out.append(
            f"  note: the BWM inputs are internally inconsistent (error"
            f" {w.consistency_error:.2f}); the weights above are a best fit to"
            " contradictory ratios"
        )
    return out


def _opening_range_lines(df, *, label: str = "", sessions: int = 3) -> list[str]:
    """The last few sessions' opening ranges and what broke them (lesson 17).

    Returns `[]` on a daily frame rather than a "not applicable" line: the
    opening range is an intraday object, and announcing its absence on every
    daily chart would be noise on most questions this digest serves.

    **The momentum claim is stated as refuted, because the naive version of
    it is persuasive and wrong.** "A slow, drifting break is often a fake-out"
    looks true if failure means closing back inside the range -- 87% against
    62% -- but that is nearly arithmetic: a bar that closed just past the edge
    is nearer the range. Measured as a fixed adverse move from the entry the
    gradient disappears (56-57% across every band, and the strongest breaks
    worst at 65%). A block quoting the first number alone would hand the model
    an edge that does not exist.
    """
    from market_lab.core.indicators import atr as compute_atr
    from market_lab.core.opening_range import find_opening_range_breaks, find_opening_ranges

    if df is None or df.empty:
        return []

    atr_series = compute_atr(df)
    ranges = find_opening_ranges(df, atr=atr_series)
    if not ranges:
        return []

    breaks = {b.date: b for b in find_opening_range_breaks(df, atr=atr_series)}
    out = [
        f"opening range{label} (lesson 17). The 'decisive vs drifting' grading is"
        " reported but was MEASURED AS WORTHLESS: drifting breaks look far worse"
        " (87% vs 62%) only because 'failed' means closing back inside the range,"
        " and a bar that closed just past the edge is nearer it. Judged by a fixed"
        " adverse move from the entry, every momentum band sits at 56-57% and the"
        " strongest breaks are worst. Do not treat a decisive break as an edge:"
    ]
    for opening in ranges[-sessions:]:
        width = f"{opening.width_atr:.2f} ATR wide" if opening.width_atr else "width unknown"
        line = f"  {opening.date}: {opening.low:.4f}-{opening.high:.4f} ({width})"
        brk = breaks.get(opening.date)
        if brk is None:
            line += "; never broke"
        else:
            # `momentum_atr` is None inside the frame's ATR warm-up, where the
            # break is real but cannot be graded. Saying so beats printing a
            # number that was never measured.
            grading = (
                f"{'decisive' if brk.decisive else 'drifting'},"
                f" {brk.momentum_atr:.2f} ATR past the edge"
                if brk.momentum_atr is not None
                else "momentum not gradeable this early in the frame"
            )
            line += f"; broke {brk.direction} at {brk.level:.4f} ({grading})"
            line += "; FAILED back inside" if brk.failed else ""
            if brk.excursion_atr is not None:
                line += f"; ran {brk.excursion_atr:.1f} ATR beyond"
            # The lesson names stops inside the range as one of four mistakes.
            line += f"; stop beyond {brk.stop:.4f}"
        out.append(line)
    return out


def _wave_entry_lines(df, swings=None, *, label: str = "", limit: int = 4) -> list[str]:
    """Live wave entry zones, each with the rule that invalidates it.

    Reports only entries still in play. An invalidated zone is a level the
    rules already discarded, and listing them is how a narrator ends up
    relabelling a count -- which Lesson 13 names as a thing it refuses to
    support.

    **Reached and confirmed are never merged.** The lesson's own sentence is
    "the zone says where, structure says when", and on this watchlist the
    difference is the whole edge: the zone as a resting order wins 49.6% over
    7,821 trades, the zone plus a lower-degree change of character wins 63.0%
    over 308. A block that said only "price is in the zone" would be reporting
    the coin flip.
    """
    from market_lab.core.wave_entries import find_wave_entries, live_entries

    if df is None or df.empty:
        return []

    try:
        entries = live_entries(find_wave_entries(df, swings))
    except Exception:
        logger.exception("wave entries failed")
        return []

    if not entries:
        return [
            f"wave entries{label} (lesson 13): none live -- no wave-2, wave-4 or"
            " correction-C zone is currently unbroken"
        ]

    names = {"wave_two": "wave 2", "wave_four": "wave 4", "correction_c": "correction C"}
    out = [
        f"wave entries{label} (lesson 13). A zone is not a trade: reaching it wins"
        " 49.6% on this watchlist, reaching it AND getting a lower-degree change of"
        " character wins 63.0%. Only 'confirmed' is the setup. The invalidation is"
        " as the rules give it -- a far one means a smaller position, not a nearer stop:"
    ]
    for entry in sorted(entries, key=lambda e: e.knowable_at, reverse=True)[:limit]:
        line = (
            f"  {names.get(entry.kind, entry.kind)} {entry.direction}:"
            f" zone {entry.zone_low:.4f}-{entry.zone_high:.4f},"
            f" invalidated beyond {entry.invalidation:.4f} ({entry.detail.get('rule', 'the count')}),"
            f" target {entry.target:.4f} ({entry.target_basis}); {entry.status}"
        )
        if entry.depth is not None:
            line += f"; retraced {entry.depth:.0%}"
        out.append(line)
        if entry.kind == "wave_four":
            # The lesson's own sizing warning, and it is easy to lose.
            out.append("    note: the target is wave 5, usually smaller than wave 3")
    return out


def _quote_and_estimates_lines(symbol: str, *, label: str = "") -> list[str]:
    """Where price sits in its own year, and what analysts say about it.

    **Two different kinds of thing, and the block keeps them apart.** The
    quote and the 52-week position are measurements. A price target is an
    opinion with a person behind it, and a consensus of them is a poll, not a
    probability -- which is why they are labelled rather than dropped: knowing
    the Street is 2x above the price is context worth having and is not
    evidence about the next bar.

    Fundamentals here come from one vendor and vendors disagree. Checked
    against a second source on ZIP.AX on the same day: current ratio 3.80 here
    against 1.21 there, beta 3.31 against 2.62. So the source is named and the
    figures are not presented as facts about the company.
    """
    try:
        import yfinance as yf
    except Exception:
        return []

    try:
        info = yf.Ticker(symbol).info or {}
    except Exception:
        logger.warning("quote/estimates unavailable for %s", symbol)
        return []
    if not info.get("regularMarketPrice") and not info.get("currentPrice"):
        return []

    def num(key):
        value = info.get(key)
        return value if isinstance(value, (int, float)) else None

    price = num("currentPrice") or num("regularMarketPrice")
    low52, high52 = num("fiftyTwoWeekLow"), num("fiftyTwoWeekHigh")
    out = [f"quote and estimates{label} (source: Yahoo Finance; fundamentals differ"
           f" between vendors, so treat them as that vendor's figures):"]

    day = ""
    if num("dayLow") and num("dayHigh"):
        day = f", day range {num('dayLow'):.4g}-{num('dayHigh'):.4g}"
    change = f", {num('regularMarketChangePercent'):+.2f}% today" if num("regularMarketChangePercent") is not None else ""
    out.append(f"  last {price:.4g}{day}{change}")

    if low52 and high52 and high52 > low52:
        # Position in the year's range is a measurement, unlike everything
        # below it -- it is arithmetic on prices that happened.
        pct = (price - low52) / (high52 - low52)
        out.append(f"  52-week {low52:.4g}-{high52:.4g}; price sits {pct:.0%} up that range"
                   f" ({(price / high52 - 1):+.0%} from the high, {(price / low52 - 1):+.0%} from the low)")

    valuation = [f"{name} {num(key):.4g}" for name, key in
                 (("PE", "trailingPE"), ("fwd PE", "forwardPE"), ("EPS", "trailingEps"),
                  ("fwd EPS", "forwardEps"), ("beta", "beta")) if num(key) is not None]
    if valuation:
        out.append("  " + ", ".join(valuation))

    n = num("numberOfAnalystOpinions")
    mean = num("targetMeanPrice")
    if n and mean:
        span = (f" (low {num('targetLowPrice'):.4g}, high {num('targetHighPrice'):.4g})"
                if num("targetLowPrice") and num("targetHighPrice") else "")
        out.append(
            f"  analyst targets: mean {mean:.4g}{span} across {int(n)} analysts,"
            f" {(mean / price - 1):+.0%} from here. **A poll of opinions, not a"
            " measurement** -- no hit rate attaches to it and it says nothing"
            " about the next bar."
        )

    out.append(f"  verify: https://finance.yahoo.com/quote/{symbol}")
    return out


def _liquidity_pool_lines(df, swings=None, *, label: str = "", limit: int = 3) -> list[str]:
    """Unswept liquidity, nearest first, on both sides of price.

    **Both sides, because they mean different things.** The pool above is the
    draw -- where price is being pulled. The pool below is what a pullback
    would collect before continuing, which is the shape BigBeluga calls "the
    first pool price has to collect". A block that reported only one side
    would describe half the map.

    Liquidity already reached `_key_level_lines` as a contributing *family*
    inside a stack, which named neither the pool nor its depth nor whether it
    was still resting -- enough for a narrator to invent a draw from and not
    enough to report one. This block exists so the pools can be named.

    `pool_size` is the part worth having: stops stack at an obvious double
    top, so four near-equal swings at a level is a heavier pool than a lone
    one, and the detector already collapses them for exactly that reason.

    Swept levels are omitted rather than listed. A pool closed through is
    spent, and a pool swept by a wick was defended -- both are history, and
    the question this block answers is what is still resting.
    """
    from market_lab.core.indicators import atr as compute_atr
    from market_lab.core.liquidity import find_liquidity_levels
    from market_lab.core.structure import find_swings

    if df is None or df.empty:
        return []

    try:
        swings = swings if swings is not None else find_swings(df, lookback=3)
        levels = find_liquidity_levels(df, swings)
        atr_now = float(compute_atr(df).iloc[-1])
        price = float(df["close"].iloc[-1])
    except Exception:
        logger.exception("liquidity pools failed")
        return []

    resting = [lv for lv in levels if not lv.swept]
    if not resting or not atr_now:
        return [
            f"liquidity pools{label}: none resting -- every detected pool has"
            " already been swept, so there is no identified draw on this frame"
        ]

    above = sorted((lv for lv in resting if lv.price > price), key=lambda lv: lv.price)
    below = sorted((lv for lv in resting if lv.price < price), key=lambda lv: -lv.price)

    out = [
        f"liquidity pools{label}: unswept only, nearest first. A pool is a"
        " location, not a forecast -- how often price reaches one has not been"
        " measured here. `stacked` counts near-equal swings resting together:"
        " more stacked is a heavier pool."
    ]
    for name, group in (("above (the draw)", above), ("below (a pullback would collect)", below)):
        if not group:
            out.append(f"  {name}: none resting")
            continue
        for lv in group[:limit]:
            distance = abs(lv.price - price) / atr_now
            out.append(
                f"  {name}: {lv.price:.4f}, {distance:.1f} ATR away,"
                f" stacked {lv.pool_size}, resting since {lv.start_date:%Y-%m-%d}"
            )
    return out


def _key_level_lines(df, swings=None, *, label: str = "", limit: int = 5) -> list[str]:
    """Volume nodes and the prices several families of level agree on.

    Lessons 15 and 16 in one block because they are one reading: the node
    ladder is the terrain, and a stack is where several independent kinds of
    evidence land on the same part of it.

    **Three families is the floor, and the block says why when it reports
    one.** Measured across 62 watchlist tickers, two-family clusters cover
    44% of a chart's price range against 19% for three -- so "two things
    agree here" is the ordinary state of a chart and only three is a claim.
    Reporting the count without that would let a narrator sell the ordinary
    state as confluence, which is the correction divergence needed after the
    fact.
    """
    from market_lab.core import key_levels as kl
    from market_lab.core.indicators import atr as compute_atr
    from market_lab.core.liquidity import find_liquidity_levels
    from market_lab.core.pd_array import (
        compute_dealing_range,
        find_fair_value_gaps,
        find_order_blocks,
    )
    from market_lab.core.sr_map import build_sr_map, frames_from_single
    from market_lab.core.structure import analyze_structure, find_swings
    from market_lab.core.volume_nodes import NODE_BINS, compute_period_pocs, find_volume_nodes, traverse
    from market_lab.core.volume_profile import compute_volume_profile

    if df is None or df.empty:
        return []

    if swings is None:
        swings = find_swings(df, lookback=3)
    _, events = analyze_structure(df, lookback=3)
    as_of = df.index[-1]
    last = float(df["close"].iloc[-1])

    profile = compute_volume_profile(df, num_bins=NODE_BINS)
    nodes = find_volume_nodes(profile) if profile is not None else []

    out: list[str] = []
    if nodes:
        ladder = ", ".join(
            f"{n.kind.upper()} {n.low:.4f}-{n.high:.4f}" + (" (POC)" if n.is_poc else "")
            for n in nodes
        )
        out.append(f"volume nodes{label} (lesson 15): {ladder}")
        # Where price is standing is the lesson's most actionable state: in an
        # LVN it "moves THROUGH quickly", on an HVN it stalls.
        here = next((n for n in nodes if n.low <= last <= n.high), None)
        if here is not None:
            out.append(
                f"  price {last:.4f} is inside that {here.kind.upper()}"
                + (" -- thin, so expect it to travel rather than linger"
                   if here.kind == "lvn"
                   else " -- heavy, so expect it to stall here")
            )
        for direction in ("up", "down"):
            lvn, hvn = traverse(nodes, last, direction=direction)
            if lvn is not None and hvn is not None:
                out.append(
                    f"  travelling {direction}: thin through {lvn.low:.4f}-{lvn.high:.4f},"
                    f" next shelf {hvn.low:.4f}-{hvn.high:.4f}"
                )
    else:
        out.append(f"volume nodes{label}: none -- volume is spread too evenly to name a shelf")

    atr_now = float(compute_atr(df).iloc[-1])
    if atr_now != atr_now or atr_now <= 0:
        return out

    levels = []
    levels += kl.from_prior_period(df)
    levels += kl.from_period_pocs(compute_period_pocs(df, num_bins=NODE_BINS))
    levels += kl.from_volume_nodes(nodes, known_from=as_of)
    levels += kl.from_profile(profile, known_from=as_of)
    frames = frames_from_single(df)
    if frames:
        levels += kl.from_sr_levels(build_sr_map(frames))
    levels += kl.from_liquidity(find_liquidity_levels(df, swings), index=df.index)
    levels += kl.from_zones(
        list(find_order_blocks(df, events))
        + list(find_fair_value_gaps(df, max_gaps_per_side=len(df))),
        as_of=as_of,
    )
    levels += kl.from_dealing_range(compute_dealing_range(swings), known_from=as_of)

    clusters = kl.build_key_levels(levels, atr=atr_now, as_of=as_of, index=df.index)
    if not clusters:
        out.append(
            f"key level stacks{label} (lesson 16): none -- no price has three"
            " independent families of level agreeing on it"
        )
        return out

    out.append(
        f"key level stacks{label} (lesson 16). Counts are agreeing FAMILIES, not"
        " levels, and three is the floor because two-family agreement covers 44%"
        " of a chart's price range against 19% for three -- two is the ordinary"
        " state of a chart, not confluence. Decision points, not triggers:"
    )
    for c in kl.top_key_levels(clusters, last, max_levels=limit):
        away = (c.price - last) / last * 100
        out.append(
            f"  {c.price:.4f} [{c.low:.4f}-{c.high:.4f}] {c.independence} families"
            f" ({', '.join(c.sources)}); strength {c.strength:.2f};"
            f" {away:+.1f}% away"
            + (f"; coarsest {c.coarsest_period}" if c.coarsest_period else "")
        )
    return out


def _stop_hunt_lines(df, swings=None, *, label: str = "") -> list[str]:
    """The stop-hunt reversal chain (BigBeluga's CRM read), or nothing.

    Returns `[]` rather than a "none found" line: unlike the break-and-retest
    block this is *additional*, and a chart with no stop hunt is the ordinary
    case. The caller says "neither" once, rather than this saying "not me" on
    every ticker.
    """
    from market_lab.core.stop_hunt import find_stop_hunt_reversal

    hunt = find_stop_hunt_reversal(df, swings=swings)
    if hunt is None:
        return []

    reclaimed = (
        "fully reclaimed and beyond" if hunt.reclaimed >= 1.0
        else f"{hunt.reclaimed:.0%} of the decline reclaimed"
    )
    out = [
        f"Stop-hunt reversal{label}: {hunt.direction}, {reclaimed}",
        f"  regime: {hunt.regime_breaks} consecutive breaks,"
        f" {hunt.regime_start:%Y-%m-%d} .. {hunt.regime_end:%Y-%m-%d}",
        # The distinction the whole detector exists for: this break and the
        # next one looked identical when they printed.
        f"  FAKE break {hunt.trap_date:%Y-%m-%d} -- failed within"
        f" {hunt.trap_bars} bars and took out the lows, flushing to"
        f" {hunt.flush_price:.4f} on {hunt.flush_date:%Y-%m-%d}."
        " That is the stop hunt: a break one way to collect the liquidity"
        " the other.",
        f"  real break {hunt.real_date:%Y-%m-%d} at {hunt.real_price:.4f}"
        f" ({hunt.bars_since_real} bars ago), not failed since."
        " Reported as a ChoCH. An MSS detector now exists"
        " (`core.market_structure_shift`) and an MSS is a ChoCH that displaced,"
        " but it is NOT a stronger signal: measured over 287 breaks, plain"
        " ChoCHs followed through 71.3% (Wilson 0.638) against 63.1% (0.545)"
        " for those that displaced. Never present one as an upgrade.",
    ]

    if hunt.gap is not None:
        out.append(
            f"  unfilled gap {hunt.gap.bottom:.4f}-{hunt.gap.top:.4f} left by the"
            f" reclaim, {hunt.gap_atr:.1f} ATR below price"
        )
    if hunt.draw:
        pools = ", ".join(f"{p.price:.4f}" for p in hunt.draw[:4])
        out.append(
            f"  the draw: untouched liquidity at {pools};"
            f" the first is {hunt.draw_atr:.1f} ATR above"
        )
    if hunt.airborne:
        # The source is explicit that this is a position, not a direction:
        # "what is not the trade: buying here, mid-air, beneath resting
        # liquidity, above an unfilled gap."
        out.append(
            "  POSITION: mid-air -- price has run from the gap beneath it and"
            " has not reached the liquidity above. Bullish structure does not"
            " make this a good entry price."
        )
    if hunt.invalidation is not None:
        out.append(
            f"  invalidation: {hunt.invalidation:.4f}"
            f" ({hunt.invalidation_date:%Y-%m-%d}) -- a close beyond it says"
            " the break was another failure and the regime never ended"
        )
    return out


def _bars_between(df, start, end) -> int:
    """Bars from `start` to `end` -- the axis a trendline was drawn on."""
    positions = {stamp: i for i, stamp in enumerate(df.index)}
    a, b = positions.get(start), positions.get(end)
    return 0 if a is None or b is None else abs(b - a)


def _narrative_lines(df, swings=None, *, label: str = "", news_dates=None) -> list[str]:
    """The break-and-retest chain as prose-ready facts (BigBeluga's BSX read).

    Reports the **stage** the chain actually reached, not just its levels. A
    trendline break nobody has come back to test is a different statement from
    a block that held, and both are different from no setup at all -- a
    formatter that blurred them would hand a narrator the material for a story
    it cannot support.

    Says so explicitly when there is no setup. An absent block leaves Claude
    unable to tell "no chain found" from "structure wasn't looked at", and it
    will fill that gap.
    """
    import datetime as dt

    from market_lab.core.break_retest import find_break_retest

    setup = find_break_retest(df, swings=swings)
    if setup is None:
        return _stop_hunt_lines(df, swings, label=label) or [
            f"Structural read{label}: no recent break-and-retest and no stop-hunt"
            " reversal -- no trendline break inside the last ~90 bars that a"
            " regime stands behind, and no failed break before a surviving one."
        ]

    tl = setup.trendline_break
    stage = {
        "break": "the line broke; nothing has come back to test it yet",
        "shift": "the line broke with a structure shift; no retest yet",
        "retest": "retested, but the block did NOT hold",
        "held": "retested and HELD -- the full chain",
    }[setup.stage]

    out = [
        f"Structural read{label}: {setup.direction} break-and-retest -- {stage}",
        f"  regime: {setup.regime_breaks} consecutive"
        f" {'bearish' if setup.direction == 'bullish' else 'bullish'} breaks,"
        f" {setup.regime_start:%Y-%m-%d} .. {setup.regime_end:%Y-%m-%d}",
        # `bars_held` counts only the bars scanned after the regime ended, so
        # it is not the line's lifetime. The span from its anchor is.
        f"  trendline anchored {tl.line.start_date:%Y-%m-%d} at {tl.line.start_price:.4f},"
        f" capping for {_bars_between(df, tl.line.start_date, tl.date)} bars;"
        f" broken {tl.date:%Y-%m-%d} on a close at {tl.price:.4f}"
        f" (line at {tl.line_price:.4f}), {setup.bars_since_break} bars ago",
    ]

    if setup.shift_event is not None:
        # The word "MSS" stays out of this line. A detector exists now, but it
        # measured *worse* than a plain ChoCH for follow-through, so promoting
        # the label here would imply a strength the measurement denies. See
        # the source's word would imply a detector that does not exist.
        together = "the same move" if abs(setup.shift_gap_bars or 0) <= 2 else (
            f"{abs(setup.shift_gap_bars)} bars apart"
        )
        out.append(
            f"  structure shift: {setup.shift_event.direction}"
            f" {setup.shift_event.label} {setup.shift_event.date:%Y-%m-%d} --"
            f" {together}. Reported as a ChoCH -- the first break against the"
            " trend. `core.market_structure_shift` can say whether it also"
            " displaced, which measured *weaker* for follow-through, not"
            " stronger."
        )
    else:
        out.append("  no structure shift near the break -- the line gave way on its own")

    if setup.origin_block is not None:
        ob = setup.origin_block
        out.append(
            f"  origin order block {ob.bottom:.4f}-{ob.top:.4f} (the move that broke the line)"
        )
        if setup.retested:
            verdict = "HELD" if setup.held else "FAILED -- closed back through it"
            out.append(
                f"    retested {setup.retest_date:%Y-%m-%d}, {verdict};"
                f" travelled {setup.reaction_atr:.2f} ATR away"
            )
        else:
            out.append("    not yet retested")
    else:
        out.append("  no order block recoverable for the breaking move")

    if setup.next_obstacle is not None:
        ob = setup.next_obstacle
        last = float(df["close"].iloc[-1])
        away = (ob.price - last) / last * 100
        out.append(
            f"  next obstacle: {ob.price:.4f} {ob.role} (score {ob.score:.2f},"
            f" {len(ob.tests)} tests) {away:+.1f}% away"
        )
    else:
        out.append("  no qualified level in the way")

    if setup.open_space:
        pools = ", ".join(f"{p.price:.4f}" for p in setup.open_space[:3])
        out.append(
            f"  beyond it: untouched liquidity at {pools} --"
            f" {setup.space_atr:.1f} ATR of clear run to the first"
        )

    if setup.invalidation is not None:
        out.append(
            # "Strong swing", not "protected": the SMC course read uses
            # "protected" for Lesson 03's level, which is a different one.
            f"  invalidation: strong swing {'low' if setup.direction == 'bullish' else 'high'}"
            f" {setup.invalidation:.4f} ({setup.invalidation_date:%Y-%m-%d});"
            " a close beyond it ends the premise"
        )

    # News against the structure timeline, in this block rather than beside
    # it. Handed two separate lists, a narrator has to guess the relationship;
    # the offset is the whole observation -- a break that preceded the bad
    # news means the structure absorbed it rather than caused it.
    if news_dates:
        try:
            broke = tl.date.date() if hasattr(tl.date, "date") else tl.date
            offsets = sorted((d - broke).days for d in news_dates if d)
            if offsets:
                first = offsets[0]
                when = (
                    f"the earliest headline is {abs(first)} days"
                    f" {'after' if first >= 0 else 'before'} it"
                )
                out.append(
                    f"  news vs structure: the line broke {tl.date:%Y-%m-%d}; {when}"
                    + (" -- the break came first" if first > 0 else "")
                )
        except Exception:
            logger.exception("narrative: news/structure timing failed")

    # Both chains can be true of one chart -- a trendline break-and-retest and
    # a stop hunt are different arguments, not competing ones. Appended rather
    # than chosen between.
    out += _stop_hunt_lines(df, swings, label=label)
    return out


# The ladder the ticker-analysis skill uses, minus the fetch cost of the
# rungs that rarely change an answer at this altitude.
_RESEARCH_LADDER = (("daily", 730), ("4h", 180), ("1h", 60), ("15min", 40))

# The news block is best-effort and bounded: it reaches a public endpoint that
# is regularly slow or unreachable, and no answer is worth making every
# question wait on it.
_NEWS_BUDGET_SECONDS = 10.0

# The ASIC feed is one HTTP request per trading day, so a cold cache for the
# percentile window is minutes of work. The budget covers the warm case --
# every past report is cached permanently, since a past date's file never
# changes -- and a cold one degrades to "did not respond" rather than making
# the page wait. `scripts/refresh_asic_shorts.py` is what fills it.
_SHORTS_BUDGET_SECONDS = 12.0
_SHORTS_HISTORY_DAYS = 400

# The ladder fetches four timeframes and costs ~20s cold. Like the chart
# digest, that is per *ticker*, not per question -- three questions about the
# same name should pay for it once.
_LADDER_TTL_SECONDS = 180.0
_ladder_cache: dict[str, tuple[float, list[str]]] = {}

# The whole research gather costs ~17s on a US ticker -- `_narrative` ~6s,
# `_news` ~5s and `_ladder` ~2.5s before any gateway block is counted. Like
# the digest and the ladder, that is per *ticker*, not per question: three
# questions about the same name in a sitting should pay for it once.
#
# **Prior research is deliberately outside this cache.** It changes the
# moment an answer is saved, and a follow-up question that could not see the
# answer just given would break exactly the continuity that feature exists
# for. So the measured gather is cached and the notes are always re-read.
_RESEARCH_TTL_SECONDS = 180.0
_research_cache: dict[str, tuple[float, list[str]]] = {}


def _ladder(symbol: str) -> list[str]:
    """One line per timeframe: where price sits on each rung."""
    import time

    hit = _ladder_cache.get(symbol)
    if hit is not None and time.monotonic() - hit[0] < _LADDER_TTL_SECONDS:
        return hit[1]

    from market_lab.core.indicators import atr as compute_atr
    from market_lab.core.indicators import ema, rsi
    from market_lab.core.structure import analyze_structure, current_bias

    from .chart_service import _fetch_ohlcv_with_timeout

    out = ["timeframe ladder (bias / RSI / ATR% / last structure event):"]
    for ktype, lookback in _RESEARCH_LADDER:
        try:
            df = _fetch_ohlcv_with_timeout(symbol, ktype, lookback)
            if df is None or df.empty:
                out.append(f"  {ktype:6s} no data")
                continue
            df.columns = [str(c).lower() for c in df.columns]
            last = float(df["close"].iloc[-1])
            r = rsi(df["close"]).iloc[-1]
            a = compute_atr(df).iloc[-1]
            e10, e30 = ema(df["close"], 10).iloc[-1], ema(df["close"], 30).iloc[-1]
            _, events = analyze_structure(df, lookback=3)
            bias = current_bias(events) or "unclear"
            evt = f"{events[-1].label}({events[-1].direction})" if events else "none"
            out.append(
                f"  {ktype:6s} close {last:.4f}  bias {bias:8s} EMA{'10>30' if e10 > e30 else '10<30'}"
                f"  RSI {r:.0f}  ATR {a / last * 100:.2f}%  last {evt}"
            )
        except Exception:
            logger.exception("research ladder: %s %s failed", symbol, ktype)
            out.append(f"  {ktype:6s} unavailable")

    _ladder_cache[symbol] = (time.monotonic(), out)
    if len(_ladder_cache) > 32:
        oldest = min(_ladder_cache, key=lambda k: _ladder_cache[k][0])
        del _ladder_cache[oldest]
    return out


def _edges(symbol: str) -> list[str]:
    """What the probability sweep measured for this ticker.

    Read straight from probabilities.db rather than re-running anything: the
    sweep is the artefact, and re-measuring here would take minutes and could
    disagree with the matrices on disk.
    """
    from market_lab.probabilities.db import ProbabilityDB
    from market_lab.probabilities.measure import MIN_MEANINGFUL_SAMPLE

    out: list[str] = []
    for horizon in ("swing", "intraday"):
        try:
            df = ProbabilityDB().latest_per_ticker_setup(horizon=horizon)
        except Exception:
            logger.exception("research edges: db read failed")
            return ["measured setup edges: unavailable"]
        if df.empty or "ticker" not in df:
            continue
        rows = df[df["ticker"].str.upper() == symbol.upper()]
        rows = rows[rows["entered"] > 0].sort_values("win_rate_lb", ascending=False).head(5)
        if rows.empty:
            continue
        out.append(
            f"measured setups on {symbol} -- {horizon} (Wilson lower bound, ranked)."
            " `need` is the win rate this setup's own planned reward:risk has to"
            " clear to break even -- a win rate without it is a number with"
            " nothing to beat, and 55% is strong at 1:2 and losing at 1:0.5:"
        )
        for _, r in rows.iterrows():
            thin = "  <-- too few trades to read as a rate" if r["entered"] < MIN_MEANINGFUL_SAMPLE else ""
            rrr = r.get("planned_rrr")
            if rrr is not None and rrr == rrr and rrr > 0:
                breakeven = 1.0 / (1.0 + float(rrr))
                # The honest comparison is the *bound* against breakeven, not
                # the rate: a point estimate over the line has not shown it.
                verdict = "" if r["win_rate_lb"] > breakeven else "  <-- bound is under its own breakeven"
                need = f" rrr 1:{rrr:.1f} need {breakeven:.0%}{verdict}"
            else:
                need = " rrr unrecorded, so the win rate has no breakeven to clear"
            out.append(
                f"  {r['setup']:26s} n={int(r['entered']):3d} win {r['win_rate']:.0%}"
                f" lb {r['win_rate_lb']:.0%} avgR {r['avg_r']:+.2f}{need}{thin}"
            )
    if not out:
        out.append(
            f"no probability-sweep rows for {symbol} -- run "
            "scripts/run_probability_sweep.py to measure it"
        )
    return out


def _news(symbol: str, *, days: int = 14, limit: int = 6) -> list[str]:
    """Recent headlines, via the same connector the moomoo news skills use.

    The connector talks to moomoo's news endpoint over the public internet and
    is the flakiest thing in this context -- it times out often enough that a
    failure has to read as "no news", not as a broken answer.
    """
    import datetime as dt

    from market_lab.data.news_client import MoomooConnector
    from market_lab.data.router import run_with_timeout

    end = dt.date.today()
    start = end - dt.timedelta(days=days)

    def _fetch():
        # Construction is INSIDE the budget on purpose: MoomooConnector's
        # __init__ probes the endpoint (`self.is_available = self._check_api()`),
        # so building it costs ~10s on its own when the service is down.
        # Timing only the fetch left the real cost outside the clock.
        connector = MoomooConnector()
        if not connector.is_available:
            return None  # distinct from "returned nothing"
        return connector.fetch_news(symbol, start.isoformat(), end.isoformat(), size=limit * 3)

    # Hard budget. The connector retries each news type with its own 8-10s
    # timeouts, so an unreachable endpoint costs ~30s -- long enough to make
    # every research question feel broken, for the least important of the
    # three blocks.
    try:
        items = run_with_timeout(_fetch, timeout_seconds=_NEWS_BUDGET_SECONDS)
    except Exception as exc:
        logger.warning("research news failed for %s: %s", symbol, exc)
        return ["news: the moomoo news service did not respond -- unknown, not absent"]

    # The connector swallows connection errors and returns an empty list, so
    # "no items" alone must not be reported as "no news" -- that would have
    # Claude assert a quiet news week when the endpoint is simply unreachable.
    if items is None:
        return ["news: the moomoo news service is unreachable -- unknown, not absent"]
    if not items:
        return [f"news: nothing published for {symbol} in the last {days} days"]

    out = [f"recent news ({len(items)} items in {days} days, newest first):"]
    for item in items[:limit]:
        when = str(getattr(item, "publish_time", "") or "")[:16]
        out.append(f"  [{when}] {(getattr(item, 'title', '') or '')[:140]}")
    return out


def _shorts(symbol: str) -> list[str]:
    """Reported short interest -- ASIC for ASX names, moomoo for US ones.

    The one dataset here that is neither price nor narrative: who is
    positioned against the stock.

    Returns `[]` where neither feed reaches rather than a "not available"
    line -- a block that announced its own absence would be noise on most
    questions this page gets. A *failure* still returns a line, because "the
    feed did not answer" and "this market has no such feed" must not look the
    same in a prompt.

    Both numbers go in. The level says how crowded the short side is, but only
    against the market -- 3% is unremarkable in isolation and top-decile on the
    ASX, so the rank out of everything reported that day is what makes it
    legible. The direction says what that crowd is doing, and a high-but-
    falling reading (covering) argues the opposite of a high-and-rising one
    (conviction being added). Quoting the level alone cannot tell them apart.

    The lag is stated every time and is never zero: ASIC publishes a date's
    positions four business days later, so this is always last week's
    positioning, and any question of the form "are shorts covering *now*" is
    one this feed cannot answer.
    """
    from market_lab.data.asic_shorts import is_asx, short_trend
    from market_lab.data.router import run_with_timeout

    if not is_asx(symbol):
        lines = _us_shorts(symbol)
        # Only beside short data: where no feed reaches, this block stays
        # silent, and a stop-risk paragraph alone would break that.
        return lines + _stop_risk_block(symbol) if lines else lines

    try:
        trend = run_with_timeout(
            lambda: short_trend(symbol, days=_SHORTS_HISTORY_DAYS),
            timeout_seconds=_SHORTS_BUDGET_SECONDS,
        )
    except Exception as exc:
        logger.warning("research shorts failed for %s: %s", symbol, exc)
        return ["short interest: ASIC feed did not respond -- unknown, not absent"]

    if trend is None:
        return [
            f"short interest: {symbol} has no reported position in the latest"
            " ASIC report -- nothing reported, which is not the same as zero shorted"
        ]

    p = trend.position
    out = [
        f"short interest (ASIC, reported): {p.percent:.2f}% of {p.shares_on_issue / 1e6:.0f}M"
        f" shares on issue ({p.short_shares / 1e6:.1f}M short),"
        f" ranked {p.rank} of {p.reported_products} products reported",
        f"  as at {p.report_date} -- {p.report_lag_days} business days stale;"
        " ASIC publishes four days in arrears, so this is not today's positioning",
    ]

    changes = [
        (label, value)
        for label, value in (("1w", trend.change_1w), ("1m", trend.change_1m), ("3m", trend.change_3m))
        if value is not None
    ]
    if changes:
        moves = ", ".join(f"{label} {value:+.2f}pp" for label, value in changes)
        out.append(
            f"  change in percentage points: {moves}"
            " (rising = shorts adding, falling = covering)"
        )
    if trend.percentile is not None and trend.observations >= 20:
        out.append(
            f"  sits at the {trend.percentile:.0f}th percentile of its own"
            f" last {trend.observations} readings"
        )
    return out + _stop_risk_block(symbol)


def describe_stop_risk(r: dict) -> list[str]:
    """A short's stop risk in words: every method's answer, which one validation
    trusts, and what the stop and the stop-and-reverse did. Pure."""
    def p(v, d=1):
        return "unknown" if v is None else f"{v * 100:.{d}f}%"

    stop, n = r["stop"] - 1, r["sessions"]
    hist, cf, model = r["history"], r["closed_form"], r["model"]
    parts = [f"history {p((hist['all'] or {}).get('rate'))} (n={(hist['all'] or {}).get('n', 0)})"]
    if hist.get("regime"):
        parts.append(f"from {r['regime']['today']} days {p(hist['regime']['rate'])} (n={hist['regime']['n']})")
    if cf.get("at_iv") is not None:
        parts.append(f"closed form at IV {p(cf['iv'], 0)} {p(cf['at_iv'], 2)}")
    parts.append(f"regime simulation {p(model['real']['touch'])}")
    if model.get("implied"):
        parts.append(f"market-implied simulation {p(model['implied']['touch'])}")
    out = [f"  stop risk (as of {r['as_of']}): a +{stop:.0%} stop on a short within {n} sessions -- " + "; ".join(parts)]
    v = r.get("verdict")
    if v:
        noise = ("and better than the stock's own history beyond the noise between tickers"
                 if v.get("best_beats_history") else
                 "but its edge over the stock's own history is within noise -- say so")
        out.append(f"  walk-forward validation ({v['run_date']}) found {v['best_method']} best calibrated"
                   + (f" (skill {v['best_skill']:+.1%} over the base rate)" if v.get("best_skill") is not None else "")
                   + f", {noise}")
    else:
        out.append("  no walk-forward validation yet -- present these as unvalidated")
    sr = model["real"]["stop_and_reverse"]["pnl"]
    ns = model["real"]["no_stop"]["pnl"]
    out.append(f"  on the model's paths: stop-and-reverse P&L 5th/50th/95th pct {sr['p5']:+.1%} / {sr['p50']:+.1%} /"
               f" {sr['p95']:+.1%}; holding the short with no stop, worst-5% average {ns['cvar5']:+.1%}")
    if model.get("earnings_step"):
        out.append(f"  earnings react on session {model['earnings_step']} of the window -- the simulation draws that day"
                   f" from {model['earnings_pool']} past reactions")
    return out


def _stop_risk_block(symbol: str) -> list[str]:
    from market_lab.data.router import run_with_timeout
    from market_lab.probabilities.stop_risk import reading

    try:
        r = run_with_timeout(lambda: reading(symbol), timeout_seconds=25)
    except Exception as exc:
        logger.warning("stop risk failed for %s: %s", symbol, exc)
        return []
    return describe_stop_risk(r)


def _cloud(symbol: str) -> list[str]:
    """What the coverage is *about*, from the cached word cloud.

    Cache-only: rebuilding reaches the same flaky endpoint `_news` already
    budgets for, and a term cloud is never worth making a question wait. If
    nothing is cached, the block simply says so.
    """
    from market_lab.data.word_cloud import archive_size, cached_word_cloud

    out: list[str] = []
    for period in ("daily", "weekly"):
        cloud = cached_word_cloud(symbol, period)
        if cloud is None or not cloud.terms:
            continue
        terms = ", ".join(f"{t.term}({t.count})" for t in cloud.terms[:12])
        out.append(f"word cloud {period} ({cloud.documents} items {cloud.start}..{cloud.end}): {terms}")
    if not out:
        n = archive_size(symbol)
        out.append(
            f"word cloud: nothing cached yet ({n} items archived) -- "
            "GET /api/wordcloud?refresh=true builds it"
        )
    return out


def _vwap_band_profile(symbol: str) -> list[str]:
    """VWAP band profile on the daily frame.

    Daily rather than intraday on purpose: the script's auto anchor is seven
    months there, which is the multi-month mean this block is useful for. On
    a 15-minute frame the anchor is two days and it says much less.
    """
    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 380)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _vwap_band_profile_lines(df, float(df["close"].iloc[-1]), label=" (daily, 380d)")
    except Exception:
        logger.exception("research: vwap band profile failed for %s", symbol)
        return ["vwap band profile: unavailable"]


def _daily_profile(symbol: str) -> list[str]:
    """Volume profile on the daily frame -- the rung people mean by "value"."""
    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 380)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _profile_lines(df, float(df["close"].iloc[-1]), label=" (daily, 380d)")
    except Exception:
        logger.exception("research: daily volume profile failed for %s", symbol)
        return ["volume profile: unavailable"]


# Daily and 4h, not daily alone. Lesson 12 says truncations are more
# frequent on lower timeframes, so a daily-only view would systematically
# under-report the thing the count is there to catch -- and two rungs that
# disagree is itself the answer to most wave questions.
_WAVE_RUNGS = (("daily", 730), ("4h", 180))


def _waves(symbol: str) -> list[str]:
    """The Elliott count on each of two rungs."""
    from market_lab.core.structure import find_swings

    from .chart_service import _fetch_ohlcv_with_timeout

    out: list[str] = []
    for ktype, lookback in _WAVE_RUNGS:
        try:
            df = _fetch_ohlcv_with_timeout(symbol, ktype, lookback)
            if df is None or df.empty:
                continue
            df.columns = [str(c).lower() for c in df.columns]
            out.extend(_wave_lines(df, find_swings(df, lookback=3), label=f" ({ktype})"))
        except Exception:
            logger.exception("research: wave count %s %s failed", symbol, ktype)
            out.append(f"Elliott count ({ktype}): unavailable")
    return out


def _combos(symbol: str) -> list[str]:
    """SFP-at-liquidity combos on the daily frame."""
    from market_lab.core.structure import find_swings

    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _combo_lines(df, find_swings(df, lookback=3), label=" (daily)")
    except Exception:
        logger.exception("research: sfp/liquidity combos failed for %s", symbol)
        return ["SFP at liquidity: unavailable"]


# Daily only, and cached. `_research` has no top-level cache, so every block
# in it is paid per question -- and this one runs the structure, trendline,
# order-block, S/R and liquidity detectors together. Same shape as the ladder
# cache: 180s TTL, evict the oldest past 32.
_NARRATIVE_TTL_SECONDS = 180.0
_narrative_cache: dict[str, tuple[float, list[str]]] = {}
_news_date_cache: dict[str, tuple[float, list]] = {}


def _narrative(symbol: str) -> list[str]:
    """The structural read on the daily frame."""
    import time

    hit = _narrative_cache.get(symbol)
    if hit is not None and time.monotonic() - hit[0] < _NARRATIVE_TTL_SECONDS:
        return hit[1]

    from market_lab.core.structure import find_swings

    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        out = _narrative_lines(
            df, find_swings(df, lookback=3), label=" (daily)", news_dates=_news_dates(symbol),
        )
    except Exception:
        logger.exception("research: structural read failed for %s", symbol)
        return ["Structural read: unavailable"]

    _narrative_cache[symbol] = (time.monotonic(), out)
    if len(_narrative_cache) > 32:
        oldest = min(_narrative_cache, key=lambda k: _narrative_cache[k][0])
        del _narrative_cache[oldest]
    return out


def _news_dates(symbol: str, *, days: int = 90) -> list:
    """Publish dates only, for placing headlines on the structure timeline.

    Deliberately a wider window than `_news`' 14 days: the point is where the
    news sits relative to a break that may be weeks old, and a fortnight
    cannot reach back far enough to answer that. Best-effort -- the timing
    line is a bonus, and losing it must not cost the structural read.

    Cached on its own: `_research` also calls `_news`, so without this one
    research question reaches the (slow, flaky) news endpoint twice.
    """
    import datetime as dt
    import time

    from market_lab.data.news_client import MoomooConnector
    from market_lab.data.router import run_with_timeout

    end = dt.date.today()
    start = end - dt.timedelta(days=days)

    def _fetch():
        connector = MoomooConnector()
        if not connector.is_available:
            return []
        found = []
        for item in connector.fetch_news(symbol, start.isoformat(), end.isoformat(), size=40):
            stamp = str(getattr(item, "publish_time", ""))[:10]
            try:
                found.append(dt.date.fromisoformat(stamp))
            except ValueError:
                continue
        return found

    hit = _news_date_cache.get(symbol)
    if hit is not None and time.monotonic() - hit[0] < _NARRATIVE_TTL_SECONDS:
        return hit[1]
    try:
        found = run_with_timeout(_fetch, timeout_seconds=_NEWS_BUDGET_SECONDS) or []
    except Exception:
        found = []
    _news_date_cache[symbol] = (time.monotonic(), found)
    if len(_news_date_cache) > 32:
        del _news_date_cache[min(_news_date_cache, key=lambda k: _news_date_cache[k][0])]
    return found


def _divergences(symbol: str) -> list[str]:
    """Divergences on the daily frame."""
    from market_lab.core.structure import find_swings

    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _divergence_lines(df, find_swings(df, lookback=3), label=" (daily)")
    except Exception:
        logger.exception("research: divergences failed for %s", symbol)
        return ["divergence: unavailable"]


def _last_close(symbol: str) -> float | None:
    """Latest daily close, or None. Best-effort by design.

    Used only to date a stored note against what price has done since, so a
    failure here must cost the note nothing -- it loses the "% since" line and
    keeps everything else.
    """
    try:
        from .chart_service import _fetch_ohlcv_with_timeout

        df = _fetch_ohlcv_with_timeout(symbol, "daily", 10)
        if df is None or df.empty:
            return None
        df.columns = [str(c).lower() for c in df.columns]
        return float(df["close"].iloc[-1])
    except Exception:
        logger.warning("last close unavailable for %s", symbol)
        return None


def _prior_research(symbol: str) -> list[str]:
    """Earlier answers about this ticker, so a question builds on them.

    Goes LAST in the research context, after every measurement. That ordering
    is the point: the model reads what is true now, then what it concluded
    before, and a note that has been overtaken by the data is obvious rather
    than authoritative.
    """
    try:
        notes = research_db.for_context(symbol)
    except Exception:
        logger.exception("prior research unavailable for %s", symbol)
        return []
    if not notes:
        return []
    return format_for_context(notes, last_price=_last_close(symbol))


def _us_shorts(symbol: str) -> list[str]:
    """The moomoo half of `_shorts`.

    Carries the same two ideas as the ASIC block -- a level and its direction
    -- plus days-to-cover, which is the US answer to "is that a lot" now that
    there is no cross-market rank to lean on.

    The day's short *volume* is reported on its own line and never folded
    into the level. They differ by an order of magnitude (AAPL: 10.7% of one
    day's volume printed short against 0.96% of float held short) and reading
    one as the other is the standard mistake with this data.
    """
    from market_lab.data import coverage as cov
    from market_lab.data.router import run_with_timeout

    if not cov.is_covered(cov.SHORT_INTEREST, symbol):
        return []

    try:
        from market_lab.data.moomoo_positioning import us_short_trend

        from . import moomoo_routes
        from .shorts_routes import _gateway_code

        trend = run_with_timeout(
            lambda: us_short_trend(moomoo_routes._quote(), _gateway_code(symbol)),
            timeout_seconds=_SHORTS_BUDGET_SECONDS,
        )
    except Exception as exc:
        logger.warning("research shorts (moomoo) failed for %s: %s", symbol, exc)
        return ["short interest: the moomoo gateway did not respond -- unknown, not absent"]

    if trend is None:
        return [
            f"short interest: nothing reported for {symbol} -- which is not the"
            " same as zero shorted"
        ]

    out = [
        f"short interest (moomoo, settlement date): {trend['percent']:.2f}% of float"
        f" ({trend['short_shares'] / 1e6:.1f}M shares short),"
        f" {trend['days_to_cover']:.1f} days to cover at average volume",
        f"  as at {trend['report_date']} -- reported about twice a month, so this"
        " is not today's positioning",
    ]

    changes = [
        (label, trend.get(key))
        for label, key in (("1w", "change_1w"), ("1m", "change_1m"), ("3m", "change_3m"))
        if trend.get(key) is not None
    ]
    if changes:
        moves = ", ".join(f"{label} {value:+.2f}pp" for label, value in changes)
        out.append(
            f"  change in percentage points: {moves}"
            " (rising = shorts adding, falling = covering)"
        )
    if trend.get("percentile") is not None and trend.get("observations", 0) >= 20:
        out.append(
            f"  sits at the {trend['percentile']:.0f}th percentile of its own"
            f" last {trend['observations']} readings"
        )
    if trend.get("daily_short_percent") is not None:
        out.append(
            f"  separately, {trend['daily_short_percent']:.1f}% of volume printed"
            f" short on {trend['daily_short_date']} -- a share of that day's"
            " trading, not of the float; do not compare it with the level above"
        )
    try:
        from market_lab.probabilities.squeeze import live_reading

        squeeze = run_with_timeout(
            lambda: live_reading(moomoo_routes._quote(), symbol, trend.get("percent"), trend.get("days_to_cover")),
            timeout_seconds=_SHORTS_BUDGET_SECONDS,
        )
        out.extend(describe_squeeze(squeeze))
    except Exception as exc:
        logger.warning("squeeze reading failed for %s: %s", symbol, exc)
    return out


def describe_squeeze(r: dict) -> list[str]:
    """The squeeze score with what it has actually been worth. Pure.

    Never a probability of its own: the score is the circulated SI+DTC
    formula, and the only rates quoted are measured ones for the band it
    falls in, beside the base rate and the same band among names about as
    volatile -- the comparison that separates short interest from plain
    jumpiness.
    """
    if r.get("score") is None:
        return []
    met = [c["name"].lower() for c in r["conditions"] if c["met"]]
    out = [f"  squeeze score {r['score']:.0f}/100 (short-interest + days-to-cover points; a score, not a"
           f" probability); conditions met {r['conditions_met']} of 4"
           + (f": {', '.join(met)}" if met else "")]
    m = r.get("measured")
    if not m or not m.get("base"):
        out.append("  what that score has been worth is not measured yet -- quote no odds for it")
        return out

    def rate(row):
        return (f"{row['rate']:.0%} (n={int(row['n'])}, lower bound {row['lb']:.0%})"
                if row and row.get("lb") is not None else None)

    base, band, within = m["base"], m.get("score_band"), m.get("score_within_vol")
    line = (f"  measured {m['run_date']} on {int(base['n'])} reports across {int(base['tickers'])} names:"
            f" a {m['definition']} followed {base['rate']:.0%} of all reports")
    if band:
        line += f"; {rate(band)} in this score band"
    if within:
        line += f"; {rate(within)} among names as volatile ({r['vol_band']})"
    out.append(line)
    judged = within or band
    if judged and judged.get("lb") is not None:
        compare = within and m.get("vol_band")
        reference = m["vol_band"]["rate"] if compare else base["rate"]
        verdict = ("beats" if judged["lb"] > reference else "does not beat")
        out.append(f"  that {verdict} the {'same-volatility ' if compare else ''}base rate of {reference:.0%}"
                   " beyond its own noise" + ("" if verdict == "beats" else
                   " -- treat the score as describing positioning, not predicting a squeeze"))
    return out


def _gateway(symbol: str, dataset: str):
    """A quote context for `symbol`, or None when the dataset does not reach
    this market. Keeps the three gateway blocks below from repeating the gate.
    """
    from market_lab.data import coverage as cov

    if not cov.is_covered(dataset, symbol):
        return None
    from . import moomoo_routes

    return moomoo_routes._quote()


def _options(symbol: str) -> list[str]:
    """Is volatility expensive, and which way is the option market leaning.

    Research-only, like `_shorts`: this is a gateway lookup keyed by ticker,
    not anything derived from the chart's own bars, so it has no place in the
    chart panel's context and is not a `_*_lines` helper.

    **IV rank and IV percentile are both reported because they are different
    questions.** Rank is position between the 52-week low and high;
    percentile is the share of days IV was lower. NFLX reads 64 and 84 on the
    same day -- two thirds up the range, but higher than on five days in six.
    Quoting one as the other misreads how unusual the level is.
    """
    from market_lab.data.moomoo_options import underlying_overview
    from market_lab.data.router import run_with_timeout

    from market_lab.data import coverage as cov

    ctx = _gateway(symbol, cov.OPTIONS)
    if ctx is None:
        return []

    try:
        from .shorts_routes import _gateway_code

        overview = run_with_timeout(
            lambda: underlying_overview(ctx, _gateway_code(symbol)),
            timeout_seconds=_SHORTS_BUDGET_SECONDS,
        )
    except Exception as exc:
        logger.warning("research options failed for %s: %s", symbol, exc)
        return ["options: the moomoo gateway did not respond -- unknown, not absent"]

    if not overview:
        return [f"options: {symbol} has no listed options"]

    out = [
        f"options (moomoo): implied vol {overview['iv']:.1f}%,"
        f" IV rank {overview['iv_rank']:.0f} (position between the 52-week low and high),"
        f" IV percentile {overview['iv_percentile']:.0f}"
        " (share of days IV was lower -- a different question from rank)"
    ]
    if overview.get("iv_minus_hv30") is not None:
        spread = overview["iv_minus_hv30"]
        reading = "above" if spread > 0 else "below"
        out.append(
            f"  30-day realised vol {overview['hv_30d']:.1f}%, so options are priced"
            f" {abs(spread):.1f} points {reading} what the stock has actually done"
        )
    ratios = []
    if overview.get("put_call_volume_ratio") is not None:
        ratios.append(f"volume {overview['put_call_volume_ratio']:.2f}")
    if overview.get("put_call_oi_ratio") is not None:
        ratios.append(f"open interest {overview['put_call_oi_ratio']:.2f}")
    if ratios:
        out.append(
            f"  put/call ratio -- {', '.join(ratios)}."
            " Volume is today's positioning, open interest the standing book;"
            " a high ratio in both is a position that has been building, in"
            " volume alone it is a day of hedging"
        )

    out.extend(_vol_history_block(symbol, ctx))

    # The usual reason IV rank is elevated. Without it a high reading reads
    # as a view about the stock rather than a scheduled event.
    try:
        from moomoo import Market

        from market_lab.data.moomoo_calendars import next_earnings

        report = next_earnings(ctx, Market.US, _gateway_code(symbol))
    except Exception:
        report = None
    if report:
        when = "after the close" if report["pub_type"] == "AFTER" else (
            "before the open" if report["pub_type"] == "BEFORE" else "")
        out.append(
            f"  next earnings {report['date']}"
            f"{f' ({report['days_away']} days away)' if report.get('days_away') is not None else ''}"
            f"{f', {when}' if when else ''}."
            " Implied vol is usually bid into a report and falls after it, so a"
            " high IV rank this close to one is often the event rather than a view"
        )
    return out


def _ordinal(value: float) -> str:
    n = int(round(value))
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def describe_vol_history(summary: dict) -> list[str]:
    """The stored IV history, in words. Pure, so it is tested on its own.

    The premium line is the one the overview cannot give: whether *this*
    stock's options usually overcharge for the move that follows, measured
    over the year rather than asserted. A spread is only "rich" against the
    stock's own habit -- 7 points is ordinary for NVDA and wide for AAPL.
    """
    if not summary.get("sessions") or summary.get("iv") is None:
        return []
    out = []
    n = summary.get("ranked_over", 0)
    if summary.get("iv_percentile") is not None:
        lo, hi = summary.get("iv_year_low"), summary.get("iv_year_high")
        where = ("the lowest of the past year" if summary["iv_percentile"] == 0
                 else "the highest of the past year" if summary.get("iv_rank") == 100
                 else f"the {_ordinal(summary['iv_percentile'])} percentile of the past year")
        change = summary.get("iv_change_5d")
        out.append(
            f"  IV history (stored, {summary['sessions']} sessions from {summary['first_session']}):"
            f" IV {summary['iv']:.1f}% is {where} (range {lo:.1f}-{hi:.1f} over {n} sessions)"
            + (f", {change:+.1f} pts over 5 sessions" if change is not None else "")
        )
    if summary.get("hv30_percentile") is not None and summary.get("hv30") is not None:
        out.append(f"  30-day realised {summary['hv30']:.1f}% is the {_ordinal(summary['hv30_percentile'])}"
                   " percentile of its year")
    vrp = summary.get("vrp") or {}
    if vrp.get("median_year") is not None:
        spread, pct = summary.get("iv_minus_hv30"), summary.get("spread_percentile")
        habit = (f"  premium: IV exceeded the realised move over the following {vrp['forward_sessions']}"
                 f" sessions on {vrp['share_overpriced_year']:.0f}% of days this year, by a median"
                 f" {vrp['median_year']:+.1f} pts (n={vrp['samples_year']})")
        if spread is not None and pct is not None:
            reading = ("rich against its own habit" if pct >= 80
                       else "thin against its own habit" if pct <= 20 else "ordinary for this name")
            habit += (f"; today's IV-over-realised {spread:+.1f} pts is the {_ordinal(pct)} percentile"
                      f" of its year -- {reading}")
        out.append(habit)
    if summary.get("put_call_oi_percentile") is not None:
        out.append(f"  put/call open interest {summary['put_call_oi']:.2f} ({summary['put_call_oi_session']})"
                   f" is the {_ordinal(summary['put_call_oi_percentile'])} percentile of its year")
    return out


def _vol_history_block(symbol: str, ctx) -> list[str]:
    from market_lab.data.router import run_with_timeout
    from market_lab.options.vol_history import load, summarize

    try:
        frame, note = run_with_timeout(lambda: load(symbol, ctx=ctx), timeout_seconds=_SHORTS_BUDGET_SECONDS)
    except Exception as exc:
        logger.warning("vol history failed for %s: %s", symbol, exc)
        return ["  IV history: unavailable this time -- unknown, not absent"]
    lines = describe_vol_history(summarize(frame)) if not frame.empty else []
    if note and lines:
        lines.append(f"  (IV history {note})")
    return lines


def _reference(symbol: str) -> list[str]:
    """Who the company is, what analysts think, and where the multiple sits.

    All three are *opinion or description*, not measurement, and the block
    says so: a consensus target is a mean of whatever each house last
    published, and houses reaffirm stale numbers for months. The spread and
    the date carry more than the average does.
    """
    from market_lab.data.moomoo_reference import (
        analyst_consensus,
        company_profile,
        rating_summary,
        valuation,
    )
    from market_lab.data.router import run_with_timeout

    from market_lab.data import coverage as cov

    ctx = _gateway(symbol, cov.REFERENCE)
    if ctx is None:
        return []

    from .shorts_routes import _gateway_code

    code = _gateway_code(symbol)
    try:
        profile, consensus, ratings, value = run_with_timeout(
            lambda: (
                company_profile(ctx, code),
                analyst_consensus(ctx, code),
                rating_summary(ctx, code, limit=5),
                valuation(ctx, code),
            ),
            timeout_seconds=_SHORTS_BUDGET_SECONDS * 2,
        )
    except Exception as exc:
        logger.warning("research reference failed for %s: %s", symbol, exc)
        return ["company reference: the moomoo gateway did not respond -- unknown, not absent"]

    out: list[str] = []
    if profile.get("Company Name"):
        bits = [f"company: {profile['Company Name']}"]
        for label, key in (("listed", "Market"), ("founded", "Founded"), ("staff", "Employees")):
            if profile.get(key):
                bits.append(f"{label} {profile[key]}")
        out.append(", ".join(bits))

    if consensus.get("average") is not None:
        out.append(
            f"analyst consensus: {consensus.get('rating', '?')} from"
            f" {consensus.get('total', '?')} analysts, target average"
            f" {consensus['average']:.2f} (low {consensus.get('lowest', 0):.2f},"
            f" high {consensus.get('highest', 0):.2f}) as at"
            f" {consensus.get('update_time_str', 'an unstated date')}"
        )
        if consensus.get("buy") is not None:
            out.append(
                f"  split: {consensus['buy']:.0f}% buy, {consensus.get('hold', 0):.0f}% hold,"
                f" {consensus.get('sell', 0):.0f}% sell"
            )
        out.append(
            "  these are opinions with dates, not measurements -- a house that"
            " reaffirms an old target still counts toward the average"
        )
    for r in ratings[:4]:
        if r.get("target_price") is not None:
            out.append(
                f"  {r['institution']}: {r['rating']} target {r['target_price']:.2f}"
                f" ({r['date']})"
            )

    if value.get("current") is not None:
        line = f"valuation: {value.get('valuation_type', 'PE')} {value['current']:.1f}"
        if value.get("average") is not None:
            line += f" against its own average of {value['average']:.1f}"
        out.append(line)
    return out


def _flow(symbol: str) -> list[str]:
    """Where money went today, split by order size.

    The split is the point. Net inflow with the super and big buckets
    negative is retail buying what institutions are selling, and the headline
    number alone cannot show that.
    """
    from market_lab.data.moomoo_positioning import capital_distribution
    from market_lab.data.router import run_with_timeout

    from market_lab.data import coverage as cov

    ctx = _gateway(symbol, cov.CAPITAL_FLOW)
    if ctx is None:
        return []

    try:
        from .shorts_routes import _gateway_code

        dist = run_with_timeout(
            lambda: capital_distribution(ctx, _gateway_code(symbol)),
            timeout_seconds=_SHORTS_BUDGET_SECONDS,
        )
    except Exception as exc:
        logger.warning("research capital flow failed for %s: %s", symbol, exc)
        return ["capital flow: the moomoo gateway did not respond -- unknown, not absent"]

    if dist is None or dist.empty:
        return []

    row = dist.iloc[0]
    buckets = []
    for label, into, out_of in (
        ("super", "capital_in_super", "capital_out_super"),
        ("big", "capital_in_big", "capital_out_big"),
        ("mid", "capital_in_mid", "capital_out_mid"),
        ("small", "capital_in_small", "capital_out_small"),
    ):
        if into in dist.columns and out_of in dist.columns:
            net = float(row[into]) - float(row[out_of])
            buckets.append(f"{label} {net / 1e6:+.1f}M")
    if not buckets:
        return []

    return [
        f"capital flow today (net, by order size): {', '.join(buckets)}",
        "  order size stands in for participant: super and big are where"
        " institutional prints land, small is retail. The buckets disagreeing"
        " with each other is the signal, not the total",
    ]


def _shorts_block(symbol: str) -> list[str]:
    """`_shorts` plus its trailing blank, or nothing at all.

    The separator travels with the block so a US ticker -- where `_shorts`
    is correctly silent -- does not leave a stray empty line in the
    context.
    """
    lines = _shorts(symbol)
    return lines + [""] if lines else []


def _channel(symbol: str) -> list[str]:
    """The channel or wedge on the daily frame."""
    from market_lab.core.structure import find_swings

    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _channel_lines(df, find_swings(df, lookback=3), label=" (daily)")
    except Exception:
        logger.exception("research: channel failed for %s", symbol)
        return []


def _nwo(symbol: str) -> list[str]:
    """The Neural Weight Oscillator's reading on the daily frame."""
    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _nwo_lines(df, label=" (daily)")
    except Exception:
        logger.exception("research: nwo failed for %s", symbol)
        return []


def _opening_range(symbol: str) -> list[str]:
    """Opening ranges on the 15-minute frame.

    Its own fetch rather than the daily one every other research block uses:
    an opening range does not exist on daily bars, so reading it there would
    return nothing and look like "this ticker has no opening range".
    """
    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "15min", 30)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _opening_range_lines(df, label=" (15min)")
    except Exception:
        logger.exception("research: opening range failed for %s", symbol)
        return []


def _wave_entries(symbol: str) -> list[str]:
    """Live wave entry zones on the daily frame."""
    from market_lab.core.structure import find_swings

    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _wave_entry_lines(df, find_swings(df, lookback=3), label=" (daily)")
    except Exception:
        logger.exception("research: wave entries failed for %s", symbol)
        return ["wave entries: unavailable"]


def _key_levels(symbol: str) -> list[str]:
    """Volume nodes and key-level stacks on the daily frame."""
    from market_lab.core.structure import find_swings

    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _key_level_lines(df, find_swings(df, lookback=3), label=" (daily)")
    except Exception:
        logger.exception("research: key levels failed for %s", symbol)
        return ["key levels: unavailable"]


def _liquidity_pools(symbol: str) -> list[str]:
    """Unswept liquidity on the daily frame, both sides of price."""
    from market_lab.core.structure import find_swings

    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _liquidity_pool_lines(df, find_swings(df, lookback=3), label=" (daily)")
    except Exception:
        logger.exception("research: liquidity pools failed for %s", symbol)
        return []



def _smc_read_lines(df, *, label: str = ", daily") -> list[str]:
    """Structure and liquidity in the order BigBeluga's SMC Course asks about them.

    Lesson 01's three questions -- structure for direction, liquidity for the
    target, zone for the entry -- with the first two answered by
    `core.smc_course`: 20-bar swing and 3-bar internal structure, the
    protected level that moves only on a BOS, the phase, the inducement, the
    dealing range and its premium/discount, and the pools split internal and
    external. "Protected" here is Lesson 03's level; the structural read's
    invalidation is a different one and is labelled "strong swing".
    """
    from market_lab.core import smc_course as smc
    from market_lab.core.indicators import atr as compute_atr
    from market_lab.core.swing_profile import decimals

    df = df.rename(columns=str.lower)
    if len(df) < 2 * smc.SWING_LOOKBACK + 2:
        return []
    r = smc.read(df)
    close = float(df["close"].iloc[-1])
    d = decimals(close)
    a = float(compute_atr(df, 14).iloc[-1])

    def f(v) -> str:
        return f"{v:.{d}f}"

    def day(i) -> str:
        return f"{df.index[int(i)]:%Y-%m-%d}"

    row = r.swing.frame.iloc[-1]
    bias = int(row["bias"])
    out = [f"SMC course read{label} (BigBeluga SMC Course lessons 02-11: 20-bar swing and 3-bar internal"
           " structure, every break judged on a close):"]
    if bias == 0:
        return out + ["- swing structure: no swing break yet in this window"]

    up = bias == 1
    word = "up" if up else "down"
    last = r.swing.events[-1]
    if row["confirmed"]:
        bos = next(e for e in reversed(r.swing.events) if e.kind == "BOS")
        out.append(f"- swing bias: {word}, confirmed by a BOS on {bos.date:%Y-%m-%d}"
                   f" (close {'above' if up else 'below'} {f(bos.level)})")
    else:
        what = "a failed CHoCH flipped it back" if last.kind == "CHoCH_failed" else "CHoCH"
        out.append(f"- swing bias: {word}, NOT confirmed -- {what} on {last.date:%Y-%m-%d} (close"
                   f" {'above' if up else 'below'} {f(last.level)}) with no BOS {word} since; a hypothesis until one"
                   " prints (lesson 03)")
    side = "low" if up else "high"
    dist = abs(close - float(row["protected"])) / a if a else None
    out.append(f"- protected {side} {f(row['protected'])} ({day(row['protected_bar'])})"
               + (f", {dist:.1f} ATR from the close" if dist is not None else "")
               + f" -- a close {'below' if up else 'above'} it is a CHoCH; a wick through it is only a warning."
               " It moves only on a new BOS.")
    out.append(f"- weak {'high' if up else 'low'} {f(row['weak'])} ({day(row['weak_bar'])}) -- the latest"
               f" {'high' if up else 'low'} not yet broken, the first draw")

    irow = r.internal.frame.iloc[-1]
    if r.internal.events:
        ie = r.internal.events[-1]
        ib = {1: "up", -1: "down"}.get(int(irow["bias"]), "none")
        out.append(f"- internal structure: {ib}; last internal {ie.kind} {ie.direction} on {ie.date:%Y-%m-%d}"
                   " (timing only -- an internal break never changes the swing bias)")

    p = r.phase
    if p["efficiency"] is not None:
        give = f"; {p['giveback'] * 100:.0f}% of the leg from the protected level given back" if p["giveback"] is not None else ""
        out.append(f"- phase: {p['phase']} (efficiency {p['efficiency'] * 100:.0f}% over {smc.PHASE_WINDOW} bars,"
                   f" {p['efficiency_range'] * 100:.0f}% over {smc.RANGE_WINDOW}{give}). Thresholds are"
                   f" market_lab's -- expansion >= {smc.EXPANSION_ER:.0%}, range <= {smc.RANGE_ER:.0%} with no swing"
                   " event for 30 bars; the course gives none")

    ind = r.inducement
    if ind is None:
        out.append(f"- inducement: none yet -- no internal pullback {side} since the swing break (an expansion;"
                   " lesson 05 accepts the missed entry rather than chasing)")
    else:
        eq = f", with {ind.equal_count} equal {side}(s)" if ind.equal_count else ""
        state = (f"taken on {day(ind.taken_bar)} -- the course's entry now wants a reaction that holds beyond the"
                 f" protected {side}, then an internal break {word}") if ind.taken_bar is not None else (
                 "resting -- the obvious early level; the course waits for it to be traded through first")
        out.append(f"- inducement: the first internal pullback {side} after the swing break, {f(ind.price)}"
                   f" ({day(ind.bar)}){eq}: {state}")

    rng = r.dealing_range
    if rng:
        good = "discount" if up else "premium"
        out.append(f"- dealing range {f(rng['low'])}-{f(rng['high'])} (protected to weak), equilibrium"
                   f" {f(rng['equilibrium'])}; the close sits {rng['position_pct']:.0f}% up it = {rng['zone']}."
                   f" The course takes {'longs' if up else 'shorts'} from {good}; its own BTC count (74 pullbacks)"
                   " found depth did not predict continuation -- it sets entry price and reward-to-risk")

    def pool(pl) -> str:
        size = f" x{pl.pool_size}" if pl.pool_size > 1 else ""
        return f"{f(pl.price)}{size}"

    ext, inn = r.pools["external"], r.pools["internal"]
    if ext:
        above = sorted((x for x in ext if x.price > close), key=lambda x: x.price)[:2]
        below = sorted((x for x in ext if x.price < close), key=lambda x: -x.price)[:2]
        out.append("- external liquidity (20-bar swings at or beyond the range): above "
                   + (", ".join(pool(x) for x in above) or "none") + "; below "
                   + (", ".join(pool(x) for x in below) or "none"))
    if inn:
        above = sorted((x for x in inn if x.price > close), key=lambda x: x.price)[:3]
        below = sorted((x for x in inn if x.price < close), key=lambda x: -x.price)[:3]
        out.append("- internal liquidity (3-bar swings inside the range): above "
                   + (", ".join(pool(x) for x in above) or "none") + "; below "
                   + (", ".join(pool(x) for x in below) or "none"))
    return out


def _smc_read(symbol: str) -> list[str]:
    """The SMC course read on the daily frame (`_smc_read_lines`)."""
    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, "daily", 730)
        if df is None or df.empty:
            return []
        df.columns = [str(c).lower() for c in df.columns]
        return _smc_read_lines(df)
    except Exception:
        logger.exception("research: SMC course read failed for %s", symbol)
        return ["SMC course read: unavailable"]


def _accumulation(symbol: str) -> list[str]:
    """Money flow, volume and sector-relative return -- the Research page's
    Accumulation panel, as text (`accumulation_routes.brief_lines`)."""
    from .accumulation_routes import brief_lines

    return brief_lines(symbol)

def _gather_research(symbol: str) -> list[str]:
    """The Analysis page's wider context: ladder, structural read, waves,
    combos, divergences, profile, key levels, channel/wedge, the ported
    oscillator, edges, accumulation, short interest, news, cloud, and prior
    research.

    Short interest sits between the edges and the news because that is what it
    is -- positioning, not price and not narrative. It is also the only block
    that stays silent for a whole market: the ASIC feed is ASX-only.
    """
    gathered = (
        _ladder(symbol) + [""]
        + _narrative(symbol) + [""]
        + _waves(symbol) + [""]
        + _wave_entries(symbol) + [""]
        + _opening_range(symbol) + [""]
        + _combos(symbol) + [""]
        + _divergences(symbol) + [""]
        + _daily_profile(symbol) + [""]
        + _vwap_band_profile(symbol) + [""]
        + _key_levels(symbol) + [""]
        + _liquidity_pools(symbol) + [""]
        + _smc_read(symbol) + [""]
        + _channel(symbol) + [""]
        + _nwo(symbol) + [""]
        + _edges(symbol) + [""]
        + _options(symbol) + [""]
        + _flow(symbol) + [""]
        + _reference(symbol) + [""]
        + _accumulation(symbol) + [""]
        + _shorts_block(symbol)
        + _quote_and_estimates_lines(symbol) + [""]
        + _news(symbol) + [""]
        + _cloud(symbol)
    )
    return gathered


def _research(symbol: str) -> list[str]:
    """The Analysis page's context: the measured gather plus prior research.

    Only the gather is cached; notes are re-read every time. See
    `_RESEARCH_TTL_SECONDS`.
    """
    import time

    hit = _research_cache.get(symbol)
    if hit is not None and time.monotonic() - hit[0] < _RESEARCH_TTL_SECONDS:
        gathered = hit[1]
    else:
        gathered = _gather_research(symbol)
        _research_cache[symbol] = (time.monotonic(), gathered)
        if len(_research_cache) > 32:
            oldest = min(_research_cache, key=lambda k: _research_cache[k][0])
            del _research_cache[oldest]

    prior = _prior_research(symbol)
    return gathered + [""] + prior if prior else gathered


# What a brief asks for. Owned here rather than typed by the browser: the
# button sends no prose, so the request cannot drift from the format the
# system prompt describes, and there is one place to change it.
_BRIEF_REQUEST = (
    "Write the brief for this ticker, in the sections given, from the CONTEXT "
    "above. Where a section has no evidence behind it, say so in one line "
    "rather than filling it."
)


def _prompt(req: AskRequest) -> str:
    """The user's question, prefixed with what they're looking at."""
    if req.mode == "swing_chat":
        return _swing_chat_prompt(req)
    if req.mode in ("research", "brief"):
        asked = _BRIEF_REQUEST if req.mode == "brief" else req.question
        if not req.symbol:
            return (
                "CONTEXT: no ticker set -- the user hasn't named one yet, so no "
                f"measurements were gathered.\n\n{asked}"
            )
        try:
            gathered = _research(req.symbol)
        except Exception as exc:
            logger.exception("research context failed for %s", req.symbol)
            gathered = [f"(context unavailable: {type(exc).__name__})"]
        return (
            f"CONTEXT (research on {req.symbol}, gathered by market_lab)\n"
            + "\n".join(gathered)
            + f"\n\n{asked}"
        )


    if not req.symbol:
        return req.question

    lines = [f"symbol: {req.symbol}", f"timeframe: {req.ktype or 'daily'}"]
    if req.lookback_days:
        lines.append(f"lookback: {req.lookback_days} days")
    if req.indicators:
        # Truncated: a card can carry 25+ indicators and the full list buries
        # the question without telling Claude much it can't re-derive.
        shown = ", ".join(req.indicators[:12])
        if len(req.indicators) > 12:
            shown += f", and {len(req.indicators) - 12} more"
        lines.append(f"indicators drawn: {shown}")

    block = "CONTEXT (the chart on screen)\n" + "\n".join(lines)

    try:
        measured = _measured(req.symbol, req.ktype or "daily", req.lookback_days or 380)
        block += "\n\nMEASURED (computed by market_lab, treat as ground truth)\n" + "\n".join(measured)
    except Exception as exc:
        logger.exception("claude digest failed for %s", req.symbol)
        block += f"\n\nMEASURED: unavailable ({type(exc).__name__})"

    return f"{block}\n\n{req.question}"


def _swing_chat_prompt(req: AskRequest) -> str:
    """A question about a swing plan: the plan on the first turn, a fresh NOW block on every turn.

    The first turn is the one without a session id -- a resumed session
    (after an idle reap) restores its earlier turns, plan included.
    """
    from market_lab.core.accumulation import market

    from . import swing_chat, swing_routes

    plan = swing_routes.plans_db.get(req.plan_id) if req.plan_id else None
    symbol = (plan["symbol"] if plan else (req.symbol or "")).strip().upper()
    if not symbol:
        return f"CONTEXT: no ticker selected, so no plan or measurements were gathered.\n\n{req.question}"
    if plan is None:
        latest = [p for p in swing_routes.plans_db.latest() if p["symbol"] == symbol]
        plan = swing_routes.plans_db.get(latest[0]["id"]) if latest else None

    market_name = swing_routes._MARKET[market(symbol)][1]
    if plan is not None:
        profile = plan["profile"]
    else:
        try:
            profile, market_name = swing_routes.measure(symbol)
        except Exception as exc:
            logger.exception("swing chat: no plan and no profile for %s", symbol)
            return f"CONTEXT: no plan for {symbol} and its price history failed ({type(exc).__name__}).\n\n{req.question}"
    return swing_chat.prompt(symbol, req.question, plan=plan, profile=profile, market_name=market_name,
                             first_turn=req.session_id is None)


def _sse(events: Iterator[dict]) -> Iterator[str]:
    for event in events:
        yield f"data: {json.dumps(event)}\n\n"


@router.get("/status")
def status() -> dict:
    return bridge.status()


def _turn_failed(event: dict) -> bool:
    """Whether a bridge event says the turn went wrong.

    Shared by the streaming route and `write_brief` so the two cannot drift
    on what counts as failure. The CLI reports failure two ways -- an
    `error` event, or `is_error` on the closing `done` -- and checking only
    the first once cached failed turns as settled research.
    """
    return event.get("type") == "error" or (
        event.get("type") == "done" and bool(event.get("is_error"))
    )


@dataclass
class BriefResult:
    symbol: str
    text: str
    saved: bool
    error: str | None = None
    duration_ms: int | None = None


def write_brief(symbol: str) -> BriefResult:
    """Write the structured brief for one ticker, without a browser.

    The same request the Research page's button makes -- same CONTEXT, same
    prompt, a fresh session so it gets the brief system prompt -- collected
    rather than streamed, for callers with nobody watching: the scheduled
    `watchlist_briefs` task. Saved as research only when the turn succeeded,
    exactly as the route does, so a half-written brief never becomes a note.
    """
    symbol = symbol.strip().upper()
    if not cli_available():
        return BriefResult(symbol=symbol, text="", saved=False,
                           error="the `claude` CLI is not on PATH")

    req = AskRequest(question="brief", mode="brief", symbol=symbol)
    parts: list[str] = []
    failed: str | None = None
    duration = None
    try:
        for event in bridge.ask(_prompt(req), session_id=None, mode="brief"):
            if event.get("type") == "text":
                parts.append(event.get("text", ""))
            elif _turn_failed(event):
                failed = str(event.get("error") or "the turn ended in an error")
            if event.get("type") == "done":
                duration = event.get("duration_ms")
    except ClaudeUnavailableError as exc:
        failed = str(exc)

    text = "".join(parts)
    if failed or not text.strip():
        return BriefResult(symbol=symbol, text=text, saved=False,
                           error=failed or "empty response", duration_ms=duration)
    try:
        research_db.add(symbol, req.question, text, price_at_ask=_last_close(symbol))
    except Exception as exc:
        logger.exception("could not store brief for %s", symbol)
        return BriefResult(symbol=symbol, text=text, saved=False,
                           error=f"written but not saved: {exc}", duration_ms=duration)
    return BriefResult(symbol=symbol, text=text, saved=True, duration_ms=duration)


@router.post("/ask")
def ask(req: AskRequest) -> StreamingResponse:
    if not cli_available():
        raise HTTPException(
            status_code=503,
            detail="the `claude` CLI is not on PATH -- install Claude Code to use this panel",
        )

    def stream() -> Iterator[str]:
        # Accumulated as it streams so the finished answer can be kept.
        # Research is only worth caching if it survives the session, and the
        # bridge tears its session down after a few idle minutes.
        parts: list[str] = []
        failed = False
        try:
            for event in bridge.ask(_prompt(req), session_id=req.session_id, mode=req.mode):
                if event.get("type") == "text":
                    parts.append(event.get("text", ""))
                elif _turn_failed(event):
                    failed = True
                yield from _sse([event])
        except ClaudeUnavailableError as exc:
            failed = True
            yield f"data: {json.dumps({'type': 'error', 'error': str(exc)})}\n\n"

        # Only research-mode answers, only with a ticker to key them to, and
        # never a turn that errored -- a half-streamed answer saved as
        # research would poison every later question about the name.
        if req.mode in ("research", "brief") and req.symbol and not failed:
            try:
                research_db.add(
                    req.symbol, req.question, "".join(parts),
                    price_at_ask=_last_close(req.symbol),
                )
            except Exception:
                logger.exception("could not store research for %s", req.symbol)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        # nginx and friends buffer SSE into uselessness without this.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/reset")
def reset(session_id: str) -> dict:
    """End a conversation and free its subprocess."""
    bridge.reset(session_id)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Research notes -- reading and curating what has been cached
# ---------------------------------------------------------------------------


@router.get("/research-notes")
def list_research_notes(symbol: str) -> dict:
    """Everything cached for one ticker, newest first.

    Answers come back whole. The truncation in `format_for_context` exists to
    bound a *prompt*; a reader looking at their own saved research should see
    all of it.
    """
    symbol = symbol.strip().upper()
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    notes = research_db.list(symbol)
    return {"symbol": symbol, "count": len(notes), "notes": notes,
            "context_limit": CONTEXT_NOTE_LIMIT}


@router.patch("/research-notes/{note_id}")
def pin_research_note(note_id: int, pinned: bool) -> dict:
    """Pin or unpin a note.

    Pinned notes are chosen for the next prompt ahead of recent ones, so this
    is how one conclusion worth keeping survives a run of quick questions.
    """
    if not research_db.set_pinned(note_id, pinned):
        raise HTTPException(status_code=404, detail="no such note")
    return {"id": note_id, "pinned": pinned}


@router.delete("/research-notes/{note_id}")
def delete_research_note(note_id: int) -> dict:
    """Delete one note.

    Necessary rather than a convenience: a wrong conclusion that keeps being
    fed back into the context is worse than no cache at all.
    """
    if not research_db.delete(note_id):
        raise HTTPException(status_code=404, detail="no such note")
    return {"id": note_id, "deleted": True}


@router.delete("/research-notes")
def clear_research_notes(symbol: str) -> dict:
    symbol = symbol.strip().upper()
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    return {"symbol": symbol, "deleted": research_db.clear(symbol)}
