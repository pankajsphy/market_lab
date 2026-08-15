from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd
import yfinance as yf

from market_lab.core.patterns.ohlc import normalize_ohlc_data


@dataclass(frozen=True)
class RSIResult:
    date: datetime
    interval: int
    rsi: float


class RSIAnalyzer:
    def __init__(self, price_data: pd.DataFrame, *, interval: int = 14, price_column: str = 'Close'):
        if interval <= 0:
            raise ValueError('interval must be a positive integer')
        self.price_data = price_data
        self.interval = interval
        self.price_column = price_column

    def _price_series(self) -> pd.Series:
        normalized = normalize_ohlc_data(self.price_data, consumer_name='RSIAnalyzer')
        if not isinstance(normalized.index, pd.DatetimeIndex):
            normalized.index = pd.to_datetime(normalized.index)
        normalized = normalized.sort_index()

        if self.price_column not in normalized.columns:
            raise ValueError(f'Missing required price column: {self.price_column}')

        return pd.to_numeric(normalized[self.price_column], errors='coerce').dropna()

    @staticmethod
    def _resolve_target_date(price_series: pd.Series, target_date: str | datetime | pd.Timestamp) -> pd.Timestamp:
        resolved_target = pd.Timestamp(target_date)
        if resolved_target in price_series.index:
            return resolved_target

        available_dates = price_series.index[price_series.index <= resolved_target]
        if len(available_dates) == 0:
            raise ValueError(f'No trading data available on or before {resolved_target.date()}')
        return available_dates[-1]

    def compute(self, target_date: str | datetime | pd.Timestamp) -> RSIResult:
        price_series = self._price_series()
        resolved_target = self._resolve_target_date(price_series, target_date)
        window = price_series.loc[:resolved_target]

        if len(window) < self.interval + 1:
            raise ValueError(
                f'Insufficient data: need at least {self.interval + 1} days, got {len(window)}'
            )

        delta = window.diff()
        gain = delta.where(delta > 0, 0.0)
        loss = -delta.where(delta < 0, 0.0)

        avg_gain = gain.iloc[1:self.interval + 1].mean()
        avg_loss = loss.iloc[1:self.interval + 1].mean()

        for i in range(self.interval + 1, len(window)):
            current_gain = gain.iloc[i]
            current_loss = loss.iloc[i]
            avg_gain = (avg_gain * (self.interval - 1) + current_gain) / self.interval
            avg_loss = (avg_loss * (self.interval - 1) + current_loss) / self.interval

        if avg_loss == 0:
            rsi_value = 100.0
        else:
            rs = avg_gain / avg_loss
            rsi_value = 100 - (100 / (1 + rs))

        return RSIResult(
            date=resolved_target.to_pydatetime(),
            interval=self.interval,
            rsi=float(rsi_value),
        )


def compute_rsi_from_data(
    price_data: pd.DataFrame,
    date: str,
    interval: int = 14,
    *,
    price_column: str = 'Close',
) -> float:
    analyzer = RSIAnalyzer(price_data, interval=interval, price_column=price_column)
    return analyzer.compute(date).rsi


def get_rsi_for_stock(
    ticker: str,
    date: str,
    interval: int = 14,
    *,
    price_column: str = 'Close',
) -> RSIResult:
    target_date = pd.Timestamp(date)
    start_date = target_date - timedelta(days=interval * 2 + 10)
    data = yf.download(ticker, start=start_date, end=target_date + timedelta(days=1), progress=False)
    if data is None or data.empty:
        raise ValueError(f'No data found for {ticker} in the specified range.')

    analyzer = RSIAnalyzer(data, interval=interval, price_column=price_column)
    return analyzer.compute(date)


def compute_rsi(ticker: str, date: str, interval: int = 14) -> float:
    return get_rsi_for_stock(ticker, date, interval).rsi

# ----------------------------------------------------------------------
# Example usage
# ----------------------------------------------------------------------
if __name__ == "__main__":
    ticker = "AAPL"
    date = "2026-06-16"        # today's date (or any trading day)
    interval = 14
    
    try:
        rsi_result = get_rsi_for_stock(ticker, date, interval)
        print(f"RSI({rsi_result.interval}) for {ticker} on {rsi_result.date.date()}: {rsi_result.rsi:.2f}")
    except Exception as e:
        print("Error:", e)