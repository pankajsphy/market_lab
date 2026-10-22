# Independent-leg long strangle backtest

`market_lab.options.backtest.strangle` replays a long out-of-the-money call and put with independent profit targets. It works for any US stock with suitable historical contract quotes, using the same expiry for the two selected contracts. The ticker is an input; nothing is specific to Netflix. Multiple symbols can appear in one run, with separate per-symbol metrics.

This is a historical quote replay engine, not a stock-price Monte Carlo model, broker trading system or assertion that the strategy has an edge. The existing daily stock/aggregate IV datasets and current option snapshots do **not** supply the required historical intraday bid/ask records. No market data is purchased or downloaded by this command.

## Quick start

### Browser UI

Open **Options → Strategy backtests** (`/options/backtest`) in the market_lab app. The **Synthetic demo** source runs a comparison without market data. The **Your data** tab accepts the three CSVs described below and an optional comma-separated US ticker filter. Input-format help and downloadable synthetic sample files are built into the page. The combined JSON request must be below 25 MB; larger datasets can use the Python API or CLI.

Targets and stops are entered as **percentages** in the UI (`10, 15`), and converted to the fractions used by the Python API. Costs and quote-age/retry settings are editable. The optional validation date starts at midnight in **America/New_York**, including the appropriate daylight-saving offset. Changing the form marks displayed results as belonging to the previous run until a new run succeeds.

Results show paired target comparisons, average return charts, whole-position win rates, leg-by-leg trade outcomes, earnings groups, missing-data exclusions and the run's assumptions. Filter the results by period and stock. The earlier-data target selection is across all stocks in that run; interval estimates likewise describe the whole run's selected period. The trade ledger and full summary are downloadable.

Each successful browser run is stored in a unique folder under the configured report directory: `strangle/ui_runs/<run_id>/`. The page can reopen the most recent 50 runs. Raw uploaded source files are not retained; their content hashes are saved. Reopening a run restores its settings; uploaded files must be selected again before rerunning it. Demo runs remain labelled synthetic. Repeated runs do not overwrite previous browser runs.

The **Saved forecasts** navigation links to existing reports at `/reports/`. Their original URLs still work and receive a link back to the strangle page when served, without changing stored report files. The UI and uploads stay on the local server; there is no external service, brokerage connection, automatic contract selection or live data download.

### Command line

From the project directory:

```bash
uv run python -m market_lab.forecasting.distribution strangle --demo
```

This runs four deliberately synthetic quote paths. `outputs/strangle/demo/` contains `summary.json`, the detailed `trades.csv` ledger, and three example input CSVs. These examples exercise the mechanics; their returns and hit rates are not market evidence.

Replay your own historical data:

```bash
uv run python -m market_lab.forecasting.distribution strangle \
  --quotes data/strangle/quotes.csv \
  --trades data/strangle/entries.csv \
  --sessions data/strangle/sessions.csv \
  --take-profits 0.10 0.15 \
  --fee-per-contract 0.65 \
  --slippage-per-share 0.01 \
  --validation-start 2026-01-01T00:00:00Z \
  --output-dir outputs/strangle/research
```

Add `--symbols AAPL MSFT NFLX` to filter the entry instructions, or omit it to process every supplied symbol. Symbols normalize to the project's `US.AAPL` convention. The command uses its own arguments and does not require an OpenD connection or the forecasting `config.toml`.

## Input contracts

All timestamps must include a timezone offset (`Z` or, for example, `-04:00`). UTC normalization handles offset differences. Naive times, ambiguous duplicate contract/timestamp rows and future-dated observations are rejected. Select contracts **using information available at entry**; do not choose them retrospectively based on which options performed best. A typical entry policy is approximately 14 calendar days to expiry and 3.5% OTM on each side, but the engine accepts any supplied OTM strikes and horizon.

### Contract quote CSV

