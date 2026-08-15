# Pattern Effectiveness CSV Columns

This file documents the columns produced by the candlestick pattern effectiveness analysis in [candlestick_pivot_level_probabilities.py](/Users/psharma/Documents/personal/finance/pattern_finder/candlestick_pivot_level_probabilities.py).

The CSV is typically created from the `pattern_effectiveness` or `pattern_effectiveness_robust` DataFrame in Cell 17 of [notebooks/candlesticks.ipynb](/Users/psharma/Documents/personal/finance/notebooks/candlesticks.ipynb).

For the full scoring method and formula, see [scoring.md](/Users/psharma/Documents/personal/finance/pattern_finder/scoring.md).

## Column Definitions

### `pattern_name`
The candlestick pattern being evaluated.

Examples: `Morning Star`, `Bullish Engulfing`, `Doji`.

### `signal_type`
The expected direction of the pattern.

- `bullish`: the pattern is expected to be followed by an upward move
- `bearish`: the pattern is expected to be followed by a downward move
- `neutral`: the pattern is treated as a movement or indecision signal rather than a directional one

### `sample_count`
The number of historical occurrences of that pattern included in the calculation.

Higher values usually make the ranking more reliable. Very small sample counts can produce noisy results.

### `effect_score`
A bounded composite score in the range `[-100, 100]` that summarizes pattern effectiveness.

Interpretation:
- near `+100`: very strong and consistent follow-through in the expected direction
- near `0`: weak or mixed edge
- near `-100`: strong tendency to move against the expected direction

Construction:
- combines `avg_signal_aligned_return_pct` (magnitude of aligned move) and `directional_win_rate` (consistency)
- uses a `tanh` transform on aligned return so extreme returns do not dominate
- clamps final values to `[-100, 100]`

### `directional_win_rate`
The share of occurrences where the next trading session moved in the pattern's expected direction.

Examples:
- for a bullish pattern, this is the fraction of cases where the next-session return was positive
- for a bearish pattern, this is the fraction of cases where the next-session return was negative
- for a neutral pattern, this is the fraction of cases where the absolute next-session move was positive, which is usually `1.0` unless the next session was flat

### `avg_next_session_return_pct`
The average next-session return, in percent, from the signal-day close to the next-session close.

This keeps the market's actual sign:
- positive means the stock rose on average
- negative means the stock fell on average

Formula:

`((next_session_close / signal_close) - 1) * 100`

### `avg_abs_next_session_return_pct`
The average absolute size of the next-session move, in percent.

This ignores direction and measures only magnitude.

Examples:
- `+1.2%` contributes `1.2`
- `-1.2%` also contributes `1.2`

### `avg_signal_aligned_return_pct`
The average next-session return after converting it into the pattern's expected direction.

This is the main effectiveness score used to rank patterns.

Interpretation:
- bullish pattern: unchanged from the raw return
- bearish pattern: sign is flipped, so a successful downward move becomes positive
- neutral pattern: absolute return is used

Examples:
- bullish pattern followed by `+1.2%` contributes `+1.2`
- bullish pattern followed by `-1.2%` contributes `-1.2`
- bearish pattern followed by `-1.2%` contributes `+1.2`
- bearish pattern followed by `+1.2%` contributes `-1.2`

Higher values indicate stronger average follow-through in the expected direction.

### `avg_pivot_distance`
The average distance of the assigned next-session pivot outcome from `PP`.

Pivot distance is measured as:
- `PP` -> `0`
- `S1` or `R1` -> `1`
- `S2` or `R2` -> `2`
- `S3` or `R3` -> `3`

Higher values indicate that the pattern more often led to next sessions that reached pivot levels farther from the pivot point.

### `most_common_pivot_level`
The pivot outcome that occurred most often for that pattern.

Possible values are:
- `S3`, `S2`, `S1`
- `PP`
- `R1`, `R2`, `R3`

This is based on the analysis rule that each qualifying next session is assigned exactly one pivot outcome.

## Notes

- `pattern_effectiveness` contains all detected patterns with at least one qualifying observation.
- `pattern_effectiveness_robust` is a filtered version, usually keeping only patterns with `sample_count >= min_sample_count`.
- The ranking in the notebook sorts primarily by `effect_score`, then by `avg_signal_aligned_return_pct`, `directional_win_rate`, `avg_abs_next_session_return_pct`, and `sample_count`.