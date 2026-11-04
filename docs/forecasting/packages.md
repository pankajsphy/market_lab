# Multi-leg strategies: straddles, verticals, butterflies, condors, calendars

Open the Options strategies page (`/options/backtest`) and pick a strategy from the list. Each one is a fixed set of legs, defined in `src/market_lab/options/backtest/catalog.py`; ratio spreads and backspreads ([spreads.md](spreads.md)) now run on the same engine. The long strangle keeps its own engine, because its legs exit independently ([strangle.md](strangle.md)).

| Group | Strategy | Legs (per unit) | Strike rule | Return basis |
| --- | --- | --- | --- | --- |
| Straddles & short premium | Long straddle | buy call, buy put | call = put | max loss |
| | Short straddle | sell call, sell put | call = put | reference capital |
| | Short strangle | sell put, sell call | put < call | reference capital |
| Vertical spreads | Bull call | buy call, sell call | long < short | max loss |
| | Bear call | buy call, sell call | short < long | max loss |
| | Bull put | buy put, sell put | long < short | max loss |
| | Bear put | buy put, sell put | short < long | max loss |
| Butterflies & condors | Call / put butterfly | buy lower, sell 2 middle, buy upper | lower < middle < upper | max loss |
| | Iron butterfly | buy put wing, sell put, sell call, buy call wing | wing < short put = short call < wing | max loss |
| | Iron condor | buy put wing, sell put, sell call, buy call wing | each strike below the next | max loss |
| Calendars & diagonals | Call / put calendar | sell near, buy later | same strike | net debit |
| | Call / put diagonal | sell near, buy later | different strikes | net debit |

Butterflies may be broken-wing (unequal wings); a trade whose strikes do not make the named strategy is refused rather than replayed as something else.

## Return basis

Targets and stops are fractions of the return basis, and `net_return` is net P/L divided by it.

- **Max loss**: the trade's own worst payoff at expiry, from its entry fills and entry fees, computed exactly (`options/payoff.extremes`). A 50% target on an iron condor that can lose $380 closes at +$190.
- **Reference capital**: a dollar amount per unit you choose, for strategies whose loss is unbounded. It is not margin or a maximum loss.
- **Net debit**: calendars and diagonals have no single payoff at expiry, so their basis is what they cost. One entered for a credit has no positive basis and is skipped with issue `credit_entry`.

Losses can exceed the basis: a gap is filled at the observed price, not at the stop.

## Mechanics

All legs enter on the first quote moment, within the entry window, when every leg has a fresh executable quote with enough displayed size: bought legs at ask plus slippage, sold legs at bid minus slippage. The package is marked each moment at the side it would close on, and all legs exit together on the final time exit, the stop, or the target, in that order. A moment where any leg lacks an exit quote is skipped; no leg ever exits alone. A package still open at its exit deadline is **incomplete**; no expiry settlement is invented.

Time spreads close before the near leg expires: the exit deadline is clipped to the earliest expiry. Nothing models early assignment, exercise, dividends or margin.

## Inputs

Three CSVs, as for spreads. Entries name each leg by role:

- every strategy: `trade_id,symbol,entry_at,exit_at,spot`, optional `quantity,earnings_at`;
- per leg: `<role>_contract,<role>_strike` — e.g. `long_put_contract`, `short_call_strike`;
- one-expiry strategies: a shared `expiry_at`; calendars and diagonals: `short_front_expiry,long_back_expiry`.

The sample files on the page show the exact columns for the selected strategy. The synthetic demo prices every leg with Black-Scholes on a seeded random walk (`synthetic.py`); it tests mechanics only.

## OpenD recordings

For a package strategy, choose a contract for each leg (and a later expiry for a calendar or diagonal). Recording samples every leg about every ten seconds and writes the role-named entries file, so a finished recording replays like an upload.

## Command line

```
python -m market_lab.forecasting.distribution spread --strategy iron_condor --demo
python -m market_lab.forecasting.distribution spread --strategy put_calendar \
    --quotes quotes.csv --trades entries.csv --sessions sessions.csv --take-profits .1 .25
```
