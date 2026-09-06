---
name: ticker-analysis
description: Produce a full analytical write-up on one ticker across a 4-rung timeframe ladder (daily/4h/1h/15min) using market_lab's own indicator library — trend bias and Trend Matrix, EMA stack, RSI, ATR, market structure (BOS/ChoCH), swing trendlines, resting buyside/sellside liquidity, Elliott wave count, candlestick patterns and Volume Profile on each rung — then lists the tradeable setups from the strategy registry with hit rates measured by backtesting each setup on that ticker's own history, and the levels still live right now with entry/stop/target. Use this when the user asks to analyze a ticker, wants a read on a stock's trend or price movement, asks "what's the setup on <TICKER>", asks for trade ideas with probabilities, or wants to know where a stock is likely to go and why.
---

# Ticker analysis — multi-timeframe, with measured setup probabilities

Given a ticker, this produces the description a trader would actually want:
where the trend is on each timeframe, what price is doing, which indicators
agree, and which setups are live — each with a hit rate that came from
backtesting that setup on *this* ticker rather than from a rule of thumb.

Everything is computed by `market_lab`'s own library. Nothing here
reimplements an indicator, and nothing estimates a number.

## Relationship to `multi-timeframe-volume-profile`

These two overlap deliberately but answer different questions, so pick by
what is being asked:

| | `multi-timeframe-volume-profile` | this skill |
|---|---|---|
| Question | "where is the volume, and what is the profile shape?" | "what is this ticker doing, and what can I trade?" |
| Ladder | 5 intraday rungs (4h down to 5min) | daily → 15min, anchored on daily |
| Depth | Volume Profile + FVG in detail, **with charts** | broad indicator sweep, **text only** |
| Setups | one FVG backtest | every swing-horizon registry setup, plus live levels |

Use that one when the question is about volume distribution or a chart is
wanted. Use this one for a general read or for trade selection. Running both
is reasonable for a serious look at a name.

Once a setup has been picked, **`setup-backtest`** goes deeper on it alone —
any horizon (not just swing), exit-rule sensitivity, position sizing, and a
side-by-side comparison of the same setup across horizons.

## Prerequisites

`market_lab` installed in the repo's own `.venv` (`uv sync` from the repo
root). No other setup — the script imports the library directly and writes
no files.

Data routing is automatic: US/HK/CN symbols go through the local Moomoo
OpenD gateway, everything else (including ASX `.AX`) through yfinance. The
script does not care which, but see **Read the staleness warning first**
below, because it matters.

## Running an analysis

```bash
uv run python .claude/skills/ticker-analysis/scripts/analyze_ticker.py <TICKER>
```

Takes roughly 10–30 seconds — four fetches plus the indicator sweep and the
backtest. Add `--json` for machine-readable output (stdout carries only the
JSON; all diagnostics go to stderr, so it pipes safely). `--setup-lookback N`
changes the daily window the setup hit rates are measured over, default 380
bars. `--no-sentiment` skips the tone lookup.

```bash
uv run python .claude/skills/ticker-analysis/scripts/analyze_ticker.py BHP.AX
uv run python .claude/skills/ticker-analysis/scripts/analyze_ticker.py AAPL --json
```

The ladder is fixed at daily / 4h / 1h / 15min so runs stay comparable
between tickers and between days.

## Read the staleness warning first

**If the output prints `!! STALE DATA`, deal with that before reading
anything else.** The setup backtest and the live levels are computed on the
daily frame, so when daily lags, those levels are not live — they are old
levels being described in the present tense. Say so plainly rather than
quietly reporting them.

The check compares each rung against the freshest rung on the ladder rather
than against today, so a weekend or a market holiday does not trip it.

**The case this warning was written for has since been fixed.** It used to
fire routinely — a real observed instance had AAPL's daily frame ending
2026-05-04 while its own 4h frame was current to 08-28, a 116-day gap, daily
close 276 against intraday 315 — and it was read at the time as the feeds
disagreeing. The actual cause was a bug in `data.router`: it never passed
`max_count` to the Moomoo client, whose default is 180, and Moomoo paginates
*forward* from `start`, so every US/HK/CN request returned the **oldest** 180
bars of the requested window. The router now sizes `max_count` from the
lookback, and the same call returns 500 bars ending yesterday.

The check stays as the backstop it should always have been — a feed really
can lag — but it should now be rare. If it fires often again, suspect the
data layer before believing the feeds.

## What the output contains

**The ladder table** — one row per timeframe: bar count, last bar, close,
structural trend bias, Trend Matrix direction, RSI(14), ATR as a percentage
of price, position within the window's own range (0 at the low, 1 at the
high), and how price sits against the 10/30/60 EMA stack.

**Per-timeframe detail** — recent BOS/ChoCH events, resting buyside and
sellside liquidity with the nearest pool either side, current support and
resistance trendline prices, Volume Profile POC and value area, the best
Elliott wave count with its conformance score, and any non-neutral
candlestick pattern in the last 5 bars.

**Setup hit rates** — every setup in `SETUP_REGISTRY` that declares the
`swing` horizon, detected over the daily window and run through
`market_lab.probabilities.measure` (the same code the watchlist sweep and the
`setup-backtest` skill use, so the same question asked three ways gives one
answer), reported as levels found / filled / never filled, win rate, average
R and total R. The session-anchored intraday setups are excluded here: they
cannot fire on a daily frame, and listing them all at zero would read as
evidence they failed rather than as a frame they were never measured on.

**Live levels** — levels detected in the last 20 bars that price has not yet
reached, closest first, with entry, projected stop and target, and how far
price must travel to trigger.

## Interpreting it honestly

This is where the skill earns its keep or misleads, so:

- **A hit rate is history on this ticker, not a probability.** It says what
  the setup did over the loaded window on this symbol. It is not a forecast,
  and it is not a claim about the setup in general.
- **Always quote the sample size with the rate.** The script flags anything
  under 10 filled trades, and those flags must survive into the write-up —
  "100% (1 trade)" is honest, a bare "100%" is not.
- **Unfilled levels are information.** A setup with 22 levels and 13 fills
  has a different problem from one that fills every time and loses. Report
  both numbers.
- **The stops and targets are the backtester's defaults** — 1× ATR each, a
  roughly 1:1 planned R:R, with the swing horizon's hold rules (give up
  waiting for a fill after 20 bars, force-close after 40). Those are the
  rules the hit rates were measured under. Quote a different stop and the hit
  rate no longer applies to it.
- **This is the swing-horizon answer.** The same setup measured on 15-minute
  bars often behaves differently and has a far larger sample. Use
  `setup-backtest --compare-horizons` when that question matters.
- **Timeframes disagreeing is a finding, not an error.** Daily up against
  15min down is the normal shape of a pullback. Say what the disagreement
  implies rather than averaging it away.
- **The wave count carries a fit score** and only one degree is counted.
  Below about 0.7, mention it as weak or leave it out.

- **Sentiment is context, never evidence.** The tone line at the end is
  fetched now; every rate above was measured over months of bars. It sits in
  its own section, enters no number, and must not be presented as
  confirmation of a setup.

Do not add a price target, a confidence percentage, or a directional call
that the output does not support. If the evidence is mixed, the write-up
should say it is mixed.

## Presenting the result

Lead with a two or three sentence verdict — the dominant trend, where price
sits in it, and what would change the read. Then the per-timeframe detail,
then the setups. Keep every probability next to its sample size.

If the user asked about a specific trade or direction, answer that question
first and use the rest as support.
