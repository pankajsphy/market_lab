"""Causal daily features. Missing options remain missing; no backward fill."""
from __future__ import annotations

import numpy as np
import pandas as pd

from market_lab.core import indicators as ta
from market_lab.probabilities import regimes


def build_features(bars, options=None, surface=None, *, iv_lag=1, oi_lag=2, max_age_days=4):
    c = bars.close
    f = pd.DataFrame(index=bars.index)
    daily = np.log(c).diff()
    for n in (1, 5, 20, 60):
        f[f"return_{n}"] = np.log(c / c.shift(n))
    for n in (5, 20, 60):
        f[f"rv_{n}"] = daily.rolling(n).std() * np.sqrt(252)
    for n in (20, 60):
        f[f"sma_distance_{n}"] = c / ta.sma(c, n) - 1
    f["rsi_14"] = ta.rsi(c) / 100
    f["macd_hist"] = ta.macd(c).histogram / c
    f["stochastic_14"] = ta.stochastic(bars).k / 100
    f["atr_14"] = ta.atr(bars) / c
    f["volume_ratio"] = np.log(ta.volume_ratio(bars).clip(lower=.001))
    f["mfi_14"] = ta.mfi(bars) / 100
    bands = ta.bollinger_bands(c)
    f["bollinger_width"] = (bands.upper - bands.lower) / bands.mid
    f["regime"] = regimes.classify(c)
    if options is not None and not options.empty:
        o = options.copy()
        o.index = pd.to_datetime(o["session"]).dt.normalize()
        if o.index.has_duplicates:
            raise ValueError("Option history contains duplicate sessions.")
        o = o.reindex(bars.index)
        iv = pd.to_numeric(o["iv"], errors="coerce").where(lambda x: x > 0) / 100
        f["option_iv"] = iv.shift(iv_lag)
        f["option_iv_minus_rv"] = f.option_iv - f.rv_20
        f["option_iv_change_5"] = f.option_iv.diff(5)
        f["option_iv_percentile"] = f.option_iv.rolling(252, min_periods=60).rank(pct=True)
        for name, put, call, lag in (("volume", "put_volume", "call_volume", iv_lag),
                                     ("oi", "put_oi", "call_oi", oi_lag)):
            if put in o and call in o:
                p, q = (pd.to_numeric(o[k], errors="coerce") for k in (put, call))
                f[f"option_put_call_{name}"] = np.log1p((p / q.where(q > 0)).where(p >= 0)).shift(lag)
    if surface is not None and not surface.empty:
        s = surface.copy()
        s["observed_at"] = pd.to_datetime(s.observed_at, utc=True)
        s = s.sort_values("observed_at").drop_duplicates("observed_at", keep="last")
        # Availability is collection time, never the session/date stamped on an option.
        cutoff = (bars.index + pd.Timedelta(hours=16, minutes=30)).tz_localize("America/New_York").tz_convert("UTC")
        surface_cols = [v for v in s if v.startswith("surface_")]
        joined = pd.merge_asof(pd.DataFrame({"cutoff": cutoff}), s[["observed_at"] + surface_cols],
                               left_on="cutoff", right_on="observed_at", direction="backward",
                               tolerance=pd.Timedelta(days=max_age_days))
        for col in surface_cols:
            f[col] = pd.to_numeric(joined[col], errors="coerce").to_numpy()
    return f.replace([np.inf, -np.inf], np.nan)


def base_columns(features):
    return [c for c in features if not c.startswith(("option_", "surface_"))]
