# Candlestick Effect Scoring Method

This document explains the scoring algorithm used to assign each candlestick pattern an effectiveness score in the range `[-100, 100]`.

## Goal

The score combines:

- directional consistency (`directional_win_rate`)
- expected-direction return strength (`avg_signal_aligned_return_pct`)

So a pattern that is both consistent and strong gets a high positive score, while a pattern that tends to fail gets a negative score.

## Inputs

For each pattern:

- `w = directional_win_rate` (in `[0, 1]`)
- `r = avg_signal_aligned_return_pct` (percentage points, can be negative)

## Formula

1. Return-strength component (bounded with `tanh`):

   `return_component = 60 * tanh(r / 2)`

2. Consistency component (mapped from `[0, 1]` to `[-40, 40]`):

   `consistency_component = 40 * ((w - 0.5) / 0.5)`

3. Combine and clamp:

   `raw_score = return_component + consistency_component`

   `effect_score = max(-100, min(100, raw_score))`

## Why this works

- `tanh` prevents a few extreme returns from dominating rankings.
- Win rate gives a strong penalty to inconsistent patterns.
- Weights (`60` and `40`) balance magnitude and consistency.
- Clamping guarantees the final score is always in `[-100, 100]`.

## Interpretation

- `+70` to `+100`: strong and reliable signal
- `+20` to `+70`: positive edge, moderate confidence
- `-20` to `+20`: weak or mixed edge
- `-70` to `-20`: consistently poor signal
- `-100` to `-70`: strongly adverse signal

## Implementation reference

The implemented method lives in:

- `CandlestickPivotLevelProbabilityAnalyzer._compute_effect_score`
- File: `pattern_finder/candlestick_pivot_level_probabilities.py`
