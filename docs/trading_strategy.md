# US Opening-Box Trading Strategy (Implemented Version)

## Objective
Trade intraday reactions around the US opening-hour range using simple, repeatable rules:
- Range rejection entries at box boundaries
- Breakout then pullback entries (no breakout chasing)
- Fixed risk/reward anchored to box geometry

## Timeframe And Data
- Market timezone: America/New_York
- Primary execution timeframe: 5-minute bars
- Box formation window: first 60 minutes from US market open (9:30 ET)
- Trade execution window: first 2 hours after the opening-hour box closes

## Configuration Parameters
- `US_OPEN = 09:30`
- `BOX_DURATION = 60` minutes
- `TF_MINUTES = 5`
- `TAKE_PROFIT_MULTIPLE = 2`
- `STOP_LOSS_AT_BOX = True`

## Step-By-Step Algorithm

### 1) Build The Opening Box
For each trading day:
1. Find the first 5-minute bar at or after 9:30 ET.
2. Collect the next 60 minutes of bars (12 bars on 5-minute timeframe).
3. Compute:
   - `box_high`: highest high in that 60-minute segment
   - `box_low`: lowest low in that 60-minute segment
   - `box_height = box_high - box_low`
   - `midline = (box_high + box_low) / 2`
4. Skip day if `box_height <= 0`.

### 2) Define The Execution Window
- Start scanning at the first bar after the opening box closes.
- Scan only 120 minutes (24 bars on 5-minute timeframe).
- No new entries outside this post-box 2-hour window.

### 3) Candle Rejection Definitions

#### Bullish rejection near support level `L`
A candle is bullish rejection if all are true:
1. `Low <= L`
2. `Close >= L + 0.1 * box_height`
3. Lower wick ratio >= 50%
   - `lower_wick = min(Open, Close) - Low`
   - `candle_range = High - Low`
   - `lower_wick / candle_range >= 0.5`

#### Bearish rejection near resistance level `L`
A candle is bearish rejection if all are true:
1. `High >= L`
2. `Close <= L - 0.1 * box_height`
3. Upper wick ratio >= 50%
   - `upper_wick = High - max(Open, Close)`
   - `candle_range = High - Low`
   - `upper_wick / candle_range >= 0.5`

## Entry Logic
Only one active position at a time.

### A) Range entries (before breakout confirmation)
1. Short setup at top of box:
   - Trigger: bearish rejection at `box_high`
   - Entry: candle close
   - Stop:
     - if `STOP_LOSS_AT_BOX`: `box_high`
     - else: `entry + box_height`
   - Target: `entry - TAKE_PROFIT_MULTIPLE * box_height`

2. Long setup at bottom of box:
   - Trigger: bullish rejection at `box_low`
   - Entry: candle close
   - Stop:
     - if `STOP_LOSS_AT_BOX`: `box_low`
     - else: `entry - box_height`
   - Target: `entry + TAKE_PROFIT_MULTIPLE * box_height`

### B) Breakout then pullback entries (do not chase breakout)
A state variable tracks breakout direction:
- `None`, `up`, or `down`

1. Breakout detection:
   - If `Close > box_high`, set breakout state to `up`
   - If `Close < box_low`, set breakout state to `down`
   - No immediate entry on breakout candle

2. Up-breakout pullback long:
   - Invalidation: if `Close < midline`, cancel breakout state
   - Trigger: bullish rejection at `box_high` (retest support)
   - Entry: candle close
   - Stop:
     - if `STOP_LOSS_AT_BOX`: `box_low`
     - else: `entry - box_height`
   - Target: `entry + TAKE_PROFIT_MULTIPLE * box_height`

3. Down-breakout pullback short:
   - Invalidation: if `Close > midline`, cancel breakout state
   - Trigger: bearish rejection at `box_low` (retest resistance)
   - Entry: candle close
   - Stop:
     - if `STOP_LOSS_AT_BOX`: `box_high`
     - else: `entry + box_height`
   - Target: `entry - TAKE_PROFIT_MULTIPLE * box_height`

## Position Management
For each open position, on each bar in the execution window:

### Long position
1. If `Low <= stop`: exit at stop (`reason = stop`)
2. Else if `High >= target`: exit at target (`reason = target`)

### Short position
1. If `High >= stop`: exit at stop (`reason = stop`)
2. Else if `Low <= target`: exit at target (`reason = target`)

### Window-end forced exit
- If position remains open on last bar of execution window:
  - Exit at current close
  - `reason = window_close`

