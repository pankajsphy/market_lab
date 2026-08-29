"""Fundamental quality filters -- configurable thresholds, not hardcoded,
applied against market_lab.screener.fundamentals's output.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class FundamentalFilters:
    """Default thresholds are a reasonable starting point (liquid, real
    companies with positive earnings) -- tune freely, nothing downstream
    depends on these specific numbers.
    """

    min_market_cap: float = 300_000_000       # $300M -- excludes micro-caps
    min_float_shares: float = 10_000_000      # excludes thinly-floated/manipulation-prone names
    require_positive_eps: bool = True         # trailing EPS > 0
    min_avg_dollar_volume: float = 1_000_000  # 30-day avg $ volume -- basic liquidity floor
    min_price: float = 2.0                    # excludes penny stocks


def apply_filters(df: pd.DataFrame, filters: FundamentalFilters = FundamentalFilters()) -> pd.DataFrame:
    """Keep only rows that pass every configured threshold. Rows with a
    fetch error, or missing the specific field a given threshold checks,
    are dropped (fail-closed: can't verify quality, don't include).
    """
    if df.empty:
        return df

    mask = df["error"].isna() if "error" in df.columns else pd.Series(True, index=df.index)
    mask &= df["market_cap"].notna() & (df["market_cap"] >= filters.min_market_cap)
    mask &= df["float_shares"].notna() & (df["float_shares"] >= filters.min_float_shares)
    mask &= df["avg_dollar_volume_30d"].notna() & (df["avg_dollar_volume_30d"] >= filters.min_avg_dollar_volume)
    mask &= df["price"].notna() & (df["price"] >= filters.min_price)
    if filters.require_positive_eps:
        mask &= df["trailing_eps"].notna() & (df["trailing_eps"] > 0)

    return df[mask].reset_index(drop=True)
