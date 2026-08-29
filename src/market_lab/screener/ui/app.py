"""Streamlit viewer over screener.db.

Usage:
    uv run streamlit run src/market_lab/screener/ui/app.py

This is a *viewer*, not a re-runner: all fetching/scoring happens in
scripts/run_screener.py (the weekend batch job); the app only reads past
runs from screener.db and, for the detail/chart view, re-fetches just the
one selected ticker's OHLCV on demand to draw its chart.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from market_lab.core.indicators import rsi as compute_rsi
from market_lab.core.pd_array import find_fair_value_gaps
from market_lab.core.plotly_charts import build_interactive_chart
from market_lab.core.structure import analyze_structure
from market_lab.data.router import get_ohlcv
from market_lab.screener.db import ScreenerDB
from market_lab.screener.pipeline import DEFAULT_LOOKBACK_DAYS
from market_lab.screener.scoring import score_ticker
from market_lab.screener.trade_plan import build_trade_plan

st.set_page_config(page_title="Market Lab Screener", layout="wide")

_MARKET_CAP_BANDS = {
    "All": (0.0, float("inf")),
    "Micro (<$300M)": (0.0, 300e6),
    "Small ($300M-$2B)": (300e6, 2e9),
    "Mid ($2B-$10B)": (2e9, 10e9),
    "Large (>$10B)": (10e9, float("inf")),
}


@st.cache_data(ttl=300)
def _load_run_dates() -> list[str]:
    return ScreenerDB().list_run_dates()


@st.cache_data(ttl=300)
def _load_run(run_date: str) -> pd.DataFrame:
    return ScreenerDB().get_run(run_date)


@st.cache_data(ttl=300, show_spinner="Fetching chart data...")
def _load_detail(ticker: str, lookback_days: int = DEFAULT_LOOKBACK_DAYS):
    df = get_ohlcv(ticker, ktype="daily", lookback_days=lookback_days)
    df.columns = [str(c).lower() for c in df.columns]
    df["rsi14"] = compute_rsi(df["close"])
    swings, events = analyze_structure(df, lookback=3)
    fvgs = find_fair_value_gaps(df, max_gaps_per_side=len(df))
    score = score_ticker(df)
    plan = build_trade_plan(df, score.active_long_levels)
    return df, swings, events, fvgs, score, plan


def _render_sidebar_filters(df: pd.DataFrame) -> pd.DataFrame:
    st.sidebar.header("Filters")

    markets = sorted(df["market"].dropna().unique().tolist())
    selected_markets = st.sidebar.multiselect("Market", markets, default=markets)

    min_score = st.sidebar.slider("Min score", 0.0, 100.0, 0.0, step=1.0)

    sectors = sorted(df["sector"].dropna().unique().tolist())
    selected_sectors = st.sidebar.multiselect("Sector", sectors, default=sectors)

    band_label = st.sidebar.selectbox("Market cap", list(_MARKET_CAP_BANDS.keys()), index=0)
    lo, hi = _MARKET_CAP_BANDS[band_label]

    out = df[
        df["market"].isin(selected_markets)
        & (df["score"] >= min_score)
        & (df["sector"].isin(selected_sectors) | df["sector"].isna())
        & (df["market_cap"].fillna(0.0).between(lo, hi))
    ]
    return out


def main() -> None:
    st.title("Market Lab Screener")
    st.caption("Rule-based, long-biased composite score — a heuristic ranking, not a statistical win probability. See scoring.py for the exact components.")

    run_dates = _load_run_dates()
    if not run_dates:
        st.warning("No screener runs found yet. Run `python scripts/run_screener.py` first.")
        return

    run_date = st.sidebar.selectbox("Run date", run_dates, index=0)
    df = _load_run(run_date)
    if df.empty:
        st.info(f"No results stored for {run_date}.")
        return

    filtered = _render_sidebar_filters(df)
    st.subheader(f"{len(filtered)} / {len(df)} tickers — run {run_date}")

    display_cols = [
        "watchlist", "ticker", "market", "score", "trend_bias", "n_active_long_levels",
        "profile_shape", "value_area_position", "rsi", "price", "market_cap", "sector",
    ]
    table = filtered[display_cols].sort_values("score", ascending=False).rename(columns={"watchlist": "📌"})
    table["📌"] = table["📌"].astype(bool).map({True: "📌", False: ""})
    selection = st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
    )

    selected_rows = selection.selection.rows if selection is not None else []
    if not selected_rows:
        st.info("Select a row above to see its score breakdown and chart. 📌 marks tickers pinned to your watchlist (always tracked, never filtered out).")
        return

    ranked = filtered[display_cols].sort_values("score", ascending=False).reset_index(drop=True)
    row = ranked.iloc[selected_rows[0]]
    ticker, market = row["ticker"], row["market"]

    st.markdown(f"### {ticker} ({market}) — score {row['score']:.1f}")
    cols = st.columns(5)
    cols[0].metric("Trend", str(row["trend_bias"] or "-"))
    cols[1].metric("Active long setups", int(row["n_active_long_levels"]))
    cols[2].metric("Profile shape", str(row["profile_shape"] or "-"))
    cols[3].metric("Value area", str(row["value_area_position"] or "-"))
    cols[4].metric("RSI", f"{row['rsi']:.1f}" if pd.notna(row["rsi"]) else "-")

    try:
        chart_df, swings, events, fvgs, score, plan = _load_detail(ticker)
    except Exception as exc:
        st.error(f"Could not fetch chart data for {ticker}: {exc}")
        return

    st.markdown("#### Trade plan")
    st.caption(
        "Heuristic entry/exit levels, not personalized or guaranteed advice: entries are the "
        "same untouched long setups behind the score above; stops/targets come from "
        "scanning.risk's Volume Profile placement (behind/ahead of the nearest low/high-volume "
        "zone), falling back to a fixed ATR multiple when a profile can't be built."
    )
    if not plan:
        st.info("No active long setup currently has a valid entry/exit plan for this ticker.")
    else:
        primary = plan[0]
        st.markdown(
            f"**Primary idea:** {primary.setup_kind} long at **${primary.entry:.2f}** "
            f"({primary.distance_to_entry_pct:+.1f}% from current price) — "
            f"stop **${primary.stop:.2f}** ({-primary.risk_pct:.1f}%), "
            f"target **${primary.target:.2f}** (+{primary.reward_pct:.1f}%), "
            f"R:R **{primary.risk_reward:.1f}**"
        )
        plan_df = pd.DataFrame([
            {
                "Setup": r.setup_kind,
                "Entry": r.entry,
                "Stop": r.stop,
                "Target": r.target,
                "Risk %": -r.risk_pct,
                "Reward %": r.reward_pct,
                "R:R": r.risk_reward,
                "Dist. to entry %": r.distance_to_entry_pct,
                "Confluences": ", ".join(r.confluences) if r.confluences else "-",
            }
            for r in plan
        ])
        st.dataframe(
            plan_df.style.format({
                "Entry": "{:.2f}", "Stop": "{:.2f}", "Target": "{:.2f}",
                "Risk %": "{:+.1f}", "Reward %": "{:+.1f}", "R:R": "{:.1f}",
                "Dist. to entry %": "{:+.1f}",
            }),
            width="stretch", hide_index=True,
        )

    fig = build_interactive_chart(ticker, chart_df, swings=swings, events=events, fvgs=fvgs, title=f"{ticker} — daily")
    for i, r in enumerate(plan):
        is_primary = i == 0
        fig.add_hline(
            y=r.entry, line=dict(color="#1a9850", dash="solid" if is_primary else "dot", width=1.6 if is_primary else 1.0),
            annotation_text=f"{r.setup_kind} entry" if is_primary else None,
            annotation_position="right", row=1, col=1,
        )
        if is_primary:
            fig.add_hline(y=r.stop, line=dict(color="#d73027", dash="dash", width=1.2), annotation_text="stop", annotation_position="right", row=1, col=1)
            fig.add_hline(y=r.target, line=dict(color="#1f77b4", dash="dash", width=1.2), annotation_text="target", annotation_position="right", row=1, col=1)
    st.plotly_chart(fig, width="stretch")


if __name__ == "__main__":
    main()
