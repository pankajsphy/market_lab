"""Turning measured rows into the ticker x setup table.

One matrix per horizon, never one blended matrix. An intraday rate measured
over 125 sessions of 15-minute bars with a flat-by-the-bell rule and a swing
rate measured over two years of daily bars are answers to different questions;
averaging them, or sorting them into one ranking, produces a number that
describes nothing.

Cells render as `rate (n)` rather than as a bare rate, because a bare 100% and
a bare 62% look comparable on a screen and are not.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from market_lab.probabilities.measure import MIN_MEANINGFUL_SAMPLE

# The metric the table ranks on by default. See `measure.wilson_lower_bound`.
DEFAULT_METRIC = "win_rate_lb"


def to_matrix(
    df: pd.DataFrame,
    *,
    metric: str = DEFAULT_METRIC,
    horizon: str | None = None,
    variant: str = "raw",
) -> pd.DataFrame:
    """Pivot measured rows into tickers (rows) x setups (columns).

    Args:
        df: rows as returned by `ProbabilityDB.load_run`.
        metric: any numeric column -- `win_rate_lb` (default), `win_rate`,
            `avg_r`, `total_r`, `entered`.
        horizon/variant: which slice to pivot. A matrix mixing horizons would
            not mean anything, so `horizon` filters rather than groups.

    Returns:
        DataFrame of the metric, NaN where a setup was never measured on a
        ticker. Empty in, empty out.
    """
    if df.empty:
        return pd.DataFrame()

    slice_ = df[df["variant"] == variant] if "variant" in df else df
    if horizon is not None and "horizon" in slice_:
        slice_ = slice_[slice_["horizon"] == horizon]
    if slice_.empty:
        return pd.DataFrame()

    return slice_.pivot_table(index="ticker", columns="setup", values=metric, aggfunc="last")


def to_markdown(
    df: pd.DataFrame,
    *,
    metric: str = DEFAULT_METRIC,
    horizon: str | None = None,
    variant: str = "raw",
    min_sample: int = MIN_MEANINGFUL_SAMPLE,
) -> str:
    """The matrix as a markdown table of `rate (n)` cells.

    A cell whose sample is below `min_sample` is marked with a trailing `?`.
    That mark is the whole point of the rendering: it survives being pasted
    into a report, where a bare percentage would not carry its own caveat.
    """
    matrix = to_matrix(df, metric=metric, horizon=horizon, variant=variant)
    if matrix.empty:
        return "_no measurements_"

    samples = to_matrix(df, metric="entered", horizon=horizon, variant=variant)
    as_rate = metric in ("win_rate", "win_rate_lb")

    header = f"| ticker | {' | '.join(str(c) for c in matrix.columns)} |"
    divider = "|---" * (len(matrix.columns) + 1) + "|"
    lines = [
        f"**{horizon or 'all'} / {variant} / {metric}** "
        f"-- `?` marks fewer than {min_sample} filled trades",
        "",
        header,
        divider,
    ]

    for ticker, row in matrix.iterrows():
        cells = []
        for setup in matrix.columns:
            value = row[setup]
            n = samples.at[ticker, setup] if setup in samples.columns and ticker in samples.index else None
            if pd.isna(value):
                cells.append("-")
                continue
            shown = f"{value:.0%}" if as_rate else f"{value:.2f}"
            n = 0 if pd.isna(n) else int(n)
            cells.append(f"{shown} ({n})" + ("?" if n < min_sample else ""))
        lines.append(f"| {ticker} | {' | '.join(cells)} |")

    return "\n".join(lines)


def export_csv(
    df: pd.DataFrame,
    path: str | Path,
    *,
    metric: str = DEFAULT_METRIC,
    horizon: str | None = None,
    variant: str = "raw",
) -> Path:
    """Write the matrix to `path`, creating parent directories."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    to_matrix(df, metric=metric, horizon=horizon, variant=variant).to_csv(path)
    return path


def rank_setups(
    df: pd.DataFrame,
    *,
    horizon: str | None = None,
    variant: str = "raw",
    min_sample: int = MIN_MEANINGFUL_SAMPLE,
) -> pd.DataFrame:
    """Setups ranked across the whole watchlist.

    Pooled across tickers deliberately: one ticker's 3 trades says nothing,
    but the same setup's 200 trades across 60 names is the closest this repo
    gets to a statement about the setup itself. Still only a statement about
    this watchlist over this window.

    Pooling has a failure mode this reports rather than hides. A setup that
    fires once or twice per ticker across 50 tickers shows a pooled sample of
    ~100 that looks solid, while *no individual measurement* is meaningful and
    the handful of levels that filled are the ones price happened to move
    decisively toward -- a selection effect, not an edge. A real observed case:
    `volume_weighted_order_block` pooled to 94% over 128 swing trades, from a
    median of 2 trades per ticker.

    So `thin_sample` is true when the pooled count is small **or** when the
    typical ticker contributed too few trades to mean anything, and
    `median_per_ticker` is reported alongside so the shape of the sample is
    visible rather than inferred.
    """
    if df.empty:
        return pd.DataFrame()

    slice_ = df[df["variant"] == variant] if "variant" in df else df
    if horizon is not None and "horizon" in slice_:
        slice_ = slice_[slice_["horizon"] == horizon]
    slice_ = slice_[slice_["entered"] > 0]
    if slice_.empty:
        return pd.DataFrame()

    grouped = slice_.groupby("setup").agg(
        tickers=("ticker", "nunique"),
        levels=("levels", "sum"),
        entered=("entered", "sum"),
        median_per_ticker=("entered", "median"),
        wins=("wins", "sum"),
        losses=("losses", "sum"),
        total_r=("total_r", "sum"),
    )
    from market_lab.probabilities.measure import wilson_lower_bound

    grouped["win_rate"] = grouped["wins"] / (grouped["wins"] + grouped["losses"])
    grouped["win_rate_lb"] = [
        wilson_lower_bound(int(w), int(w + l)) for w, l in zip(grouped["wins"], grouped["losses"])
    ]
    grouped["avg_r"] = grouped["total_r"] / grouped["entered"]
    grouped["thin_sample"] = (grouped["entered"] < min_sample) | (grouped["median_per_ticker"] < min_sample)
    return grouped.sort_values("win_rate_lb", ascending=False)
