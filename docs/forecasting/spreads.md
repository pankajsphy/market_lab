# Ratio spreads and backspreads

Open the local Options strategies page (`/options/backtest`). Choose **Ratio spread** or **Backspread**, then **Calls** or **Puts**. Strangle remains available with its existing independent exits. Straddles, verticals, butterflies, condors and calendars are in [packages.md](packages.md).

| Strategy | Default long leg | Default short leg | Intact-contract expiry loss |
| --- | --- | --- | --- |
| Call ratio spread | Buy 1 lower-strike call | Sell 2 higher-strike calls | Unlimited on an upside move |
| Put ratio spread | Buy 1 higher-strike put | Sell 2 lower-strike puts | Finite; potentially large on a downside move |
| Call backspread | Buy 2 higher-strike calls | Sell 1 lower-strike call | Finite, with loss possible between strikes |
| Put backspread | Buy 2 lower-strike puts | Sell 1 higher-strike put | Finite, with loss possible between strikes |

All legs must have the same stock, option type and expiry. Contract counts are editable: ratio spreads must sell more than they buy; backspreads must buy more than they sell. These definitions follow the Options Industry Council’s [call ratio spread](https://www.optionseducation.org/strategies/all-strategies/short-ratio-call-spread), [put ratio spread](https://www.optionseducation.org/strategies/all-strategies/short-ratio-put-spread), [call backspread](https://www.optionseducation.org/strategies/all-strategies/long-ratio-call-spread) and [put backspread](https://www.optionseducation.org/strategies/all-strategies/long-ratio-put-spread) descriptions.

## Targets, stops and costs

Spreads enter and exit as a complete package. Net dollar P/L is the sum of both legs after entry and exit fees. The long leg buys at ask plus slippage and sells at bid minus slippage; the short leg sells at bid minus slippage and buys back at ask plus slippage. Fees multiply by every contract on each side, with a standard 100-share multiplier.

**Reference capital** is a user-chosen positive dollar amount per spread unit. For example, with $1,000 per unit, a 10% target requires $100 net profit per unit and a 15% target requires $150. A 10% stop triggers at a $100 net loss per unit, subject to executable quotes. This denominator works for debit, zero-cost and credit entries; it is **not** broker margin, an account-capital constraint or a maximum loss. Changing it changes target and stop thresholds. Keep it consistent when comparing results. The default $1,000 is an illustrative input, not a margin recommendation.

A target or stop closes **all legs together**, at observed executable prices. No partial entry or exit is assumed. A gap can produce a loss beyond the stop or reference capital. The final time exit takes precedence at its timestamp. Insufficient exit quotes leave the entire trade incomplete. No expiry settlement is invented.

The ledger reports signed entry cash flow (positive means credit), each leg’s actual contract quantity and P/L, net package return and intact-contract maximum expiry loss. Expiry loss includes entry fees but excludes exit, assignment and exercise costs. It is conditional on keeping the original contracts intact; it does not model intermediate capital needs.

## Data and controls

The synthetic demo has four invented paths for each variant; it tests mechanics, not profitability. Use **Your data** for any US stock with suitable standard options. The UI downloads sample files matching the selected strategy and restores spread settings when opening a saved run.

Three CSVs are required:

- Quotes: `timestamp,contract,bid,ask,bid_size,ask_size`, optional `quote_at` for the original source quote time. Sizes are contracts. Invalid or stale updates invalidate older quotes.
- Entries: `trade_id,symbol,entry_at,exit_at,expiry_at,spot,long_contract,short_contract,long_strike,short_strike`, optional `quantity,earnings_at`. Quantity is spread units; default 1. All times need timezone offsets; entry < final exit < expiry. Contract metadata must be verified by the caller; identifiers are opaque to the replay engine.
- Sessions: `open_at,close_at` for actual exchange sessions, including early closes and holidays.

Required strike ordering is shown in the table above. Both strikes need not be out of the money. Each run uses one strategy, option type and contract ratio; entries can cover multiple US stocks and different strike pairs. Quote freshness and size checks apply to each buy/sell side and the entire multiplied quantity.

Targets are compared on identical entries. Paired metrics exclude a trade if any target lacks a completed result. A validation cutoff chooses a target using earlier mean net returns only and evaluates it on later trades; crossing windows are purged. Inspect incomplete/skipped entries before interpreting results. No target is selected without a cutoff. Existing strangle targets remain per-leg premium gains before fees; spread targets use package net returns on reference capital and therefore are not directly equivalent percentages.

## Python and command line

```python
from market_lab.options.backtest.spreads import SpreadStructure, SpreadRules, compare_targets

summary, ledger = compare_targets(
    quotes, entries, sessions,
    structure=SpreadStructure(strategy="backspread", option_type="call",
                              long_count=2, short_count=1, capital_basis=1000),
    rules=SpreadRules(stop_loss=0.20, fee_per_contract=0.65),
    targets=(0.10, 0.15),
    validation_start="2026-01-07T05:00:00Z",
)
```

```bash
uv run python -m market_lab.forecasting.distribution spread --demo --strategy backspread --option-type put
uv run python -m market_lab.forecasting.distribution spread --strategy ratio_spread --option-type call \
  --long-count 1 --short-count 2 --capital-basis 1000 \
  --quotes quotes.csv --trades entries.csv --sessions sessions.csv \
  --symbols AAPL NFLX --take-profits 0.10 0.15 --stop-loss 0.20 \
  --output-dir outputs/call-ratio
```

CLI output defaults to `outputs/spreads` (`demo` subdirectory for synthetic examples). Browser runs use the existing `outputs/strangle/ui_runs/<id>` store so saved strangle runs remain accessible. Each run saves settings, implementation/input fingerprints, a summary and a trade ledger.

## Modeling limits

The engine does not simulate early assignment, exercise, dividends, borrowing, broker margin, forced liquidation, complex-order-book liquidity, latency, queue position or partial fills. Those omissions can materially affect American equity options with short legs. The package fill assumption requires both leg quotes but does not establish that a live combination order would fill. Use unadjusted standard 100-share contracts and point-in-time selections; adjusted deliverables and corporate-action handling are the caller’s responsibility.

Statistics describe the supplied completed quotes and entries. Closed-trade drawdown omits open-position risk and is suppressed for overlapping windows; no portfolio capital constraint is imposed. Block intervals are approximate and need at least 30 paired trades and five blocks. No synthetic result establishes an optimal target for real trading.
