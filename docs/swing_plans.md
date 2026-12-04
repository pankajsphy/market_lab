# Swing plans

The **Swing plans** page (Research → Swing plans, `/swing`) shows a daily plan
for each ticker:

1. a key levels and volatility table
2. two standard setups, a pullback retest and a momentum breakout, each with a
   stop zone and a target zone
3. caveats

Plans are rewritten after each close by the `swing_plans` task, and on demand
from the page.

| Piece | Where |
| --- | --- |
| The measured numbers | `src/market_lab/core/swing_profile.py` |
| The plan's format (Claude system prompt) | `_SWING_SHAPE` in `src/market_lab/dashboard_api/claude_bridge.py` |
| Writing, storage, refresh queue, API | `src/market_lab/dashboard_api/swing_routes.py`, `swing_plans_db.py` |
| Daily task | `swing_plans` kind in `src/market_lab/tasks/kinds.py` |
| Page | `frontend/src/pages/SwingPlansPage.tsx` |

## Measured first, written second

market_lab computes every number in a plan from completed daily sessions
before Claude sees anything:

- ATR(14), as a price and as a percentage of the close.
- **Gap risk:** the share of the past year's sessions that opened more than
  half an ATR away from the prior close.
- The 5-, 20-, 50-, 100- and 200-day simple moving averages. Each has a slope
  over ten sessions and a note of which side of it price closed.
- The MACD histogram and how many sessions ago it last changed sign. RSI(14).
- Last-session volume against its 20-session and 50-session averages.
- The 52-week range and the last 20 sessions' box.
- **Beta** against the S&P/ASX 200 (ASX names) or SPY (US names), from one
  year of daily returns. This is not the five-year monthly beta quote sites
  show, and the two can differ a lot: PLS is 1.57 here and 0.95 on Yahoo.
- **The level ladder.** Swing pivots from the last six months, the averages,
  the box edges and the 52-week extremes, merged into bands where they sit
  within a third of an ATR of each other. The four nearest bands above and
  below the close are listed.

The prompt also includes these blocks, which the brief already uses: the
key-level stacks, unswept liquidity pools, accumulation readings, short
interest, measured setup edges, quote and estimates, and news. Claude must
take every price from this context. A stop or target zone has to be a band
from the ladder, never an ATR multiple or a percentage. So a plan can be wrong
about what a level means, but not about where it is. The page shows the
numbers the plan was written from beside the text, so any level can be
checked.

market_lab has no live commodity or futures data. A caveat may name what
usually moves the stock overnight (lithium for PLS, for example) as general
knowledge, but it may not quote a price for it.

## Refreshing

- **Refresh** on a plan rewrites that ticker's plan.
- **Write plan** writes one for any ticker you type. ASX tickers need `.AX`.
- **Refresh all** rewrites every ticker in the universe. The universe is the
  `swing_plans` task's ticker list if that task exists, otherwise your held
  positions.

Each plan is a fresh Claude session of about a minute (PLS.AX took 50 s).
Refreshes run one at a time. Pressing Refresh while a batch is running adds
the ticker to the end of the queue. The page shows plans as they finish.

Every plan is kept. The list marks a plan more than a day old, and earlier
plans for a ticker stay available from the selector above it.

## Asking about a plan

Under each plan, **Ask about this plan** is a chat for the session the plan
was written for: "it fell to 2.31 but now 2.36", "what should I watch into
the close?". Every question goes out with a NOW block that market_lab
measures as it is asked (`src/market_lab/dashboard_api/swing_chat.py`):

- the exchange's local time, the session phase and the minutes left to the
  close. For the ASX that includes the closing auction (16:00–16:10, with the
  match at 16:10–16:12) and a flag on Fridays.
- today's open, high and low with their times, the last price, the session
  VWAP and the range in ATRs, all from 5-minute bars.
- volume so far against what the previous week's sessions had traded **by
  the same clock time**, so "light afternoon volume" is a measurement.
- where the last price sits on the plan's ladder, and which bands today's
  range has traded into.
- your open holding from the portfolio ledger.

The first question in a thread also carries the plan text and its profile.
Follow-ups carry only a fresh NOW block. ASX intraday bars come from yfinance
and run about 20 minutes late, so type the price you see: the chat treats it
as the latest. Answers lead with a verdict against the plan's bands. Where the
next move decides things they add a small table: if price does X, what it
means, and the next step for the plan. Any rule of thumb not measured on the
ticker is labelled as one. Each plan keeps its own thread in the browser, and
**Clear** starts a new one.

## The daily task

Tasks → New → **Write daily swing plans**. Choose held positions, the
watchlist (capped by `limit`), or a list of tickers. The default schedule is
weekdays at 17:30 Sydney. That is after the ASX close and its data settling,
and US names get the session that closed that morning. As with every task,
review it and complete a dry run before enabling it. The dry run writes one
plan.

## What a plan is not

A plan describes how its structure is commonly traded; it is not an
instruction. The setups are standard patterns. Unless a plan names a measured
edge from the probability sweep, with its sample size and Wilson bound, its
setups have not been backtested on that ticker.
