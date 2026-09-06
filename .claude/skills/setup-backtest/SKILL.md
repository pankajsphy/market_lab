---
name: setup-backtest
description: Backtest one named trade setup on one ticker at a chosen horizon (intraday or swing) and report what it actually did — levels found, how many filled, win rate with its Wilson lower bound and sample size, expectancy in R, drawdown — then price every level still live with entry, stop, target, catastrophic stop, R:R and position size. Can sweep exit rules and SL/PT multiples as a sensitivity check, and measure the same setup across every horizon it supports to answer "is this an intraday edge or a swing edge?". Use when the user asks whether a specific setup works on a specific stock, wants entry/exit/target/stop levels for a setup, asks for the hit rate or probability of a setup, asks whether something is better day-traded or swung, or wants to compare exit rules.
---

# Setup backtest — one ticker, one setup, one horizon

Answers the two questions a trader actually has about a setup on a name:
**has this worked here**, and **at what prices would I take the next one**.

Every number is computed by `market_lab.probabilities.measure`, the same code
the watchlist sweep (`scripts/run_probability_sweep.py`) and the
`ticker-analysis` skill call. The same question asked three ways gives one
answer. Nothing is estimated.

## Prerequisites

`market_lab` installed in the repo's own `.venv` (`uv sync` from the repo
root). US/HK/CN symbols route through the local Moomoo OpenD gateway;
everything else, including ASX `.AX`, through yfinance.

## Running it

```bash
uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py <TICKER> <SETUP> [options]
```

```bash
# swing (default): daily bars, 730 days, multi-day holds
uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py AAPL unicorn

# intraday: 15min bars, flat by the session close
uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py AAPL vwap_band_fade --horizon intraday

# the same setup on every horizon it supports, side by side
uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py AAPL order_block_retest --compare-horizons

# with position sizing, and a context filter applied
uv run python .claude/skills/setup-backtest/scripts/backtest_setup.py KCN.AX rejection \
    --variant trend_matrix --account-balance 100000 --risk-pct 1.0
```

`--json` puts machine-readable output on stdout (diagnostics go to stderr, so
it pipes safely). Run `--help` for the full option list.

**Setups** come from `market_lab.strategies.registry.SETUP_REGISTRY` — the
`vp_playbook` book setups, the swing structure setups, and the session-anchored
intraday ones. Each declares which horizons it is meant for; the script warns
if you ask for a different one rather than refusing.

**Horizons** come from `market_lab.horizons`:

| | ktype | lookback | holds | flat by the close |
|---|---|---|---|---|
| `scalp` | 5min | 55d | ≤78 bars | yes |
| `intraday` | 15min | 180d | ≤26 bars | yes |
| `swing` | daily | 730d | ≤40 bars | no |
| `position` | daily | 1825d | ≤120 bars | no |

**Variants** are the context filters in `strategies.setups.filters`: `pd_zone`
(longs in discount, shorts in premium), `trend_matrix` (with the trend),
`htf_bias` (agrees with the timeframe above), `volume_node` (priced at a
heavy-volume node), `session_time` (not at the open or the bell). Compare a
variant against `raw` to see whether the filter earns its place on this name.

## Reading the output honestly

This is where the skill earns its keep or misleads.

- **A hit rate is history on this ticker under these exit rules — not a
  probability and not a forecast.** It says what happened over the loaded
  window. It is not a claim about the setup in general.
- **Always quote the sample size.** The report prints the Wilson 95% lower
  bound next to every rate for exactly this reason: 1 win from 1 trade is
  "100%" and its lower bound is 21%. Anything under 10 filled trades is
  flagged; that flag must survive into the write-up.
- **Unfilled levels are information.** 24 levels with 12 fills is a different
  problem from 12 levels that all fill and lose. Report both numbers.
- **The stop and target are the rules the rate was measured under.** Quote a
  different stop and the hit rate no longer applies to it. That is why the
  report prints the multiples alongside the rate, and why the pending levels
  are priced with the very same functions.
- **Never compare an intraday rate with a swing rate as if they were one
  measurement.** `--compare-horizons` prints them side by side and says so.
  Different bars, different hold rules, wildly different sample sizes — a
  50-trade intraday result and a 6-trade swing result on the same setup are
  not two data points on one scale.
- **ASX intraday samples are small.** yfinance serves about 40 sessions of
  5m/15m bars and nothing older, where US symbols get months through OpenD.
  The report prints the session count and a `!!` note when the horizon was
  degraded; treat those rates as indicative.
- **`--optimize` is in-sample fitting.** The best row is the one that best fits
  this history, which is not the same as the one that will work next. Read it
  as a sensitivity check: if the edge survives across most of the grid it is
  probably real, and if it lives in one cell it is probably noise.
- **Intraday exits are bar-level, not tick-level.** Within a single 5m or 15m
  bar the simulator cannot know whether the stop or the target was touched
  first, so `FixedExitRule` resolves the tie pessimistically — the stop wins.
  Real intraday results will differ; that assumption is deliberate and
  conservative, not a precision claim.
- **Sentiment is context, never evidence.** It is fetched now; the hit rate was
  measured over months or years of bars. It sits in its own section and enters
  none of the statistics. `--no-sentiment` turns it off.

## Presenting the result

Lead with the answer to what was asked — does this setup work on this name,
or what are the levels — in two or three sentences. Then the measured block,
then the pending levels with their prices.

Keep every rate next to its sample size, in every sentence where it appears.
If the sample is thin, say the count instead of the rate.

If the user asked about a trade they are considering, answer that first and
use the rest as support. Do not add a price target, a confidence percentage,
or a directional call the output does not support.

## Related skills

- **`ticker-analysis`** — the broad read on one ticker across a timeframe
  ladder, with every setup's hit rate at once. Use it to pick a setup; use
  this one to study the setup you picked.
- **`scripts/run_probability_sweep.py`** — the same measurement across the
  whole watchlist, persisted to `probabilities.db`. Use it to find which
  setups are worth studying at all.
