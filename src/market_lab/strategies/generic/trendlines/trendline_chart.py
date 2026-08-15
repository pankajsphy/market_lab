import pandas as pd
import yfinance as yf
import plotly.graph_objects as go
from typing import List, Dict, Optional, Tuple, Union
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import warnings
warnings.filterwarnings("ignore")


# ---------- Data fetching ----------

def fetch_ohlc(symbol: str, start: str, interval: str = "1wk", auto_adjust: bool = True) -> pd.DataFrame:
    """Fetch OHLCV data from Yahoo Finance. Returns tz-naive index."""
    ticker = yf.Ticker(symbol)
    data = ticker.history(start=start, interval=interval, auto_adjust=auto_adjust)
    if data.empty:
        raise ValueError(f"No {interval} data returned for {symbol}")
    if hasattr(data.columns, "nlevels") and data.columns.nlevels > 1:
        data.columns = data.columns.get_level_values(0)
    data = data[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
    if data.index.tz is not None:
        data.index = data.index.tz_localize(None)
    return data


# ---------- Trendline detection ----------

def _find_swings(series: pd.Series, direction: str, window: int = 5) -> List[int]:
    """Find indices of local minima (direction='low') or maxima (direction='high')."""
    indices = []
    n = len(series)
    if direction == "low":
        for i in range(window, n - window):
            if all(series.iloc[i] < series.iloc[i - j] for j in range(1, window + 1)) and \
               all(series.iloc[i] < series.iloc[i + j] for j in range(1, window + 1)):
                indices.append(i)
    elif direction == "high":
        for i in range(window, n - window):
            if all(series.iloc[i] > series.iloc[i - j] for j in range(1, window + 1)) and \
               all(series.iloc[i] > series.iloc[i + j] for j in range(1, window + 1)):
                indices.append(i)
    return indices


def _longest_chain(df: pd.DataFrame, direction: str = "up", window: int = 5) -> Dict:
    """
    Find the longest chain of trendlines (up or down) using swing points.
    Returns {'total': int, 'rays': list of (start_idx, start_price, _, end_idx, end_price, _, slope)}
    """
    if direction == "up":
        swing_indices = _find_swings(df["Low"], "low", window)
        price_col = "Low"
        candidates = []
        for i, a in enumerate(swing_indices):
            for b in swing_indices[i+1:]:
                if b - a < 2:
                    continue
                start_price = df.iloc[a][price_col]
                end_price = df.iloc[b][price_col]
                if end_price <= start_price:
                    continue
                touches = 0
                valid = True
                for k in range(a, b+1):
                    price_at_k = start_price + (end_price - start_price) * (k - a) / (b - a)
                    if abs(df.iloc[k][price_col] - price_at_k) < 1e-6:
                        touches += 1
                    elif df.iloc[k][price_col] < price_at_k - 1e-6:
                        valid = False
                        break
                if valid and touches >= 2:
                    slope = (end_price - start_price) / (b - a)
                    candidates.append((a, start_price, b, end_price, touches, slope))
        candidates.sort(key=lambda x: (-x[4], -(x[2]-x[0])))
        selected = []
        for cand in candidates:
            a, _, b, _, _, _ = cand
            overlap = False
            for sel in selected:
                sa, _, sb, _, _, _ = sel
                if sa <= a and b <= sb:
                    overlap = True
                    break
            if not overlap:
                selected.append(cand)
        rays = [(a, sa, None, b, sb, None, slope) for a, sa, b, sb, _, slope in selected]
        return {"total": len(rays), "rays": rays}

    else:  # down
        swing_indices = _find_swings(df["High"], "high", window)
        price_col = "High"
        candidates = []
        for i, a in enumerate(swing_indices):
            for b in swing_indices[i+1:]:
                if b - a < 2:
                    continue
                start_price = df.iloc[a][price_col]
                end_price = df.iloc[b][price_col]
                if end_price >= start_price:
                    continue
                touches = 0
                valid = True
                for k in range(a, b+1):
                    price_at_k = start_price + (end_price - start_price) * (k - a) / (b - a)
                    if abs(df.iloc[k][price_col] - price_at_k) < 1e-6:
                        touches += 1
                    elif df.iloc[k][price_col] > price_at_k + 1e-6:
                        valid = False
                        break
                if valid and touches >= 2:
                    slope = (end_price - start_price) / (b - a)
                    candidates.append((a, start_price, b, end_price, touches, slope))
        candidates.sort(key=lambda x: (-x[4], -(x[2]-x[0])))
        selected = []
        for cand in candidates:
            a, _, b, _, _, _ = cand
            overlap = False
            for sel in selected:
                sa, _, sb, _, _, _ = sel
                if sa <= a and b <= sb:
                    overlap = True
                    break
            if not overlap:
                selected.append(cand)
        rays = [(a, sa, None, b, sb, None, slope) for a, sa, b, sb, _, slope in selected]
        return {"total": len(rays), "rays": rays}


# ---------- Ray projection and intersection ----------

def project_ray_to_window(
    a_date: pd.Timestamp,
    a_price: float,
    b_date: pd.Timestamp,
    b_price: float,
    window_start: pd.Timestamp,
    window_end: pd.Timestamp
) -> Optional[Tuple[pd.Timestamp, float, pd.Timestamp, float, float]]:
    """Project a ray defined by two points onto a given window."""
    day_span = (b_date - a_date).days
    if day_span == 0:
        return None
    slope_per_day = (b_price - a_price) / day_span
    x0 = max(a_date, window_start)
    if x0 > window_end:
        return None
    y0 = a_price + slope_per_day * (x0 - a_date).days
    y1 = a_price + slope_per_day * (window_end - a_date).days
    return (x0, y0, window_end, y1, slope_per_day)


def intersection_date(
    ray_a: Dict[str, Union[pd.Timestamp, float]],
    ray_b: Dict[str, Union[pd.Timestamp, float]]
) -> Optional[pd.Timestamp]:
    """Calculate forward intersection of two rays. ray = {'start': Timestamp, 'y0': float, 'slope_per_day': float}"""
    m1, m2 = ray_a["slope_per_day"], ray_b["slope_per_day"]
    if abs(m1 - m2) < 1e-12:
        return None
    d1 = ray_a["start"].value / 86_400_000_000_000
    d2 = ray_b["start"].value / 86_400_000_000_000
    y1, y2 = ray_a["y0"], ray_b["y0"]
    t_days = (y2 - y1 + m1 * d1 - m2 * d2) / (m1 - m2)
    t = pd.Timestamp(t_days, unit="D")
    if t < max(ray_a["start"], ray_b["start"]):
        return None
    return t


# ---------- Chart builder ----------

@dataclass
class OverlayConfig:
    interval: str          # e.g., '1mo', '1wk', '1d', '4h', '1h'
    color: str = "green"
    dash: str = "solid"    # 'solid', 'dot', 'dash', 'longdash', 'dashdot'
    width: float = 2.0
    hide_bottom_up: int = 3   # hide this many upward rays with lowest right-edge value
    hide_top_down: int = 0    # hide this many downward rays with highest right-edge value
    lookback_years: Optional[float] = None  # if None, auto-compute based on interval

@dataclass
class TrendlineChartConfig:
    symbol: str = "CBA.AX"
    base_interval: str = "1wk"          # interval for the candlestick chart AND breakout detection
    base_lookback_years: int = 5         # how far back to fetch base data
    overlay_intervals: List[OverlayConfig] = field(default_factory=lambda: [
        OverlayConfig(interval='1mo', color='darkgreen', dash='dot', width=2, hide_bottom_up=2),
        OverlayConfig(interval='1wk', color='green', dash='solid', width=2.5, hide_bottom_up=3),
        OverlayConfig(interval='1d', color='limegreen', dash='dash', width=1.8, hide_bottom_up=2, lookback_years=2),
        OverlayConfig(interval='4h', color='cyan', dash='dashdot', width=1.5, hide_bottom_up=1, lookback_years=0.5),
        OverlayConfig(interval='1h', color='magenta', dash='dot', width=1.2, hide_bottom_up=1, lookback_years=0.25),
    ])
    extend_future_months: int = 6
    width: int = 1350
    height: int = 820


class TrendlineChart:
    def __init__(self, config: TrendlineChartConfig):
        self.config = config
        self.base_df = None
        self.overlay_dfs = {}   # interval -> DataFrame
        self.window_start = None
        self.window_end = None
        self.x_max = None
        self.up_rays = []       # list of ray dicts from all overlays (displayed)
        self.down_rays = []     # same
        self.signals = []       # list of signal dicts

    def _get_lookback(self, interval: str, default_years: float) -> str:
        """Return a start date string for the given interval."""
        years = default_years
        if interval == '1mo':
            years = 10
        elif interval == '1wk':
            years = 5
        elif interval == '1d':
            years = 2
        elif interval == '4h':
            years = 0.5
        elif interval == '1h':
            years = 0.25
        for oc in self.config.overlay_intervals:
            if oc.interval == interval and oc.lookback_years is not None:
                years = oc.lookback_years
        start = (pd.Timestamp.today().normalize() - pd.DateOffset(years=years)).strftime("%Y-%m-%d")
        return start

    def fetch_data(self) -> None:
        """Fetch base and overlay data."""
        base_start = (pd.Timestamp.today().normalize() - pd.DateOffset(years=self.config.base_lookback_years)).strftime("%Y-%m-%d")
        self.base_df = fetch_ohlc(self.config.symbol, start=base_start, interval=self.config.base_interval)
        self.window_start = self.base_df.index.min()
        self.window_end = self.base_df.index.max()

        for oc in self.config.overlay_intervals:
            if oc.interval == self.config.base_interval:
                self.overlay_dfs[oc.interval] = self.base_df
                continue
            start = self._get_lookback(oc.interval, 1.0)
            df = fetch_ohlc(self.config.symbol, start=start, interval=oc.interval)
            self.overlay_dfs[oc.interval] = df

    def compute_trendlines(self) -> None:
        """Compute trendlines for all overlay intervals and filter/hide rays."""
        all_up_candidates = []
        all_down_candidates = []

        for oc in self.config.overlay_intervals:
            df = self.overlay_dfs.get(oc.interval)
            if df is None:
                continue
            up_res = _longest_chain(df, direction="up")
            down_res = _longest_chain(df, direction="down")

            # Upward rays
            for n, (a_idx, a_price, _, b_idx, b_price, _, slope) in enumerate(up_res["rays"], start=1):
                a_date = df.index[a_idx]
                b_date = df.index[b_idx]
                projected = project_ray_to_window(a_date, a_price, b_date, b_price,
                                                  self.window_start, self.window_end)
                if projected is None:
                    continue
                x0, y0, x1, y1, slope_per_day = projected
                all_up_candidates.append({
                    "interval": oc.interval,
                    "x": [x0, x1],
                    "y": [y0, y1],
                    "line": dict(color=oc.color, width=oc.width, dash=oc.dash),
                    "name": f"{oc.interval} Up {n}",
                    "start": x0,
                    "y0": y0,
                    "slope_per_day": slope_per_day,
                    "y_at_right": y1,
                })

            # Downward rays
            for n, (a_idx, a_price, _, b_idx, b_price, _, slope) in enumerate(down_res["rays"], start=1):
                a_date = df.index[a_idx]
                b_date = df.index[b_idx]
                projected = project_ray_to_window(a_date, a_price, b_date, b_price,
                                                  self.window_start, self.window_end)
                if projected is None:
                    continue
                x0, y0, x1, y1, slope_per_day = projected
                all_down_candidates.append({
                    "interval": oc.interval,
                    "x": [x0, x1],
                    "y": [y0, y1],
                    "line": dict(color=oc.color, width=oc.width, dash=oc.dash),
                    "name": f"{oc.interval} Down {n}",
                    "start": x0,
                    "y0": y0,
                    "slope_per_day": slope_per_day,
                    "y_at_right": y1,
                })

        # Hide bottom N upward rays per interval
        grouped_up = {}
        for r in all_up_candidates:
            grouped_up.setdefault(r["interval"], []).append(r)
        self.up_rays = []
        for interval, rays in grouped_up.items():
            hide = next((oc.hide_bottom_up for oc in self.config.overlay_intervals if oc.interval == interval), 0)
            sorted_rays = sorted(rays, key=lambda r: r["y_at_right"])
            self.up_rays.extend(sorted_rays[hide:])

        # Hide top N downward rays per interval
        grouped_down = {}
        for r in all_down_candidates:
            grouped_down.setdefault(r["interval"], []).append(r)
        self.down_rays = []
        for interval, rays in grouped_down.items():
            hide = next((oc.hide_top_down for oc in self.config.overlay_intervals if oc.interval == interval), 0)
            sorted_rays = sorted(rays, key=lambda r: r["y_at_right"], reverse=True)
            self.down_rays.extend(sorted_rays[hide:])

    def compute_x_extent(self) -> None:
        """Extend x-axis to furthest intersection of displayed up/down rays."""
        intersections = []
        for up in self.up_rays:
            up_geom = {"start": up["start"], "y0": up["y0"], "slope_per_day": up["slope_per_day"]}
            for down in self.down_rays:
                down_geom = {"start": down["start"], "y0": down["y0"], "slope_per_day": down["slope_per_day"]}
                t = intersection_date(up_geom, down_geom)
                if t is not None:
                    intersections.append(t)
        self.x_max = self.window_end
        if intersections:
            furthest = max(intersections)
            cap_max = self.window_end + pd.DateOffset(months=self.config.extend_future_months)
            self.x_max = min(furthest + pd.DateOffset(months=2), cap_max)

    def _line_value(self, ray: Dict, date: pd.Timestamp) -> float:
        """Calculate ray value at a given date."""
        days = (date - ray["start"]).days
        return ray["y0"] + ray["slope_per_day"] * days

    def _find_safety_line(self, action: str, action_line: Dict, current_date: pd.Timestamp, current_price: float) -> Optional[Dict]:
        """
        Find the opposing line that acts as the safety line.
        For LONG: nearest upward ray below current price.
        For SHORT: nearest downward ray above current price.
        """
        if action == "LONG":
            candidates = []
            for r in self.up_rays:
                val = self._line_value(r, current_date)
                if val < current_price:
                    candidates.append((r, val))
            if not candidates:
                return None
            # Choose the one with the highest value below price (closest support)
            best_ray, best_val = max(candidates, key=lambda x: x[1])
            return {"ray": best_ray, "value": best_val}
        else:  # SHORT
            candidates = []
            for r in self.down_rays:
                val = self._line_value(r, current_date)
                if val > current_price:
                    candidates.append((r, val))
            if not candidates:
                return None
            # Choose the one with the lowest value above price (closest resistance)
            best_ray, best_val = min(candidates, key=lambda x: x[1])
            return {"ray": best_ray, "value": best_val}

    def detect_breakouts(self, lookback_bars: int = 10) -> pd.DataFrame:
        """
        Scan the last `lookback_bars` of base_df for breakouts.
        Returns DataFrame with signals: Date, Action, Line, Entry, Safety_Line, Stop.
        """
        signals = []
        if len(self.base_df) < lookback_bars:
            start_idx = 0
        else:
            start_idx = len(self.base_df) - lookback_bars

        for i in range(start_idx, len(self.base_df)):
            date = self.base_df.index[i]
            candle = self.base_df.iloc[i]
            close = candle["Close"]

            # Check upward rays (supports) - break down = SHORT
            for up_ray in self.up_rays:
                line_val = self._line_value(up_ray, date)
                if close < line_val:  # closed below support
                    safety = self._find_safety_line("SHORT", up_ray, date, close)
                    if safety is not None:
                        signals.append({
                            "date": date,
                            "action": "SHORT",
                            "line_name": up_ray["name"],
                            "line_type": "UP (support)",
                            "entry": close,
                            "safety_line_name": safety["ray"]["name"],
                            "safety_value": safety["value"],
                            "stop": safety["value"]  # stop just beyond safety
                        })
                        break  # take first significant breakout per bar

            # Check downward rays (resistances) - break up = LONG
            for down_ray in self.down_rays:
                line_val = self._line_value(down_ray, date)
                if close > line_val:  # closed above resistance
                    safety = self._find_safety_line("LONG", down_ray, date, close)
                    if safety is not None:
                        signals.append({
                            "date": date,
                            "action": "LONG",
                            "line_name": down_ray["name"],
                            "line_type": "DOWN (resistance)",
                            "entry": close,
                            "safety_line_name": safety["ray"]["name"],
                            "safety_value": safety["value"],
                            "stop": safety["value"]
                        })
                        break

        self.signals = signals
        if not signals:
            return pd.DataFrame()
        df_signals = pd.DataFrame(signals)
        df_signals = df_signals.drop_duplicates(subset=["date", "action"])
        return df_signals

    def build_figure(self, signals_df: Optional[pd.DataFrame] = None) -> go.Figure:
        """Construct the Plotly figure with candles, rays, and breakout markers."""
        fig = go.Figure(
            data=[
                go.Candlestick(
                    x=self.base_df.index,
                    open=self.base_df["Open"],
                    high=self.base_df["High"],
                    low=self.base_df["Low"],
                    close=self.base_df["Close"],
                    name=f"{self.config.symbol} {self.config.base_interval}",
                )
            ]
        )

        # Add all upward rays
        for r in self.up_rays:
            fig.add_trace(go.Scatter(x=r["x"], y=r["y"], mode="lines",
                                     line=r["line"], name=r["name"], showlegend=True))

        # Add all downward rays
        for r in self.down_rays:
            fig.add_trace(go.Scatter(x=r["x"], y=r["y"], mode="lines",
                                     line=r["line"], name=r["name"], showlegend=True))

        # Add breakout markers if signals exist
        if signals_df is not None and not signals_df.empty:
            long_signals = signals_df[signals_df["action"] == "LONG"]
            short_signals = signals_df[signals_df["action"] == "SHORT"]

            # Entry markers
            if not long_signals.empty:
                fig.add_trace(go.Scatter(
                    x=long_signals["date"],
                    y=long_signals["entry"],
                    mode="markers",
                    marker=dict(symbol="triangle-up", size=15, color="green"),
                    name="LONG Entry",
                    text=long_signals.apply(lambda r: f"LONG: {r['line_name']} | Stop: {r['stop']:.2f}", axis=1),
                    hoverinfo="text"
                ))
            if not short_signals.empty:
                fig.add_trace(go.Scatter(
                    x=short_signals["date"],
                    y=short_signals["entry"],
                    mode="markers",
                    marker=dict(symbol="triangle-down", size=15, color="red"),
                    name="SHORT Entry",
                    text=short_signals.apply(lambda r: f"SHORT: {r['line_name']} | Stop: {r['stop']:.2f}", axis=1),
                    hoverinfo="text"
                ))

            # Safety / Stop lines as dashed horizontals
            for _, row in signals_df.iterrows():
                fig.add_hline(
                    y=row["stop"],
                    line_dash="dash",
                    line_color="orange" if row["action"] == "LONG" else "purple",
                    annotation_text=f"{row['action']} Stop @ {row['stop']:.2f}",
                    annotation_position="bottom right"
                )

        title = f"{self.config.symbol} {self.config.base_interval} Candlestick + Trendline Rays"
        if signals_df is not None and not signals_df.empty:
            title += f" | {len(signals_df)} Breakout Signal(s) Detected"

        fig.update_layout(
            title=title,
            xaxis_title="Date",
            yaxis_title="Price",
            xaxis_rangeslider_visible=False,
            xaxis_range=[self.window_start, self.x_max],
            template="plotly_white",
            height=self.config.height,
            width=self.config.width,
            margin=dict(l=40, r=20, t=65, b=40),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
        )
        return fig

    def generate(self, detect_breakouts: bool = True, lookback_bars: int = 10) -> Tuple[go.Figure, pd.DataFrame]:
        """
        Run full pipeline: fetch data, compute lines, detect breakouts, build figure.
        Returns (figure, signals_dataframe).
        """
        self.fetch_data()
        self.compute_trendlines()
        self.compute_x_extent()

        signals_df = pd.DataFrame()
        if detect_breakouts:
            signals_df = self.detect_breakouts(lookback_bars=lookback_bars)

        fig = self.build_figure(signals_df)
        return fig, signals_df


# ---------- Example usage ----------
if __name__ == "__main__":
    config = TrendlineChartConfig(
        symbol="CBA.AX",
        base_interval="1d",   # using daily for detection; you can set '1h', '4h', etc.
        base_lookback_years=2,
        overlay_intervals=[
            OverlayConfig(interval='1mo', color='darkgreen', dash='dot', width=2, hide_bottom_up=2),
            OverlayConfig(interval='1wk', color='green', dash='solid', width=2.5, hide_bottom_up=3),
            OverlayConfig(interval='1d', color='limegreen', dash='dash', width=1.8, hide_bottom_up=2, lookback_years=2),
            OverlayConfig(interval='4h', color='cyan', dash='dashdot', width=1.5, hide_bottom_up=1, lookback_years=0.5),
            OverlayConfig(interval='1h', color='magenta', dash='dot', width=1.2, hide_bottom_up=1, lookback_years=0.25),
        ]
    )
    chart = TrendlineChart(config)
    fig, signals = chart.generate(detect_breakouts=True, lookback_bars=5)

    print("\n=== BREAKOUT SIGNALS ===")
    if not signals.empty:
        print(signals[["date", "action", "line_name", "entry", "safety_line_name", "stop"]])
    else:
        print("No breakouts detected in the last 5 bars.")

    fig.show()