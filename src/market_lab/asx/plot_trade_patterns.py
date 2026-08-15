"""
Utilities to visualize individual trades with candlesticks and detected patterns.

Patterns currently overlaid:
- Bullish / bearish Fair Value Gaps (3-candle structure)
- Bullish / bearish engulfing candles

Typical notebook usage:

    from market_lab.asx.plot_trade_patterns import plot_trade_with_patterns
    fig, ax = plot_trade_with_patterns("MRVL", trade_row, interval="1m")
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

from market_lab.strategies.generic_data_legacy import fetch_ohlcv


@dataclass
class PatternEvent:
    index: int
    ts: pd.Timestamp
    kind: str
    top: float | None = None
    bottom: float | None = None


def _detect_fvg_events(df: pd.DataFrame) -> list[PatternEvent]:
    events: list[PatternEvent] = []
    if len(df) < 3:
        return events

    for i in range(2, len(df)):
        c0 = df.iloc[i - 2]
        c2 = df.iloc[i]

        # Bullish FVG: candle 3 low above candle 1 high
        if float(c2["Low"]) > float(c0["High"]):
            events.append(
                PatternEvent(
                    index=i,
                    ts=df.index[i],
                    kind="bullish_fvg",
                    bottom=float(c0["High"]),
                    top=float(c2["Low"]),
                )
            )

        # Bearish FVG: candle 3 high below candle 1 low
        if float(c2["High"]) < float(c0["Low"]):
            events.append(
                PatternEvent(
                    index=i,
                    ts=df.index[i],
                    kind="bearish_fvg",
                    bottom=float(c2["High"]),
                    top=float(c0["Low"]),
                )
            )

    return events


def _detect_engulfing_events(df: pd.DataFrame) -> list[PatternEvent]:
    events: list[PatternEvent] = []
    if len(df) < 2:
        return events

    for i in range(1, len(df)):
        prev = df.iloc[i - 1]
        curr = df.iloc[i]

        prev_open = float(prev["Open"])
        prev_close = float(prev["Close"])
        curr_open = float(curr["Open"])
        curr_close = float(curr["Close"])

        bullish = (
            curr_close > curr_open
            and prev_close < prev_open
            and curr_open < prev_close
            and curr_close > prev_open
        )
        bearish = (
            curr_close < curr_open
            and prev_close > prev_open
            and curr_open > prev_close
            and curr_close < prev_open
        )

        if bullish:
            events.append(PatternEvent(index=i, ts=df.index[i], kind="bullish_engulfing"))
        if bearish:
            events.append(PatternEvent(index=i, ts=df.index[i], kind="bearish_engulfing"))

    return events


def _prepare_trade_window(
    symbol: str,
    entry_time: pd.Timestamp,
    exit_time: pd.Timestamp,
    interval: str,
    pre_minutes: int,
    post_minutes: int,
) -> pd.DataFrame:
    start = (entry_time - timedelta(minutes=pre_minutes)).date().isoformat()
    end = (exit_time + timedelta(minutes=post_minutes) + timedelta(days=1)).date().isoformat()

    raw = fetch_ohlcv(symbol, start, end, interval=interval)
    if raw.empty:
        return raw

    left = entry_time - timedelta(minutes=pre_minutes)
    right = exit_time + timedelta(minutes=post_minutes)
    return raw.loc[(raw.index >= left) & (raw.index <= right)].copy()


def _reconstruct_fvg_scalping_levels(
    symbol: str,
    entry_time: pd.Timestamp,
    direction: str,
    tick_size: float,
    risk_reward: float,
) -> tuple[float, float] | None:
    """Rebuild exact stop/target for one FVG scalping entry timestamp."""
    day_start = entry_time.date().isoformat()
    day_end = (entry_time.date() + timedelta(days=1)).isoformat()
    day_df = fetch_ohlcv(symbol, day_start, day_end, interval="1m")
    if day_df.empty:
        return None

    day_df = day_df.between_time("09:30", "16:00").copy()
    if len(day_df) < 20:
        return None

    open_slice = day_df.between_time("09:30", "09:34")
    if len(open_slice) < 5:
        return None

    resistance = float(open_slice["High"].max())
    support = float(open_slice["Low"].min())
    bars = day_df.iloc[5:].copy()

    state_direction: str | None = None
    fvg: dict[str, float] | None = None
    retest_start_idx: int | None = None

    for i in range(2, len(bars)):
        c0 = bars.iloc[i - 2]
        c2 = bars.iloc[i]

        if state_direction is None:
            if float(c2["Close"]) > resistance and float(c2["Low"]) > float(c0["High"]):
                state_direction = "long"
                fvg = {"bottom": float(c0["High"]), "top": float(c2["Low"])}
            elif float(c2["Close"]) < support and float(c2["High"]) < float(c0["Low"]):
                state_direction = "short"
                fvg = {"bottom": float(c2["High"]), "top": float(c0["Low"])}
            continue

        if fvg is None:
            continue

        if retest_start_idx is None:
            if float(c2["High"]) >= fvg["bottom"] and float(c2["Low"]) <= fvg["top"]:
                retest_start_idx = i
            continue

        prev = bars.iloc[i - 1]
        curr = c2
        bull_eng = (
            float(curr["Close"]) > float(curr["Open"])
            and float(prev["Close"]) < float(prev["Open"])
            and float(curr["Open"]) < float(prev["Close"])
            and float(curr["Close"]) > float(prev["Open"])
        )
        bear_eng = (
            float(curr["Close"]) < float(curr["Open"])
            and float(prev["Close"]) > float(prev["Open"])
            and float(curr["Open"]) > float(prev["Close"])
            and float(curr["Close"]) < float(prev["Open"])
        )

        if state_direction == "long" and bull_eng:
            entry_idx = i + 1
            if entry_idx >= len(bars) or bars.index[entry_idx] != entry_time or direction != "long":
                continue
            entry_price = float(curr["Close"])
            window = bars.iloc[retest_start_idx : i + 1]
            stop = float(window["Low"].min()) - tick_size
            target = entry_price + (entry_price - stop) * risk_reward
            return stop, target

        if state_direction == "short" and bear_eng:
            entry_idx = i + 1
            if entry_idx >= len(bars) or bars.index[entry_idx] != entry_time or direction != "short":
                continue
            entry_price = float(curr["Close"])
            window = bars.iloc[retest_start_idx : i + 1]
            stop = float(window["High"].max()) + tick_size
            target = entry_price - (stop - entry_price) * risk_reward
            return stop, target

    return None


def _compute_double_bollinger_overlays(
    df: pd.DataFrame,
    bb1_period: int = 20,
    bb1_std: float = 2.0,
    bb2_period: int = 4,
    bb2_std: float = 4.0,
) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    close = df["Close"].astype(float)
    open_ = df["Open"].astype(float)

    bb1_ma = close.rolling(bb1_period).mean()
    bb1_sigma = close.rolling(bb1_period).std(ddof=0)
    out["bb1_upper"] = bb1_ma + bb1_std * bb1_sigma
    out["bb1_lower"] = bb1_ma - bb1_std * bb1_sigma

    bb2_ma = open_.rolling(bb2_period).mean()
    bb2_sigma = open_.rolling(bb2_period).std(ddof=0)
    out["bb2_upper"] = bb2_ma + bb2_std * bb2_sigma
    out["bb2_lower"] = bb2_ma - bb2_std * bb2_sigma
    return out


def _intraday_opening_range(
    df: pd.DataFrame,
    trade_day: pd.Timestamp,
    end_time: str,
) -> tuple[float, float] | None:
    day_slice = df[df.index.normalize() == trade_day.normalize()]
    if day_slice.empty:
        return None
    opening = day_slice.between_time("09:30", end_time)
    if opening.empty:
        return None
    return float(opening["High"].max()), float(opening["Low"].min())


def plot_trade_with_patterns(
    symbol: str,
    trade: pd.Series | dict,
    interval: str = "1m",
    pre_minutes: int = 60,
    post_minutes: int = 45,
    strategy_name: str | None = None,
    title_prefix: str = "",
    show: bool = True,
    save_path: str | Path | None = None,
):
    """
    Plot one trade as candlesticks with entry/exit and pattern overlays.

    trade requires keys:
      entry_time, exit_time, entry_price, exit_price, direction, pnl, reason
    """
    row = trade if isinstance(trade, dict) else trade.to_dict()

    def _first_float(data: dict, keys: list[str]) -> float | None:
        for key in keys:
            if key in data and pd.notna(data[key]):
                try:
                    return float(data[key])
                except (TypeError, ValueError):
                    continue
        return None

    entry_time = pd.Timestamp(row["entry_time"])
    exit_time = pd.Timestamp(row["exit_time"])
    entry_price = float(row["entry_price"])
    exit_price = float(row["exit_price"])
    direction = str(row["direction"]).lower()
    pnl = float(row.get("pnl", np.nan))
    reason = str(row.get("reason", ""))

    # Best-effort lookup for optional risk/target columns from any strategy output.
    stop_loss = _first_float(row, ["stop_loss", "stop", "stop_price", "sl", "stop_level"])
    target_price = _first_float(
        row,
        ["target_price", "take_profit", "tp", "profit_target", "target", "take_profit_price"],
    )
    rr_multiple = _first_float(row, ["risk_reward", "take_profit_multiple", "rr"])
    if rr_multiple is None or rr_multiple <= 0:
        rr_multiple = 1.0

    stop_source = "actual" if stop_loss is not None else "unknown"
    target_source = "actual" if target_price is not None else "unknown"

    # Strategy-specific exact reconstruction when raw rows do not carry target/stop.
    if strategy_name and strategy_name.strip().lower() == "fvg scalping":
        fvg_rr = rr_multiple if rr_multiple > 1.0 else 3.0
        exact_levels = _reconstruct_fvg_scalping_levels(
            symbol=symbol,
            entry_time=entry_time,
            direction=direction,
            tick_size=0.01,
            risk_reward=fvg_rr,
        )
        if exact_levels is not None:
            stop_loss, target_price = exact_levels
            stop_source = "actual"
            target_source = "actual"

    dir_sign = 1.0 if direction == "long" else -1.0

    # Fallback inference when explicit columns are unavailable.
    if stop_loss is None and reason.lower() == "stop":
        stop_loss = exit_price
        if stop_source == "unknown":
            stop_source = "inferred"
    if target_price is None and reason.lower() == "target":
        target_price = exit_price
        if target_source == "unknown":
            target_source = "inferred"

    # Always show both lines by inferring missing levels.
    # 1) If one side is known, infer the other using RR.
    # 2) If both are unknown, use realized move as a symmetric proxy around entry.
    if stop_loss is not None and target_price is None:
        risk = abs(entry_price - stop_loss)
        target_price = entry_price + dir_sign * rr_multiple * risk
        if target_source == "unknown":
            target_source = "inferred"
    elif target_price is not None and stop_loss is None:
        reward = abs(target_price - entry_price)
        risk = reward / rr_multiple if rr_multiple > 0 else reward
        stop_loss = entry_price - dir_sign * risk
        if stop_source == "unknown":
            stop_source = "inferred"
    elif target_price is None and stop_loss is None:
        proxy = abs(exit_price - entry_price)
        if proxy == 0:
            proxy = max(entry_price * 0.002, 1e-6)
        stop_loss = entry_price - dir_sign * proxy
        target_price = entry_price + dir_sign * proxy
        if stop_source == "unknown":
            stop_source = "inferred"
        if target_source == "unknown":
            target_source = "inferred"

    pnl_pct = (pnl / entry_price * 100.0) if entry_price else np.nan
    if direction == "long":
        profit_margin_abs = target_price - entry_price
    else:
        profit_margin_abs = entry_price - target_price
    profit_margin_pct = (profit_margin_abs / entry_price * 100.0) if entry_price else np.nan

    df = _prepare_trade_window(
        symbol=symbol,
        entry_time=entry_time,
        exit_time=exit_time,
        interval=interval,
        pre_minutes=pre_minutes,
        post_minutes=post_minutes,
    )
    if df.empty:
        raise ValueError(f"No price data found for {symbol} in trade window")

    fvg_events = _detect_fvg_events(df)
    engulfing_events = _detect_engulfing_events(df)
    profile = (strategy_name or "").strip().lower()

    x = np.arange(len(df))
    open_ = df["Open"].to_numpy(float)
    high = df["High"].to_numpy(float)
    low = df["Low"].to_numpy(float)
    close = df["Close"].to_numpy(float)

    fig, ax = plt.subplots(figsize=(14, 6))

    # Candlesticks
    body_width = 0.6
    for i in range(len(df)):
        color = "#22aa22" if close[i] >= open_[i] else "#cc3333"
        ax.vlines(x[i], low[i], high[i], color=color, linewidth=1.1, alpha=0.95)
        body_low = min(open_[i], close[i])
        body_h = max(abs(close[i] - open_[i]), 1e-6)
        ax.add_patch(
            Rectangle(
                (x[i] - body_width / 2, body_low),
                body_width,
                body_h,
                facecolor=color,
                edgecolor=color,
                linewidth=0.8,
                alpha=0.9,
            )
        )

    # FVG pattern boxes (3-candle structure)
    for ev in fvg_events:
        if ev.top is None or ev.bottom is None:
            continue
        color = "#66cc66" if ev.kind == "bullish_fvg" else "#ff9999"
        start_i = max(0, ev.index - 2)
        end_i = ev.index
        pattern_low = float(np.min(low[start_i : end_i + 1]))
        pattern_high = float(np.max(high[start_i : end_i + 1]))
        ax.add_patch(
            Rectangle(
                (start_i - 0.5, pattern_low),
                (end_i - start_i + 1),
                max(pattern_high - pattern_low, 1e-9),
                facecolor="none",
                edgecolor=color,
                linewidth=1.2,
                linestyle="--",
                alpha=0.9,
            )
        )

    # Engulfing pattern boxes (2-candle structure)
    for ev in engulfing_events:
        start_i = max(0, ev.index - 1)
        end_i = ev.index
        pattern_low = float(np.min(low[start_i : end_i + 1]))
        pattern_high = float(np.max(high[start_i : end_i + 1]))
        color = "#00aa00" if ev.kind == "bullish_engulfing" else "#cc0000"
        ax.add_patch(
            Rectangle(
                (start_i - 0.5, pattern_low),
                (end_i - start_i + 1),
                max(pattern_high - pattern_low, 1e-9),
                facecolor="none",
                edgecolor=color,
                linewidth=1.2,
                linestyle=":",
                alpha=0.9,
            )
        )

    # Entry / exit lines
    entry_idx = int(np.argmin(np.abs((df.index - entry_time).total_seconds())))
    exit_idx = int(np.argmin(np.abs((df.index - exit_time).total_seconds())))

    ax.axvline(entry_idx, color="#0055ff", linestyle="--", linewidth=1.2, label="entry")
    ax.axvline(exit_idx, color="#8a2be2", linestyle="--", linewidth=1.2, label="exit")
    ax.axhline(entry_price, color="#0055ff", linestyle=":", linewidth=1.0, alpha=0.7)
    ax.axhline(exit_price, color="#8a2be2", linestyle=":", linewidth=1.0, alpha=0.7)

    if stop_loss is not None:
        ax.axhline(
            stop_loss,
            color="#d62728",
            linestyle="-.",
            linewidth=1.2,
            alpha=0.85,
            label=f"stop_loss {stop_source} ({stop_loss:.3f})",
        )
    if target_price is not None:
        ax.axhline(
            target_price,
            color="#2ca02c",
            linestyle="-.",
            linewidth=1.2,
            alpha=0.85,
            label=f"profit_target {target_source} ({target_price:.3f})",
        )

    # Strategy-specific structural overlays.
    if profile == "double bollinger":
        bb = _compute_double_bollinger_overlays(df)
        ax.plot(x, bb["bb1_upper"].to_numpy(float), color="#1f77b4", linewidth=1.0, alpha=0.9, label="BB1 upper")
        ax.plot(x, bb["bb1_lower"].to_numpy(float), color="#1f77b4", linewidth=1.0, alpha=0.9, label="BB1 lower")
        ax.plot(x, bb["bb2_upper"].to_numpy(float), color="#ff7f0e", linewidth=1.0, alpha=0.9, label="BB2 upper")
        ax.plot(x, bb["bb2_lower"].to_numpy(float), color="#ff7f0e", linewidth=1.0, alpha=0.9, label="BB2 lower")

    if profile == "opening box":
        levels = _intraday_opening_range(df, entry_time, end_time="10:29")
        if levels is not None:
            box_high, box_low = levels
            ax.axhspan(
                box_low,
                box_high,
                facecolor="#9ca3af",
                alpha=0.12,
                label="opening box range",
                zorder=0,
            )
            ax.axhline(box_high, color="#6b7280", linestyle="--", linewidth=1.0, alpha=0.8, label=f"opening box high ({box_high:.3f})")
            ax.axhline(box_low, color="#6b7280", linestyle="--", linewidth=1.0, alpha=0.8, label=f"opening box low ({box_low:.3f})")

    if profile == "quick flip scalper":
        levels = _intraday_opening_range(df, entry_time, end_time="09:44")
        if levels is not None:
            box_high, box_low = levels
            ax.axhline(box_high, color="#7c3aed", linestyle="--", linewidth=1.0, alpha=0.8, label=f"quickflip box high ({box_high:.3f})")
            ax.axhline(box_low, color="#7c3aed", linestyle="--", linewidth=1.0, alpha=0.8, label=f"quickflip box low ({box_low:.3f})")

    if profile in {"fvg scalping", "fvg day trade"}:
        levels = _intraday_opening_range(df, entry_time, end_time="09:34")
        if levels is not None:
            level_high, level_low = levels
            ax.axhline(level_high, color="#0ea5e9", linestyle="--", linewidth=1.0, alpha=0.7, label=f"session key high ({level_high:.3f})")
            ax.axhline(level_low, color="#0ea5e9", linestyle="--", linewidth=1.0, alpha=0.7, label=f"session key low ({level_low:.3f})")

    # Formatting
    step = max(1, len(df) // 8)
    ticks = x[::step]
    labels = [df.index[i].strftime("%m-%d %H:%M") for i in ticks]
    ax.set_xticks(ticks)
    ax.set_xticklabels(labels, rotation=30, ha="right")

    direction_tag = direction.upper()
    title = (
        f"{title_prefix}{symbol} {direction_tag} | entry={entry_price:.3f} "
        f"exit={exit_price:.3f} pnl={pnl:.3f} reason={reason}"
    )
    ax.set_title(title)
    ax.set_ylabel("Price")
    ax.grid(alpha=0.2)

    stop_text = f"{stop_loss:.4f}" if stop_loss is not None else "n/a"
    target_text = f"{target_price:.4f}" if target_price is not None else "n/a"
    margin_label = (
        f"Profit margin: {profit_margin_abs:.4f} ({profit_margin_pct:.2f}%)\n"
        f"Realized PnL: {pnl:.4f} ({pnl_pct:.2f}%)\n"
        f"Stop loss: {stop_text} ({stop_source}) | Target: {target_text} ({target_source})"
    )
    ax.text(
        0.01,
        0.98,
        margin_label,
        transform=ax.transAxes,
        va="top",
        ha="left",
        fontsize=9,
        bbox={"boxstyle": "round", "facecolor": "white", "alpha": 0.78, "edgecolor": "#999"},
    )

    legend_handles, legend_labels = ax.get_legend_handles_labels()
    pattern_handles = [
        Line2D([0], [0], color="#66cc66", linestyle="--", linewidth=1.2, label="bullish FVG box (3-candle)"),
        Line2D([0], [0], color="#ff9999", linestyle="--", linewidth=1.2, label="bearish FVG box (3-candle)"),
        Line2D([0], [0], color="#00aa00", linestyle=":", linewidth=1.2, label="bullish engulfing box (2-candle)"),
        Line2D([0], [0], color="#cc0000", linestyle=":", linewidth=1.2, label="bearish engulfing box (2-candle)"),
    ]
    ax.legend(handles=legend_handles + pattern_handles, loc="best")
    plt.tight_layout()

    if save_path is not None:
        Path(save_path).parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(save_path, dpi=140)

    if show:
        plt.show()

    return fig, ax


def plot_first_n_trades(
    trades_df: pd.DataFrame,
    n: int = 3,
    interval: str = "1m",
    pre_minutes: int = 60,
    post_minutes: int = 45,
) -> None:
    """Convenience helper to plot the first N trades from a trades DataFrame."""
    if trades_df is None or trades_df.empty:
        print("No trades to plot")
        return

    n = min(n, len(trades_df))
    for i, (_, row) in enumerate(trades_df.head(n).iterrows(), start=1):
        symbol = str(row["symbol"])
        print(f"Plotting trade {i}/{n}: {symbol}, {row['direction']}, pnl={row['pnl']:.3f}")
        plot_trade_with_patterns(
            symbol=symbol,
            trade=row,
            interval=interval,
            pre_minutes=pre_minutes,
            post_minutes=post_minutes,
            title_prefix=f"Trade {i} | ",
            show=True,
        )


def summarize_detected_patterns(df: pd.DataFrame) -> dict[str, int]:
    """Return counts of FVG and engulfing patterns in a given OHLC DataFrame."""
    fvg = _detect_fvg_events(df)
    eng = _detect_engulfing_events(df)
    return {
        "bullish_fvg": sum(1 for e in fvg if e.kind == "bullish_fvg"),
        "bearish_fvg": sum(1 for e in fvg if e.kind == "bearish_fvg"),
        "bullish_engulfing": sum(1 for e in eng if e.kind == "bullish_engulfing"),
        "bearish_engulfing": sum(1 for e in eng if e.kind == "bearish_engulfing"),
    }


def explain_trade_steps(
    symbol: str,
    trade: pd.Series | dict,
    interval: str = "1m",
    pre_minutes: int = 60,
    post_minutes: int = 45,
    strategy_name: str | None = None,
) -> list[str]:
    """
    Build a step-by-step narrative for why a trade likely entered and exited.

        Notes:
        - This is an evidence-based explanation derived from candles around the trade,
            not a replay of internal strategy state.
        - When strategy_name is provided, the narrative uses strategy-specific logic.
    """
    row = trade if isinstance(trade, dict) else trade.to_dict()

    entry_time = pd.Timestamp(row["entry_time"])
    exit_time = pd.Timestamp(row["exit_time"])
    direction = str(row["direction"]).lower()
    entry_price = float(row["entry_price"])
    exit_price = float(row["exit_price"])
    pnl = float(row.get("pnl", np.nan))
    reason = str(row.get("reason", "")).lower()
    profile = (strategy_name or "").strip().lower()

    df = _prepare_trade_window(
        symbol=symbol,
        entry_time=entry_time,
        exit_time=exit_time,
        interval=interval,
        pre_minutes=pre_minutes,
        post_minutes=post_minutes,
    )

    if df.empty:
        return [
            f"Trade on {symbol} ({direction})",
            "1) Could not load price window for this trade.",
            "2) Entry/exit explanation unavailable due to missing data.",
        ]

    fvg_events = _detect_fvg_events(df)
    engulfing_events = _detect_engulfing_events(df)

    # Identify nearest pre-entry pattern evidence.
    pre_entry_fvg = [e for e in fvg_events if e.ts <= entry_time]
    pre_entry_eng = [e for e in engulfing_events if e.ts <= entry_time]
    nearest_fvg = pre_entry_fvg[-1] if pre_entry_fvg else None
    nearest_eng = pre_entry_eng[-1] if pre_entry_eng else None

    steps: list[str] = []
    steps.append(
        f"Trade summary: {symbol} {direction.upper()} | entry {entry_time} @ {entry_price:.4f} | "
        f"exit {exit_time} @ {exit_price:.4f} | pnl {pnl:.4f}"
    )

    if profile == "opening box":
        steps.append(
            f"1) Opening Box profile: the setup focuses on post-open range behavior on {interval} candles."
        )
        steps.append(
            "2) Entry likely followed an opening-range interaction and reversal/break continuation "
            "that matched wick/close filters from the configuration."
        )
        steps.append(
            "3) Risk model: stop is box-anchored or pattern-anchored, and target uses configured "
            "take-profit multiple."
        )
    elif profile == "double bollinger":
        steps.append(
            "1) Double Bollinger profile: signal comes from overlap of fast and slow Bollinger zones "
            "plus swing-structure confirmation."
        )
        steps.append(
            "2) Entry likely came from reversal/breakout/type-2 confirmation after interacting with "
            "outer band extremes."
        )
        steps.append(
            "3) Risk model: stop near opposite outer band and target projected by configured "
            "risk multiple."
        )
    elif profile == "quick flip scalper":
        steps.append(
            "1) Quick Flip profile: setup is constrained to opening-box manipulation/reversal "
            "inside the early-session scan window."
        )
        steps.append(
            "2) Entry likely followed a reversal candle pattern after probing beyond the opening range "
            "boundary."
        )
        steps.append(
            "3) Risk model: stop around reversal extreme; target typically maps to opposite side of "
            "the opening box."
        )
    elif profile in {"fvg scalping", "fvg day trade"}:
        steps.append(
            "1) FVG profile: market context scanned for imbalance (FVG), retest, and engulfing "
            f"confirmation on {interval} candles."
        )
        if nearest_fvg is not None:
            gap_side = "bullish" if nearest_fvg.kind == "bullish_fvg" else "bearish"
            steps.append(
                "2) FVG evidence: "
                f"{gap_side} FVG detected near {nearest_fvg.ts} "
                f"(zone {nearest_fvg.bottom:.4f} - {nearest_fvg.top:.4f})."
            )
        else:
            steps.append(
                "2) No nearby pre-entry FVG detected in the visible window; "
                "entry may rely on earlier structure outside this slice."
            )

        if nearest_eng is not None:
            eng_side = "bullish" if nearest_eng.kind == "bullish_engulfing" else "bearish"
            steps.append(
                "3) Confirmation candle: "
                f"{eng_side} engulfing near {nearest_eng.ts}, aligning with trade direction."
            )
        else:
            steps.append(
                "3) No engulfing confirmation found immediately before entry in the shown window."
            )
    else:
        steps.append(
            "1) Market context scanned before entry for imbalance and confirmation patterns "
            f"on {interval} candles."
        )

        if nearest_fvg is not None:
            gap_side = "bullish" if nearest_fvg.kind == "bullish_fvg" else "bearish"
            steps.append(
                "2) FVG evidence: "
                f"{gap_side} FVG detected near {nearest_fvg.ts} "
                f"(zone {nearest_fvg.bottom:.4f} - {nearest_fvg.top:.4f})."
            )
        else:
            steps.append(
                "2) No nearby pre-entry FVG detected in the visible window; "
                "entry may rely on earlier structure outside this slice."
            )

        if nearest_eng is not None:
            eng_side = "bullish" if nearest_eng.kind == "bullish_engulfing" else "bearish"
            steps.append(
                "3) Candle confirmation: "
                f"{eng_side} engulfing printed near {nearest_eng.ts}, supporting directional intent."
            )
        else:
            steps.append(
                "3) No engulfing confirmation found immediately before entry in the shown window."
            )

    if direction == "long":
        steps.append(
            "4) Directional rationale (long): entry is consistent with support-side reclaim/continuation "
            "behavior in this profile."
        )
    else:
        steps.append(
            "4) Directional rationale (short): entry is consistent with resistance-side rejection/continuation "
            "behavior in this profile."
        )

    if reason == "target":
        steps.append(
            "5) Exit rationale: take-profit target was hit, indicating the move reached "
            "the planned reward level."
        )
    elif reason == "stop":
        steps.append(
            "5) Exit rationale: stop-loss was hit, so price invalidated the setup beyond "
            "allowed risk."
        )
    elif reason == "window_close":
        steps.append(
            "5) Exit rationale: trade was closed by time/window rule before stop/target."
        )
    else:
        steps.append(
            f"5) Exit rationale: closed with reason '{reason}' from the backtest record."
        )

    return steps
