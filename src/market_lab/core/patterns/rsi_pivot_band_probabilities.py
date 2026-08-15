from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime

import pandas as pd

from market_lab.core.patterns.pivot_band_probabilities import PivotBandProbabilityAnalyzer
from market_lab.core.patterns.rsi import RSIAnalyzer


RSI_BUCKET_ORDER = [
    'RSI >= 80',
    '50 < RSI < 80',
    '20 <= RSI <= 50',
    'RSI < 20',
]

PIVOT_LEVEL_ORDER = ['S3', 'S2', 'S1', 'PP', 'R1', 'R2', 'R3']


@dataclass(frozen=True)
class RSIPivotLevelTouchObservation:
    signal_date: datetime
    next_session_date: datetime
    rsi: float
    rsi_bucket: str
    pivot_level: str


@dataclass(frozen=True)
class RSIPivotLevelTouchProbability:
    rsi_bucket: str
    pivot_level: str
    outcome_count: int
    sample_count: int
    probability: float
    percentage: float


class RSIPivotBandProbabilityAnalyzer:
    def __init__(self, price_data: pd.DataFrame, *, rsi_interval: int = 14, price_column: str = 'Close'):
        self.price_data = price_data
        self.rsi_interval = rsi_interval
        self.price_column = price_column

    @staticmethod
    def classify_rsi_bucket(rsi_value: float) -> str:
        if rsi_value >= 80:
            return 'RSI >= 80'
        if rsi_value > 50:
            return '50 < RSI < 80'
        if rsi_value >= 20:
            return '20 <= RSI <= 50'
        return 'RSI < 20'

    def _analysis_dataframe(self) -> pd.DataFrame:
        pivot_analyzer = PivotBandProbabilityAnalyzer(self.price_data, price_column=self.price_column)
        analysis_df = pivot_analyzer._build_pivot_dataframe().copy()
        if not isinstance(analysis_df.index, pd.DatetimeIndex):
            analysis_df.index = pd.to_datetime(analysis_df.index)
        return analysis_df.sort_index()

    def observations(self) -> list[RSIPivotLevelTouchObservation]:
        analysis_df = self._analysis_dataframe()
        rsi_analyzer = RSIAnalyzer(self.price_data, interval=self.rsi_interval, price_column=self.price_column)

        required_columns = {'High', 'Low', 'PP', 'R1', 'R2', 'R3', 'S1', 'S2', 'S3'}
        missing_columns = required_columns.difference(analysis_df.columns)
        if missing_columns:
            raise ValueError(f'Missing required columns: {sorted(missing_columns)}')

        observations: list[RSIPivotLevelTouchObservation] = []
        for index in range(1, len(analysis_df)):
            next_session = analysis_df.iloc[index]
            if next_session[PIVOT_LEVEL_ORDER].isna().any():
                continue

            signal_date = analysis_df.index[index - 1]
            next_session_date = analysis_df.index[index]
            try:
                rsi_result = rsi_analyzer.compute(signal_date)
            except ValueError as exc:
                if 'Insufficient data' in str(exc):
                    continue
                raise
            next_session_high = float(next_session['High'])
            next_session_low = float(next_session['Low'])
            next_session_close = float(next_session['Close'])
            rsi_bucket = self.classify_rsi_bucket(rsi_result.rsi)

            chosen_level = self._select_furthest_touched_pivot_level(
                next_session,
                next_session_low=next_session_low,
                next_session_high=next_session_high,
                next_session_close=next_session_close,
            )
            if chosen_level is None:
                continue

            observations.append(
                RSIPivotLevelTouchObservation(
                    signal_date=signal_date.to_pydatetime() if hasattr(signal_date, 'to_pydatetime') else signal_date,
                    next_session_date=next_session_date.to_pydatetime() if hasattr(next_session_date, 'to_pydatetime') else next_session_date,
                    rsi=float(rsi_result.rsi),
                    rsi_bucket=rsi_bucket,
                    pivot_level=chosen_level,
                )
            )

        return observations

    @staticmethod
    def _pivot_distance_from_pp(pivot_level: str) -> int:
        if pivot_level == 'PP':
            return 0
        return int(pivot_level[1])

    def _select_furthest_touched_pivot_level(
        self,
        row: pd.Series,
        *,
        next_session_low: float,
        next_session_high: float,
        next_session_close: float,
    ) -> str | None:
        touched_levels = [
            pivot_level
            for pivot_level in PIVOT_LEVEL_ORDER
            if next_session_low <= float(row[pivot_level]) <= next_session_high
        ]
        if not touched_levels:
            return None

        max_distance = max(self._pivot_distance_from_pp(level) for level in touched_levels)
        furthest_levels = [level for level in touched_levels if self._pivot_distance_from_pp(level) == max_distance]
        if len(furthest_levels) == 1:
            return furthest_levels[0]

        pivot_point = float(row['PP'])
        if next_session_close >= pivot_point:
            resistance_side = [level for level in furthest_levels if level.startswith('R') or level == 'PP']
            if resistance_side:
                return sorted(resistance_side, key=self._pivot_distance_from_pp, reverse=True)[0]

        if next_session_close < pivot_point:
            support_side = [level for level in furthest_levels if level.startswith('S') or level == 'PP']
            if support_side:
                return sorted(support_side, key=self._pivot_distance_from_pp, reverse=True)[0]

        return sorted(furthest_levels, key=lambda level: (self._pivot_distance_from_pp(level), level), reverse=True)[0]

    def summary(self) -> pd.DataFrame:
        observations = self.observations()
        if not observations:
            raise ValueError('No RSI-to-next-session pivot-level touch observations available.')

        observation_df = pd.DataFrame(asdict(item) for item in observations)
        rows: list[RSIPivotLevelTouchProbability] = []
        for rsi_bucket in RSI_BUCKET_ORDER:
            bucket_slice = observation_df[observation_df['rsi_bucket'] == rsi_bucket]
            sample_count = len(bucket_slice)
            for pivot_level in PIVOT_LEVEL_ORDER:
                outcome_count = int((bucket_slice['pivot_level'] == pivot_level).sum()) if sample_count > 0 else 0
                probability = 0.0 if sample_count == 0 else outcome_count / sample_count
                rows.append(
                    RSIPivotLevelTouchProbability(
                        rsi_bucket=rsi_bucket,
                        pivot_level=pivot_level,
                        outcome_count=outcome_count,
                        sample_count=sample_count,
                        probability=probability,
                        percentage=round(probability * 100, 2),
                    )
                )

        return pd.DataFrame(asdict(row) for row in rows)


def compute_rsi_conditioned_next_session_pivot_band_probabilities(
    price_data: pd.DataFrame,
    *,
    rsi_interval: int = 14,
    price_column: str = 'Close',
) -> pd.DataFrame:
    analyzer = RSIPivotBandProbabilityAnalyzer(
        price_data,
        rsi_interval=rsi_interval,
        price_column=price_column,
    )
    return analyzer.summary()