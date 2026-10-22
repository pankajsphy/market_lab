"""Turning the gateway's replies into frames that survive arithmetic.

Three shapes come back from the SDK and none of them is quite a DataFrame:

- **A nested dict.** `get_research_analyst_consensus` returns
  `{'highest': 400.0, 'average': 347.98, ...}`; `get_financials_statements`
  returns `{'next_key': ..., 'structure_list': [...]}`. Several option calls
  return a dict wrapping a frame under a key like `event_list`.
- **A 3-tuple.** `get_option_market_statistic` returns three values where
  almost everything else returns `(ret, data)`, so the usual unpack raises
  `too many values to unpack`.
- **A frame with the string `'N/A'` in numeric columns.** The SDK writes it
  literally when a field is unset -- `option_net_open_interest`,
  `option_expiry_date_distance` and `option_contract_multiplier` all do
  (`quote/quote_query.py`). That is the dangerous one: it silently makes the
  column `object` dtype, so `float(x)` either raises far from the cause or,
  worse, a comparison quietly succeeds against a string.

None of this is exotic, but each is a separate small trap and handling them at
every call site is how one of them gets missed. `moomoo_routes._clean` already
does half the job (numpy scalars and NaN to JSON-safe values); this absorbs it
and does the rest.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

# What the SDK writes into a field it has no value for. `'N/A'` is the
# documented one; the others turn up in practice and mean the same thing.
_MISSING = {"N/A", "n/a", "", "None", "null", "--"}


def scrub(value: Any) -> Any:
    """One value, JSON-safe and with the SDK's placeholders as None.

    Absorbs `moomoo_routes._clean`: numpy scalars unwrap, NaN and infinity
    become None (JSON has no literal for either), and `'N/A'` stops
    masquerading as data.
    """
    if isinstance(value, np.generic):
        value = value.item()
    if value is None:
        return None
    if isinstance(value, str):
        return None if value.strip() in _MISSING else value
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


def as_frame(payload: Any, *, key: str | None = None) -> pd.DataFrame:
    """Whatever the SDK returned, as a DataFrame.

    Args:
        key: for a dict that wraps a frame or a list under one key
            (`event_list`, `structure_list`), the key to unwrap. When the
            dict is itself the record -- an analyst consensus, say -- leave it
            None and get a single row.
    """
    if payload is None:
        return pd.DataFrame()
    if isinstance(payload, pd.DataFrame):
        return payload.copy()

    if isinstance(payload, dict):
        if key is not None:
            return as_frame(payload.get(key))
        # A dict of scalars is one record; a dict containing a frame or list
        # under a single key is that thing, unwrapped.
        nested = [v for v in payload.values() if isinstance(v, (pd.DataFrame, list))]
        if len(nested) == 1 and len(payload) <= 2:
            return as_frame(nested[0])
        return pd.DataFrame([payload])

    if isinstance(payload, (list, tuple)):
        rows = [p for p in payload if isinstance(p, dict)]
        if rows:
            return pd.DataFrame(rows)
        return pd.DataFrame()

    return pd.DataFrame()


def unpack(result: Any) -> tuple[Any, Any]:
    """`(ret, data)` from an SDK reply of two *or three* values.

    `get_option_market_statistic` returns three. Unpacking blind raises
    `ValueError: too many values to unpack`, which reads like a bug in the
    caller rather than an inconsistency in the SDK.
    """
    if isinstance(result, tuple) and len(result) >= 2:
        return result[0], result[1] if len(result) == 2 else result[1:]
    return result, None


def numeric(frame: pd.DataFrame, columns) -> pd.DataFrame:
    """Coerce the named columns to real numbers, `'N/A'` becoming NaN.

    Explicit rather than inferred: a column of prices that happens to be all
    placeholders this minute would otherwise stay text and compare wrong
    later, silently.
    """
    out = frame.copy()
    for column in columns:
        if column in out.columns:
            out[column] = pd.to_numeric(
                out[column].map(lambda v: scrub(v)), errors="coerce"
            )
    return out


def records(frame: pd.DataFrame) -> list[dict]:
    """A frame as JSON-safe dicts. What every route returns."""
    if frame is None or frame.empty:
        return []
    return [{k: scrub(v) for k, v in row.items()} for row in frame.to_dict("records")]
