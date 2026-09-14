"""Faithful port of Zeiierman's "Neural Weight Oscillator" Pine Script
indicator (© Zeiierman, CC BY-NC-SA 4.0 --
https://creativecommons.org/licenses/by-nc-sa/4.0/).

A 0-100 oscillator built from three normalised components -- Trend, Mean
Reversion and Momentum -- combined by a Best-Worst Method weighting, with an
online-trained linear layer on top and signal dots at oscillator/signal-line
crossovers.

**What the source calls this, and what it is.** Four things about the script
are worth stating plainly, because the published description does not and
because each one changes how the output should be read:

* **"Neural" is a three-input linear model.** `pred = w·[trend, mean,
  momentum] + b`, with no hidden layer and no nonlinearity, trained with Adam
  against a Huber loss. It reaches the oscillator by **two** paths, and
  reading only the first badly understates it: the line blend is capped at
  `0.30 x 1 x 0.25 = 0.075`, worth at most 7.5 oscillator points -- but the
  feature amplifiers, confined to `[0.70, 1.30]`, are worth up to
  `0.30 x 50 x sum(weights) = 15` points on their own. Measured on AAPL daily
  the learned layer moves the line by a median of 6.8 points and a maximum of
  15.5. It is not a rounding error; see `docs/neural_weight_oscillator.md`.
* **At the default inputs this is mostly a trend oscillator.** Solving the BWM
  at Best=Trend / Worst=Momentum with the shipped ratios gives weights
  0.635 / 0.259 / 0.106. The reversal character comes entirely from the
  `<30` / `>70` gate on the *signals*, not from the oscillator.
* **RSI enters twice with opposite signs.** `mean_reversion` carries
  `0.5·(100−rsi)` and `momentum` carries `0.35·rsi`, so at the default weights
  the momentum term cancels 29% of the mean-reversion term. `trendSlope` and
  the momentum component's `emaMomentum` are also the *same* quantity under
  two normalisations. BWM presumes independent criteria; two of these three
  share inputs.
* **The "sweep" does not sweep a 10-bar low.** The source writes
  `low < low[10] and close > low[10]`, where `low[10]` is the low of the
  single bar ten bars ago -- not `ta.lowest(low, 10)`. It is a reclaim of one
  arbitrary reference bar. `sweep_mode` carries both readings rather than
  picking one; see `_sweep_flags`.

Distinct from the three detectors it sits nearest:

- `core.divergence` compares price against an oscillator across swing pivots.
  This produces the oscillator itself and never looks at pivots.
- `core.trend_matrix` is the other BigBeluga-style Pine port here, but it is a
  structure state machine emitting flips, not a bounded oscillator.
- `core.sfp_liquidity` also keys off a swept level reclaimed on the close, but
  from *confirmed swing pivots* with `find_swings`' centred-window lag. The
  gate here is a rolling bar offset with no confirmation lag at all, which is
  why it is reproduced rather than swapped for the repo's own detector.

Covers: the three component scores, the BWM weight solve and its consistency
error, the adaptive training layer (memory, Huber loss, Adam), the feature
amplifiers and line blend, the oscillator, signal line and histogram, and the
bull/bear signal conditions.

Not ported: the BWM guide table, the layered gradient fills and every colour
input -- presentation the chart layer owns. `bwmError` is computed *and
returned* here, unlike the source, which calculates it and never uses it.

Simplifications from the original script:

* Pine's `ta.ema` seeds from an SMA of the first `length` values; this uses
  the repo's `indicators.ema` (`ewm(adjust=False)`, seeded on the first
  value), so the first few bars of every EMA differ slightly before
  converging. Matching the repo's own EMA was judged more useful than
  matching Pine's warm-up.
* `array.sort` has unspecified tie order in Pine; the batch here is built with
  a stable `sorted(...)`, so the Adam trajectory is deterministic.

**This module carries the repo's first bar-by-bar fitted model.** Everywhere
else -- `sr_map`, `waves`, `screener.scoring` -- weights are hand-set and the
docstring says so. The inverse disclosure is owed here: these weights *are*
fitted, online, and that has a cost. The trained state carries forward from
whatever bar the frame starts at, so **the oscillator's value on a given date
depends on how much history was loaded**; two lookbacks disagree on the same
bar. `use_training=False` is the reproducible configuration.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.indicators import ema, rsi, sma

# Pine `input` defaults live on the function signatures; these are the
# script's hardcoded constants, which it exposes nowhere.
_RSI_LEN = 14
_ATR_LEN = 14
_MOMENTUM_LEN = 20

_WARMUP_BARS = 100
_TARGET_LEN = 3
_MEMORY_SIZE = 150
_BATCH_SIZE = 20

_LR = 0.01
_HUBER_D = 0.01
_BETA1 = 0.9
_BETA2 = 0.999
_EPS = 1e-8

_AI_CENTER_LEN = 100
_HIST_SMOOTH = 3

# The signal gate's zone bounds and the sweep's bar offset, all hardcoded in
# the source.
_BULL_ZONE = 30.0
_BEAR_ZONE = 70.0
_SWEEP_OFFSET = 10
_SWEEP_LOOKBACK = 10

_CRITERIA = ("Trend", "Mean Reversion", "Momentum")


@dataclass(kw_only=True)
class BwmWeights:
    """The solved Best-Worst weights, and how self-consistent the inputs were."""

    trend: float
    mean_reversion: float
    momentum: float
    # Max deviation of the solved weights from the stated ratios. The source
    # computes this and then never reads it, so a self-contradictory
    # Best/Worst setup silently yields nonsense weights; it is returned here.
    consistency_error: float

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.trend, self.mean_reversion, self.momentum)


@dataclass(kw_only=True)
class NwoComponents:
    """The three 0-100 component scores, per bar."""

    trend: pd.Series
    mean_reversion: pd.Series
    momentum: pd.Series


@dataclass(kw_only=True)
class NwoResult:
    oscillator: pd.Series
    signal_line: pd.Series
    histogram: pd.Series  # centred on zero, unlike the source's 50-based plot
    components: NwoComponents
    weights: BwmWeights
    bull_signal: pd.Series
    bear_signal: pd.Series
    # The four trained parameters per bar, or None when training was off.
    # Kept so the ablation can say how far the learned layer actually moved
    # things rather than taking the 7.5% ceiling on trust.
    learned: pd.DataFrame | None = None
    detail: dict = field(default_factory=dict)


# ----------------------------------------------------------------- helpers
#
# Private by repo precedent: `fibonacci.band_fit` lives beside its caller and
# the clamps elsewhere are inline. These get hoisted into `indicators.py` the
# day a second module wants them, not before.


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(x, hi))


def _normalize(series: pd.Series, lo: float, hi: float) -> pd.Series:
    """Pine's `normalize`: map `[lo, hi]` onto 0-100 and clamp outside it."""
    if hi == lo:
        return pd.Series(50.0, index=series.index)
    return ((series - lo) / (hi - lo) * 100.0).clip(0.0, 100.0)


