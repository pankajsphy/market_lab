from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from market_lab.asx.trade_explorer_profiles import STRATEGY_PROFILES


def launch_strategy_trade_explorer(
    namespace: Mapping[str, Any],
    strategy_profiles: Mapping[str, Mapping[str, Any]] | None = None,
) -> None:
    """Render an interactive trade explorer widget in notebooks.

    Parameters
    ----------
    namespace:
        Notebook variable namespace, typically passed as ``globals()``.
    strategy_profiles:
        Optional strategy profile mapping to override defaults.
    """
    try:
        import ipywidgets as widgets
        from IPython.display import clear_output, display
    except Exception as exc:
        print("ipywidgets is required for interactive controls.")
        print(f"Import error: {exc}")
        return

    import pandas as pd

    from market_lab.asx.plot_trade_patterns import explain_trade_steps, plot_trade_with_patterns

    profiles = dict(strategy_profiles or STRATEGY_PROFILES)
    if not profiles:
        print("No strategy profiles are configured.")
        return

    default_strategy = "FVG Scalping" if "fvg_scalp_result" in namespace else "Opening Box"

    strategy_dd = widgets.Dropdown(
        options=list(profiles.keys()),
        value=default_strategy,
        description="Strategy:",
        layout=widgets.Layout(width="300px"),
    )

    symbol_dd = widgets.Dropdown(
        options=[],
        description="Symbol:",
        layout=widgets.Layout(width="220px"),
    )

    idx_slider = widgets.IntSlider(
        value=0,
        min=0,
        max=0,
        step=1,
        description="Trade #",
        continuous_update=False,
        layout=widgets.Layout(width="430px"),
    )

    refresh_btn = widgets.Button(description="Refresh Trades", button_style="info")
    prev_btn = widgets.Button(description="Previous", button_style="")
    next_btn = widgets.Button(description="Next", button_style="")
    plot_btn = widgets.Button(description="Plot Selected Trade", button_style="success")

    autosave_chk = widgets.Checkbox(value=False, description="Auto-save PNG")
    save_dir_txt = widgets.Text(
        value="asx/outputs/trade_plots",
        description="Save dir:",
        layout=widgets.Layout(width="430px"),
    )

    out = widgets.Output()

    def current_result_df() -> pd.DataFrame:
        profile = profiles[strategy_dd.value]
        result_var = profile["result_var"]
        res = namespace.get(result_var)
        if res is None:
            return pd.DataFrame()

        trades = getattr(res, "trades", pd.DataFrame())
        if trades is None:
            return pd.DataFrame()
        return trades.copy()

    def refresh_symbols(_=None) -> None:
        df = current_result_df()
        if df.empty or "symbol" not in df.columns:
            symbol_dd.options = []
            symbol_dd.value = None
            symbol_dd.disabled = True
            return

        symbols = sorted(df["symbol"].dropna().unique().tolist())
        symbol_dd.options = symbols
        symbol_dd.disabled = len(symbols) <= 1
        if symbols:
            symbol_dd.value = symbols[0]

    def get_trade_subset() -> pd.DataFrame:
        df = current_result_df()
        if df.empty or symbol_dd.value is None:
            return pd.DataFrame()
        return df[df["symbol"] == symbol_dd.value].reset_index(drop=True)

    def update_nav_state(subset: pd.DataFrame) -> None:
        has_rows = not subset.empty
        prev_btn.disabled = (not has_rows) or idx_slider.value <= idx_slider.min
        next_btn.disabled = (not has_rows) or idx_slider.value >= idx_slider.max
        plot_btn.disabled = not has_rows

    def refresh(_=None) -> None:
        subset = get_trade_subset()
        with out:
            clear_output(wait=True)

            profile = profiles[strategy_dd.value]
            result_var = profile["result_var"]
            if result_var not in namespace:
                idx_slider.min = 0
                idx_slider.max = 0
                idx_slider.value = 0
                update_nav_state(pd.DataFrame())
                print(
                    f"Result '{result_var}' is not available in memory. "
                    "Run the corresponding backtest cell first, then refresh."
                )
                return

            if subset.empty:
                idx_slider.min = 0
                idx_slider.max = 0
                idx_slider.value = 0
                update_nav_state(subset)
                print(f"No trades for symbol {symbol_dd.value} in {strategy_dd.value}.")
                return

            idx_slider.min = 0
            idx_slider.max = len(subset) - 1
            idx_slider.value = min(max(idx_slider.value, idx_slider.min), idx_slider.max)
            update_nav_state(subset)

            print(f"Available trades: {len(subset)} for {symbol_dd.value} ({strategy_dd.value})")
            display(
                subset[
                    [
                        "symbol",
                        "direction",
                        "entry_time",
                        "exit_time",
                        "entry_price",
                        "exit_price",
                        "pnl",
                        "reason",
                    ]
                ]
            )

    def plot_selected(_=None) -> None:
        subset = get_trade_subset()
        with out:
            clear_output(wait=True)

            if subset.empty:
                print("No trade to plot.")
                return

            row = subset.iloc[idx_slider.value]
            profile = profiles[strategy_dd.value]
            selected_interval = profile["interval"]
            pre_mins = profile["pre_mins"]
            post_mins = profile["post_mins"]

            save_path = None
            if autosave_chk.value:
                save_dir = Path(save_dir_txt.value).expanduser()
                save_dir.mkdir(parents=True, exist_ok=True)
                ts = pd.Timestamp(row["entry_time"]).strftime("%Y%m%d_%H%M")
                strat_slug = strategy_dd.value.lower().replace(" ", "_")
                file_name = f"{row['symbol']}_{strat_slug}_trade_{idx_slider.value}_{ts}.png"
                save_path = save_dir / file_name

            print(
                f"\nPlotting {row['symbol']} trade #{idx_slider.value} "
                f"| {row['direction']} | pnl={row['pnl']:.3f} | strategy={strategy_dd.value}"
            )

            plot_trade_with_patterns(
                symbol=row["symbol"],
                trade=row,
                interval=selected_interval,
                pre_minutes=pre_mins,
                post_minutes=post_mins,
                strategy_name=strategy_dd.value,
                title_prefix=f"{strategy_dd.value} | ",
                show=True,
                save_path=save_path,
            )

            if save_path is not None:
                print(f"Saved chart: {save_path}")

            print("\nStep-by-step trade explanation:")
            for line in explain_trade_steps(
                symbol=row["symbol"],
                trade=row,
                interval=selected_interval,
                pre_minutes=pre_mins,
                post_minutes=post_mins,
                strategy_name=strategy_dd.value,
            ):
                print(line)

            update_nav_state(subset)

    def go_prev(_=None) -> None:
        if idx_slider.value > idx_slider.min:
            idx_slider.value -= 1
            plot_selected()

    def go_next(_=None) -> None:
        if idx_slider.value < idx_slider.max:
            idx_slider.value += 1
            plot_selected()

    def on_slider_change(change: dict[str, Any]) -> None:
        if change.get("name") == "value":
            subset = get_trade_subset()
            update_nav_state(subset)

    def on_strategy_change(change: dict[str, Any]) -> None:
        if change.get("name") == "value":
            refresh_symbols()
            refresh()

    strategy_dd.observe(on_strategy_change, names="value")
    symbol_dd.observe(refresh, names="value")
    idx_slider.observe(on_slider_change, names="value")

    refresh_btn.on_click(refresh)
    plot_btn.on_click(plot_selected)
    prev_btn.on_click(go_prev)
    next_btn.on_click(go_next)

    controls = widgets.HBox([strategy_dd, symbol_dd])
    nav = widgets.HBox([prev_btn, next_btn, plot_btn])
    options = widgets.HBox([autosave_chk, save_dir_txt])
    display(widgets.VBox([controls, idx_slider, nav, options, refresh_btn, out]))

    refresh_symbols()
    refresh()
