"""Deterministic synthetic data for exercising the pipeline, not market evidence."""
import numpy as np
import pandas as pd


def synthetic_data(rows=1800, seed=17):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end="2026-10-09", periods=rows)
    state = 0
    transition = np.array([[.97, .025, .005], [.04, .94, .02], [.01, .08, .91]])
    records, options = [], []
    previous = 100.
    for day in dates:
        state = rng.choice(3, p=transition[state])
        sigma = [.008, .018, .035][state]
        gap = rng.standard_t(7) * sigma * .30
        ret = rng.standard_t(7) * sigma * .75 + .0002
        opening = previous * np.exp(gap)
        close = opening * np.exp(ret)
        high = max(opening, close) * np.exp(abs(rng.normal(0, sigma*.4)))
        low = min(opening, close) * np.exp(-abs(rng.normal(0, sigma*.4)))
        records.append([opening, high, low, close, int(rng.lognormal(14, .5))])
        options.append({"session": str(day.date()), "iv": sigma*np.sqrt(252)*120,
                        "hv30": sigma*np.sqrt(252)*100, "underlying_price": close,
                        "call_volume": 1000., "put_volume": 900 + 200*state,
                        "call_oi": 5000., "put_oi": 4000 + 1000*state})
        previous = close
    bars = pd.DataFrame(records, columns=["open", "high", "low", "close", "volume"], index=dates)
    bars.index.name = "date"
    return bars, pd.DataFrame(options)
