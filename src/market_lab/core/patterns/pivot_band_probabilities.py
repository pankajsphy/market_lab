from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime

import pandas as pd

from market_lab.core.patterns.ohlc import normalize_ohlc_data
from market_lab.core.patterns.pivot_levels import PivotLevels, compute_pivot_levels


BAND_ORDER = [
    'Below S3',
    'S3 to S2',
    'S2 to S1',
    'S1 to PP',
    'PP to R1',
    'R1 to R2',
    'R2 to R3',
    'Above R3',
]


@dataclass(frozen=True)
class PivotBandObservation:
    date: datetime
    price: float
    band: str


@dataclass(frozen=True)
class PivotBandProbability:
    band: str
    count: int
    probability: float
    percentage: float


class PivotBandProbabilityAnalyzer:
    def __init__(self, price_data: pd.DataFrame, *, price_column: str = 'Close'):
        self.price_data = price_data
        self.price_column = price_column

    @staticmethod
    def classify_price_into_pivot_band(price: float, row: pd.Series) -> str:
        if pd.isna(price):
            return 'Unknown'
        if price < row['S3']:
            return 'Below S3'
        if price < row['S2']:
            return 'S3 to S2'
        if price < row['S1']:
            return 'S2 to S1'
        if price < row['PP']:
            return 'S1 to PP'
        if price < row['R1']:
            return 'PP to R1'
        if price < row['R2']:
            return 'R1 to R2'
        if price < row['R3']:
            return 'R2 to R3'
        return 'Above R3'

    def _build_pivot_dataframe(self) -> pd.DataFrame:
        normalized = normalize_ohlc_data(self.price_data, consumer_name='PivotBandProbabilityAnalyzer')
        pivot_levels = compute_pivot_levels(normalized)
        pivot_df = self._pivot_levels_to_dataframe(pivot_levels)
        return normalized.join(pivot_df, how='left')

    @staticmethod
    def _pivot_levels_to_dataframe(pivot_levels: list[PivotLevels]) -> pd.DataFrame:
        pivot_df = pd.DataFrame(
            [(p.date, p.pivot, p.r1, p.r2, p.r3, p.s1, p.s2, p.s3) for p in pivot_levels],
            columns=['Date', 'PP', 'R1', 'R2', 'R3', 'S1', 'S2', 'S3'],
        )
        if pivot_df.empty:
            return pivot_df.reindex(columns=['PP', 'R1', 'R2', 'R3', 'S1', 'S2', 'S3'])
        pivot_df.set_index('Date', inplace=True)
        return pivot_df

    def observations(self) -> list[PivotBandObservation]:
        analysis_df = self._build_pivot_dataframe()
        required_columns = {'PP', 'R1', 'R2', 'R3', 'S1', 'S2', 'S3', self.price_column}
        missing_columns = required_columns.difference(analysis_df.columns)
        if missing_columns:
            raise ValueError(f'Missing required columns: {sorted(missing_columns)}')

        valid = analysis_df.dropna(
            subset=['PP', 'R1', 'R2', 'R3', 'S1', 'S2', 'S3', self.price_column]
        ).copy()
        if valid.empty:
            raise ValueError('No rows available after dropping missing pivot or price values.')

        valid['pivot_band'] = valid.apply(
            lambda row: self.classify_price_into_pivot_band(row[self.price_column], row),
            axis=1,
        )

        return [
            PivotBandObservation(
                date=index.to_pydatetime() if hasattr(index, 'to_pydatetime') else index,
                price=float(row[self.price_column]),
                band=row['pivot_band'],
            )
            for index, row in valid.iterrows()
        ]

    def probability_rows(self) -> list[PivotBandProbability]:
        observations = self.observations()
        counts = pd.Series([item.band for item in observations]).value_counts().reindex(BAND_ORDER, fill_value=0)
        probabilities = counts / counts.sum()

        return [
            PivotBandProbability(
                band=band,
                count=int(counts.loc[band]),
                probability=float(probabilities.loc[band]),
                percentage=round(float(probabilities.loc[band]) * 100, 2),
            )
            for band in BAND_ORDER
        ]

    def summary(self) -> pd.DataFrame:
        return pd.DataFrame(asdict(row) for row in self.probability_rows())


def compute_pivot_band_probabilities(
    price_data: pd.DataFrame,
    *,
    price_column: str = 'Close',
) -> pd.DataFrame:
    analyzer = PivotBandProbabilityAnalyzer(price_data, price_column=price_column)
    return analyzer.summary()