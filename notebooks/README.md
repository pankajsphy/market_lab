# Analysis notebooks

Exploratory work that is not yet a detector, a script or a test. A notebook is
the right home for a question you are still forming — "does this pattern do
anything?", "what does this distribution look like?" — and the wrong home for
anything the app depends on.

## Setup

```bash
uv sync --group notebook      # opt-in; not in the default environment
uv run jupyter lab
```

The package is installed from `src/`, so `import market_lab` works in a kernel
started this way with no `sys.path` fiddling. Starting Jupyter outside `uv run`
is the usual reason an import fails.

## Where things go

| | |
|---|---|
| `notebooks/*.ipynb` | committed — analysis worth keeping and re-reading |
| `notebooks/scratch/` | **gitignored** — anything with real positions in it |

**A committed notebook carries its outputs.** A cell that printed holdings,
cost basis or broker balances leaves that in the file, and it is the same class
of financial record as the `*.db` files the repo already refuses to track —
only harder to notice in a diff. Two rules follow:

- Work touching the portfolio goes in `scratch/`.
- Before committing anything else, **Kernel → Restart and Clear All Outputs**.
  A notebook whose outputs are cleared also diffs legibly, which is the second
  reason to do it.

## What a notebook is not

This repo's convention is that a measurement only counts once it is
reproducible — which means a script, with its result written down where the
thing it qualifies will be read. `scripts/measure_mss.py` is the shape:
it runs from the command line, prints sample sizes and a Wilson bound, and the
finding is quoted in the module docstring of the detector it judges.

So when a notebook finds something, promote it. The notebook is how you found
out; it is not where the finding lives, because nothing re-runs a notebook and
a stale cell is indistinguishable from a current one.

Two things this repo has learned the hard way are worth carrying in:

- **Measure before believing it.** A plausible mechanism is not evidence. Among
  the things that looked obvious here and were not: oscillator agreement adds
  no hit rate, the neural weight oscillator is a coin flip, the wedge bias is
  real but belongs to slope rather than convergence, and an MSS follows through
  *less* often than a plain ChoCH.
- **Check whether a result could be produced by definitions alone** before
  believing it is about the market.

## Starting points

- `00_start_here.ipynb` — loads bars and runs the main detectors against them.
- `01_streak_conditional_probability.ipynb` — P(next bar up | the last k bars
  went one way), for a ticker, a timeframe and a bar count, against the base
  rate rather than against 50%. Also conditions on an indicator (RSI, MACD,
  volume, Bollinger — swappable in one line) and scores the run against what
  that indicator achieves *alone*, since RSI is high because price went up.
- `02_session_correlation.ipynb` — does one part of the day predict the next?
  Computes the naive and the tradeable answer side by side, because the gap
  between them is the lesson.
