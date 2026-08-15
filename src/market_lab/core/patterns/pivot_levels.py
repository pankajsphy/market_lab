import pandas as pd
import yfinance as yf
from dataclasses import dataclass
from datetime import datetime
from market_lab.core.patterns.ohlc import normalize_ohlc_data

# ----------------------------------------------------------------------
# Data class to store pivot levels for a given date
# ----------------------------------------------------------------------
@dataclass
class PivotLevels:
    date: datetime          # The trading day for which these levels are valid
    pivot: float            # Pivot Point (PP)
    r1: float               # Resistance 1
    r2: float               # Resistance 2
    r3: float               # Resistance 3
    s1: float               # Support 1
    s2: float               # Support 2
    s3: float               # Support 3

    def __repr__(self):
        return (f"{self.date.date()} | PP={self.pivot:.2f} | R1={self.r1:.2f} R2={self.r2:.2f} R3={self.r3:.2f} | "
                f"S1={self.s1:.2f} S2={self.s2:.2f} S3={self.s3:.2f}")

# ----------------------------------------------------------------------
# Function to compute pivot levels from a DataFrame of daily prices
# ----------------------------------------------------------------------
def compute_pivot_levels(df: pd.DataFrame) -> list[PivotLevels]:
    """
    Compute traditional pivot levels for each day based on the previous day's OHLC.
    
    Parameters:
        df: DataFrame with columns: 'Open', 'High', 'Low', 'Close' and a DatetimeIndex.
            The data should be sorted in ascending order (oldest first).
    
    Returns:
        List of PivotLevels objects for each day that has a previous day.
    """
    df = normalize_ohlc_data(df, consumer_name='Pivot level computation')
    if not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index)
    df = df.sort_index()
    
    results = []
    
    # For each day starting from index 1 (needs previous day)
    for i in range(1, len(df)):
        prev = df.iloc[i-1]
        curr_date = df.index[i]
        
        high_prev = prev['High']
        low_prev = prev['Low']
        close_prev = prev['Close']
        
        # Pivot point formula
        pp = (high_prev + low_prev + close_prev) / 3
        
        # Resistance levels
        r1 = (2 * pp) - low_prev
        r2 = pp + (high_prev - low_prev)
        r3 = high_prev + 2 * (pp - low_prev)
        
        # Support levels
        s1 = (2 * pp) - high_prev
        s2 = pp - (high_prev - low_prev)
        s3 = low_prev - 2 * (high_prev - pp)
        
        results.append(PivotLevels(
            date=curr_date,
            pivot=pp,
            r1=r1, r2=r2, r3=r3,
            s1=s1, s2=s2, s3=s3
        ))
    
    return results

# ----------------------------------------------------------------------
# Helper: fetch daily data and compute pivot levels for a stock
# ----------------------------------------------------------------------
def get_pivot_levels_for_stock(ticker: str, start_date: str, end_date: str) -> pd.DataFrame:
    """
    Fetch daily OHLC data and compute pivot levels.
    Returns a DataFrame containing the original data plus pivot columns.
    """
    data = yf.download(ticker, start=start_date, end=end_date, progress=False)
    if data is None or data.empty:
        raise ValueError(f"No data found for {ticker} in the given date range.")

    data = normalize_ohlc_data(data, consumer_name='Pivot level computation')
    
    # Compute pivots
    pivot_list = compute_pivot_levels(data)
    
    # Create a DataFrame from the pivot results
    pivot_df = pd.DataFrame([(p.date, p.pivot, p.r1, p.r2, p.r3, p.s1, p.s2, p.s3) 
                             for p in pivot_list],
                            columns=['Date', 'PP', 'R1', 'R2', 'R3', 'S1', 'S2', 'S3'])
    pivot_df.set_index('Date', inplace=True)
    
    # Merge with original data (align on date)
    combined = data.join(pivot_df, how='left')
    return combined


