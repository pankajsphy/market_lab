/**
 * What the backtest columns actually mean.
 *
 * One definition per term, in one place, because these labels appear on two
 * different surfaces — the Backtesting grid and the single-setup metric tiles —
 * and a metric explained two ways is worse than one explained none.
 *
 * Every definition here is written from the code that produces the number
 * (`strategies/vp_playbook/backtest/engine.py` and `report.py`), not from the
 * general finance meaning of the word, so it says what this app computed
 * rather than what the term usually implies.
 */
export const GLOSSARY: Record<string, string> = {
  levels: "Entry levels the detector found over the whole history, whether or not price ever reached them.",

  filled:
    "Levels price actually traded to, so a position was opened. The rest expired unfilled — a setup can look busy and still rarely trigger.",

  "never filled":
    "Levels price never reached before the horizon's wait limit expired. Not losses; trades that never happened.",

  "win rate":
    "Share of filled trades that closed positive. On its own it says nothing about whether the setup made money — see Avg R.",

  "wilson lb":
    "The 95% lower bound on that win rate given how many trades it came from. 70% on 10 trades and 70% on 500 are not the same claim, and this is the number the probability sweep ranks on.",

  "avg r":
    "R is one trade's profit or loss divided by its risk — the distance from the entry to the initial stop. +1R means it gained exactly what it put at risk; −1R means the stop was hit. Avg R is the mean across filled trades, so it is the expectancy per trade in units of risk. This, not the win rate, is what says whether a setup makes money: 40% winners at +2R each is profitable, 60% winners at 1:1 barely is.",

  "total r":
    "Every trade's R added up. Scales with how often the setup fired, so compare Avg R between setups and read this for the size of the sample's total result.",

  "max dd (r)":
    "The deepest peak-to-trough fall of the running R total, in R. What the losing streak would have cost, in units of the risk taken per trade.",

  "planned r:r":
    "The reward-to-risk aimed for at entry — target distance divided by stop distance — averaged over trades. What was planned, not what was achieved.",

  "net win":
    "The win rate after paying the round-trip cost. A trade that scraped a small gross profit becomes a loss once both sides are paid for.",

  "net avg r":
    "Expectancy per trade after the round-trip cost. The column the cost model exists for: on 15-minute bars a setup can read positive gross and negative here, because the stop distance is small relative to the cost.",

  "wins / losses":
    "How the filled trades resolved at a stop or target. Timeouts and session closes are counted apart, so these two need not add up to Filled.",

  "bars / sessions":
    "How much history the measurement actually saw — bars, and the number of trading days they span. A small sample is a small sample however good the rate looks.",

  timeouts:
    "Trades that hit neither stop nor target before the horizon's hold limit, closed at the last bar instead.",

  "session closes":
    "Intraday trades flattened at the bell rather than at a stop or target. A high count means the horizon's hold limit, not the setup, decided the outcome.",

  cost:
    "Round-trip cost in basis points per side — commission plus roughly half the spread — charged on entry and again on exit. Zero reproduces the stored probability-sweep figures exactly. Note this does not model gap risk: a stop is still assumed to fill at the stop.",

  stop:
    "How far the stop sits from the entry, and in what units. × ATR scales with each name's own volatility; % of entry is the same everywhere and is what a broker order looks like.",

  target:
    "How far the target sits from the entry. × the stop (R) sets it as a multiple of the stop distance, so the planned reward-to-risk is fixed regardless of the stop's own units.",

  "exit rule":
    "How a position is managed after entry. fixed leaves stop and target alone; breakeven moves the stop to entry at 75% of the way to target; lockin moves it to entry plus 30% of the planned move; alternative only stops on a close beyond the level.",

  timeframe:
    "The bar interval and how much history the horizon uses — and its hold limits. A setup measured on 15-minute bars is a different claim from the same setup on daily.",
};

/** Look a term up case-insensitively; undefined when there is no definition. */
export function define(term: string): string | undefined {
  return GLOSSARY[term.trim().toLowerCase()];
}
