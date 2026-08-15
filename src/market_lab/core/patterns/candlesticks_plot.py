import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import mplfinance as mpf
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from datetime import datetime
from typing import List, Optional, Sequence
from market_lab.core.patterns.candlestick_patterns import PatternResult  
from market_lab.core.patterns.ohlc import normalize_ohlc_data


# Pattern lengths (number of candles that form each pattern)
PATTERN_LENGTHS = {
    # Single-candle patterns
    'Hammer': 1,
    'Inverted Hammer': 1,
    'Shooting Star': 1,
    'Hanging Man': 1,
    'Dragonfly Doji': 1,
    'Gravestone Doji': 1,
    'Doji': 1,
    'Spinning Top': 1,
    'Bullish Marubozu': 1,
    'Bearish Marubozu': 1,
    # Two-candle patterns
    'Bullish Engulfing': 2,
    'Bearish Engulfing': 2,
    'Piercing Line': 2,
    'Dark Cloud Cover': 2,
    'Bullish Fair Value Gap': 2,
    'Bearish Fair Value Gap': 2,
    'Upside Tasuki Gap': 2,
    'Downside Tasuki Gap': 2,
    # Three-candle patterns
    'Morning Star': 3,
    'Evening Star': 3,
    'Three White Soldiers': 3,
    'Three Black Crows': 3,
    'Rising Three Methods': 3,
    'Falling Three Methods': 3,
}

# Fixed marker mapping: ensures consistent markers for each pattern across all plots
PATTERN_MARKERS = {
    # Single-candle patterns
    'Hammer': 'o',
    'Inverted Hammer': 's',
    'Shooting Star': 'D',
    'Hanging Man': '^',
    'Dragonfly Doji': 'v',
    'Gravestone Doji': 'P',
    'Doji': 'X',
    'Spinning Top': '*',
    'Bullish Marubozu': '<',
    'Bearish Marubozu': '>',
    # Two-candle patterns
    'Bullish Engulfing': 'h',
    'Bearish Engulfing': '8',
    'Piercing Line': 'p',
    'Dark Cloud Cover': 'H',
    'Bullish Fair Value Gap': 'd',
    'Bearish Fair Value Gap': '1',
    'Upside Tasuki Gap': '2',
    'Downside Tasuki Gap': '3',
    # Three-candle patterns
    'Morning Star': '4',
    'Evening Star': '+',
    'Three White Soldiers': 'x',
    'Three Black Crows': '|',
    'Rising Three Methods': '_',
    'Falling Three Methods': 'D',
}


def _normalize_plot_ohlc_data(df: pd.DataFrame) -> pd.DataFrame:
    return normalize_ohlc_data(df, consumer_name='plot_patterns', coerce_volume=True)


def _compute_rsi_series(price_series: pd.Series, interval: int) -> pd.Series:
    if interval <= 0:
        raise ValueError('RSI interval must be a positive integer')

    numeric_prices = pd.to_numeric(price_series, errors='coerce').dropna()
    delta = numeric_prices.diff()
    gains = delta.clip(lower=0.0)
    losses = -delta.clip(upper=0.0)

    avg_gain = gains.ewm(alpha=1 / interval, adjust=False, min_periods=interval).mean()
    avg_loss = losses.ewm(alpha=1 / interval, adjust=False, min_periods=interval).mean()

    relative_strength = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + relative_strength))
    rsi = rsi.where(avg_loss != 0.0, 100.0)
    return rsi.clip(lower=0.0, upper=100.0)


def _pattern_marker_for_index(index: int) -> str:
    """Return a per-pattern marker; falls back to numeric text markers if needed."""
    marker_cycle = [
        'o', 's', 'D', '^', 'v', 'P', 'X', '*', '<', '>', 'h', '8',
        'p', 'H', 'd', '1', '2', '3', '4', '+', 'x', '|', '_'
    ]
    if index < len(marker_cycle):
        return marker_cycle[index]
    # Text markers provide additional unique symbols when pattern count is large.
    return f'${index + 1}$'

