"""Point-in-time availability gate for external observations."""

from __future__ import annotations

import pandas as pd


def asof_gate(frame: pd.DataFrame, origin: object, *, available_at_col: str = "available_at") -> pd.DataFrame:
    """Keep only observations published no later than ``origin``.

    An unknown availability timestamp is not evidence of availability and is
    excluded. Invalid timestamps and incompatible timezones fail closed.
    """
    if available_at_col not in frame:
        raise ValueError(f"missing {available_at_col} column")
    try:
        available = pd.to_datetime(frame[available_at_col], errors="raise")
        cutoff = pd.Timestamp(origin)
        mask = available.notna() & available.le(cutoff)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"invalid {available_at_col} timestamps or origin: {exc}") from exc
    return frame.loc[mask].copy()
