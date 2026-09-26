# Forecast Feature Availability Registry

Every feature below is computed from a **completed daily OHLCV bar at t or earlier**. `source_time` is the exchange-local session date; `available_at` is after that session's final close. No feature may be used for an earlier origin. `asof_gate()` filters external observations with unknown or later publication timestamps.

| Feature | Formula / dependency | Earliest availability | Caveat |
|---|---|---|---|
| `ret_1`, `ret_3`, `ret_5` | close(t)/close(t-k) − 1 | close(t) | Must share an adjustment policy with label. |
| `range_pct`, `body_pct` | (high−low)/close; (close−open)/open | close(t) | Completed bar only. |
| `volume_rel20` | volume / trailing 20-bar mean | close(t) | NaN before 20 bars/zero mean. |
| `atr_pct` | Wilder ATR(14)/close | close(t) | Warm-up NaN; no backfill. |
| `rsi14` | Wilder RSI(14) | close(t) | Warm-up NaN. |
| `ema_spread`, `macd_hist` | EMA12−EMA26 and MACD histogram divided by close | close(t) | Values depend only on past/current bars. |

`tests/forecasting/test_features.py` checks prefix invariance: appending future bars cannot change any already computed feature. `tests/forecasting/test_asof.py` checks unknown/late external publications fail closed. Inputs with duplicate/unsorted dates, invalid prices, invalid volume or ambiguous column names are rejected.

## Candidate families (not implemented; require independent ablation)

1. Market/sector relative strength, index breadth, volatility regime, gap × volume surprise and historical liquidity/spread: obtain a past-as-of index/sector series and verify cross-symbol date joins and release timing.
2. Candlestick patterns from `core/patterns/candlestick_patterns.py`: use only patterns whose final forming candle is completed. Avoid multiple correlated labels as separate evidence.
3. Confirmed swings/ChoCH, SFP/FVG/order-block stage, volume-profile distances and shape, channel slope: require an explicit `knowable_at` timestamp. Full-frame fits or pivot labels may repaint; comparing full history to each historical prefix is the acceptance test. A setup hit rate in `probabilities` is *not* a next-close forecast feature unless itself estimated strictly on prior dates.
4. News/sentiment, earnings, options/IV and short interest: only when an archived **publication-time** history exists. Current snapshots or published-in-arrears feeds cannot be joined backward to the event date. Keep these missing rather than inventing historical values.
5. Intraday: separate dataset/model with an exchange session calendar, finalized bar cutoff and last **completed** higher-timeframe indicators. ASX/yfinance intraday history is too short for an immediate release.

Retain a new family only after date-grouped walk-forward ablation improves calibration and/or a predeclared utility metric on an untouched forward period. Current pilot did not beat the simple prevalence baseline, so no new feature should be marketed as predictive merely because it appears on the chart.