## Outputs
Each trade record contains:
- `symbol`
- `entry_time`, `exit_time`
- `direction` (`long` or `short`)
- `entry_price`, `exit_price`
- `pnl`
- `reason` (`stop`, `target`, or `window_close`)

Backtest summary metrics (in notebook main cell):
- Total P&L
- Win rate

## Notes
- This implementation is intentionally rule-based and indicator-light.
- It enforces breakout patience by requiring pullback confirmation.
- It is currently optimized for intraday behavior around the US open and exits by a strict time window if unresolved.

## Pseudocode
```text
for each trading_day in data grouped by Date:
   locate first bar >= US_OPEN
   build 60-minute box from that index
   box_high, box_low, box_height = box metrics
   if box_height <= 0: continue

   midline = (box_high + box_low) / 2
   scan_start = first_open + bars_in_60min
   scan_end = min(day_len, scan_start + bars_in_120min)

   active_position = None
   breakout_state = None  # None | up | down

   for bar in day[scan_start:scan_end]:
      candle = {Open, High, Low, Close}

      if active_position is None:
         if breakout_state is None:
            if Close > box_high:
               breakout_state = up
               continue
            if Close < box_low:
               breakout_state = down
               continue

            # Range entries
            if bearish_rejection(candle, box_high, box_height):
               open short with stop/target from config
               continue
            if bullish_rejection(candle, box_low, box_height):
               open long with stop/target from config
               continue

         else if breakout_state == up:
            if Close < midline:
               breakout_state = None
               continue
            if bullish_rejection(candle, box_high, box_height):
               open long (pullback entry)
               breakout_state = None
               continue

         else if breakout_state == down:
            if Close > midline:
               breakout_state = None
               continue
            if bearish_rejection(candle, box_low, box_height):
               open short (pullback entry)
               breakout_state = None
               continue

      else:
         if long:
            if Low <= stop: close reason=stop
            else if High >= target: close reason=target
         else if short:
            if High >= stop: close reason=stop
            else if Low <= target: close reason=target

         if still open and last bar in scan window:
            close at bar Close, reason=window_close

return DataFrame(trades)
```

## Parameter Tuning Guide

### Tuning Order (Recommended)
1. `TAKE_PROFIT_MULTIPLE`
2. Rejection strictness (wick ratio and close-distance threshold)
3. Execution window length after box close
4. Box duration / timeframe
5. Stop placement mode (`STOP_LOSS_AT_BOX`)

### 1) Take-Profit Multiple
- Parameter: `TAKE_PROFIT_MULTIPLE`
- Typical range: `1.0` to `3.0`
- Effect:
   - Lower values: higher hit-rate, smaller average winner
   - Higher values: lower hit-rate, larger average winner
- Good first sweep: `1.0, 1.5, 2.0, 2.5, 3.0`

### 2) Rejection Strictness
Current implementation uses:
- Close distance threshold: `0.1 * box_height`
- Wick ratio threshold: `>= 0.5`

Suggested sweep:
- Close threshold: `0.05, 0.10, 0.15`
- Wick ratio: `0.4, 0.5, 0.6`

Effect:
- Stricter filters reduce trade count and often reduce false entries.
- Looser filters increase opportunity count but can increase noise/stops.

### 3) Post-Box Execution Window
Current implementation scans 120 minutes after box close.

Suggested sweep:
- `60, 90, 120, 150` minutes

Effect:
- Shorter window: fewer trades, tighter session focus.
- Longer window: more trades, higher chance of regime shift/noise.

### 4) Box Definition
Current implementation:
- `BOX_DURATION = 60`
- `TF_MINUTES = 5`

Suggested alternatives:
- `BOX_DURATION`: `30, 45, 60`
- `TF_MINUTES`: `1, 3, 5`

Effect:
- Shorter boxes react faster but are noisier.
- Longer boxes are more stable but can delay signals.

### 5) Stop Placement
Parameter: `STOP_LOSS_AT_BOX`

Modes:
- `True`: stop anchored to box boundary (structural stop)
- `False`: stop set at one box-height from entry (distance-based stop)

Effect:
- Box-boundary stops are more context-aware.
- Distance stops can normalize risk size across setups.

## Evaluation Checklist
When comparing parameter sets, track at least:
- Total P&L
- Win rate
- Profit factor
- Max drawdown
- Number of trades
- Average trade P&L
- Distribution of exit reasons (`stop`, `target`, `window_close`)

## Guardrails
- Keep train/test periods separate (avoid tuning on the full sample).
- Re-run across multiple symbols, not only one ticker.
- Prefer stable parameter regions over single best-point results.
- If trade count is very low, treat results as statistically weak.