| Column | Meaning |
| --- | --- |
| `timestamp` | Time this record was available to the strategy |
| `contract` | Unique identifier of the actual listed option contract |
| `bid`, `ask` | Dollars per underlying share, not per contract |
| `bid_size`, `ask_size` | Displayed number of option contracts, not shares |
| `quote_at` | Optional quote source timestamp; defaults to `timestamp` |

Supply actual option quotes, preferably NBBO ticks or sufficiently frequent snapshots. Do not substitute stock OHLC, option last-trade prices or midpoint bars. If records were sampled from an older quote, supply its original `quote_at` so staleness can be measured. Each contract/timestamp must be unique; preserve feed ordering in your preprocessing instead of silently retaining one of several different quotes at the same instant.

Crossed, negative, nonfinite or fractional-size quotes are unusable and counted. In-session invalid or stale updates invalidate the cached quote rather than allowing the old bid to remain executable. A zero bid or insufficient displayed size cannot fill a sell. Fresh unchanged quotes can persist only within the same supplied session and up to `--max-quote-age-seconds` (60 by default).

### Entry instructions CSV

| Column | Meaning |
| --- | --- |
| `trade_id` | Unique identifier across all symbols |
| `symbol` | US ticker, e.g. `AAPL` or `US.AAPL` |
| `entry_at` | Requested simultaneous entry time |
| `exit_at` | Mandatory time to start closing any remaining leg |
| `expiry_at` | Actual expiry timestamp, strictly after `exit_at` |
| `spot` | Stock price at the planned entry decision |
| `call_contract`, `put_contract` | IDs matching the quote CSV |
| `call_strike`, `put_strike` | Must satisfy `put_strike < spot < call_strike` |
| `quantity` | Optional positive integer contracts **per leg**, default 1 |
| `earnings_at` | Optional known announcement timestamp; blank means unknown |

The caller must verify both contracts belong to this symbol, have this expiry, are unadjusted standard **100-share** contracts and use prices/strikes consistent with corporate actions. The replay cannot verify arbitrary vendor contract identifiers. It does not select strikes, model nonstandard deliverables or simulate exercise/assignment. It requires a planned exit before expiry; missing closing quotes never become an invented zero payoff.

### Session calendar CSV

Columns `open_at` and `close_at` define actual exchange sessions, including holidays, daylight-saving offsets and early closes. Sessions must be nonempty, positive-duration and nonoverlapping. Planned entry and exit must be inside a supplied session. Only quotes inside the supplied intervals can execute; do not create weekday-only calendars that accidentally admit US exchange holidays. The engine trusts this calendar rather than guessing a trading schedule. Session boundaries are inclusive.

## Execution and exits

- Buy both legs together at their asks plus configured per-share slippage, only when both quotes are fresh and both ask sizes cover the requested quantity. No partial entry is modeled. Entry retries for up to 60 seconds, capped by that session's close and the planned exit. Unfilled entries are `skipped`.
- Each leg has a standing profit target relative to its actual purchase price. Sell at the observed bid minus slippage when that modeled price reaches the target. Gaps can fill above the target; no intrabar touches are inferred. Targets are gross premium returns; commissions are accounted for separately in net P&L.
- `--stop-loss 0.50` enables a per-leg stop at a 50% premium loss. It executes at an available modeled bid, including any gap below the stop. Stops are not price guarantees.
- `--remaining-leg hold` (default) preserves the remaining option's target and optional stop. `close` sells it at the first executable bid after the other leg exits. `breakeven` adds a stop at its original premium after the other leg exits; spreads, gaps, slippage and fees can still produce a loss. These policies activate after the first exit of **either kind**, not just a profitable exit. Both legs hitting their targets at the same timestamp are processed as two target exits.
- `--remaining-max-minutes 120` optionally starts an elapsed-calendar-time deadline when the first leg exits. If it expires outside a session, an executable exit waits for a supplied trading session. The mandatory `exit_at` still takes precedence.
- At `exit_at`, open legs are sold at executable bids, with up to `--exit-window-seconds` (60 by default) to obtain a quote. This retry window is capped by the session close and strictly before expiry. If any leg remains unfilled, the trade is `incomplete`, full-position return is null, and any already closed leg's realized P&L remains visible.
- Forced time exits take precedence over targets at the same instant. After the first exit, remaining-leg close/time/breakeven rules precede the original stop and target. Fills assume immediately available displayed size; order latency, queue priority, partial fills and competition for liquidity across simultaneous trades are not simulated.