def _roc(series: pd.Series, length: int) -> pd.Series:
    """`close / close[length] - 1`. Not `indicators.daily_returns`, which is
    `pct_change()` with no period and is committed to meaning one bar."""
    return series / series.shift(length) - 1.0


def _rolling_stdev(series: pd.Series, length: int) -> pd.Series:
    """Pine's `ta.stdev` is the *population* standard deviation; pandas
    defaults to the sample one. `ddof=0` is the whole point of this wrapper."""
    return series.rolling(window=length, min_periods=length).std(ddof=0)


# --------------------------------------------------------------------- BWM


def _criterion_index(name: str) -> int:
    try:
        return _CRITERIA.index(name)
    except ValueError as exc:
        raise ValueError(f"criterion must be one of {_CRITERIA}, got {name!r}") from exc


def solve_bwm(
    best_to_others: tuple[float, float, float],
    relative_to_worst: tuple[float, float, float],
    *,
    best: str = "Trend",
    worst: str = "Momentum",
) -> BwmWeights:
    """Solve the Best-Worst weights the way the source does.

    **This is not Rezaei's Best-Worst Method.** The published BWM solves a
    minimax program; the script uses the closed form
    `sqrt((a_BW / bo_i) * ow_i)`, normalised. The approximation is kept
    because the point is to reproduce the indicator, but it should not be
    described as the method it is named after.

    The best criterion's own Best-to-Others entry and the worst criterion's
    own Relative-to-Worst entry are forced to 1, exactly as the source does
    with its two `array.set` calls -- so a user who leaves them at another
    value gets the same weights the chart would show, rather than a different
    answer from the same inputs.
    """
    bo = list(best_to_others)
    ow = list(relative_to_worst)
    best_idx = _criterion_index(best)
    worst_idx = _criterion_index(worst)
    bo[best_idx] = 1.0
    ow[worst_idx] = 1.0

    if any(v <= 0 for v in bo) or any(v <= 0 for v in ow):
        raise ValueError("BWM comparison values must be positive")

    a_bw = bo[worst_idx]
    rel = [math.sqrt((a_bw / bo[i]) * ow[i]) for i in range(3)]
    total = sum(rel)
    weights = [r / total for r in rel]

    # The source's `bwmObjective`, reproduced so the number can be reported.
    w_best, w_worst = weights[best_idx], weights[worst_idx]
    error = 0.0
    for i in range(3):
        error = max(
            error,
            abs((w_best / weights[i]) - bo[i]),
            abs((weights[i] / w_worst) - ow[i]),
        )

    return BwmWeights(
        trend=weights[0],
        mean_reversion=weights[1],
        momentum=weights[2],
        consistency_error=error,
    )


