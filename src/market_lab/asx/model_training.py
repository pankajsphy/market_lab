#type: ignore
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

import numpy as np
import pandas as pd
import yfinance as yf
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import LeaveOneOut, TimeSeriesSplit
from sklearn.preprocessing import StandardScaler

from market_lab.asx.significant_changes import StockAnalyzer

try:
    from market_lab.data.news_client import MoomooConnector
except ImportError:
    MoomooConnector = None  # type: ignore


TickerTask = TypeVar("TickerTask")
TickerTaskResult = TypeVar("TickerTaskResult")


@dataclass
class TrainingConfig:
    """Configuration for feature engineering and model training."""

    train_ratio: float = 0.7
    random_state: int = 42
    baseline_estimators: int = 100
    enhanced_estimators: int = 300
    all_feature_estimators: int = 400
    baseline_max_depth: int = 5
    enhanced_max_depth: int = 6
    all_feature_max_depth: int = 6
    cv_splits: int = 4
    threshold_min: float = 0.2
    threshold_max: float = 0.8
    threshold_step: float = 0.01
    default_ticker_mode: str = "agnostic"
    cv_strategy: str = "timeseries"  # options: timeseries, loo
    output_subdir: str = "outputs"
    use_cache: bool = True
    parallel_ticker_jobs: bool = True
    max_workers: Optional[int] = None


@dataclass
class ModelMetrics:
    """Classification metrics for a model run at a single threshold."""

    accuracy: float
    balanced_accuracy: float
    precision: float
    recall: float
    f1: float


@dataclass
class ModelOutcome:
    """Complete output for one trained model."""

    model_name: str
    feature_columns: List[str]
    train_rows: int
    test_rows: int
    default_threshold: float
    default_metrics: ModelMetrics
    tuned_threshold: Optional[float] = None
    tuned_metrics: Optional[ModelMetrics] = None
    cv_balanced_accuracy_scores: List[float] = field(default_factory=list)
    feature_importance: pd.DataFrame = field(default_factory=pd.DataFrame)


@dataclass
class FeatureFrames:
    """Event-level and merged feature frames."""

    rally_news: pd.DataFrame
    drop_news: pd.DataFrame
    rally_features: pd.DataFrame
    drop_features: pd.DataFrame
    combined_features: pd.DataFrame


@dataclass
class FullTrainingResult:
    """Full training pipeline output."""

    feature_frames: FeatureFrames
    baseline_outcome: ModelOutcome
    enhanced_outcome: ModelOutcome
    all_feature_outcome: ModelOutcome


@dataclass
class DualModeTrainingResult:
    """Comparison output for ticker-agnostic vs ticker-dependent training."""

    agnostic: FullTrainingResult
    dependent: FullTrainingResult
    data_summary: pd.DataFrame


@dataclass
class PipelineArtifacts:
    """Paths and in-memory frames produced by staged pipeline steps."""

    output_dir: Path
    rally_news: pd.DataFrame = field(default_factory=pd.DataFrame)
    drop_news: pd.DataFrame = field(default_factory=pd.DataFrame)
    data_summary: pd.DataFrame = field(default_factory=pd.DataFrame)
    feature_frames: Optional[FeatureFrames] = None
    enhanced_features: pd.DataFrame = field(default_factory=pd.DataFrame)
    all_features: pd.DataFrame = field(default_factory=pd.DataFrame)


@dataclass
class NextDayDirectionResult:
    """Single-ticker next-day direction training output."""

    ticker: str
    threshold: float
    event_dataset: pd.DataFrame
    model_outcome: ModelOutcome
    test_predictions: pd.DataFrame


