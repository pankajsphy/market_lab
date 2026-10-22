from __future__ import annotations

import numpy as np
import pandas as pd

from market_lab.data.moomoo_frames import numeric


def summarize_surface(frame, spot, observed_at):
    """Liquidity-filtered ATM variance interpolation and 25-delta skew.

    IV is converted from the SDK's percentage points to annual decimal units.
    Quotes without a bid, positive IV, OI >= 20, or with spread/mid > 50%
    are excluded. Missing expiry brackets remain missing, never extrapolated.
    """
    cols = ["bid_price", "ask_price", "option_open_interest", "option_implied_volatility",
            "option_strike_price", "option_delta"]
    f = frame.copy()
    for c in cols:
        if c not in f:
            f[c] = np.nan
    f = numeric(f, cols)
    mid = (f.bid_price + f.ask_price) / 2
    spread = (f.ask_price - f.bid_price) / mid
    f = f[(f.bid_price > 0) & (f.ask_price >= f.bid_price) & (spread <= .5) &
          (f.option_open_interest >= 20) & (f.option_implied_volatility > 0)].copy()
    now = pd.Timestamp(observed_at).tz_convert("America/New_York").tz_localize(None).normalize()
    f["dte"] = (pd.to_datetime(f.expiry).dt.normalize() - now).dt.days
    f["iv"] = f.option_implied_volatility / 100
    out = {"observed_at": observed_at, "usable_contracts": len(f)}
    points = []
    for dte, g in f[f.dte > 0].groupby("dte"):
        atm = []
        for right in ("CALL", "PUT"):
            side = g[g.option_type == right]
            if side.empty:
                continue
            nearest = side.iloc[np.argmin(abs(side.option_strike_price / spot - 1))]
            if abs(nearest.option_strike_price / spot - 1) <= .10:
                atm.append(nearest.iv)
        if atm:
            points.append((float(dte), float(np.mean(atm))))
    for tenor in (30, 60, 90, 180, 365):
        value = np.nan
        if points:
            x, iv = np.asarray(sorted(points)).T
            if x.min() <= tenor <= x.max():
                value = float(np.sqrt(np.interp(tenor, x, iv ** 2 * x) / tenor))
        out[f"surface_atm_iv_{tenor}"] = value
    out["surface_term_90_30"] = out["surface_atm_iv_90"] - out["surface_atm_iv_30"]
    out["surface_skew_25d_30"] = np.nan
    if not f.empty:
        dte = float(f.iloc[np.argmin(abs(f.dte - 30))].dte)
        near = f[f.dte == dte]
        if abs(dte - 30) <= 10:
            ivs = {}
            for right, target in (("PUT", -.25), ("CALL", .25)):
                side = near[(near.option_type == right) & near.option_delta.notna()]
                if not side.empty:
                    row = side.iloc[np.argmin(abs(side.option_delta - target))]
                    if abs(row.option_delta - target) <= .10:
                        ivs[right] = row.iv
            if len(ivs) == 2:
                out["surface_skew_25d_30"] = float(ivs["PUT"] - ivs["CALL"])
    return out