def plot_patterns(
    df: pd.DataFrame,
    patterns: List[PatternResult],
    ticker: str = "Stock",
    figsize: tuple = (14, 8),
    annotated_patterns: Optional[Sequence[str]] = None,
    show_annotation_text: bool = True,
    marker_position: str = 'auto',
    marker_gap_ratio: float = 0.2,
    text_gap_ratio: float = 0.3,
    marker_type_above: str = '^',
    marker_type_below: str = 'v',
    marker_color: Optional[str] = None,
    include_volume: bool = False,
    moving_average_periods: Optional[Sequence[int]] = None,
    show_moving_average_legend: bool = True,
    include_rsi_curves: bool = False,
    rsi_periods: Optional[Sequence[int]] = None,
    show_rsi_guides: bool = True,
    show_rsi_legend: bool = True,
    volume_bar_width: float = 0.7,
    style_patterns_by_name: bool = False,
    show_pattern_legend: bool = False,
    pattern_color_mode: str = 'pattern',
    bullish_pattern_color: str = 'blue',
    bearish_pattern_color: str = 'red',
    neutral_pattern_color: str = 'orange',
    same_day_vertical_spacing_ratio: float = 0.2,
):
    """
    Plot candlestick chart with detected patterns annotated.
    
    Parameters:
    df: DataFrame with columns: Open, High, Low, Close, Volume (optional). Index must be datetime.
    patterns: List of PatternResult objects from detector.detect_all_patterns()
    ticker: Title for the plot.
    figsize: Figure size.
    annotated_patterns: Optional list of pattern names to annotate. None annotates all patterns.
    show_annotation_text: Whether to render the pattern name text next to each annotation marker.
    marker_position: Where to place the marker relative to the wick.
        - 'auto': bearish above high wick, bullish below low wick, neutral above high wick.
        - 'above': always above high wick.
        - 'below': always below low wick.
    marker_gap_ratio: Vertical gap between wick and marker as a fraction of candle range.
    text_gap_ratio: Additional vertical gap between marker and annotation text as a fraction of candle range.
    marker_type_above: Matplotlib marker symbol for markers placed above wick (e.g. '^').
    marker_type_below: Matplotlib marker symbol for markers placed below wick (e.g. 'v').
    marker_color: Optional single color override for all markers and annotation accents.
    include_volume: Whether to render a trading volume panel below price candles.
    moving_average_periods: Optional moving-average intervals to overlay (e.g. [10, 20, 50]).
    show_moving_average_legend: Whether to render a legend for moving-average overlays.
    include_rsi_curves: Whether to overlay RSI curve(s) on a right-side secondary y-axis.
    rsi_periods: Optional RSI intervals to plot when include_rsi_curves=True (e.g. [14] or [7, 14]).
    show_rsi_guides: Whether to render the RSI 30/70 guide lines on the right-side axis.
    show_rsi_legend: Whether to include RSI curve labels in the legend.
    volume_bar_width: Relative width for volume bars. Lower values add more gap between bars.
    style_patterns_by_name: Whether to give each candlestick pattern its own marker/color styling.
    show_pattern_legend: Whether to render a legend for candlestick pattern markers.
    pattern_color_mode: Pattern color strategy when style_patterns_by_name=True.
        - 'pattern': different color and marker per pattern.
        - 'signal': different marker per pattern, but color by signal type.
    bullish_pattern_color: Marker/legend color used for bullish patterns in signal color mode.
    bearish_pattern_color: Marker/legend color used for bearish patterns in signal color mode.
    neutral_pattern_color: Marker/legend color used for neutral patterns in signal color mode.
    same_day_vertical_spacing_ratio: Additional vertical spacing (as a candle-range fraction)
        applied between markers that share the same day while preserving the same x-coordinate.
    """
    normalized_marker_position = marker_position.strip().lower()
    valid_marker_positions = {'auto', 'above', 'below'}
    if normalized_marker_position not in valid_marker_positions:
        raise ValueError(
            f"marker_position must be one of {sorted(valid_marker_positions)}, got '{marker_position}'"
        )
    if marker_gap_ratio < 0:
        raise ValueError('marker_gap_ratio must be non-negative')
    if text_gap_ratio < 0:
        raise ValueError('text_gap_ratio must be non-negative')
    if not marker_type_above:
        raise ValueError('marker_type_above must be a non-empty marker symbol')
    if not marker_type_below:
        raise ValueError('marker_type_below must be a non-empty marker symbol')
    if not (0 < volume_bar_width <= 1):
        raise ValueError('volume_bar_width must be in the range (0, 1]')
    if same_day_vertical_spacing_ratio < 0:
        raise ValueError('same_day_vertical_spacing_ratio must be non-negative')
    normalized_pattern_color_mode = pattern_color_mode.strip().lower()
    valid_pattern_color_modes = {'pattern', 'signal'}
    if normalized_pattern_color_mode not in valid_pattern_color_modes:
        raise ValueError(
            f"pattern_color_mode must be one of {sorted(valid_pattern_color_modes)}, got '{pattern_color_mode}'"
        )

    mav_periods = None
    if moving_average_periods is not None:
        if len(moving_average_periods) == 0:
            raise ValueError('moving_average_periods must not be empty when provided')
        mav_periods = tuple(int(period) for period in moving_average_periods)
        if any(period <= 0 for period in mav_periods):
            raise ValueError('moving_average_periods must contain positive integers')

    normalized_rsi_periods: tuple[int, ...] = (14,)
    if rsi_periods is not None:
        if len(rsi_periods) == 0:
            raise ValueError('rsi_periods must not be empty when provided')
        normalized_rsi_periods = tuple(int(period) for period in rsi_periods)
        if any(period <= 0 for period in normalized_rsi_periods):
            raise ValueError('rsi_periods must contain positive integers')

    # Prepare data: ensure index is datetime and sort
    plot_df = _normalize_plot_ohlc_data(df)
    if not isinstance(plot_df.index, pd.DatetimeIndex):
        plot_df.index = pd.to_datetime(plot_df.index)
    plot_df.sort_index(inplace=True)

    show_volume_panel = include_volume and 'Volume' in plot_df.columns
    if include_volume and not show_volume_panel:
        print('Volume column not found; plotting without volume panel.')

    rsi_series_by_period: dict[int, pd.Series] = {}
    if include_rsi_curves:
        close_series = pd.to_numeric(plot_df['Close'], errors='coerce')
        for period in normalized_rsi_periods:
            rsi_series_by_period[period] = _compute_rsi_series(close_series, period)

    # Use a typical candle range floor so same-day vertical stacking still separates
    # markers when an individual candle has a very small high-low range.
    candle_ranges = (plot_df['High'] - plot_df['Low']).astype(float)
    positive_candle_ranges = candle_ranges.where(candle_ranges > 0).dropna()
    typical_candle_range = float(positive_candle_ranges.median()) if len(positive_candle_ranges) else 1e-6

    selected_pattern_names = None
    if annotated_patterns is not None:
        selected_pattern_names = {pattern_name.casefold() for pattern_name in annotated_patterns}

    pattern_style_map: dict[str, tuple[str, str]] = {}
    if style_patterns_by_name:
        color_cycle = (
            list(plt.get_cmap('tab10')(np.linspace(0, 1, 10)))
            + list(plt.get_cmap('Set2')(np.linspace(0, 1, 8)))
            + list(plt.get_cmap('Dark2')(np.linspace(0, 1, 8)))
        )

        unique_pattern_names: list[str] = []
        for pattern in patterns:
            if selected_pattern_names is not None and pattern.pattern_name.casefold() not in selected_pattern_names:
                continue
            if pattern.pattern_name not in unique_pattern_names:
                unique_pattern_names.append(pattern.pattern_name)

        for index, pattern_name in enumerate(unique_pattern_names):
            # Use fixed marker from PATTERN_MARKERS for consistency across plots
            marker = PATTERN_MARKERS.get(pattern_name, _pattern_marker_for_index(index))
            pattern_style_map[pattern_name] = (
                marker,
                color_cycle[index % len(color_cycle)],
            )

    # Create a mapping of dates to patterns for labeling
    # Collect unique dates and combine patterns (if multiple on same date)
    pattern_map = {}
    for p in patterns:
        if selected_pattern_names is not None and p.pattern_name.casefold() not in selected_pattern_names:
            continue
        date_key = p.date.date() if hasattr(p.date, 'date') else p.date
        pattern_map.setdefault(date_key, []).append(p)

    # Prepare additional plots for annotations (arrows, markers)
    # We'll use mpf.make_addplot for overlays

    # Create a list of annotations: (date, y_position, text, color)
    # For bullish: above candle, for bearish: below candle
    annotations = []
    for date_key, pattern_list in pattern_map.items():
        # Find the candle's index in the DataFrame
        try:
            # Convert date_key to Timestamp for indexing
            if isinstance(date_key, datetime):
                date_ts = pd.Timestamp(date_key)
            else:
                date_ts = pd.Timestamp(date_key)
            # Get the candle's OHLC for that day
            candle = plot_df.loc[plot_df.index == date_ts]
            if candle.empty:
                continue
            # Get high and low for vertical placement
            high = candle['High'].iloc[0]
            low = candle['Low'].iloc[0]
            candle_range = max(float(high - low), 1e-9)

            def _resolved_marker_position(signal_type: str) -> str:
                if normalized_marker_position in {'above', 'below'}:
                    return normalized_marker_position
                if signal_type == 'bullish':
                    return 'below'
                return 'above'

            # For each pattern on this date, decide position
            for pattern_index, pat in enumerate(pattern_list):
                text = pat.pattern_name
                if style_patterns_by_name:
                    marker_style, pattern_color = pattern_style_map[pat.pattern_name]
                    if normalized_pattern_color_mode == 'signal':
                        if pat.signal_type == 'bullish':
                            color = bullish_pattern_color
                        elif pat.signal_type == 'bearish':
                            color = bearish_pattern_color
                        else:
                            color = neutral_pattern_color
                    else:
                        color = pattern_color
                else:
                    if pat.signal_type == 'bullish':
                        default_color = 'green'
                    elif pat.signal_type == 'bearish':
                        default_color = 'red'
                    else:
                        default_color = 'orange'
                    color = marker_color or default_color
                    # Use fixed marker from PATTERN_MARKERS for consistency across plots
                    marker_style = PATTERN_MARKERS.get(pat.pattern_name, 'o')

                resolved_position = _resolved_marker_position(pat.signal_type)
                spacing_base_range = max(candle_range, typical_candle_range)
                stack_offset = pattern_index * spacing_base_range * same_day_vertical_spacing_ratio
                if resolved_position == 'above':
                    marker_price = high + candle_range * marker_gap_ratio + stack_offset
                    text_y = marker_price + candle_range * text_gap_ratio + stack_offset
                    va = 'bottom'
                    if marker_style is None:
                        marker_style = marker_type_above
                else:
                    marker_price = low - candle_range * marker_gap_ratio - stack_offset
                    text_y = marker_price - candle_range * text_gap_ratio - stack_offset
                    va = 'top'
                    if marker_style is None:
                        marker_style = marker_type_below

                base_x = int(plot_df.index.get_indexer(pd.DatetimeIndex([date_ts]))[0])
                x_pos = base_x
                annotations.append((x_pos, marker_price, text_y, text, color, va, marker_style))
        except Exception as e:
            print(f"Skipping pattern on {date_key} due to: {e}")

    # Now create the plot using mplfinance
    # We'll add markers using custom style and addplot for arrows (if many)
    # Since mplfinance doesn't directly support text annotations easily, we will plot
    # the candlestick first, then use matplotlib's axes to add annotations.

    # Create the basic candlestick plot
    # Use custom style to increase visibility
    style = mpf.make_mpf_style(base_mpf_style='charles', 
                               gridstyle=':', 
                               y_on_right=False)

    # Plot without showing yet, get the axes
    plot_kwargs = {
        'type': 'candle',
        'style': style,
        'volume': show_volume_panel,
        'update_width_config': {'volume_width': volume_bar_width},
        'title': f"{ticker} - Detected Candlestick Patterns",
        'ylabel': 'Price',
        'figsize': figsize,
        'returnfig': True,
    }
    if mav_periods is not None:
        plot_kwargs['mav'] = mav_periods

    fig, axes = mpf.plot(plot_df, **plot_kwargs)
    ax = axes[0]  # main price axis
    rsi_ax = None

    if include_rsi_curves or show_rsi_guides:
        rsi_ax = ax.twinx()
        rsi_ax.set_ylim(0, 100)
        rsi_ax.set_ylabel('RSI')
        rsi_ax.yaxis.set_label_position('right')
        rsi_ax.yaxis.tick_right()
        rsi_ax.tick_params(axis='y', colors='dimgray')
        rsi_ax.grid(False)

        if include_rsi_curves and rsi_series_by_period:
            rsi_colors = list(plt.get_cmap('viridis')(np.linspace(0.15, 0.85, max(len(rsi_series_by_period), 2))))
            for index, period in enumerate(normalized_rsi_periods):
                rsi_ax.plot(
                    range(len(plot_df.index)),
                    rsi_series_by_period[period].reindex(plot_df.index),
                    color=rsi_colors[index % len(rsi_colors)],
                    linewidth=1.5,
                    alpha=0.9,
                    label=f'RSI {period}',
                )

        if show_rsi_guides:
            for level, style_color in ((80, '#b22222'), (20, '#1f77b4')):
                rsi_ax.axhline(level, color=style_color, linestyle='--', linewidth=0.8, alpha=0.5)

    # Add shading for multi-candle patterns
    for p in patterns:
        if selected_pattern_names is not None and p.pattern_name.casefold() not in selected_pattern_names:
            continue
        
        pattern_length = PATTERN_LENGTHS.get(p.pattern_name, 1)
        if pattern_length > 1:
            # Get the indices for this pattern
            date_key = p.date.date() if hasattr(p.date, 'date') else p.date
            date_ts = pd.Timestamp(date_key)
            end_idx = int(plot_df.index.get_indexer(pd.DatetimeIndex([date_ts]))[0])
            start_idx = max(0, end_idx - pattern_length + 1)
            
            # Determine shading color based on signal type
            if p.signal_type == 'bullish':
                shade_color = bullish_pattern_color
                alpha_value = 0.15
            elif p.signal_type == 'bearish':
                shade_color = bearish_pattern_color
                alpha_value = 0.15
            else:
                shade_color = neutral_pattern_color
                alpha_value = 0.10
            
            # Get high and low for the entire pattern range
            pattern_range_df = plot_df.iloc[start_idx:end_idx+1]
            pattern_high = pattern_range_df['High'].max()
            pattern_low = pattern_range_df['Low'].min()
            
            # Add semi-transparent rectangle
            rect = Rectangle(
                (start_idx - 0.5, pattern_low),
                (end_idx - start_idx + 1),
                (pattern_high - pattern_low),
                linewidth=0,
                facecolor=shade_color,
                alpha=alpha_value,
                zorder=1
            )
            ax.add_patch(rect)

    legend_handles = []
    legend_labels = []

    if show_moving_average_legend and mav_periods is not None:
        ma_lines = list(ax.lines)[:len(mav_periods)]
        if len(ma_lines) == len(mav_periods):
            legend_handles.extend(ma_lines)
            legend_labels.extend([f'MA {period}' for period in mav_periods])

    if show_rsi_legend and include_rsi_curves and rsi_ax is not None:
        legend_handles.extend(rsi_ax.lines[:len(normalized_rsi_periods)])
        legend_labels.extend([f'RSI {period}' for period in normalized_rsi_periods])

    if show_pattern_legend and pattern_style_map:
        # Prefer signal colors in legend when requested.
        signal_type_by_pattern: dict[str, str] = {}
        for pattern in patterns:
            signal_type_by_pattern.setdefault(pattern.pattern_name, pattern.signal_type)

        for pattern_name, (pattern_marker, pattern_color) in pattern_style_map.items():
            if normalized_pattern_color_mode == 'signal':
                signal_type = signal_type_by_pattern.get(pattern_name, 'neutral')
                if signal_type == 'bullish':
                    legend_color = bullish_pattern_color
                elif signal_type == 'bearish':
                    legend_color = bearish_pattern_color
                else:
                    legend_color = neutral_pattern_color
            else:
                legend_color = pattern_color

            legend_handles.append(
                Line2D(
                    [0],
                    [0],
                    marker=pattern_marker,
                    color='none',
                    markerfacecolor=legend_color,
                    markeredgecolor=legend_color,
                    markersize=7,
                    linestyle='None',
                )
            )
            legend_labels.append(pattern_name)

    if legend_handles:
        ax.legend(legend_handles, legend_labels, loc='upper left', fontsize=8, framealpha=0.85, ncol=2)

    # Add annotations on the existing axes
    for x_pos, marker_y, text_y, text, color, va, marker_style in annotations:
        if show_annotation_text:
            ax.annotate(
                text,
                xy=(x_pos, marker_y),
                xytext=(x_pos, text_y),
                arrowprops=dict(arrowstyle='->', color=color, lw=1.5),
                fontsize=8,
                color=color,
                weight='bold',
                ha='center',
                va=va,
                bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor=color, alpha=0.7)
            )
        # Add marker with configurable wick offset for readability.
        ax.plot(x_pos, marker_y, marker_style, color=color, markersize=7, alpha=0.9)

    plt.tight_layout()
    plt.show()
