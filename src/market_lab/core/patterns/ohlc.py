import pandas as pd


def normalize_ohlc_data(
    df: pd.DataFrame,
    *,
    consumer_name: str = 'OHLC consumer',
    coerce_volume: bool = False,
) -> pd.DataFrame:
    normalized = df.copy()
    required_columns = {'Open', 'High', 'Low', 'Close'}

    if isinstance(normalized.columns, pd.MultiIndex):
        if normalized.columns.nlevels != 2:
            raise ValueError(f'{consumer_name} expects a flat OHLC table or a 2-level single-ticker MultiIndex.')

        first_level = set(normalized.columns.get_level_values(0))
        second_level = set(normalized.columns.get_level_values(1))

        if required_columns.issubset(first_level):
            instruments = normalized.columns.get_level_values(1).unique()
            if len(instruments) != 1:
                raise ValueError(f'{consumer_name} expects OHLC data for a single instrument.')
            normalized.columns = normalized.columns.get_level_values(0)
        elif required_columns.issubset(second_level):
            instruments = normalized.columns.get_level_values(0).unique()
            if len(instruments) != 1:
                raise ValueError(f'{consumer_name} expects OHLC data for a single instrument.')
            normalized.columns = normalized.columns.get_level_values(1)
        else:
            raise ValueError(f'{consumer_name} could not identify OHLC columns in the input data.')

    missing_columns = required_columns.difference(normalized.columns)
    if missing_columns:
        raise ValueError(f'Missing required OHLC columns: {sorted(missing_columns)}')

    numeric_columns = ['Open', 'High', 'Low', 'Close']
    if coerce_volume and 'Volume' in normalized.columns:
        numeric_columns.append('Volume')

    for column in numeric_columns:
        normalized[column] = pd.to_numeric(normalized[column], errors='coerce')

    normalized = normalized.dropna(subset=['Open', 'High', 'Low', 'Close'])
    return normalized