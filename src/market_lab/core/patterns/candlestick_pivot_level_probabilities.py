from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Sequence

import pandas as pd

from market_lab.core.patterns.candlestick_patterns import CandlestickPatternDetector, PatternResult
from market_lab.core.patterns.pivot_band_probabilities import PivotBandProbabilityAnalyzer


PIVOT_LEVEL_ORDER = ['S3', 'S2', 'S1', 'PP', 'R1', 'R2', 'R3']


@dataclass(frozen=True)
class CandlestickPivotLevelObservation:
    signal_date: datetime
    next_session_date: datetime
    matched_patterns: tuple[str, ...]
    pivot_level: str


@dataclass(frozen=True)
class CandlestickPivotLevelProbability:
    pivot_level: str
    outcome_count: int
    sample_count: int
    probability: float
    percentage: float


@dataclass(frozen=True)
class CandlestickPatternEffectiveness:
    pattern_name: str
    signal_type: str
    sample_count: int
    effect_score: float
    directional_win_rate: float
    avg_next_session_return_pct: float
    avg_abs_next_session_return_pct: float
    avg_signal_aligned_return_pct: float
    avg_pivot_distance: float
    most_common_pivot_level: str


class CandlestickPivotLevelProbabilityAnalyzer:
    def __init__(
        self,
        price_data: pd.DataFrame,
        *,
        pattern_names: Sequence[str],
        lookback_days: int = 3,
        price_column: str = 'Close',
    ):
        if not pattern_names:
            raise ValueError('pattern_names must contain at least one candlestick pattern name')
        if lookback_days <= 0:
            raise ValueError('lookback_days must be a positive integer')

        self.price_data = price_data
        self.pattern_names = tuple(pattern_names)
        self.lookback_days = lookback_days
        self.price_column = price_column
        self._pattern_name_set = {name.casefold() for name in self.pattern_names}

    def _analysis_dataframe(self) -> pd.DataFrame:
        pivot_analyzer = PivotBandProbabilityAnalyzer(self.price_data, price_column=self.price_column)
        analysis_df = pivot_analyzer._build_pivot_dataframe().copy()
        if not isinstance(analysis_df.index, pd.DatetimeIndex):
            analysis_df.index = pd.to_datetime(analysis_df.index)
        return analysis_df.sort_index()

    def _detected_patterns_by_date(self) -> dict[pd.Timestamp, list[PatternResult]]:
        detector = CandlestickPatternDetector(self.price_data)
        detected_patterns = detector.detect_all_patterns()

        patterns_by_date: dict[pd.Timestamp, list[PatternResult]] = {}
        for pattern in detected_patterns:
            if pattern.pattern_name.casefold() not in self._pattern_name_set:
                continue
            pattern_date = pd.Timestamp(pattern.date).normalize()
            patterns_by_date.setdefault(pattern_date, []).append(pattern)
        return patterns_by_date

    def observations(self) -> list[CandlestickPivotLevelObservation]:
        observation_df = self._observation_dataframe()
        return [
            CandlestickPivotLevelObservation(
                signal_date=row.signal_date,
                next_session_date=row.next_session_date,
                matched_patterns=row.matched_patterns,
                pivot_level=row.pivot_level,
            )
            for row in observation_df.itertuples(index=False)
        ]

    def _observation_dataframe(self) -> pd.DataFrame:
        analysis_df = self._analysis_dataframe()
        patterns_by_date = self._detected_patterns_by_date()

        required_columns = {'High', 'Low', 'Close', 'PP', 'R1', 'R2', 'R3', 'S1', 'S2', 'S3'}
        missing_columns = required_columns.difference(analysis_df.columns)
        if missing_columns:
            raise ValueError(f'Missing required columns: {sorted(missing_columns)}')

        observation_rows: list[dict[str, object]] = []
        for index in range(1, len(analysis_df)):
            next_session = analysis_df.iloc[index]
            if next_session[PIVOT_LEVEL_ORDER].isna().any():
                continue

            signal_window_index = analysis_df.index[max(0, index - self.lookback_days):index]
            matched_patterns = self._matched_pattern_names(signal_window_index, patterns_by_date)
            if not matched_patterns:
                continue

            signal_session_date = analysis_df.index[index - 1]
            signal_session = analysis_df.iloc[index - 1]
            next_session_date = analysis_df.index[index]
            chosen_level = self._select_furthest_touched_pivot_level(
                next_session,
                next_session_low=float(next_session['Low']),
                next_session_high=float(next_session['High']),
                next_session_close=float(next_session['Close']),
            )
            if chosen_level is None:
                continue

            signal_close = float(signal_session['Close'])
            next_session_close = float(next_session['Close'])
            next_session_return_pct = ((next_session_close / signal_close) - 1.0) * 100.0

            observation_rows.append(
                {
                    'signal_date': signal_session_date.to_pydatetime() if hasattr(signal_session_date, 'to_pydatetime') else signal_session_date,
                    'next_session_date': next_session_date.to_pydatetime() if hasattr(next_session_date, 'to_pydatetime') else next_session_date,
                    'matched_patterns': matched_patterns,
                    'pivot_level': chosen_level,
                    'signal_close': signal_close,
                    'next_session_close': next_session_close,
                    'next_session_return_pct': next_session_return_pct,
                    'next_session_abs_return_pct': abs(next_session_return_pct),
                }
            )

        return pd.DataFrame(observation_rows)

    def _matched_pattern_names(
        self,
        signal_window_index: pd.DatetimeIndex,
        patterns_by_date: dict[pd.Timestamp, list[PatternResult]],
    ) -> tuple[str, ...]:
        matched_names: list[str] = []
        for session_date in signal_window_index:
            normalized_date = pd.Timestamp(session_date).normalize()
            for pattern in patterns_by_date.get(normalized_date, []):
                if pattern.pattern_name not in matched_names:
                    matched_names.append(pattern.pattern_name)
        return tuple(matched_names)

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
        observation_df = self._observation_dataframe()
        if observation_df.empty:
            raise ValueError('No next-session pivot-level observations matched the requested candlestick patterns.')

        sample_count = len(observation_df)

        rows: list[CandlestickPivotLevelProbability] = []
        for pivot_level in PIVOT_LEVEL_ORDER:
            outcome_count = int((observation_df['pivot_level'] == pivot_level).sum())
            probability = outcome_count / sample_count
            rows.append(
                CandlestickPivotLevelProbability(
                    pivot_level=pivot_level,
                    outcome_count=outcome_count,
                    sample_count=sample_count,
                    probability=probability,
                    percentage=round(probability * 100, 2),
                )
            )

        return pd.DataFrame(asdict(row) for row in rows)

    def pattern_effectiveness_summary(self) -> pd.DataFrame:
        rows: list[CandlestickPatternEffectiveness] = []

        for pattern_name in self.pattern_names:
            single_pattern_analyzer = CandlestickPivotLevelProbabilityAnalyzer(
                self.price_data,
                pattern_names=[pattern_name],
                lookback_days=self.lookback_days,
                price_column=self.price_column,
            )
            observation_df = single_pattern_analyzer._observation_dataframe()
            if observation_df.empty:
                continue

            signal_type = single_pattern_analyzer._signal_type_for_pattern(pattern_name)
            signal_aligned_returns = observation_df['next_session_return_pct'].map(
                lambda value: single_pattern_analyzer._signal_aligned_return_pct(signal_type, float(value))
            )
            directional_win_rate = float((signal_aligned_returns > 0).mean())
            avg_signal_aligned_return_pct = float(signal_aligned_returns.mean())
            effect_score = self._compute_effect_score(
                avg_signal_aligned_return_pct=avg_signal_aligned_return_pct,
                directional_win_rate=directional_win_rate,
            )
            most_common_pivot_level = str(observation_df['pivot_level'].mode().iloc[0])
            avg_pivot_distance = float(
                observation_df['pivot_level'].map(self._pivot_distance_from_pp).mean()
            )

            rows.append(
                CandlestickPatternEffectiveness(
                    pattern_name=pattern_name,
                    signal_type=signal_type,
                    sample_count=int(len(observation_df)),
                    effect_score=round(effect_score, 2),
                    directional_win_rate=round(directional_win_rate, 4),
                    avg_next_session_return_pct=round(float(observation_df['next_session_return_pct'].mean()), 4),
                    avg_abs_next_session_return_pct=round(float(observation_df['next_session_abs_return_pct'].mean()), 4),
                    avg_signal_aligned_return_pct=round(avg_signal_aligned_return_pct, 4),
                    avg_pivot_distance=round(avg_pivot_distance, 4),
                    most_common_pivot_level=most_common_pivot_level,
                )
            )

        if not rows:
            raise ValueError('No single-pattern observations were available for the requested candlestick patterns.')

        summary_df = pd.DataFrame(asdict(row) for row in rows)
        return summary_df.sort_values(
            by=['effect_score', 'avg_signal_aligned_return_pct', 'directional_win_rate', 'avg_abs_next_session_return_pct', 'sample_count'],
            ascending=[False, False, False, False, False],
        ).reset_index(drop=True)

    @staticmethod
    def _compute_effect_score(*, avg_signal_aligned_return_pct: float, directional_win_rate: float) -> float:
        # Map aligned return and consistency into a bounded score in [-100, 100].
        return float(
            max(
                -100.0,
                min(
                    100.0,
                    (60.0 * math.tanh(avg_signal_aligned_return_pct / 2.0))
                    + (40.0 * ((directional_win_rate - 0.5) / 0.5)),
                ),
            )
        )

    def _signal_type_for_pattern(self, pattern_name: str) -> str:
        detector = CandlestickPatternDetector(self.price_data)
        for pattern in detector.detect_all_patterns():
            if pattern.pattern_name == pattern_name:
                return pattern.signal_type
        raise ValueError(f'Pattern not found in detected results: {pattern_name}')

    @staticmethod
    def _signal_aligned_return_pct(signal_type: str, next_session_return_pct: float) -> float:
        normalized_signal_type = signal_type.casefold()
        if normalized_signal_type == 'bullish':
            return next_session_return_pct
        if normalized_signal_type == 'bearish':
            return -next_session_return_pct
        return abs(next_session_return_pct)


def compute_candlestick_conditioned_pivot_level_probabilities(
    price_data: pd.DataFrame,
    *,
    pattern_names: Sequence[str],
    lookback_days: int = 3,
    price_column: str = 'Close',
) -> pd.DataFrame:
    analyzer = CandlestickPivotLevelProbabilityAnalyzer(
        price_data,
        pattern_names=pattern_names,
        lookback_days=lookback_days,
        price_column=price_column,
    )
    return analyzer.summary()


def rank_candlestick_patterns_by_effectiveness(
    price_data: pd.DataFrame,
    *,
    pattern_names: Sequence[str],
    lookback_days: int = 1,
    price_column: str = 'Close',
) -> pd.DataFrame:
    analyzer = CandlestickPivotLevelProbabilityAnalyzer(
        price_data,
        pattern_names=pattern_names,
        lookback_days=lookback_days,
        price_column=price_column,
    )
    return analyzer.pattern_effectiveness_summary()