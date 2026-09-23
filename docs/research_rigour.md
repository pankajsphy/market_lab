# What market_lab can take from a public quant-research publication

Prompted by [lach-quant-research.com](https://lach-quant-research.com/), an
independent systematic-backtest publication run by one researcher under the
banner *"Less hype. More evidence."* This is not a plan to copy it. It is what
fell out of holding market_lab against a publication standard — including one
finding that is a correctness bug rather than a missing feature, and one
measurement that changes how the existing results should be read.

## What the site actually is

A research library. One strategy at a time (EMA crossover published; RSI,
Bollinger, MACD, price action and a London-breakout study in progress), each
tested across several markets and years, presented as dashboards and
downloadable reports, most of it members-only. Its stated commitments are
worth quoting because they are the right ones:

> publishing both positive and negative findings · documenting the methodology
> used · avoiding exaggerated performance claims · acknowledging the
> limitations of historical testing

Its public methodology is thin — five numbered steps and no stated position on
overfitting, sample size or significance — and its own copy is inconsistent
(the homepage says the EMA project covers "28 markets, 22 years"; the research
library says "8 markets, 16 years"). So the value here is the comparison, not
the content.

## Where market_lab is already ahead

**On the thing the site is proudest of.** market_lab publishes negative
findings *and* wires them into the tool. When the divergence work measured a
coin flip, the number went into the registry note, the module docstring, the
indicator catalog description **and both LLM prompts** — so the assistant
cannot quote a refuted claim back at you. When lesson 17's momentum claim
turned out to be an artifact, the same machinery retracted it everywhere in
one commit. A published report cannot reach into the analyst's answer that
way.

**On ranking.** `matrix.DEFAULT_METRIC` is `win_rate_lb` — the Wilson 95%
lower bound, not the raw rate. Ranking by a sample-size-aware statistic by
default is stricter than the industry-standard habit of sorting by profit
factor (which is what this repo's own legacy `grid_search` does). Anything
under `MIN_MEANINGFUL_SAMPLE = 10` is marked unreadable rather than shown.

**On causality.** Every detector dates its levels at the bar they became
knowable, and the recent modules make that argument explicitly.

## Gap 1 — there is no cost model, and it matters on exactly one horizon

Confirmed absent across `src/`, `scripts/` and both engines: no commission, no
spread, no slippage, no borrow. `commission` appears only in the portfolio
ledger — real recorded trades — never in the simulator. Three details in
`strategies/vp_playbook/backtest/engine.py` compound it:

- fills are assumed **at the exact level price** (`_find_entry_index`);
- a stop fills at **exactly** the stop, so a bar gapping through it still
  fills there;
- the sweep default is **1:1 R:R**, the most cost-sensitive geometry available.

So every number in `probabilities.db`, and every figure quoted in
`docs/STRATEGIES.md`, is gross and frictionless.

### The arithmetic

With stop `S`, target `T` and round-trip cost `C` in price units, a win pays
`(T − C)/S` in R and a loss costs `(S + C)/S`. Zero expectation gives

```
breakeven win rate = (S + C) / (T + S)
```

which at 1:1 is `(1 + c)/2`, where `c = C/S`. Since the stop is
`stop_atr_mult × ATR`, `c` is just cost-in-bps over ATR-as-a-percent-of-price.
**The whole question is how wide the stop is relative to the cost** — which is
why the answer differs sharply by horizon.

### Measured on the actual watchlist

Median ATR as a percent of price, over the same frames the sweep uses
(`scripts/measure_cost_sensitivity.py`):

| horizon | ktype | names | median ATR% |
|---|---|---|---|
| swing | daily | 62 | **2.887%** |
| intraday | 15min | 63 | **0.550%** |

(The two are consistent: √(1/26) × 2.887% = 0.566%, against 0.550% measured —
a useful check that the figure is not an artifact of the ATR window.)

Breakeven win rate at 1:1 R with a 1-ATR stop:

| horizon | gross | 2bp | 5bp | 10bp | 20bp |
|---|---|---|---|---|---|
| swing | 50.0% | 50.3% | 50.9% | 51.7% | 53.5% |
| **intraday** | 50.0% | **51.8%** | **54.5%** | **59.1%** | **68.2%** |

**On the swing horizon costs are close to irrelevant** — a 2.9% ATR stop
swamps any realistic retail cost. **Intraday they are potentially decisive.**
At a plausible 5bp round trip on a liquid US name, an intraday setup needs
54.5% just to break even; at 20bp — which is not unreasonable for a small ASX
name where the spread alone is the cost — it needs 68.2%, and nothing in the
repo reaches that.

### Which stored results survive

From the fullest stored run (2026-09-01), judged on the Wilson lower bound:

| horizon | setup | n | win | lb | 5bp | 10bp |
|---|---|---|---|---|---|---|
| intraday | smc_order_block | 116 | 83.6% | 75.8% | pass | pass |
| intraday | volume_weighted_order_block | 313 | 78.6% | 73.7% | pass | pass |
| intraday | **unicorn** | 2223 | 65.6% | 63.6% | **pass** | **pass** |
| intraday | sr_map_reaction | 133 | 70.7% | 62.4% | pass | pass |
| intraday | order_block_retest | 3775 | 55.4% | 53.9% | **fail** | fail |
| intraday | rejection | 3786 | 55.2% | 53.6% | **fail** | fail |
| intraday | vwap_band_fade | 6169 | 50.6% | 49.4% | fail | fail |
| intraday | vwap_band_fade `failed_probe` | 6952 | 50.2% | 49.0% | fail | fail |
| scalp | vwap_band_fade `failed_probe` | 2990 | 48.5% | 46.7% | fail | fail |
| swing | **unicorn** | 1379 | 59.4% | 56.8% | **pass** | **pass** |
| swing | order_block_retest | 1023 | 56.3% | 53.2% | pass | pass |
| swing | rejection | 888 | 53.9% | 50.7% | fail | fail |

**Two things to read carefully.**

The 90%-plus rows are the pooling artifact the sweep's own docstring already
warns about: `volume_weighted_order_block` and `smc_order_block` have a
**median of 2 trades per ticker** and `thin_sample = True`. Pooling 53 tickers
of two trades each into one 94% figure is not a 94% strategy. They should not
be read as passing anything.

Once those are set aside, **`unicorn` is the only setup with both a genuine
per-ticker sample (median 18 swing / 29 intraday, `thin_sample = False`) and a
lower bound that clears a realistic cost on both horizons.** `order_block_retest`
and `rejection` are equally broad but sit right at or below the 5bp intraday
breakeven — meaning they are the two setups whose apparent edge a cost model
would most likely erase.

And the recent lesson results, for completeness: `stacked_level_reaction` swing
lb 51.7% is *exactly* the 10bp breakeven — borderline; intraday lb 46.0% fails
at every cost level and was already marginal gross.

**Done** (2026-09-17). `simulate_trades` takes `cost_bps`, charged per side;
`Trade` carries `cost` and `r_multiple_net`; `SetupMeasurement` carries
`cost_bps`, `win_rate_net` and `avg_r_net`, the last two `None` at zero cost so
an absent net figure can never be mistaken for one that equalled its gross. The
default is 0.0 and that was *proved* rather than assumed — every stored
measurement was recomputed and compared field by field before and after.

Visible in the Analysis page's **Backtesting** tab, which defaults to 5bp. The
first real run showed exactly what this section predicted: `order_block_retest`
on 15-minute bars goes **+0.131 R gross to −0.166 R net**, while its swing row
barely moves.

**Not carried into `setup_stats`.** That table's unique key has no cost column,
so a cost-aware sweep would silently overwrite gross rows — Gap 2 below.
`run_probability_sweep.py` therefore still has no cost flag, and the DB still
stores gross only.

**What it still does not fix**, because bps-per-side is commission and spread:
fills are assumed at the exact level price, and a stop fills at exactly the
stop even when the bar gaps through it. A net figure is optimistic too — just
less so than a gross one.

## Gap 2 — parameter sweeps are unsupported, and the schema silently loses results

`measure_setup` accepts `detect_kwargs`, but `run_probability_sweep.py` never
passes it and has no flag for it. Every parameter study in this repo is a
hand-written throwaway that prints to stdout and persists nothing:
`scripts/measure_wave_entries.py`, `measure_opening_range.py`,
`measure_key_levels.py`, plus a fourth written for divergence and not kept.
Four of these in the last fortnight of lesson work.

The part that is a bug rather than a gap: **`setup_stats`'s unique key does not
include detector parameters.**

```
UNIQUE(run_date, ticker, setup, horizon, variant, ktype,
       exit_rule, stop_atr_mult, target_atr_mult)
```

Exit parameters are versioned. Detector parameters are not. Two runs of the
same setup with different `detect_kwargs` collide on that key and the second
**silently overwrites the first** — so the database cannot hold the very
comparison every recent lesson was built to make.

Note that `BacktestEngine.grid_search` already exists, with a `param_grid` and
ranking. It works only for the 9 legacy `Strategy` classes, produces the legacy
metric set and persists nothing. The capability is in the repo, on the side
where the work is not happening.

**Recommendation.** Add `detect_kwargs` to the sweep as a JSON flag, add a
`params` column to the unique key, and let the three measurement scripts write
their results rather than print them. This is the change that would have saved
the most work in the last two weeks.

## Gap 3 — 4,662 stored measurements reach nobody

`probabilities.db` holds 4,662 rows across 4 run dates, 63 tickers and 24
setups. It is read by exactly one backend function — `claude_routes._edges` —
which emits five lines per horizon into an LLM prompt. There is **no REST
endpoint**, and the frontend has no per-strategy page (routes are dashboard,
screener, portfolio, analysis, chart).

And although history is keyed by `run_date`, **nothing compares runs**.
`latest_per_ticker_setup` collapses to the newest row by design, so "is this
setup decaying?" is unanswerable today even though four generations of data
are sitting there.

**Recommendation.** A `/api/setups` endpoint over `rank_setups` plus a Strategy
page: pooled stats per setup, the per-ticker distribution (which is what makes
the pooling artifact visible), and the win-rate series across `run_date`. The
data already exists; only the view is missing. This is the item the user said
they would use.

## Gap 4 — the metric set is six numbers

win rate, Wilson LB, avg R, total R, max drawdown in R, planned R:R — plus
counts and a caveat string. Absent: profit factor, expectancy in currency,
Sharpe, Sortino, equity curve, exposure, average hold time, duration
distribution, losing streaks.

The fix is **not** to copy `generic_data_legacy/utils.py::summarise_trades`.
`adapters.py` documents exactly why the two families are never mixed: *"a
strategy's 58% and a setup's 0.58 are not the same measurement and cannot be
ranked against each other."* What belongs on `SetupMeasurement` is the R-native
equivalents — profit factor from R, expectancy already there as `avg_r`, and
hold time, which is free (`Trade` carries `entry_date` and `exit_date`; nothing
computes the difference).

Also worth knowing: `simulate_trades` treats every level independently, with no
shared capital and no exposure cap. The R figures are therefore per-trade
quality, never portfolio performance, and should not be presented as the latter.

## Gap 5 — breadth, which is mostly a data ceiling

63 tickers. Swing reaches 730 days; intraday asks for 180 but is **clamped to
55 for any `.AX` name** by yfinance's limits (`router._YFINANCE_MAX_LOOKBACK_DAYS`).
The `position` horizon already reaches 1825 days and is never swept — the
cheapest available breadth win. Against the site's claimed 16 years this is
thin, but most of the difference is a data-source limit rather than a choice.

## Ranked

| # | Gap | Effort | What it changes |
|---|---|---|---|
| ~~1~~ | ~~**Cost model**~~ | **done** | Shipped 2026-09-17 with the Backtesting tab. `order_block_retest` intraday measured +0.131R gross, −0.166R net at 5bp. |
| 2 | **Parameter sweeps + the unique-key bug** | Small–Medium | Stops results being silently overwritten; retires four throwaway scripts. |
| 3 | **Strategy page + `/api/setups`** | Medium | Surfaces 4,662 rows nobody can see, including decay across runs and the pooling artifact. |
| 4 | **R-native metrics** | Small | Profit factor and hold time, cheaply. Lower value than it looks — `avg_r` already carries expectancy. |
| 5 | **Sweep the `position` horizon** | Trivial | 5 years instead of 2, for one flag. |

**One-line summary.** The site's discipline is already market_lab's, and in
one respect market_lab exceeds it — a refuted claim propagates into the
assistant's own prompts. What it lacks is the plumbing around the discipline:
costs are unmodelled in the one place they bite, parameter studies cannot be
stored, and the results nobody can see are the ones that would reveal both.