def compute_next_day_pivot_levels(price_data: pd.DataFrame) -> pd.DataFrame:
    """
    Compute traditional pivot levels for the next trading session using the most
    recent row in *price_data* as the reference session.

    Parameters
    ----------
    price_data : pd.DataFrame
        Daily OHLC data with a DatetimeIndex.  A yfinance single-ticker
        MultiIndex DataFrame is accepted and normalised automatically.

    Returns
    -------
    pd.DataFrame
        One-row DataFrame with columns: date, PP, R1, R2, R3, S1, S2, S3,
        plus the reference High / Low / Close used for the calculation.
    """
    df = normalize_ohlc_data(price_data, consumer_name='compute_next_day_pivot_levels')
    if df.empty:
        raise ValueError('price_data is empty.')
    if not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index)

    last_row = df.iloc[-1]
    last_date = df.index[-1]

    def _scalar(value) -> float:
        if hasattr(value, 'item'):
            return float(value.item())
        return float(value)

    high  = _scalar(last_row['High'])
    low   = _scalar(last_row['Low'])
    close = _scalar(last_row['Close'])

    pp = (high + low + close) / 3
    r1 = 2 * pp - low
    r2 = pp + (high - low)
    r3 = high + 2 * (pp - low)
    s1 = 2 * pp - high
    s2 = pp - (high - low)
    s3 = low - 2 * (high - pp)

    next_date = last_date + pd.tseries.offsets.BDay(1)

    return pd.DataFrame({
        'next_session': [next_date.date()],
        'reference_date': [last_date.date()],
        'High': [round(high, 2)],
        'Low': [round(low, 2)],
        'Close': [round(close, 2)],
        'PP': [round(pp, 2)],
        'R1': [round(r1, 2)],
        'R2': [round(r2, 2)],
        'R3': [round(r3, 2)],
        'S1': [round(s1, 2)],
        'S2': [round(s2, 2)],
        'S3': [round(s3, 2)],
    })


def get_next_day_pivot_levels_for_tickers(
    tickers: list[str],
    *,
    period: str = '5d',
) -> pd.DataFrame:
    """
    Fetch the most recent daily OHLC for each ticker and return a single
    DataFrame with next-day pivot levels for all of them.

    Parameters
    ----------
    tickers : list[str]
        List of ticker symbols, e.g. ['AAPL', 'MRVL', 'TSLA'].
    period : str
        yfinance period string used to fetch recent data (default '5d').
        Keep this short — only the last row is used per ticker.

    Returns
    -------
    pd.DataFrame
        One row per ticker with columns:
        ticker, next_session, reference_date, High, Low, Close,
        PP, R1, R2, R3, S1, S2, S3.
        Tickers for which data could not be fetched are skipped with a warning.
    """
    rows: list[pd.DataFrame] = []
    for ticker in tickers:
        try:
            price_data = yf.download(ticker, period=period, progress=False, auto_adjust=True)
            if price_data is None or price_data.empty:
                print(f'Warning: no data for {ticker}, skipping.')
                continue
            row = compute_next_day_pivot_levels(price_data)
            row.insert(0, 'ticker', ticker)
            rows.append(row)
        except Exception as exc:
            print(f'Warning: {ticker} failed with {exc!r}, skipping.')

    if not rows:
        raise ValueError('No pivot levels could be computed for any of the requested tickers.')

    return pd.concat(rows, ignore_index=True)


def get_next_day_pivot_levels_and_rsi_for_tickers(
    tickers: list[str],
    *,
    rsi_interval: int = 14,
    period: str = '60d',
) -> pd.DataFrame:
    """
    Fetch the most recent daily OHLC for each ticker and return a single
    DataFrame with next-day pivot levels and current RSI for all of them.

    Parameters
    ----------
    tickers : list[str]
        List of ticker symbols, e.g. ['AAPL', 'MRVL', 'TSLA'].
    rsi_interval : int
        RSI period for calculation (default 14).
    period : str
        yfinance period string used to fetch recent data (default '60d').
        Must be long enough to compute RSI (at least rsi_interval + 1 days).
        Keep this short — only the last row is used per ticker.

    Returns
    -------
    pd.DataFrame
        One row per ticker with columns:
        ticker, next_session, reference_date, High, Low, Close,
        PP, R1, R2, R3, S1, S2, S3, RSI.
        Tickers for which data could not be fetched are skipped with a warning.
    """
    from market_lab.core.patterns.rsi import RSIAnalyzer

    rows: list[pd.DataFrame] = []
    for ticker in tickers:
        try:
            price_data = yf.download(ticker, period=period, progress=False, auto_adjust=True)
            if price_data is None or price_data.empty:
                print(f'Warning: no data for {ticker}, skipping.')
                continue

            # Compute next-day pivot levels
            row = compute_next_day_pivot_levels(price_data)

            # Compute RSI for the most recent date
            rsi_analyzer = RSIAnalyzer(price_data, interval=rsi_interval, price_column='Close')
            rsi_result = rsi_analyzer.compute(price_data.index.max())

            # Add ticker and RSI columns to the row
            row.insert(0, 'ticker', ticker)
            row['RSI'] = round(rsi_result.rsi, 2)
            rows.append(row)
        except Exception as exc:
            print(f'Warning: {ticker} failed with {exc!r}, skipping.')

    if not rows:
        raise ValueError('No pivot levels/RSI could be computed for any of the requested tickers.')

    return pd.concat(rows, ignore_index=True)

