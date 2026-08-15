import pandas as pd
import numpy as np
import yfinance as yf
from dataclasses import dataclass
from typing import List, Optional
from datetime import datetime
from market_lab.core.patterns.ohlc import normalize_ohlc_data
from market_lab.core.pd_array import find_fair_value_gaps

# ----------------------------------------------------------------------
# Data class to hold detection results
# ----------------------------------------------------------------------
@dataclass
class PatternResult:
    """Result of a detected candlestick pattern."""
    date: datetime
    pattern_name: str
    signal_type: str  # 'bullish', 'bearish', 'neutral'
    strength: str      # 'strong', 'moderate', 'weak' (optional)
    description: str
    candle_indices: Optional[List[int]] = None  # Indices of candles forming the pattern (for multi-candle patterns)

# ----------------------------------------------------------------------
# Main detector class
# ----------------------------------------------------------------------
class CandlestickPatternDetector:
    """
    Detects common candlestick patterns in OHLC data.
    Expects a pandas DataFrame with columns: Open, High, Low, Close, Volume (optional).
    """

    def __init__(self, df: pd.DataFrame, body_percent_threshold: float = 0.6,
                 wick_percent_threshold: float = 0.3, small_body_percent: float = 0.2,
                 gap_percent_threshold: float = 0.1):
        """
        :param df: DataFrame with OHLC data (index as datetime or with 'Date' column).
        :param body_percent_threshold: Minimum body relative to range to be considered 'long' (0-1).
        :param wick_percent_threshold: Minimum wick relative to range for hammer/shooting star.
        :param small_body_percent: Maximum body relative to range for 'small' candles.
        :param gap_percent_threshold: Minimum gap relative to previous close to consider a gap.
        """
        self.df = df.copy()
        if 'Date' in self.df.columns:
            self.df.set_index('Date', inplace=True)
        self.df.index = pd.to_datetime(self.df.index)
        self.df = normalize_ohlc_data(self.df, consumer_name='CandlestickPatternDetector')

        self.body_thresh = body_percent_threshold
        self.wick_thresh = wick_percent_threshold
        self.small_body_thresh = small_body_percent
        self.gap_thresh = gap_percent_threshold

        # Precompute candle attributes for speed
        self._compute_candle_attributes()

        # Fair Value Gap dates come from the canonical detector (market_lab.core.pd_array)
        # rather than a bespoke re-implementation -- see _is_bullish/bearish_fair_value_gap.
        gaps = find_fair_value_gaps(self.df.rename(columns=str.lower))
        self._bullish_fvg_dates = {g.formed_at for g in gaps if g.type == "bullish"}
        self._bearish_fvg_dates = {g.formed_at for g in gaps if g.type == "bearish"}

    def _compute_candle_attributes(self):
        df = self.df
        df['Body'] = abs(df['Close'] - df['Open'])
        df['Range'] = df['High'] - df['Low']
        df['BodyPct'] = df['Body'] / df['Range'].replace(0, np.nan)
        # Use np.maximum / np.minimum to avoid DataFrame issues
        df['UpperWick'] = df['High'] - np.maximum(df['Open'], df['Close'])
        df['LowerWick'] = np.minimum(df['Open'], df['Close']) - df['Low']
        df['UpperWickPct'] = df['UpperWick'] / df['Range'].replace(0, np.nan)
        df['LowerWickPct'] = df['LowerWick'] / df['Range'].replace(0, np.nan)
        df['IsBullish'] = df['Close'] > df['Open']
        df['IsBearish'] = df['Close'] < df['Open']
        df['IsLong'] = df['BodyPct'] >= self.body_thresh
        df['IsSmall'] = df['BodyPct'] <= self.small_body_thresh



    # ------------------------------------------------------------------
    # Single candle patterns
    # ------------------------------------------------------------------
    def _is_hammer(self, i: int) -> bool:
        """Hammer: small body at top, long lower wick, appears after downtrend."""
        if i == 0: return False
        candle = self.df.iloc[i]
        prev_close = self.df.iloc[i-1]['Close']
        # Downtrend check: previous close > current close? simplistic; better: compare prev low to current low
        downtrend = prev_close > candle['Close']  # basic downtrend condition
        return (downtrend and
                candle['LowerWickPct'] >= self.wick_thresh and
            candle['UpperWickPct'] <= 0.2 and
                candle['BodyPct'] <= 0.4)

    def _is_inverted_hammer(self, i: int) -> bool:
        """Inverted Hammer: small body at bottom, long upper wick, after downtrend."""
        if i == 0: return False
        candle = self.df.iloc[i]
        prev_close = self.df.iloc[i-1]['Close']
        downtrend = prev_close > candle['Close']
        return (downtrend and candle['IsBullish'] and
                candle['UpperWickPct'] >= self.wick_thresh and
                candle['LowerWickPct'] <= 0.1 and
                candle['BodyPct'] <= 0.4)

    def _is_shooting_star(self, i: int) -> bool:
        """Shooting star: small body at bottom, long upper wick, after uptrend."""
        if i == 0: return False
        candle = self.df.iloc[i]
        prev_close = self.df.iloc[i-1]['Close']
        uptrend = prev_close < candle['Close']
        return (uptrend and candle['IsBearish'] and
                candle['UpperWickPct'] >= self.wick_thresh and
                candle['LowerWickPct'] <= 0.1 and
                candle['BodyPct'] <= 0.4)

    def _is_hanging_man(self, i: int) -> bool:
        """Hanging man: same shape as hammer but after uptrend."""
        if i == 0: return False
        candle = self.df.iloc[i]
        prev_close = self.df.iloc[i-1]['Close']
        uptrend = prev_close < candle['Close']
        return (uptrend and candle['IsBearish'] and
                candle['LowerWickPct'] >= self.wick_thresh and
                candle['UpperWickPct'] <= 0.1 and
                candle['BodyPct'] <= 0.4)

    def _is_doji(self, i: int) -> bool:
        """Doji: open and close almost equal (body < 5% of range)."""
        candle = self.df.iloc[i]
        return candle['BodyPct'] <= 0.05

    def _is_dragonfly_doji(self, i: int) -> bool:
        """Dragonfly Doji: long lower wick, no upper wick, open=close at high."""
        candle = self.df.iloc[i]
        return (self._is_doji(i) and
                candle['LowerWickPct'] >= self.wick_thresh and
                candle['UpperWickPct'] <= 0.05)

    def _is_gravestone_doji(self, i: int) -> bool:
        """Gravestone Doji: long upper wick, no lower wick, open=close at low."""
        candle = self.df.iloc[i]
        return (self._is_doji(i) and
                candle['UpperWickPct'] >= self.wick_thresh and
                candle['LowerWickPct'] <= 0.05)

    def _is_spinning_top(self, i: int) -> bool:
        """Spinning top: small body with long upper and lower wicks."""
        candle = self.df.iloc[i]
        return (candle['BodyPct'] <= self.small_body_thresh and
                candle['UpperWickPct'] >= 0.2 and
                candle['LowerWickPct'] >= 0.2)

    def _is_marubozu(self, i: int, bullish: bool) -> bool:
        """Marubozu (bullish or bearish): no or very small wicks."""
        candle = self.df.iloc[i]
        if bullish:
            return (candle['IsBullish'] and
                    candle['UpperWickPct'] <= 0.05 and
                    candle['LowerWickPct'] <= 0.05 and
                    candle['IsLong'])
        else:
            return (candle['IsBearish'] and
                    candle['UpperWickPct'] <= 0.05 and
                    candle['LowerWickPct'] <= 0.05 and
                    candle['IsLong'])

    # ------------------------------------------------------------------
    # Two candle patterns
    # ------------------------------------------------------------------
    def _is_bullish_engulfing(self, i: int) -> bool:
        """Bullish Engulfing: small red followed by larger green that engulfs previous body."""
        if i == 0: return False
        curr = self.df.iloc[i]
        prev = self.df.iloc[i-1]
        return (prev['IsBearish'] and curr['IsBullish'] and
                curr['Open'] < prev['Close'] and curr['Close'] > prev['Open'])

    def _is_bearish_engulfing(self, i: int) -> bool:
        """Bearish Engulfing: small green followed by larger red that engulfs previous body."""
        if i == 0: return False
        curr = self.df.iloc[i]
        prev = self.df.iloc[i-1]
        return (prev['IsBullish'] and curr['IsBearish'] and
                curr['Open'] > prev['Close'] and curr['Close'] < prev['Open'])

    def _is_piercing_line(self, i: int) -> bool:
        """Piercing Line: red candle followed by green that closes above midpoint of red body."""
        if i == 0: return False
        curr = self.df.iloc[i]
        prev = self.df.iloc[i-1]
        midpoint = (prev['Open'] + prev['Close']) / 2
        return (prev['IsBearish'] and curr['IsBullish'] and
                curr['Open'] < prev['Close'] and curr['Close'] > midpoint)

    def _is_dark_cloud_cover(self, i: int) -> bool:
        """Dark Cloud Cover: green candle followed by red that closes below midpoint of green body."""
        if i == 0: return False
        curr = self.df.iloc[i]
        prev = self.df.iloc[i-1]
        midpoint = (prev['Open'] + prev['Close']) / 2
        return (prev['IsBullish'] and curr['IsBearish'] and
                curr['Open'] > prev['Close'] and curr['Close'] < midpoint)

    def _is_upside_tasuki_gap(self, i: int) -> bool:
        """Upside Tasuki Gap: gap up, then red candle opening within previous green body."""
        if i < 1: return False
        curr = self.df.iloc[i]
        prev = self.df.iloc[i-1]
        gap = prev['Close'] < curr['Open'] if prev['IsBullish'] else prev['Close'] < curr['Open']
        return (prev['IsBullish'] and curr['IsBearish'] and gap and
                curr['Open'] < prev['Close'] and curr['Open'] > prev['Open'])

    def _is_downside_tasuki_gap(self, i: int) -> bool:
        """Downside Tasuki Gap: gap down, then green candle opening within previous red body."""
        if i < 1: return False
        curr = self.df.iloc[i]
        prev = self.df.iloc[i-1]
        gap = prev['Close'] > curr['Open'] if prev['IsBearish'] else prev['Close'] > curr['Open']
        return (prev['IsBearish'] and curr['IsBullish'] and gap and
                curr['Open'] > prev['Close'] and curr['Open'] < prev['Open'])

    def _is_bearish_sash(self, i: int) -> bool:
        """Bearish Sash: long bullish candle followed by bearish candle crossing from upper to lower half of prior body."""
        if i < 1: return False
        curr = self.df.iloc[i]
        prev = self.df.iloc[i-1]
        midpoint = (prev['Open'] + prev['Close']) / 2

        return (prev['IsBullish'] and prev['IsLong'] and curr['IsBearish'] and
                midpoint < curr['Open'] <= prev['Close'] and
                prev['Open'] <= curr['Close'] < midpoint)

    # ------------------------------------------------------------------
    # Three candle patterns
    # ------------------------------------------------------------------
    def _is_morning_star(self, i: int) -> bool:
        """Morning Star: red, doji/small, green that closes into first body."""
        if i < 2: return False
        c1 = self.df.iloc[i-2]
        c2 = self.df.iloc[i-1]
        c3 = self.df.iloc[i]
        return (c1['IsBearish'] and c2['IsSmall'] and c3['IsBullish'] and
                c3['Close'] > (c1['Open'] + c1['Close'])/2 and
                c2['Close'] < c1['Close'] and c3['Open'] > c2['Close'])

    def _is_evening_star(self, i: int) -> bool:
        """Evening Star: green, doji/small, red that closes into first body."""
        if i < 2: return False
        c1 = self.df.iloc[i-2]
        c2 = self.df.iloc[i-1]
        c3 = self.df.iloc[i]
        return (c1['IsBullish'] and c2['IsSmall'] and c3['IsBearish'] and
                c3['Close'] < (c1['Open'] + c1['Close'])/2 and
                c2['Close'] > c1['Close'] and c3['Open'] < c2['Close'])

    def _is_three_white_soldiers(self, i: int) -> bool:
        """Three White Soldiers: three long green candles, each closing higher."""
        if i < 2: return False
        c1 = self.df.iloc[i-2]
        c2 = self.df.iloc[i-1]
        c3 = self.df.iloc[i]
        return (c1['IsBullish'] and c2['IsBullish'] and c3['IsBullish'] and
                c1['IsLong'] and c2['IsLong'] and c3['IsLong'] and
                c2['Close'] > c1['Close'] and c3['Close'] > c2['Close'] and
                c2['Open'] > c1['Open'] and c3['Open'] > c2['Open'])

    def _is_three_black_crows(self, i: int) -> bool:
        """Three Black Crows: three long red candles, each closing lower."""
        if i < 2: return False
        c1 = self.df.iloc[i-2]
        c2 = self.df.iloc[i-1]
        c3 = self.df.iloc[i]
        return (c1['IsBearish'] and c2['IsBearish'] and c3['IsBearish'] and
                c1['IsLong'] and c2['IsLong'] and c3['IsLong'] and
                c2['Close'] < c1['Close'] and c3['Close'] < c2['Close'] and
                c2['Open'] < c1['Open'] and c3['Open'] < c2['Open'])

    # ------------------------------------------------------------------
    # Four+ candle patterns (e.g., rising/falling three methods)
    # ------------------------------------------------------------------
    def _is_rising_three_methods(self, i: int) -> bool:
        """Rising Three Methods: long green, then 3 small reds inside its range, then long green."""
        if i < 4: return False
        c1 = self.df.iloc[i-4]
        c2 = self.df.iloc[i-3]
        c3 = self.df.iloc[i-2]
        c4 = self.df.iloc[i-1]
        c5 = self.df.iloc[i]
        # First candle long bullish
        if not (c1['IsBullish'] and c1['IsLong']): return False
        # Middle three small bearish
        for mid in [c2, c3, c4]:
            if not (mid['IsBearish'] and mid['IsSmall']): return False
        # Last candle long bullish
        if not (c5['IsBullish'] and c5['IsLong']): return False
        # All small candles must trade within the range of the first candle
        high1 = c1['High']
        low1 = c1['Low']
        for mid in [c2, c3, c4]:
            if mid['High'] > high1 or mid['Low'] < low1:
                return False
        # Final candle closes above first candle's close
        return c5['Close'] > c1['Close']

    def _is_falling_three_methods(self, i: int) -> bool:
        """Falling Three Methods: long red, then 3 small greens inside its range, then long red."""
        if i < 4: return False
        c1 = self.df.iloc[i-4]
        c2 = self.df.iloc[i-3]
        c3 = self.df.iloc[i-2]
        c4 = self.df.iloc[i-1]
        c5 = self.df.iloc[i]
        # First candle long bearish
        if not (c1['IsBearish'] and c1['IsLong']): return False
        # Middle three small bullish
        for mid in [c2, c3, c4]:
            if not (mid['IsBullish'] and mid['IsSmall']): return False
        # Last candle long bearish
        if not (c5['IsBearish'] and c5['IsLong']): return False
        # All small candles within first candle's range
        high1 = c1['High']
        low1 = c1['Low']
        for mid in [c2, c3, c4]:
            if mid['High'] > high1 or mid['Low'] < low1:
                return False
        # Final candle closes below first candle's close
        return c5['Close'] < c1['Close']

    # ------------------------------------------------------------------
    # Fair Value Gap patterns (gap refill)
    # ------------------------------------------------------------------
    def _is_bullish_fair_value_gap(self, i: int) -> bool:
        """
        Bullish FVG (3-candle imbalance: candle i-2's high < candle i's low),
        per the canonical detector -- see `market_lab.core.pd_array.find_fair_value_gaps`,
        whose `formed_at` is the middle candle, i.e. `self.df.index[i-1]` here.
        """
        if i < 2:
            return False
        return self.df.index[i - 1] in self._bullish_fvg_dates

    def _is_bearish_fair_value_gap(self, i: int) -> bool:
        """Bearish counterpart of `_is_bullish_fair_value_gap` -- see there."""
        if i < 2:
            return False
        return self.df.index[i - 1] in self._bearish_fvg_dates

    # ------------------------------------------------------------------
    # Master detection method
    # ------------------------------------------------------------------
    def detect_all_patterns(self) -> List[PatternResult]:
        """Run all pattern detectors and return list of PatternResult."""
        results = []
        n = len(self.df)

        # Helper to add result if pattern True
        def add(date, name, signal, strength='moderate', desc=''):
            results.append(PatternResult(date, name, signal, strength, desc))

        for i in range(n):
            date = self.df.index[i]

            # Single candle (no lookback needed except for trend)
            if self._is_hammer(i):
                add(date, 'Hammer', 'bullish', 'moderate', 'Potential bullish reversal after downtrend')
            if self._is_inverted_hammer(i):
                add(date, 'Inverted Hammer', 'bullish', 'weak', 'Needs confirmation')
            if self._is_shooting_star(i):
                add(date, 'Shooting Star', 'bearish', 'moderate', 'Potential bearish reversal after uptrend')
            if self._is_hanging_man(i):
                add(date, 'Hanging Man', 'bearish', 'moderate', 'Bearish reversal signal')
            if self._is_doji(i):
                add(date, 'Doji', 'neutral', 'weak', 'Indecision')
            if self._is_dragonfly_doji(i):
                add(date, 'Dragonfly Doji', 'bullish', 'moderate', 'Bullish reversal when after downtrend')
            if self._is_gravestone_doji(i):
                add(date, 'Gravestone Doji', 'bearish', 'moderate', 'Bearish reversal when after uptrend')
            if self._is_spinning_top(i):
                add(date, 'Spinning Top', 'neutral', 'weak', 'Indecision / potential reversal')
            if self._is_marubozu(i, bullish=True):
                add(date, 'Bullish Marubozu', 'bullish', 'strong', 'Strong bullish momentum')
            if self._is_marubozu(i, bullish=False):
                add(date, 'Bearish Marubozu', 'bearish', 'strong', 'Strong bearish momentum')

            # Two-candle patterns (need i>=1)
            if i >= 1:
                if self._is_bullish_engulfing(i):
                    add(date, 'Bullish Engulfing', 'bullish', 'strong', 'Reversal pattern')
                if self._is_bearish_engulfing(i):
                    add(date, 'Bearish Engulfing', 'bearish', 'strong', 'Reversal pattern')
                if self._is_piercing_line(i):
                    add(date, 'Piercing Line', 'bullish', 'moderate', 'Bullish reversal')
                if self._is_dark_cloud_cover(i):
                    add(date, 'Dark Cloud Cover', 'bearish', 'moderate', 'Bearish reversal')
                if self._is_upside_tasuki_gap(i):
                    add(date, 'Upside Tasuki Gap', 'bullish', 'moderate', 'Bullish continuation')
                if self._is_downside_tasuki_gap(i):
                    add(date, 'Downside Tasuki Gap', 'bearish', 'moderate', 'Bearish continuation')
                if self._is_bearish_sash(i):
                    add(date, 'Bearish Sash', 'bearish', 'moderate', 'Bearish reversal without a full engulfing close')

            # Three-candle patterns (i>=2)
            if i >= 2:
                if self._is_morning_star(i):
                    add(date, 'Morning Star', 'bullish', 'strong', 'Major reversal')
                if self._is_evening_star(i):
                    add(date, 'Evening Star', 'bearish', 'strong', 'Major reversal')
                if self._is_three_white_soldiers(i):
                    add(date, 'Three White Soldiers', 'bullish', 'strong', 'Strong continuation')
                if self._is_three_black_crows(i):
                    add(date, 'Three Black Crows', 'bearish', 'strong', 'Strong continuation')

            # Five-candle patterns (i>=4)
            if i >= 4:
                if self._is_rising_three_methods(i):
                    add(date, 'Rising Three Methods', 'bullish', 'strong', 'Bullish continuation')
                if self._is_falling_three_methods(i):
                    add(date, 'Falling Three Methods', 'bearish', 'strong', 'Bearish continuation')

            # Three-candle gap patterns (i>=2)
            if i >= 2:
                if self._is_bullish_fair_value_gap(i):
                    add(date, 'Bullish Fair Value Gap', 'bullish', 'moderate', 'Upside gap with reversion potential')
                if self._is_bearish_fair_value_gap(i):
                    add(date, 'Bearish Fair Value Gap', 'bearish', 'moderate', 'Downside gap with reversion potential')

        return results
