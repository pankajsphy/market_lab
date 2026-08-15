"""Chart annotation for TradeLevels, mirroring `market_lab.core`'s "one
function per overlay kind" pattern (see e.g. `structure.py`'s
`plot_structure_on_axis`, `pd_array.py`'s `plot_zones_on_axis`).
"""

from __future__ import annotations

import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd

from market_lab.strategies.vp_playbook.setups.base import TradeLevel

_DIRECTION_COLORS = {"long": "#1a9850", "short": "#d73027"}


def plot_levels_on_axis(ax, levels: list[TradeLevel], *, label_x: float = 0.99) -> None:
    """Draw each level as a horizontal dashed line spanning `ax`, colored
    by direction, with a small right-edge label naming its setup kind (and
    any confluences it picked up from `setups.price_action.add_confluences`).
    """
    trans = ax.get_yaxis_transform()  # x in axes-fraction, y in data coords
    for level in levels:
        color = _DIRECTION_COLORS.get(level.direction, "#666666")
        ax.axhline(level.price, color=color, linestyle="--", linewidth=1.0, alpha=0.8, zorder=3)
        label = level.setup_kind + (f" ({'+'.join(level.confluences)})" if level.confluences else "")
        ax.text(label_x, level.price, f" {label}", color=color, fontsize=7, ha="right", va="bottom", transform=trans)


def plot_candle_chart(
    df: pd.DataFrame, levels: list[TradeLevel], output_path: str, *, title: str = ""
) -> None:
    """Save a candlestick chart of `df` with `levels` drawn as horizontal lines."""
    fig, axes = mpf.plot(
        df[["open", "high", "low", "close", "volume"]],
        type="candle",
        volume=True,
        style="yahoo",
        title=title,
        returnfig=True,
    )
    plot_levels_on_axis(axes[0], levels)
    fig.savefig(output_path, dpi=120, bbox_inches="tight")
    plt.close(fig)