# -------------------------------------------------------------- components


def compute_components(
    df: pd.DataFrame,
    *,
    fast: int = 20,
    slow: int = 100,
    rsi_len: int = _RSI_LEN,
    atr_len: int = _ATR_LEN,
    momentum_len: int = _MOMENTUM_LEN,
) -> NwoComponents:
    """The three 0-100 scores, exactly as the source computes them.

    Note that `trend` and `momentum` both contain `(emaFast - emaFast[1]) /
    atr` -- raw in the first, normalised to a +-0.5 band in the second -- and
    that `rsi` appears in `mean_reversion` inverted and in `momentum` upright.
    The components are not independent, which is worth knowing before
    weighting them as if they were.
    """
    close = df["close"]
    ema_fast = ema(close, fast)
    ema_slow = ema(close, slow)
    atr_series = compute_atr(df, window=atr_len)
    rsi_series = rsi(close, rsi_len)

    # Trend: EMA spread plus EMA slope, both in ATR.
    ema_slope = (ema_fast - ema_fast.shift(1)) / atr_series
    trend_raw = (ema_fast - ema_slow) / atr_series + ema_slope
    trend_score = _normalize(trend_raw, -2.5, 2.5)

    # Mean reversion: inverted RSI and an inverted z-score, evenly blended.
    basis = sma(close, momentum_len)
    dev = _rolling_stdev(close, momentum_len)
    z = ((close - basis) / dev).where(dev != 0, 0.0)
    mean_score = (100.0 - rsi_series) * 0.5 + _normalize(-z, -2.5, 2.5) * 0.5

    # Momentum: rate of change, RSI upright, and the same EMA slope again.
    roc_norm = _normalize(_roc(close, momentum_len), -0.05, 0.05)
    ema_momentum = _normalize(ema_slope, -0.5, 0.5)
    momentum_score = roc_norm * 0.45 + rsi_series * 0.35 + ema_momentum * 0.20

    return NwoComponents(
        trend=trend_score, mean_reversion=mean_score, momentum=momentum_score
    )


def _sweep_flags(df: pd.DataFrame, mode: str) -> tuple[pd.Series, pd.Series]:
    """The bull/bear sweep gates, under whichever reading of the source.

    `"literal"` reproduces the script: `low < low[10] and close > low[10]`,
    where `low[10]` is the low of the *single bar* ten bars back. `"rolling"`
    is what that phrasing is usually meant to say -- a dip below the lowest
    low of the last ten bars, reclaimed on the close. They are genuinely
    different conditions and the difference is measurable, so both ship.
    """
    if mode == "off":
        always = pd.Series(True, index=df.index)
        return always, always

    if mode == "literal":
        bull_ref = df["low"].shift(_SWEEP_OFFSET)
        bear_ref = df["high"].shift(_SWEEP_OFFSET)
    elif mode == "rolling":
        # Excludes the current bar, or `low < ref` could never be true.
        bull_ref = df["low"].rolling(_SWEEP_OFFSET).min().shift(1)
        bear_ref = df["high"].rolling(_SWEEP_OFFSET).max().shift(1)
    else:
        raise ValueError(f"sweep_mode must be 'literal', 'rolling' or 'off', got {mode!r}")

    bull_now = (df["low"] < bull_ref) & (df["close"] > bull_ref)
    bear_now = (df["high"] > bear_ref) & (df["close"] < bear_ref)

    # Pine's `ta.barssince(cond) <= 10`: the gate stays open for ten bars
    # after a sweep. `barssince` is `na` before the first occurrence and a
    # comparison against `na` is false, hence `fillna(False)`.
    def _recent(flags: pd.Series) -> pd.Series:
        return flags.rolling(_SWEEP_LOOKBACK + 1, min_periods=1).max().fillna(0).astype(bool)

    return _recent(bull_now), _recent(bear_now)


