"""Next-trading-bar close direction labels, never a same-bar target."""

from __future__ import annotations

import numpy as np
import pandas as pd


def make_daily_labels(df: pd.DataFrame) -> pd.DataFrame:
    """Label each completed bar with the *following observed bar*.

    Input index must be strictly increasing and unique; do not sort silently,
    since this could change the meaning of a row's target. Invalid closes are
    rejected rather than yielding misleading up/down labels. The final bar has
    no known target and is omitted. Zero return is not up.
    """
    if not df.index.is_unique or not df.index.is_monotonic_increasing:
        raise ValueError("bar index must be unique and strictly increasing")
    close_cols = [col for col in df.columns if isinstance(col, str) and col.lower() == "close"]
    if len(close_cols) != 1:
        raise ValueError("close column missing or ambiguous")
    close = pd.to_numeric(df[close_cols[0]], errors="coerce")
    if not np.isfinite(close.to_numpy(dtype=float)).all() or (close <= 0).any():
        raise ValueError("close must contain only finite positive prices")

    current = close.iloc[:-1]
    target = close.iloc[1:].to_numpy(dtype=float)
    result = pd.DataFrame(index=df.index[:-1])
    result["target_close"] = target
    result["target_date"] = pd.Series(df.index[1:], index=result.index)
    result["next_return"] = target / current.to_numpy(dtype=float) - 1
    result["up"] = (result["next_return"] > 0).astype(bool)
    return result