Fees default to $0.65 per contract **per side** as an illustrative configurable assumption, not a broker quote. Slippage defaults to zero, in addition to crossing the actual spread; test higher slippage and realistic fees. Sizes/quotes are evidence for possible fills, not proof that a live order would receive those fills.

For each fully closed trade, net P&L is `100 * quantity * (call_exit - call_entry + put_exit - put_entry) - all_fees`. Net return divides this by both entry premiums plus entry fees. An early win does not make the combined trade profitable if the other leg loses more.

## Results and validation

The ledger records entry/exit prices, exit times and reasons, per-leg and combined P&L, skipped/incomplete status, earnings group and validation split. `summary.json` reports position win rate, both-target hit rate, mean/median net return, average winning/losing P&L and the exact empirical worst 5% average return, overall and by symbol/earnings group. Very small samples have unstable tail estimates.

The CLI also records the input-file hashes, replay implementation hash, rule settings and bootstrap seed for reproducibility. Keep copies of the inputs when retaining a result; output files in the selected directory are overwritten on a subsequent run.

All-target comparisons use the same set of trades that completed for **every** requested target. Reports also expose each target's individually completed trades and every exclusion. Incomplete observations can create selection bias even after pairing; investigate missing data before using the results to choose a target.

With `--validation-start`, training trades must finish their entire planned exit/retry window strictly before the cutoff. Validation entries start at or after it; crossing windows are labelled `purged`. The target with the highest **training-only mean net return** is frozen and its validation results are identified separately. Ties use the first target supplied. Without this cutoff, no target is declared optimal or selected. This is one chronological holdout, not a complete rolling walk-forward optimizer; keep later data unseen when iterating on rules.

Paired return differences use a reproducible moving-block bootstrap when there are at least 30 paired trades and five blocks. Blocks cover at least five entry observations and the longest overlapping planned-window span. Otherwise intervals are null. The intervals are descriptive under dependence/nonstationarity; many correlated stocks or few earnings events can still provide little independent evidence. An absent earnings timestamp is reported as `unknown`, not an ordinary non-earnings trade.

Closed-trade dollar drawdown includes an initial zero-equity point and is reported only for nonoverlapping planned windows. It does not capture losses while a trade is open. This module has no portfolio cash/margin constraints, capital allocation, compounding or annualized Sharpe calculation; overlapping instructions are independent research trades. For a fair target comparison, keep entry selection, quantities, costs and all other exits fixed.

## Python API

```python
import pandas as pd
from market_lab.options.backtest.strangle import StrangleRules, compare_targets

summary, ledger = compare_targets(
    quotes=pd.read_csv("data/strangle/quotes.csv"),
    trades=pd.read_csv("data/strangle/entries.csv"),
    sessions=pd.read_csv("data/strangle/sessions.csv"),
    targets=(0.10, 0.15),
    rules=StrangleRules(
        stop_loss=0.50,
        remaining_leg="hold",
        fee_per_contract=0.65,
        slippage_per_share=0.01,
    ),
    validation_start="2026-01-01T00:00:00Z",
)
```

For a single trade, construct `StrangleTrade(...)` and call `replay_trade(quotes, sessions, trade, rules)`, which returns `(ledger_record, data_quality)`. `trades_from_frame` loads the entry CSV schema. Simulation-generated **quote** paths can use this same engine, but their results must remain labelled synthetic; calibrating a pricing model is not evidence of a trading edge.