class StockModelTrainer:
    """Train rally/drop classifiers from sentiment, technical, and calendar features."""

    def __init__(self, analyzer: StockAnalyzer, config: Optional[TrainingConfig] = None):
        self.analyzer = analyzer
        self.config = config or TrainingConfig()
        self.output_dir = Path(__file__).resolve().parent / self.config.output_subdir
        self.output_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _safe_to_parquet(df: pd.DataFrame, path: Path) -> None:
        if df is None or df.empty:
            df.to_csv(path.with_suffix(".csv"), index=False)
            return
        try:
            df.to_parquet(path)
        except Exception:
            df.to_csv(path.with_suffix(".csv"), index=False)

    @staticmethod
    def _safe_read_table(path_no_ext: Path) -> pd.DataFrame:
        parquet_path = path_no_ext.with_suffix(".parquet")
        csv_path = path_no_ext.with_suffix(".csv")
        if parquet_path.exists():
            try:
                return pd.read_parquet(parquet_path)
            except Exception:
                pass
        if csv_path.exists():
            return pd.read_csv(csv_path)
        return pd.DataFrame()

    @staticmethod
    def _safe_balanced_accuracy(y_true: pd.Series, y_pred: np.ndarray) -> float:
        # balanced_accuracy is unstable when a fold has a single class.
        if len(pd.Series(y_true).unique()) < 2:
            return float(accuracy_score(y_true, y_pred))
        return float(balanced_accuracy_score(y_true, y_pred))

    def _resolve_max_workers(self, item_count: int) -> int:
        if not self.config.parallel_ticker_jobs or item_count < 2:
            return 1
        if self.config.max_workers is not None:
            return max(1, min(self.config.max_workers, item_count))
        cpu_count = os.cpu_count() or 4
        return max(1, min(item_count, max(4, cpu_count * 2), 12))

    def _map_ticker_jobs(
        self,
        items: Sequence[TickerTask],
        func: Callable[[TickerTask], TickerTaskResult],
    ) -> List[TickerTaskResult]:
        max_workers = self._resolve_max_workers(len(items))
        if max_workers == 1:
            return [func(item) for item in items]
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            return list(executor.map(func, items))

    def add_sentiment_scores(self, news_df: pd.DataFrame) -> pd.DataFrame:
        """Attach VADER/TextBlob sentiment columns to a news DataFrame."""
        if news_df is None or news_df.empty:
            return pd.DataFrame() if news_df is None else news_df

        try:
            from textblob import TextBlob  # type: ignore[import-not-found]
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore[import-not-found]
        except ImportError:
            return news_df

        analyzer_sent = SentimentIntensityAnalyzer()
        sentiment_rows: List[Dict[str, float | str]] = []

        for _, row in news_df.iterrows():
            title = row.get("title", "")
            description = row.get("description", "")
            text = f"{title} {description}"

            vader_score = analyzer_sent.polarity_scores(text)["compound"]
            textblob_score = float(TextBlob(text).sentiment.polarity)
            combined_score = (vader_score + textblob_score) / 2

            if combined_score > 0.05:
                label = "positive"
            elif combined_score < -0.05:
                label = "negative"
            else:
                label = "neutral"

            sentiment_rows.append(
                {
                    "vader_compound": vader_score,
                    "textblob_polarity": textblob_score,
                    "combined_score": combined_score,
                    "sentiment_label": label,
                }
            )

        scores_df = pd.DataFrame(sentiment_rows)
        base_df = news_df.reset_index(drop=True).copy()
        sentiment_cols = ["vader_compound", "textblob_polarity", "combined_score", "sentiment_label"]
        # Avoid duplicate column names when the incoming frame is already scored.
        base_df = base_df.drop(columns=[c for c in sentiment_cols if c in base_df.columns], errors="ignore")
        return pd.concat([base_df, scores_df], axis=1)

    def create_event_features(self, news_df: pd.DataFrame, event_type: str, ticker: Optional[str] = None) -> pd.DataFrame:
        """Create event-level sentiment features by Event_Date."""
        if news_df is None or news_df.empty:
            return pd.DataFrame()

        feature_rows: List[Dict[str, float | str | pd.Timestamp]] = []
        for event_date, event_news in news_df.groupby("Event_Date"):
            ticker_value = ticker
            if ticker_value is None:
                ticker_series = event_news["Ticker"] if "Ticker" in event_news.columns else pd.Series(["UNKNOWN"])
                ticker_value = str(ticker_series.iloc[0])
            avg_sentiment = event_news["combined_score"].mean() if "combined_score" in event_news.columns else 0.0
            pos_articles = (
                (event_news["sentiment_label"] == "positive").sum() if "sentiment_label" in event_news.columns else 0
            )
            neg_articles = (
                (event_news["sentiment_label"] == "negative").sum() if "sentiment_label" in event_news.columns else 0
            )
            article_count = len(event_news)
            sentiment_polarity = pos_articles / article_count if article_count else 0.0
            vader_avg = event_news["vader_compound"].mean() if "vader_compound" in event_news.columns else 0.0

            feature_rows.append(
                {
                    "event_date": pd.Timestamp(event_date),
                    "Ticker": ticker_value,
                    "event_type": event_type,
                    "article_count": float(article_count),
                    "avg_sentiment": float(avg_sentiment),
                    "positive_articles": float(pos_articles),
                    "negative_articles": float(neg_articles),
                    "sentiment_polarity": float(sentiment_polarity),
                    "vader_avg": float(vader_avg),
                }
            )

        return pd.DataFrame(feature_rows)

    def build_feature_frames(self, rally_news: pd.DataFrame, drop_news: pd.DataFrame) -> FeatureFrames:
        """Score news and construct event-level training frames."""
        rally_scored = self.add_sentiment_scores(rally_news)
        drop_scored = self.add_sentiment_scores(drop_news)

        rally_features = self.create_event_features(rally_scored, "rally")
        drop_features = self.create_event_features(drop_scored, "drop")

        combined = pd.concat([rally_features, drop_features], ignore_index=True)
        combined = combined.sort_values("event_date").reset_index(drop=True)
        combined["label"] = (combined["event_type"] == "rally").astype(int)

        return FeatureFrames(
            rally_news=rally_scored,
            drop_news=drop_scored,
            rally_features=rally_features,
            drop_features=drop_features,
            combined_features=combined,
        )

    def collect_significant_day_news(
        self,
        threshold: float = 3.0,
        window_days: int = 1,
        max_articles: int = 5,
    ) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        """Collect related news for 1-day gains/losses greater than the threshold."""
        gains, losses = self.analyzer.find_significant_changes(threshold=threshold, save_csv=False)

        gain_news = pd.DataFrame()
        loss_news = pd.DataFrame()

        if gains is not None and not gains.empty:
            gain_news = self.analyzer.find_related_news(
                event_dates=list(gains.index),
                window_days=window_days,
                max_articles=max_articles,
                event_type="gain",
            )
        if losses is not None and not losses.empty:
            loss_news = self.analyzer.find_related_news(
                event_dates=list(losses.index),
                window_days=window_days,
                max_articles=max_articles,
                event_type="loss",
            )

        if not gain_news.empty:
            gain_news = gain_news.copy()
            gain_news["Ticker"] = self.analyzer.ticker
        if not loss_news.empty:
            loss_news = loss_news.copy()
            loss_news["Ticker"] = self.analyzer.ticker

        summary = pd.DataFrame(
            [
                {
                    "Ticker": self.analyzer.ticker,
                    "gain_days": float(len(gains)),
                    "loss_days": float(len(losses)),
                    "gain_articles": float(len(gain_news)),
                    "loss_articles": float(len(loss_news)),
                }
            ]
        )
        return gain_news, loss_news, summary

    def build_next_day_event_dataset(
        self,
        gain_news: pd.DataFrame,
        loss_news: pd.DataFrame,
    ) -> pd.DataFrame:
        """Create event rows labeled by next-trading-day direction for a single ticker."""
        gain_scored = self.add_sentiment_scores(gain_news)
        loss_scored = self.add_sentiment_scores(loss_news)

        gain_features = self.create_event_features(gain_scored, "gain", ticker=self.analyzer.ticker)
        loss_features = self.create_event_features(loss_scored, "loss", ticker=self.analyzer.ticker)
        combined = pd.concat([gain_features, loss_features], ignore_index=True)
        if combined.empty:
            return combined

        combined["event_date"] = pd.to_datetime(combined["event_date"]).dt.tz_localize(None).dt.normalize()

        hist = self.analyzer.load_price_history().copy()
        hist.index = pd.to_datetime(hist.index).tz_localize(None).normalize()
        hist = hist.sort_index()
        hist["event_day_pct_change"] = hist["Close"].pct_change() * 100
        hist["next_day_return"] = hist["Close"].shift(-1).div(hist["Close"]).sub(1.0) * 100
        hist["next_day_up"] = (hist["next_day_return"] > 0).astype(float)
        hist["volume_ratio_20"] = hist["Volume"].div(hist["Volume"].rolling(20).mean())

        event_market = hist[["event_day_pct_change", "next_day_return", "next_day_up", "volume_ratio_20"]].reset_index()
        index_name = hist.index.name or "index"
        event_market = event_market.rename(columns={index_name: "event_date"})

        dataset = combined.merge(event_market, on="event_date", how="left")
        dataset = dataset.dropna(subset=["next_day_return", "event_day_pct_change"]).sort_values("event_date").reset_index(drop=True)
        dataset["label"] = dataset["next_day_up"].astype(int)
        dataset["event_abs_move"] = dataset["event_day_pct_change"].abs()
        dataset["event_direction"] = np.sign(dataset["event_day_pct_change"]).astype(int)
        return dataset

    def train_next_day_direction_model(self, event_dataset: pd.DataFrame) -> NextDayDirectionResult:
        """Train a next-day direction model for single-ticker significant-day events."""
        feature_cols = [
            "article_count",
            "avg_sentiment",
            "sentiment_polarity",
            "vader_avg",
            "event_day_pct_change",
            "event_abs_move",
            "event_direction",
            "volume_ratio_20",
        ]
        df = event_dataset.dropna(subset=feature_cols + ["label"]).sort_values("event_date").reset_index(drop=True)
        if len(df) < 4:
            raise ValueError("Not enough labeled significant-day events to train a next-day model.")

        train_df, test_df = self._chronological_split(df)
        if train_df.empty or test_df.empty:
            raise ValueError("Train/test split produced an empty slice for the next-day model.")

        X_train, X_test, used_feature_cols = self._build_model_matrices(train_df, test_df, feature_cols, ticker_mode="agnostic")
        y_train = train_df["label"].astype(int)
        y_test = test_df["label"].astype(int)

        model, _, test_prob = self._fit_rf(
            X_train,
            y_train,
            X_test,
            n_estimators=self.config.baseline_estimators,
            max_depth=self.config.baseline_max_depth,
            random_state=self.config.random_state,
        )

        default_metrics = self._evaluate(y_test, test_prob, threshold=0.5)
        importance = pd.DataFrame(
            {"feature": used_feature_cols, "importance": model.feature_importances_}
        ).sort_values("importance", ascending=False)

        predictions = test_df[["event_date", "event_type", "event_day_pct_change", "next_day_return", "label"]].copy()
        predictions["prob_next_day_up"] = test_prob
        predictions["prob_next_day_down"] = 1.0 - predictions["prob_next_day_up"]
        predictions["predicted_next_day_up"] = (predictions["prob_next_day_up"] >= 0.5).astype(int)

        outcome = ModelOutcome(
            model_name="single_ticker_next_day_direction",
            feature_columns=used_feature_cols,
            train_rows=len(train_df),
            test_rows=len(test_df),
            default_threshold=0.5,
            default_metrics=default_metrics,
            feature_importance=importance,
        )
        return NextDayDirectionResult(
            ticker=self.analyzer.ticker,
            threshold=0.0,
            event_dataset=df,
            model_outcome=outcome,
            test_predictions=predictions,
        )

    def run_single_ticker_next_day_pipeline(
        self,
        threshold: float = 3.0,
        window_days: int = 1,
        max_articles: int = 5,
    ) -> NextDayDirectionResult:
        """Build a one-ticker significant-day dataset and predict next-day rise/drop."""
        gain_news, loss_news, summary = self.collect_significant_day_news(
            threshold=threshold,
            window_days=window_days,
            max_articles=max_articles,
        )
        dataset = self.build_next_day_event_dataset(gain_news, loss_news)
        result = self.train_next_day_direction_model(dataset)
        result.threshold = threshold

        self._safe_to_parquet(summary, self.output_dir / f"{self.analyzer.ticker.replace('.', '_')}_next_day_summary.parquet")
        self._safe_to_parquet(dataset, self.output_dir / f"{self.analyzer.ticker.replace('.', '_')}_next_day_dataset.parquet")
        self._safe_to_parquet(result.test_predictions, self.output_dir / f"{self.analyzer.ticker.replace('.', '_')}_next_day_predictions.parquet")
        return result

    def _chronological_split(self, df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
        split_idx = int(len(df) * self.config.train_ratio)
        train_df = df.iloc[:split_idx].copy()
        test_df = df.iloc[split_idx:].copy()
        return train_df, test_df

    @staticmethod
    def _build_model_matrices(
        train_df: pd.DataFrame,
        test_df: pd.DataFrame,
        base_feature_cols: List[str],
        ticker_mode: str,
    ) -> Tuple[pd.DataFrame, pd.DataFrame, List[str]]:
        """Create model matrices and optionally add ticker one-hot features."""
        X_train = train_df[base_feature_cols].copy()
        X_test = test_df[base_feature_cols].copy()

        if ticker_mode == "dependent" and "Ticker" in train_df.columns:
            ticker_train = pd.get_dummies(train_df["Ticker"].astype(str), prefix="ticker", drop_first=True)
            ticker_test = pd.get_dummies(test_df["Ticker"].astype(str), prefix="ticker", drop_first=True)
            ticker_train, ticker_test = ticker_train.align(ticker_test, join="outer", axis=1, fill_value=0)
            X_train = pd.concat([X_train, ticker_train], axis=1)
            X_test = pd.concat([X_test, ticker_test], axis=1)

        return X_train, X_test, list(X_train.columns)

    @staticmethod
    def _evaluate(y_true: pd.Series, prob: np.ndarray, threshold: float) -> ModelMetrics:
        pred = (prob >= threshold).astype(int)
        return ModelMetrics(
            accuracy=float(accuracy_score(y_true, pred)),
            balanced_accuracy=float(balanced_accuracy_score(y_true, pred)),
            precision=float(precision_score(y_true, pred, zero_division=0)),
            recall=float(recall_score(y_true, pred, zero_division=0)),
            f1=float(f1_score(y_true, pred, zero_division=0)),
        )

    @staticmethod
    def _fit_rf(
        X_train: pd.DataFrame,
        y_train: pd.Series,
        X_test: pd.DataFrame,
        n_estimators: int,
        max_depth: int,
        random_state: int,
    ) -> Tuple[RandomForestClassifier, StandardScaler, np.ndarray]:
        scaler = StandardScaler()
        X_train_scaled = scaler.fit_transform(X_train)
        X_test_scaled = scaler.transform(X_test)

        model = RandomForestClassifier(
            n_estimators=n_estimators,
            max_depth=max_depth,
            random_state=random_state,
        )
        model.fit(X_train_scaled, y_train)
        test_prob = model.predict_proba(X_test_scaled)[:, 1]
        return model, scaler, test_prob

    def train_baseline_model(self, combined_features: pd.DataFrame, ticker_mode: str = "agnostic") -> ModelOutcome:
        """Train baseline model on sentiment-only event features."""
        feature_cols = ["article_count", "avg_sentiment", "sentiment_polarity", "vader_avg"]
        df = combined_features.dropna(subset=feature_cols + ["label"]).copy()

        train_df, test_df = self._chronological_split(df)
        X_train, X_test, used_feature_cols = self._build_model_matrices(train_df, test_df, feature_cols, ticker_mode)
        y_train = train_df["label"].astype(int)
        y_test = test_df["label"].astype(int)

        model, _, test_prob = self._fit_rf(
            X_train,
            y_train,
            X_test,
            n_estimators=self.config.baseline_estimators,
            max_depth=self.config.baseline_max_depth,
            random_state=self.config.random_state,
        )

        default_metrics = self._evaluate(y_test, test_prob, threshold=0.5)
        importance = pd.DataFrame(
            {"feature": used_feature_cols, "importance": model.feature_importances_}
        ).sort_values("importance", ascending=False)

        return ModelOutcome(
            model_name="baseline_sentiment",
            feature_columns=used_feature_cols,
            train_rows=len(train_df),
            test_rows=len(test_df),
            default_threshold=0.5,
            default_metrics=default_metrics,
            feature_importance=importance,
        )

    def _build_daily_features_for_ticker(self, ticker: str) -> pd.DataFrame:
        """Create daily scale-invariant technical and market features for a ticker."""
        stock_analyzer = StockAnalyzer(ticker, years=self.analyzer.years)
        hist = stock_analyzer.load_price_history()
        if hist is None or hist.empty:
            return pd.DataFrame()

        px = hist.copy().sort_index()
        px.index = pd.to_datetime(px.index).tz_localize(None)

        px["ret_1d"] = px["Close"].pct_change(1)
        px["ret_3d"] = px["Close"].pct_change(3)
        px["ret_5d"] = px["Close"].pct_change(5)
        px["ret_10d"] = px["Close"].pct_change(10)

        px["ma20"] = px["Close"].rolling(20).mean()
        px["ma50"] = px["Close"].rolling(50).mean()
        px["dist_ma20"] = (px["Close"] / px["ma20"]) - 1
        px["dist_ma50"] = (px["Close"] / px["ma50"]) - 1

        px["vol_20"] = px["ret_1d"].rolling(20).std()
        prev_close = px["Close"].shift(1)
        tr = pd.concat(
            [
                (px["High"] - px["Low"]).abs(),
                (px["High"] - prev_close).abs(),
                (px["Low"] - prev_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        px["atr_14"] = tr.rolling(14).mean() / px["Close"]
        px["vol_rel_20"] = px["Volume"] / px["Volume"].rolling(20).mean()

        delta = px["Close"].diff()
        gain = delta.clip(lower=0).rolling(14).mean()
        loss = (-delta.clip(upper=0)).rolling(14).mean()
        rs = gain / loss.replace(0, pd.NA)
        px["rsi_14"] = 100 - (100 / (1 + rs))

        start = (px.index.min() - pd.Timedelta(days=30)).date()
        end = (px.index.max() + pd.Timedelta(days=1)).date()
        bench = yf.Ticker("^AXJO").history(start=start, end=end)
        if bench is not None and not bench.empty:
            bench = bench.sort_index()
            bench.index = pd.to_datetime(bench.index).tz_localize(None)
            bench["mkt_ret_1d"] = bench["Close"].pct_change(1)
            bench["mkt_vol_20"] = bench["mkt_ret_1d"].rolling(20).std()
            mkt = bench[["mkt_ret_1d", "mkt_vol_20"]]
        else:
            mkt = pd.DataFrame(index=px.index, data={"mkt_ret_1d": 0.0, "mkt_vol_20": 0.0})

        feat_daily = px.join(mkt, how="left").sort_index()
        feat_daily["beta_proxy"] = (
            feat_daily["ret_1d"].rolling(60).cov(feat_daily["mkt_ret_1d"]) /
            feat_daily["mkt_ret_1d"].rolling(60).var()
        )
        feat_daily["Ticker"] = ticker
        feat_daily["trade_day"] = feat_daily.index
        return feat_daily

    def build_enhanced_feature_table(self, combined_features: pd.DataFrame) -> pd.DataFrame:
        """Attach technical and market-regime features to event rows (single or multi-stock)."""
        events = combined_features.copy()
        events["Ticker"] = events.get("Ticker", self.analyzer.ticker)
        events["event_day"] = pd.to_datetime(events["event_date"]).dt.tz_localize(None).dt.normalize()

        def _build_for_group(group: Tuple[str, pd.DataFrame]) -> pd.DataFrame:
            ticker, subset = group
            feat_daily = self._build_daily_features_for_ticker(str(ticker))
            if feat_daily.empty:
                return pd.DataFrame()
            left = subset.sort_values("event_day")
            right = feat_daily.reset_index(drop=True).sort_values("trade_day")
            merged = pd.merge_asof(
                left,
                right,
                left_on="event_day",
                right_on="trade_day",
                direction="backward",
            )
            merged["Ticker"] = str(ticker)
            return merged

        groups = list(events.groupby("Ticker", sort=False))
        enhanced_parts = [part for part in self._map_ticker_jobs(groups, _build_for_group) if not part.empty]

        if not enhanced_parts:
            return pd.DataFrame()
        return pd.concat(enhanced_parts, ignore_index=True).sort_values("event_day").reset_index(drop=True)

    def train_enhanced_model(self, enhanced: pd.DataFrame, ticker_mode: str = "agnostic") -> ModelOutcome:
        """Train model using sentiment + technical + market features."""
        feature_cols = [
            "article_count", "avg_sentiment", "sentiment_polarity", "vader_avg",
            "ret_1d", "ret_3d", "ret_5d", "ret_10d",
            "dist_ma20", "dist_ma50", "vol_20", "atr_14",
            "vol_rel_20", "rsi_14", "mkt_ret_1d", "mkt_vol_20", "beta_proxy",
        ]

        df = enhanced.dropna(subset=feature_cols + ["label"]).sort_values("event_day").reset_index(drop=True)
        train_df, test_df = self._chronological_split(df)

        X_train, X_test, used_feature_cols = self._build_model_matrices(train_df, test_df, feature_cols, ticker_mode)
        y_train = train_df["label"].astype(int)
        y_test = test_df["label"].astype(int)

        model, _, test_prob = self._fit_rf(
            X_train,
            y_train,
            X_test,
            n_estimators=self.config.enhanced_estimators,
            max_depth=self.config.enhanced_max_depth,
            random_state=self.config.random_state,
        )

        default_metrics = self._evaluate(y_test, test_prob, threshold=0.5)
        importance = pd.DataFrame(
            {"feature": used_feature_cols, "importance": model.feature_importances_}
        ).sort_values("importance", ascending=False)

        return ModelOutcome(
            model_name="enhanced_technical_market",
            feature_columns=used_feature_cols,
            train_rows=len(train_df),
            test_rows=len(test_df),
            default_threshold=0.5,
            default_metrics=default_metrics,
            feature_importance=importance,
        )

    def add_calendar_features(self, enhanced: pd.DataFrame) -> pd.DataFrame:
        """Add earnings/dividend proximity and seasonality features."""
        def _days_to_prev_next(d: pd.Timestamp, dates: pd.DatetimeIndex) -> Tuple[float, float]:
            if len(dates) == 0:
                return np.nan, np.nan
            prev_dates = dates[dates <= d]
            next_dates = dates[dates > d]
            prev_days = (d - prev_dates.max()).days if len(prev_dates) > 0 else np.nan
            next_days = (next_dates.min() - d).days if len(next_dates) > 0 else np.nan
            return float(prev_days) if pd.notna(prev_days) else np.nan, float(next_days) if pd.notna(next_days) else np.nan

        df = enhanced.copy()
        df["Ticker"] = df.get("Ticker", self.analyzer.ticker)
        df["event_day"] = pd.to_datetime(df["event_day"]).dt.tz_localize(None)

        def _build_calendar_group(group: Tuple[str, pd.DataFrame]) -> pd.DataFrame:
            ticker, subset = group
            raw_hist = yf.Ticker(str(ticker)).history(period=f"{self.analyzer.years + 1}y")
            if raw_hist is None or raw_hist.empty:
                return pd.DataFrame()
            raw_hist.index = pd.to_datetime(raw_hist.index).tz_localize(None)

            dividend_dates = pd.DatetimeIndex([])
            if "Dividends" in raw_hist.columns:
                dividend_dates = pd.to_datetime(
                    raw_hist[raw_hist["Dividends"].fillna(0) > 0].index
                ).tz_localize(None)

            earnings_dates = pd.DatetimeIndex([])
            try:
                earnings_df = yf.Ticker(str(ticker)).get_earnings_dates(limit=40)
                if earnings_df is not None and not earnings_df.empty:
                    earnings_dates = pd.to_datetime(earnings_df.index).tz_localize(None)
            except Exception:
                earnings_dates = pd.DatetimeIndex([])

            rows: List[Dict[str, float]] = []
            for day in subset["event_day"]:
                e_prev, e_next = _days_to_prev_next(day, earnings_dates)
                d_prev, d_next = _days_to_prev_next(day, dividend_dates)
                rows.append(
                    {
                        "days_from_prev_earnings": e_prev,
                        "days_to_next_earnings": e_next,
                        "near_earnings_7d": float(
                            (pd.notna(e_prev) and e_prev <= 7) or (pd.notna(e_next) and e_next <= 7)
                        ),
                        "days_from_prev_dividend": d_prev,
                        "days_to_next_dividend": d_next,
                        "near_dividend_7d": float(
                            (pd.notna(d_prev) and d_prev <= 7) or (pd.notna(d_next) and d_next <= 7)
                        ),
                        "event_month": float(day.month),
                        "event_weekday": float(day.weekday()),
                    }
                )

            cal_df = pd.DataFrame(rows, index=subset.index)
            sub_out = pd.concat([subset, cal_df], axis=1)
            return sub_out

        groups = list(df.groupby("Ticker", sort=False))
        out_parts = [part for part in self._map_ticker_jobs(groups, _build_calendar_group) if not part.empty]

        if not out_parts:
            return pd.DataFrame()

        out = pd.concat(out_parts).sort_values("event_day").reset_index(drop=True)
        for col in [
            "days_from_prev_earnings",
            "days_to_next_earnings",
            "days_from_prev_dividend",
            "days_to_next_dividend",
        ]:
            out[col] = out[col].fillna(999.0)
        return out

    def collect_news_for_ticker(
        self,
        ticker: str,
        years: Optional[int] = None,
        n_days: int = 5,
        n_day_threshold: float = 8.0,
        window_days: int = 2,
        max_articles: int = 5,
    ) -> Tuple[pd.DataFrame, pd.DataFrame, int, int]:
        """Build rally/drop news sets for one ticker."""
        local_analyzer = StockAnalyzer(ticker, years=years or self.analyzer.years)
        rallies, drops = local_analyzer.find_rally_drop(n_days=n_days, n_day_threshold=n_day_threshold)

        rally_news = pd.DataFrame()
        drop_news = pd.DataFrame()
        rally_count = 0
        drop_count = 0

        if rallies is not None and not rallies.empty:
            rally_count = len(rallies)
            rally_news = local_analyzer.find_related_news(
                event_dates=list(rallies["Start_Date"]),
                window_days=window_days,
                max_articles=max_articles,
                event_type="rally",
            )
        if drops is not None and not drops.empty:
            drop_count = len(drops)
            drop_news = local_analyzer.find_related_news(
                event_dates=list(drops["Start_Date"]),
                window_days=window_days,
                max_articles=max_articles,
                event_type="drop",
            )

        if not rally_news.empty:
            rally_news = rally_news.copy()
            rally_news["Ticker"] = ticker
        if not drop_news.empty:
            drop_news = drop_news.copy()
            drop_news["Ticker"] = ticker

        return rally_news, drop_news, rally_count, drop_count

    def collect_news_for_tickers(
        self,
        tickers: Sequence[str],
        years: Optional[int] = None,
        n_days: int = 5,
        n_day_threshold: float = 8.0,
        window_days: int = 2,
        max_articles: int = 5,
    ) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        """Collect and concatenate rally/drop news across multiple tickers."""
        rally_parts: List[pd.DataFrame] = []
        drop_parts: List[pd.DataFrame] = []
        summary_rows: List[Dict[str, float | str]] = []

        def _collect_for_ticker(ticker: str) -> Tuple[str, pd.DataFrame, pd.DataFrame, int, int]:
            rally_news, drop_news, rally_count, drop_count = self.collect_news_for_ticker(
                ticker=ticker,
                years=years,
                n_days=n_days,
                n_day_threshold=n_day_threshold,
                window_days=window_days,
                max_articles=max_articles,
            )
            return ticker, rally_news, drop_news, rally_count, drop_count

        for ticker, rally_news, drop_news, rally_count, drop_count in self._map_ticker_jobs(tickers, _collect_for_ticker):
            if not rally_news.empty:
                rally_parts.append(rally_news)
            if not drop_news.empty:
                drop_parts.append(drop_news)

            summary_rows.append(
                {
                    "Ticker": ticker,
                    "rally_events": float(rally_count),
                    "drop_events": float(drop_count),
                    "rally_articles": float(len(rally_news)),
                    "drop_articles": float(len(drop_news)),
                }
            )

        rally_all = pd.concat(rally_parts, ignore_index=True) if rally_parts else pd.DataFrame()
        drop_all = pd.concat(drop_parts, ignore_index=True) if drop_parts else pd.DataFrame()
        summary_df = pd.DataFrame(summary_rows)
        return rally_all, drop_all, summary_df

    def fetch_data(
        self,
        tickers: Sequence[str],
        years: Optional[int] = None,
        n_days: int = 5,
        n_day_threshold: float = 8.0,
        window_days: int = 2,
        max_articles: int = 5,
        force_refresh: bool = False,
    ) -> PipelineArtifacts:
        """Stage 1: fetch raw rally/drop news and store in asx/outputs."""
        rally_path = self.output_dir / "rally_news"
        drop_path = self.output_dir / "drop_news"
        summary_path = self.output_dir / "data_summary"

        if self.config.use_cache and not force_refresh:
            rally_cached = self._safe_read_table(rally_path)
            drop_cached = self._safe_read_table(drop_path)
            summary_cached = self._safe_read_table(summary_path)
            if not rally_cached.empty or not drop_cached.empty:
                return PipelineArtifacts(
                    output_dir=self.output_dir,
                    rally_news=rally_cached,
                    drop_news=drop_cached,
                    data_summary=summary_cached,
                )

        rally_news, drop_news, summary_df = self.collect_news_for_tickers(
            tickers=tickers,
            years=years,
            n_days=n_days,
            n_day_threshold=n_day_threshold,
            window_days=window_days,
            max_articles=max_articles,
        )

        self._safe_to_parquet(rally_news, rally_path.with_suffix(".parquet"))
        self._safe_to_parquet(drop_news, drop_path.with_suffix(".parquet"))
        self._safe_to_parquet(summary_df, summary_path.with_suffix(".parquet"))

        return PipelineArtifacts(
            output_dir=self.output_dir,
            rally_news=rally_news,
            drop_news=drop_news,
            data_summary=summary_df,
        )

    def prepare_data(self, artifacts: PipelineArtifacts, force_refresh: bool = False) -> PipelineArtifacts:
        """Stage 2: build feature frames and persist prepared datasets."""
        frames_path = self.output_dir / "combined_features"
        enhanced_path = self.output_dir / "enhanced_features"
        all_features_path = self.output_dir / "all_features"

        if self.config.use_cache and not force_refresh:
            combined_cached = self._safe_read_table(frames_path)
            enhanced_cached = self._safe_read_table(enhanced_path)
            all_cached = self._safe_read_table(all_features_path)
            if not combined_cached.empty and not enhanced_cached.empty and not all_cached.empty:
                empty_df = pd.DataFrame()
                artifacts.feature_frames = FeatureFrames(
                    rally_news=artifacts.rally_news,
                    drop_news=artifacts.drop_news,
                    rally_features=empty_df,
                    drop_features=empty_df,
                    combined_features=combined_cached,
                )
                artifacts.enhanced_features = enhanced_cached
                artifacts.all_features = all_cached
                return artifacts

        frames = self.build_feature_frames(artifacts.rally_news, artifacts.drop_news)
        enhanced_df = self.build_enhanced_feature_table(frames.combined_features)
        all_features_df = self.add_calendar_features(enhanced_df)

        self._safe_to_parquet(frames.combined_features, frames_path.with_suffix(".parquet"))
        self._safe_to_parquet(enhanced_df, enhanced_path.with_suffix(".parquet"))
        self._safe_to_parquet(all_features_df, all_features_path.with_suffix(".parquet"))

        artifacts.feature_frames = frames
        artifacts.enhanced_features = enhanced_df
        artifacts.all_features = all_features_df
        return artifacts

    def train(self, artifacts: PipelineArtifacts, ticker_mode: str = "agnostic") -> FullTrainingResult:
        """Stage 3: train models from prepared datasets."""
        if artifacts.feature_frames is None:
            raise ValueError("feature_frames are missing. Run prepare_data first.")

        baseline_outcome = self.train_baseline_model(artifacts.feature_frames.combined_features, ticker_mode=ticker_mode)
        enhanced_outcome = self.train_enhanced_model(artifacts.enhanced_features, ticker_mode=ticker_mode)
        all_feature_outcome = self.train_all_feature_model(artifacts.all_features, ticker_mode=ticker_mode)

        return FullTrainingResult(
            feature_frames=artifacts.feature_frames,
            baseline_outcome=baseline_outcome,
            enhanced_outcome=enhanced_outcome,
            all_feature_outcome=all_feature_outcome,
        )

    def evaluate(self, result: FullTrainingResult) -> pd.DataFrame:
        """Stage 4: summarize model metrics for reporting."""
        rows = [
            {
                "model": "baseline_sentiment",
                "accuracy": result.baseline_outcome.default_metrics.accuracy,
                "balanced_accuracy": result.baseline_outcome.default_metrics.balanced_accuracy,
                "precision": result.baseline_outcome.default_metrics.precision,
                "recall": result.baseline_outcome.default_metrics.recall,
                "f1": result.baseline_outcome.default_metrics.f1,
            },
            {
                "model": "enhanced_technical_market",
                "accuracy": result.enhanced_outcome.default_metrics.accuracy,
                "balanced_accuracy": result.enhanced_outcome.default_metrics.balanced_accuracy,
                "precision": result.enhanced_outcome.default_metrics.precision,
                "recall": result.enhanced_outcome.default_metrics.recall,
                "f1": result.enhanced_outcome.default_metrics.f1,
            },
            {
                "model": "all_features_default",
                "accuracy": result.all_feature_outcome.default_metrics.accuracy,
                "balanced_accuracy": result.all_feature_outcome.default_metrics.balanced_accuracy,
                "precision": result.all_feature_outcome.default_metrics.precision,
                "recall": result.all_feature_outcome.default_metrics.recall,
                "f1": result.all_feature_outcome.default_metrics.f1,
            },
        ]
        if result.all_feature_outcome.tuned_metrics is not None:
            rows.append(
                {
                    "model": f"all_features_tuned@{result.all_feature_outcome.tuned_threshold:.2f}",
                    "accuracy": result.all_feature_outcome.tuned_metrics.accuracy,
                    "balanced_accuracy": result.all_feature_outcome.tuned_metrics.balanced_accuracy,
                    "precision": result.all_feature_outcome.tuned_metrics.precision,
                    "recall": result.all_feature_outcome.tuned_metrics.recall,
                    "f1": result.all_feature_outcome.tuned_metrics.f1,
                }
            )
        summary = pd.DataFrame(rows)
        self._safe_to_parquet(summary, (self.output_dir / "evaluation_summary.parquet"))
        return summary

    def _run_pipeline_from_frames(self, frames: FeatureFrames, ticker_mode: str) -> FullTrainingResult:
        """Run baseline, enhanced, and all-feature models for a given ticker mode."""
        baseline_outcome = self.train_baseline_model(frames.combined_features, ticker_mode=ticker_mode)
        enhanced_df = self.build_enhanced_feature_table(frames.combined_features)
        enhanced_outcome = self.train_enhanced_model(enhanced_df, ticker_mode=ticker_mode)
        all_features_df = self.add_calendar_features(enhanced_df)
        all_feature_outcome = self.train_all_feature_model(all_features_df, ticker_mode=ticker_mode)
        return FullTrainingResult(
            feature_frames=frames,
            baseline_outcome=baseline_outcome,
            enhanced_outcome=enhanced_outcome,
            all_feature_outcome=all_feature_outcome,
        )

    def run_dual_mode_training(self, rally_news: pd.DataFrame, drop_news: pd.DataFrame) -> DualModeTrainingResult:
        """Train both ticker-agnostic and ticker-dependent pipelines on the same data."""
        frames = self.build_feature_frames(rally_news, drop_news)
        agnostic = self._run_pipeline_from_frames(frames, ticker_mode="agnostic")
        dependent = self._run_pipeline_from_frames(frames, ticker_mode="dependent")

        summary = (
            frames.combined_features.groupby("Ticker")["label"]
            .agg(total_events="count", rally_rate="mean")
            .reset_index()
            if "Ticker" in frames.combined_features.columns
            else pd.DataFrame({"Ticker": [self.analyzer.ticker], "total_events": [len(frames.combined_features)], "rally_rate": [frames.combined_features["label"].mean()]})
        )
        return DualModeTrainingResult(agnostic=agnostic, dependent=dependent, data_summary=summary)

    def run_dual_mode_training_for_tickers(
        self,
        tickers: Sequence[str],
        years: Optional[int] = None,
        n_days: int = 5,
        n_day_threshold: float = 8.0,
        window_days: int = 2,
        max_articles: int = 5,
        force_refresh: bool = False,
    ) -> DualModeTrainingResult:
        """Collect data for multiple tickers and compare agnostic vs dependent pipelines."""
        artifacts = self.fetch_data(
            tickers=tickers,
            years=years,
            n_days=n_days,
            n_day_threshold=n_day_threshold,
            window_days=window_days,
            max_articles=max_articles,
            force_refresh=force_refresh,
        )

        artifacts = self.prepare_data(artifacts, force_refresh=force_refresh)
        agnostic = self.train(artifacts, ticker_mode="agnostic")
        dependent = self.train(artifacts, ticker_mode="dependent")

        result = DualModeTrainingResult(
            agnostic=agnostic,
            dependent=dependent,
            data_summary=artifacts.data_summary,
        )
        return result

    def train_all_feature_model(self, all_features_df: pd.DataFrame, ticker_mode: str = "agnostic") -> ModelOutcome:
        """Train full model with walk-forward CV and threshold tuning."""
        tech_cols = [
            "article_count", "avg_sentiment", "sentiment_polarity", "vader_avg",
            "ret_1d", "ret_3d", "ret_5d", "ret_10d",
            "dist_ma20", "dist_ma50", "vol_20", "atr_14",
            "vol_rel_20", "rsi_14", "mkt_ret_1d", "mkt_vol_20", "beta_proxy",
        ]
        calendar_cols = [
            "days_from_prev_earnings", "days_to_next_earnings", "near_earnings_7d",
            "days_from_prev_dividend", "days_to_next_dividend", "near_dividend_7d",
            "event_month", "event_weekday",
        ]
        feature_cols = tech_cols + calendar_cols

        df = all_features_df.dropna(subset=feature_cols + ["label"]).sort_values("event_day").reset_index(drop=True)
        train_df, test_df = self._chronological_split(df)

        X_train, X_test, used_feature_cols = self._build_model_matrices(train_df, test_df, feature_cols, ticker_mode)
        y_train = train_df["label"].astype(int)
        y_test = test_df["label"].astype(int)

        if self.config.cv_strategy == "loo" and len(train_df) > 2:
            splitter = LeaveOneOut()
            split_iter = splitter.split(X_train)
        else:
            n_splits = min(self.config.cv_splits, max(2, len(train_df) - 2))
            splitter = TimeSeriesSplit(n_splits=n_splits)
            split_iter = splitter.split(X_train)

        oof_probs = np.full(len(train_df), np.nan)
        cv_scores: List[float] = []

        for tr_idx, val_idx in split_iter:
            X_tr, X_val = X_train.iloc[tr_idx], X_train.iloc[val_idx]
            y_tr, y_val = y_train.iloc[tr_idx], y_train.iloc[val_idx]

            model_cv, scaler_cv, _ = self._fit_rf(
                X_tr,
                y_tr,
                X_val,
                n_estimators=self.config.all_feature_estimators,
                max_depth=self.config.all_feature_max_depth,
                random_state=self.config.random_state,
            )
            val_prob = model_cv.predict_proba(scaler_cv.transform(X_val))[:, 1]
            oof_probs[val_idx] = val_prob
            val_pred = (val_prob >= 0.5).astype(int)
            cv_scores.append(self._safe_balanced_accuracy(y_val, val_pred))

        valid_mask = ~np.isnan(oof_probs)
        y_oof = y_train.iloc[valid_mask]
        p_oof = oof_probs[valid_mask]

        thresholds = np.arange(
            self.config.threshold_min,
            self.config.threshold_max + self.config.threshold_step,
            self.config.threshold_step,
        )
        best_threshold = 0.5
        best_metrics: Optional[ModelMetrics] = None

        for threshold in thresholds:
            metrics = self._evaluate(y_oof, p_oof, threshold=float(threshold))
            if best_metrics is None or metrics.balanced_accuracy > best_metrics.balanced_accuracy or (
                metrics.balanced_accuracy == best_metrics.balanced_accuracy and metrics.f1 > best_metrics.f1
            ):
                best_metrics = metrics
                best_threshold = float(threshold)

        final_model, _, test_prob = self._fit_rf(
            X_train,
            y_train,
            X_test,
            n_estimators=self.config.all_feature_estimators,
            max_depth=self.config.all_feature_max_depth,
            random_state=self.config.random_state,
        )

        default_metrics = self._evaluate(y_test, test_prob, threshold=0.5)
        tuned_metrics = self._evaluate(y_test, test_prob, threshold=best_threshold)

        importance = pd.DataFrame(
            {"feature": used_feature_cols, "importance": final_model.feature_importances_}
        ).sort_values("importance", ascending=False)

        return ModelOutcome(
            model_name="all_features_calendar_cv_threshold",
            feature_columns=used_feature_cols,
            train_rows=len(train_df),
            test_rows=len(test_df),
            default_threshold=0.5,
            default_metrics=default_metrics,
            tuned_threshold=best_threshold,
            tuned_metrics=tuned_metrics,
            cv_balanced_accuracy_scores=cv_scores,
            feature_importance=importance,
        )

    def run_full_training(
        self,
        rally_news: pd.DataFrame,
        drop_news: pd.DataFrame,
        ticker_mode: Optional[str] = None,
    ) -> FullTrainingResult:
        """Run complete training pipeline and return all model outcomes."""
        frames = self.build_feature_frames(rally_news, drop_news)
        mode = ticker_mode or self.config.default_ticker_mode
        return self._run_pipeline_from_frames(frames, ticker_mode=mode)
    
    def add_moomoo_features_to_dataset(
        self,
        dataset: pd.DataFrame,
        use_cache: bool = True,
        fill_nan: str = "zero",
    ) -> pd.DataFrame:
        """
        Enrich event dataset with Moomoo/Futu anomaly features.
        
        Adds columns: capital_inflow_zscore, large_order_ratio, short_interest_change,
        breakout_signal, volume_spike_zscore (one row per event_date).
        
        Args:
            dataset: Event dataset with 'event_date' and 'ticker' columns
            use_cache: Use cached Moomoo features if available
            fill_nan: How to handle NaN values - "zero" (default), "forward_fill", or "drop"
        
        Returns:
            dataset with Moomoo anomaly features merged on (ticker, event_date)
        """
        if MoomooConnector is None:
            print("⚠️  Moomoo integration not available (futu package not installed)")
            return dataset
        
        if dataset.empty or "event_date" not in dataset.columns:
            return dataset
        
        try:
            connector = MoomooConnector()
            
            if not connector.is_available:
                print("⚠️  Futu OpenD gateway not reachable. Skipping Moomoo features.")
                return dataset
            
            # Get unique ticker-date pairs
            dataset["event_date_str"] = pd.to_datetime(dataset["event_date"]).dt.strftime("%Y-%m-%d")
            ticker = self.analyzer.ticker
            date_min = dataset["event_date_str"].min()
            date_max = dataset["event_date_str"].max()
            
            # Fetch features from Moomoo
            print(f"  Fetching Moomoo features for {ticker} ({date_min} to {date_max})...")
            moomoo_features = connector.fetch_daily_features(
                ticker, 
                start_date=date_min, 
                end_date=date_max,
                use_cache=use_cache,
            )
            
            if moomoo_features.empty:
                print("  ⚠️  No Moomoo features retrieved.")
                return dataset
            
            # Rename moomoo date column to match
            moomoo_features = moomoo_features.rename(columns={"date": "event_date_str"})

            # Merge on event_date_str only (single-ticker dataset may not have a ticker column)
            feature_cols = [
                "moomoo_article_count",
                "moomoo_avg_sentiment",
                "moomoo_sentiment_std",
                "moomoo_bullish_ratio",
                "moomoo_vader_avg",
                "moomoo_notice_count",
            ]
            moomoo_features = moomoo_features[["event_date_str"] + feature_cols]

            dataset = dataset.merge(
                moomoo_features,
                on="event_date_str",
                how="left",
            )
            
            # Handle NaN values
            if fill_nan == "zero":
                for col in feature_cols:
                    if col in dataset.columns:
                        dataset[col] = dataset[col].fillna(0.0)
            elif fill_nan == "forward_fill":
                for col in feature_cols:
                    if col in dataset.columns:
                        dataset[col] = dataset[col].fillna(method="ffill").fillna(0.0)
            elif fill_nan == "drop":
                dataset = dataset.dropna(subset=feature_cols, how="any")
            
            dataset = dataset.drop(columns=["event_date_str"])
            print(f"  ✅ Added {len(feature_cols)} Moomoo features to {len(dataset)} events")
            return dataset
        
        except Exception as e:
            print(f"⚠️  Error adding Moomoo features: {e}")
            return dataset


__all__ = [
    "TrainingConfig",
    "ModelMetrics",
    "ModelOutcome",
    "FeatureFrames",
    "FullTrainingResult",
    "DualModeTrainingResult",
    "PipelineArtifacts",
    "NextDayDirectionResult",
    "StockModelTrainer",
]