def _adam_step(w: float, grad: float, m: float, v: float, step: int) -> tuple[float, float, float]:
    m = _BETA1 * m + (1.0 - _BETA1) * grad
    v = _BETA2 * v + (1.0 - _BETA2) * grad * grad
    m_hat = m / (1.0 - _BETA1**step)
    v_hat = v / (1.0 - _BETA2**step)
    return w - _LR * m_hat / (math.sqrt(v_hat) + _EPS), m, v


def compute_nwo(
    df: pd.DataFrame,
    *,
    fast: int = 20,
    slow: int = 100,
    smoothing: int = 5,
    signal_len: int = 9,
    best: str = "Trend",
    worst: str = "Momentum",
    best_to_others: tuple[float, float, float] = (1.0, 3.0, 6.0),
    relative_to_worst: tuple[float, float, float] = (6.0, 3.0, 1.0),
    use_training: bool = True,
    learn_influence: float = 0.30,
    line_influence: float = 0.25,
    sweep_mode: str = "literal",
    require_zone: bool = True,
) -> NwoResult | None:
    """The full oscillator, signal line, histogram and signals.

    Returns None on a frame too short to warm the slow EMA.

    Args:
        use_training: the adaptive layer. **False is the reproducible
            setting** -- with it on, the trained state carries from the
            frame's first bar, so the same date computed from two different
            lookbacks gives two different values.
        sweep_mode: "literal" | "rolling" | "off" -- see `_sweep_flags`.
        require_zone: whether a signal needs `osc < 30` / `osc > 70`. The
            source always requires it; its published description never
            mentions it, which is why this is a parameter.
    """
    if df is None or df.empty or len(df) < slow + _MOMENTUM_LEN:
        return None

    weights = solve_bwm(best_to_others, relative_to_worst, best=best, worst=worst)
    components = compute_components(df, fast=fast, slow=slow, momentum_len=_MOMENTUM_LEN)

    # Features are the scores re-centred to [-1, 1].
    trend_f = ((components.trend - 50.0) / 50.0).to_numpy(dtype=float)
    mean_f = ((components.mean_reversion - 50.0) / 50.0).to_numpy(dtype=float)
    mom_f = ((components.momentum - 50.0) / 50.0).to_numpy(dtype=float)

    close = df["close"].to_numpy(dtype=float)
    atr_arr = compute_atr(df, window=_ATR_LEN).to_numpy(dtype=float)
    n = len(df)

    # Bar-by-bar, matching the Pine `var` state machine -- the same loop shape
    # as `smc_luxalgo._leg_series` and `trend_matrix.compute_trend_matrix`.
    # The training is inherently sequential, so this cannot be vectorised
    # without changing what it computes.
    tw = [0.01, 0.01, 0.01]  # trend, mean, momentum
    tb = 0.0
    adam_m = [0.0, 0.0, 0.0, 0.0]
    adam_v = [0.0, 0.0, 0.0, 0.0]
    step = 0
    memory: list[tuple[float, float, float, float, float]] = []  # score, t, m, mo, target

    osc_arr = np.full(n, np.nan)
    base_ema = np.nan
    ai_center = np.nan
    learned_rows = np.full((n, 4), np.nan)

    alpha_smooth = 2.0 / (smoothing + 1.0)
    alpha_center = 2.0 / (_AI_CENTER_LEN + 1.0)
    blend = learn_influence if use_training else 0.0

    for i in range(n):
        if not (np.isfinite(trend_f[i]) and np.isfinite(mean_f[i]) and np.isfinite(mom_f[i])):
            continue

        # --- the training sample, if this bar can produce one. Features are
        # from `_TARGET_LEN` bars back and the target is the return since, so
        # everything is knowable now: causal, though path-dependent.
        if use_training and i > _WARMUP_BARS and i >= _TARGET_LEN:
            j = i - _TARGET_LEN
            past_close = close[j]
            target = close[i] / past_close - 1.0 if past_close else np.nan
            quality = max(atr_arr[j] / past_close, 1e-6) if past_close else np.nan
            if (
                np.isfinite(trend_f[j])
                and np.isfinite(mean_f[j])
                and np.isfinite(mom_f[j])
                and np.isfinite(target)
                and np.isfinite(quality)
            ):
                direction = 1.0 if target > 0 else (-1.0 if target < 0 else 0.0)
                memory.append((abs(target) / quality, trend_f[j], mean_f[j], mom_f[j], direction))
                while len(memory) > _MEMORY_SIZE:
                    memory.pop(0)

        # --- one pass of Adam over the strongest samples in memory. The
        # source re-sorts and retrains every bar, so the model is fitted
        # repeatedly to the same outliers; that is reproduced, not corrected.
        if use_training and len(memory) >= _BATCH_SIZE:
            batch = sorted(memory, key=lambda s: s[0], reverse=True)[:_BATCH_SIZE]
            for score, s_t, s_m, s_mo, s_target in batch:
                pred = tw[0] * s_t + tw[1] * s_m + tw[2] * s_mo + tb
                err = pred - s_target
                abs_err = abs(err)
                grad_err = err if abs_err <= _HUBER_D else _HUBER_D * math.copysign(1.0, err)
                grads = (grad_err * s_t, grad_err * s_m, grad_err * s_mo, grad_err)
                step += 1
                for k in range(3):
                    tw[k], adam_m[k], adam_v[k] = _adam_step(
                        tw[k], grads[k], adam_m[k], adam_v[k], step
                    )
                tb, adam_m[3], adam_v[3] = _adam_step(tb, grads[3], adam_m[3], adam_v[3], step)

        learned_rows[i] = (tw[0], tw[1], tw[2], tb)

        # --- amplification and the learned line contribution
        safe_max = max(max(abs(w) for w in tw), 1e-4)
        amplifiers = [1.0 + (w / safe_max) * blend for w in tw]

        ai_raw = tw[0] * trend_f[i] + tw[1] * mean_f[i] + tw[2] * mom_f[i] + tb
        ai_center = ai_raw if not np.isfinite(ai_center) else alpha_center * ai_raw + (1 - alpha_center) * ai_center
        ai_pred = ai_raw - ai_center
        ai_osc = 50.0 + _clamp(ai_pred * 50.0, -50.0, 50.0)
        ai_strength = _clamp(abs(ai_pred) * 3.0, 0.0, 1.0)
        line_blend = blend * ai_strength * line_influence

        # --- the oscillator itself
        raw = 50.0
        for score_i, (feature_score, weight, amp) in enumerate(
            zip(
                (components.trend.iloc[i], components.mean_reversion.iloc[i], components.momentum.iloc[i]),
                weights.as_tuple(),
                amplifiers,
            )
        ):
            raw += (float(feature_score) - 50.0) * weight * amp

        base_ema = raw if not np.isfinite(base_ema) else alpha_smooth * raw + (1 - alpha_smooth) * base_ema
        osc_arr[i] = _clamp(base_ema * (1.0 - line_blend) + ai_osc * line_blend, 0.0, 100.0)

    oscillator = pd.Series(osc_arr, index=df.index)
    signal_line = ema(oscillator, signal_len)
    histogram = ema(oscillator - signal_line, _HIST_SMOOTH)

    bull_sweep, bear_sweep = _sweep_flags(df, sweep_mode)
    prev_osc, prev_sig = oscillator.shift(1), signal_line.shift(1)
    crossed_up = (oscillator > signal_line) & (prev_osc <= prev_sig)
    crossed_down = (oscillator < signal_line) & (prev_osc >= prev_sig)

    bull = crossed_up & bull_sweep
    bear = crossed_down & bear_sweep
    if require_zone:
        bull &= oscillator < _BULL_ZONE
        bear &= oscillator > _BEAR_ZONE

    return NwoResult(
        oscillator=oscillator,
        signal_line=signal_line,
        histogram=histogram,
        components=components,
        weights=weights,
        bull_signal=bull.fillna(False),
        bear_signal=bear.fillna(False),
        learned=(
            pd.DataFrame(learned_rows, index=df.index, columns=["w_trend", "w_mean", "w_momentum", "bias"])
            if use_training
            else None
        ),
        detail={"sweep_mode": sweep_mode, "require_zone": require_zone, "use_training": use_training},
    )
