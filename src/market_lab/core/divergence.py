"""Divergence between price and an oscillator.

The four shapes traders use, in the vocabulary they use for them:

    regular bullish   price lower low    oscillator higher low    reversal up
    regular bearish   price higher high  oscillator lower high    reversal down
    hidden  bullish   price higher low   oscillator lower low     continuation up
    hidden  bearish   price lower high   oscillator higher high   continuation down

Regular is the trend running out of breath; hidden is the trend catching its
second wind after a pullback. The same geometry mirrored, arguing opposite
things -- which is why they must never be collapsed into one "divergence"
flag.

**On CVD the words change.** Against order flow, a regular divergence is
*exhaustion* (price made the new extreme on less delta, so the move is out of
fuel) and a hidden one is *absorption* (delta pushed harder and price refused,
so someone is soaking it up). Identical shapes, a different claim, and
`reading` carries whichever applies.

Two honest limits, both inherited and neither fixable here:

* **Pivots are highs and lows; oscillators come off the close.**
  `structure.find_swings` marks a swing high at the bar's `high`, while RSI and
  friends are computed from `close`. Comparing them mixes sources. Every
  charting package does the same, and the alternative -- comparing closes at
  the pivot bars -- stops matching what a trader sees on screen, so this
  follows the convention and says so rather than leaving it to be
  rediscovered.
* **A divergence is confirmed late.** `find_swings` uses a centered window, so
  the last `lookback` bars can never be a pivot; the second leg is only
  visible some bars after it printed. `bars_since` carries that lag, and no
  caller should present a divergence without it.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .structure import SwingPoint, find_swings

# Adjacent pivots are noise: two highs four bars apart are one wiggle, and
# every wiggle would produce a divergence. Measured on the watchlist, dropping
# this floor roughly doubles the count without adding a single pair anyone
# would draw by hand.
_MIN_BARS_APART = 8

# Past this the two legs are not one argument. A high in March and a high in
# September are not "the same swing failing to confirm", they are two
# different markets.
_MAX_BARS_APART = 60

# CVD is order flow, so its divergences carry the order-flow words.
_READINGS = {
    ("regular", False): "reversal",
    ("hidden", False): "continuation",
    ("regular", True): "exhaustion",
    ("hidden", True): "absorption",
}
_FLOW_OSCILLATORS = {"cvd", "obv"}


@dataclass(kw_only=True)
class Divergence:
    oscillator: str  # "rsi" | "macd" | "cvd" | "obv" | "stoch" | "mfi"
    kind: str  # "regular" | "hidden"
    direction: str  # "bullish" | "bearish"
    # What the shape claims. "reversal"/"continuation" for a momentum
    # oscillator; "exhaustion"/"absorption" for a flow one.
    reading: str

    prior_date: object
    prior_price: float
    prior_value: float
    recent_date: object
    recent_price: float
    recent_value: float

    bars_apart: int
    price_change_pct: float
    osc_change: float
    # Bars between the second pivot and the frame's last bar -- how long ago
    # this became knowable. Never zero at the default lookback.
    bars_since: int


def _pairs(swings: list[SwingPoint], want: str) -> list[tuple[SwingPoint, SwingPoint]]:
    """Consecutive same-type pivots, oldest pair first.

    `find_swings` guarantees strict H/L alternation, so same-type pivots are
    always two apart in the list.
    """
    same = [s for s in swings if s.type == want]
    return list(zip(same, same[1:]))


def find_divergences(
    df: pd.DataFrame,
    oscillator: pd.Series,
    *,
    name: str,
    swings: list[SwingPoint] | None = None,
    kinds: tuple[str, ...] = ("regular", "hidden"),
    min_bars_apart: int = _MIN_BARS_APART,
    max_bars_apart: int = _MAX_BARS_APART,
    swing_lookback: int = 3,
) -> list[Divergence]:
    """Divergences between `df`'s swing pivots and `oscillator`, oldest first.

    Takes the oscillator as a Series the caller already computed, matching
    `liquidity.find_liquidity_levels`' treatment of swings: `chart_service`
    computes RSI and MACD for its panels anyway, and recomputing them here
    would double the work and risk disagreeing with what is drawn.

    Args:
        oscillator: any series on `df`'s index. For MACD pass the **line**,
            not the histogram -- the histogram is a derivative and crosses
            constantly, so it diverges from price almost everywhere, which is
            not what the term means.
        name: how to label it, and what decides the `reading` vocabulary --
            "cvd" and "obv" get the order-flow words.
        kinds: which shapes to look for. Regular and hidden argue opposite
            things, so a caller wanting only reversals should ask for only
            regular rather than filtering afterwards.
    """
    if df.empty or oscillator is None or oscillator.empty:
        return []

    if swings is None:
        swings = find_swings(df, lookback=swing_lookback)
    if len(swings) < 3:
        return []

    positions = {stamp: i for i, stamp in enumerate(df.index)}
    last_i = len(df) - 1
    flow = name in _FLOW_OSCILLATORS

    found: list[Divergence] = []
    for direction, want in (("bearish", "H"), ("bullish", "L")):
        for prior, recent in _pairs(swings, want):
            a, b = positions.get(prior.date), positions.get(recent.date)
            if a is None or b is None:
                continue
            gap = b - a
            if gap < min_bars_apart or gap > max_bars_apart:
                continue

            try:
                prior_value = float(oscillator.loc[prior.date])
                recent_value = float(oscillator.loc[recent.date])
            except (KeyError, TypeError, ValueError):
                continue
            if prior_value != prior_value or recent_value != recent_value:  # NaN
                continue

            price_up = recent.price > prior.price
            osc_up = recent_value > prior_value
            if price_up == osc_up:
                continue  # they agree -- no divergence of any kind

            # Which shape it is comes down to whether *price* made the more
            # extreme swing. Price extreme + oscillator refusing = regular;
            # the oscillator extreme + price refusing = hidden.
            price_extreme = price_up if direction == "bearish" else not price_up
            kind = "regular" if price_extreme else "hidden"
            if kind not in kinds:
                continue

            found.append(
                Divergence(
                    oscillator=name,
                    kind=kind,
                    direction=direction,
                    reading=_READINGS[(kind, flow)],
                    prior_date=prior.date,
                    prior_price=float(prior.price),
                    prior_value=prior_value,
                    recent_date=recent.date,
                    recent_price=float(recent.price),
                    recent_value=recent_value,
                    bars_apart=gap,
                    price_change_pct=(
                        (recent.price - prior.price) / prior.price * 100.0
                        if prior.price
                        else 0.0
                    ),
                    osc_change=recent_value - prior_value,
                    bars_since=last_i - b,
                )
            )

    found.sort(key=lambda d: d.recent_date)
    return found


@dataclass(kw_only=True)
class DivergenceCluster:
    """One pivot pair, and every oscillator that diverged across it.

    Measured across the watchlist over two years: **38% of divergence pairs
    appear on exactly one oscillator** and only 9% on five or more, while
    every one of 63 tickers had a divergence somewhere. So `agreement` is how
    you tell a rare observation from the near-universal one.

    **It is not an edge, and that was measured too.** Backtested on the
    intraday horizon, requiring more agreement moves the hit rate 48.8% (one
    oscillator, 640 trades) to 50.6% (five, 176 trades) -- 1.8 points for 72%
    of the sample, comfortably inside noise. The standard advice to confirm a
    divergence with a second indicator is not supported here. Report
    agreement as rarity; do not sell it as confidence.
    """

    prior_date: object
    recent_date: object
    kind: str
    direction: str
    reading: str
    oscillators: list[str]
    agreement: int  # how many of the six agree on this exact pair
    bars_since: int
    price_change_pct: float


def cluster_divergences(divergences: list[Divergence]) -> list[DivergenceCluster]:
    """Group divergences agreeing on the same pivot pair, strongest first.

    Grouped on `(prior_date, recent_date, kind, direction)` -- the same two
    swings making the same argument. Two oscillators diverging on different
    pairs are two observations, not agreement, and collapsing them would
    manufacture confluence that is not there.
    """
    buckets: dict[tuple, list[Divergence]] = {}
    for d in divergences:
        buckets.setdefault((d.prior_date, d.recent_date, d.kind, d.direction), []).append(d)

    clusters = [
        DivergenceCluster(
            prior_date=key[0],
            recent_date=key[1],
            kind=key[2],
            direction=key[3],
            # Flow oscillators name it differently; when a cluster mixes
            # momentum and flow the momentum word wins, since it is the one
            # most readers expect. The members carry their own `reading`.
            reading=next(
                (d.reading for d in members if d.oscillator not in _FLOW_OSCILLATORS),
                members[0].reading,
            ),
            oscillators=sorted(d.oscillator for d in members),
            agreement=len(members),
            bars_since=min(d.bars_since for d in members),
            price_change_pct=members[0].price_change_pct,
        )
        for key, members in buckets.items()
    ]
    clusters.sort(key=lambda c: (c.recent_date, c.agreement), reverse=True)
    return clusters


def oscillator_series(df: pd.DataFrame, name: str) -> pd.Series | None:
    """The named oscillator computed off `df`, or None if it cannot be.

    A convenience for callers that want all six without repeating the
    per-indicator argument shapes -- `rsi` takes a Series, `mfi` takes the
    frame, `macd` returns three columns of which only one is wanted.
    """
    from .indicators import (
        cumulative_volume_delta,
        macd,
        mfi,
        obv,
        rsi,
        stochastic,
        volume_delta,
    )

    try:
        if name == "rsi":
            return rsi(df["close"])
        if name == "macd":
            # The line. See `find_divergences`' note on the histogram.
            return macd(df["close"])["macd"]
        if name == "cvd":
            # `anchor=None` -- never reset. A session-anchored CVD zeroes each
            # morning, which makes a comparison between pivots days apart
            # meaningless: the second leg would be measured from a different
            # origin than the first.
            delta = volume_delta(
                volume=df["volume"], close=df["close"], high=df["high"], low=df["low"],
            )
            return cumulative_volume_delta(delta, anchor=None)
        if name == "obv":
            return obv(df)
        if name == "stoch":
            return stochastic(df)["k"]
        if name == "mfi":
            return mfi(df)
    except Exception:
        return None
    return None


OSCILLATORS = ("rsi", "macd", "cvd", "obv", "stoch", "mfi")
