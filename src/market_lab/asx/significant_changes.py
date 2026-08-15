#type: ignore
import yfinance as yf
import pandas as pd
import requests
import re
from datetime import datetime, timedelta
from urllib.parse import quote
from xml.etree import ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, cast, Optional, Dict, List, Tuple


@dataclass
class NewsArticle:
    """Single news article with metadata."""
    title: str
    published: str
    link: str
    description: str
    ticker: str
    event_date: pd.Timestamp
    event_type: Optional[str] = None
    search_start: Optional[pd.Timestamp] = None
    search_end: Optional[pd.Timestamp] = None
    query_term: Optional[str] = None


@dataclass
class SentimentScore:
    """Sentiment analysis for a single word."""
    word: str
    frequency: int
    vader_compound: float
    textblob_polarity: float
    combined_score: float
    score_magnitude: float
    sentiment_label: str


@dataclass
class PriceEvent:
    """A significant price movement event."""
    date: pd.Timestamp
    start_close: float
    end_close: float
    pct_change: float
    start_date: Optional[pd.Timestamp] = None
    end_date: Optional[pd.Timestamp] = None
    n_day_pct_change: Optional[float] = None
    event_type: Optional[str] = None


@dataclass
class SentimentTableResult:
    """Aggregated sentiment analysis results."""
    word_table: pd.DataFrame
    article_table: pd.DataFrame
    article_count: int = 0


class StockAnalyzer:
    """
    Analyzes stock price movements, finds related news, and performs sentiment analysis.
    
    Attributes:
        ticker: Stock ticker symbol (e.g., 'NAB.AX')
        years: Number of years of historical data to analyze
    """
    
    def __init__(self, ticker: str, years: int = 5):
        """Initialize analyzer for a specific stock."""
        self.ticker = ticker
        self.years = years
        self._price_history: Optional[pd.DataFrame] = None
        self._stock_terms: Optional[List[str]] = None
    
    @property
    def stock_terms(self) -> List[str]:
        """Get or generate search terms for this ticker."""
        if self._stock_terms is None:
            self._stock_terms = self._get_stock_terms()
        return self._stock_terms
    
    def _get_stock_terms(self) -> List[str]:
        """Build a small set of search terms for the ticker."""
        terms = []
        ticker_root = self.ticker.split('.')[0]
        terms.append(ticker_root)
        terms.append(self.ticker)

        try:
            info = yf.Ticker(self.ticker).info or {}
        except Exception:
            info = {}

        for key in ("shortName", "longName", "displayName"):
            value = info.get(key)
            if isinstance(value, str) and value.strip():
                terms.append(value.strip())

        cleaned_terms = []
        for term in terms:
            if term not in cleaned_terms:
                cleaned_terms.append(term)
        return cleaned_terms
    
    def _search_google_news(self, query: str) -> List[Dict[str, str]]:
        """Search Google News RSS and return article metadata."""
        url = f'https://news.google.com/rss/search?q={quote(query)}&hl=en-AU&gl=AU&ceid=AU:en'
        response = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=20)
        root = ET.fromstring(response.text)

        articles = []
        for item in root.findall('.//item'):
            title = item.findtext('title') or ''
            pub_date = item.findtext('pubDate') or ''
            link = item.findtext('link') or ''
            description = item.findtext('description') or ''
            articles.append(
                {
                    'title': title,
                    'published': pub_date,
                    'link': link,
                    'description': description,
                }
            )
        return articles
    
    def load_price_history(self, force_reload: bool = False) -> pd.DataFrame:
        """Download and cache price history, removing dividend/split rows."""
        if self._price_history is not None and not force_reload:
            return self._price_history
        
        end_date = datetime.now()
        start_date = end_date - timedelta(days=365 * self.years)

        print(f"Fetching data for {self.ticker} from {start_date.date()} to {end_date.date()}...")

        stock = yf.Ticker(self.ticker)
        hist = stock.history(start=start_date, end=end_date)

        if hist.empty:
            print("No data retrieved. Check your internet connection or ticker symbol.")
            return None

        corporate_action_mask = pd.Series(True, index=hist.index)
        if "Dividends" in hist.columns:
            corporate_action_mask &= hist["Dividends"].fillna(0).eq(0)
        if "Stock Splits" in hist.columns:
            corporate_action_mask &= hist["Stock Splits"].fillna(0).eq(0)

        removed_rows = int((~corporate_action_mask).sum())
        hist = hist.loc[corporate_action_mask].copy()

        if removed_rows:
            print(f"Removed {removed_rows} dividend/split rows from the analysis.")

        self._price_history = hist
        return hist
    
    def find_significant_changes(
        self,
        threshold: float = 5.0,
        save_csv: bool = True,
    ) -> Tuple[pd.DataFrame, pd.DataFrame]:
        """
        Find significant 1-day stock moves.
        
        Parameters:
            threshold: 1-day percentage threshold for significant changes
            save_csv: Whether to save results to CSV files
            
        Returns:
            Tuple of (significant_gains, significant_losses) DataFrames
        """
        hist = self.load_price_history()
        if hist is None:
            return pd.DataFrame(), pd.DataFrame()

        hist = hist.copy()
        hist['Pct_Change'] = hist['Close'].pct_change() * 100
        hist = hist.dropna()

        significant_gains = hist[hist['Pct_Change'] > threshold]
        significant_losses = hist[hist['Pct_Change'] < -threshold]

        significant_gains = significant_gains.sort_index(ascending=False)
        significant_losses = significant_losses.sort_index(ascending=False)

        self._print_significant_changes(significant_gains, significant_losses, threshold)

        if save_csv:
            if not significant_gains.empty:
                significant_gains[['Close', 'Pct_Change']].to_csv('significant_gains.csv')
                print(f"\n✅ Gains saved to 'significant_gains.csv'")
            if not significant_losses.empty:
                significant_losses[['Close', 'Pct_Change']].to_csv('significant_losses.csv')
                print(f"✅ Losses saved to 'significant_losses.csv'")

        return significant_gains, significant_losses
    
    def _print_significant_changes(self, gains: pd.DataFrame, losses: pd.DataFrame, threshold: float):
        """Print formatted output for significant changes."""
        print("\n" + "="*60)
        print(f"DAYS WITH >{threshold}% GAINS")
        print("="*60)
        if not gains.empty:
            print(f"\n{'Date':<12} {'Close':>10} {'Change %':>12}")
            print("-"*35)
            for date, row in gains.iterrows():
                print(f"{date.strftime('%Y-%m-%d'):<12} {row['Close']:>10.2f} {row['Pct_Change']:>11.2f}%")
            print(f"\nTotal: {len(gains)} days")
        else:
            print("None found.")
        
        print("\n" + "="*60)
        print(f"DAYS WITH >{threshold}% LOSSES")
        print("="*60)
        if not losses.empty:
            print(f"\n{'Date':<12} {'Close':>10} {'Change %':>12}")
            print("-"*35)
            for date, row in losses.iterrows():
                print(f"{date.strftime('%Y-%m-%d'):<12} {row['Close']:>10.2f} {row['Pct_Change']:>11.2f}%")
            print(f"\nTotal: {len(losses)} days")
        else:
            print("None found.")

    def find_rally_drop(
        self,
        n_days: int = 5,
        n_day_threshold: float = 8.0,
        save_csv: bool = True,
        collapse_overlaps: bool = True,
    ) -> Tuple[pd.DataFrame, pd.DataFrame]:
        """
        Find n-day rally and drop windows.

        Parameters:
            n_days: Number of trading days used for rally/drop detection
            n_day_threshold: n-day percentage threshold for rallies/drops
            save_csv: Whether to save results to CSV files
            collapse_overlaps: Whether to merge overlapping windows and keep
                only the strongest move per connected run
            
        Returns:
            Tuple of (rallies, drops) DataFrames
        """
        hist = self.load_price_history()
        if hist is None:
            return pd.DataFrame(), pd.DataFrame()

        hist = hist.copy()
        hist['N_Day_Pct_Change'] = hist['Close'].pct_change(periods=n_days) * 100
        hist['Start_Close'] = hist['Close'].shift(n_days)
        hist['End_Close'] = hist['Close']
        hist['Start_Date'] = hist.index.to_series().shift(n_days)
        hist['End_Date'] = hist.index

        hist = hist.dropna()

        significant_rallies = hist[hist['N_Day_Pct_Change'] > n_day_threshold].sort_index(ascending=False)
        significant_n_day_drops = hist[hist['N_Day_Pct_Change'] < -n_day_threshold].sort_index(ascending=False)

        if collapse_overlaps:
            significant_rallies = self._collapse_overlapping_windows(significant_rallies, direction="rally")
            significant_n_day_drops = self._collapse_overlapping_windows(significant_n_day_drops, direction="drop")

        self._print_rally_drop(significant_rallies, significant_n_day_drops, n_days, n_day_threshold)

        if save_csv:
            if not significant_rallies.empty:
                rally_export = significant_rallies[
                    ['Start_Date', 'End_Date', 'Start_Close', 'End_Close', 'N_Day_Pct_Change']
                ]
                rally_export.to_csv(f'significant_{n_days}d_rallies.csv', index=False)
                print(f"✅ Rallies saved to 'significant_{n_days}d_rallies.csv'")
            if not significant_n_day_drops.empty:
                drop_export = significant_n_day_drops[
                    ['Start_Date', 'End_Date', 'Start_Close', 'End_Close', 'N_Day_Pct_Change']
                ]
                drop_export.to_csv(f'significant_{n_days}d_drops.csv', index=False)
                print(f"✅ Drops saved to 'significant_{n_days}d_drops.csv'")

        return significant_rallies, significant_n_day_drops

    def _collapse_overlapping_windows(self, windows: pd.DataFrame, direction: str) -> pd.DataFrame:
        """Reduce overlapping windows to one representative move per run."""
        if windows is None or windows.empty:
            return pd.DataFrame() if windows is None else windows

        ordered = windows.sort_values(["Start_Date", "End_Date"]).copy()
        selected_rows: List[pd.Series] = []
        current_group: List[pd.Series] = []
        current_group_end: Optional[pd.Timestamp] = None

        def _pick_strongest(group: List[pd.Series]) -> pd.Series:
            if direction == "rally":
                return max(group, key=lambda row: (float(row["N_Day_Pct_Change"]), row["End_Date"]))
            return min(group, key=lambda row: (float(row["N_Day_Pct_Change"]), -row["End_Date"].value))

        for _, row in ordered.iterrows():
            start_date = pd.Timestamp(row["Start_Date"])
            end_date = pd.Timestamp(row["End_Date"])

            if current_group_end is None or start_date > current_group_end:
                if current_group:
                    selected_rows.append(_pick_strongest(current_group))
                current_group = [row]
                current_group_end = end_date
                continue

            current_group.append(row)
            if end_date > current_group_end:
                current_group_end = end_date

        if current_group:
            selected_rows.append(_pick_strongest(current_group))

        collapsed = pd.DataFrame(selected_rows)
        return collapsed.sort_index(ascending=False)
    
    def _print_rally_drop(self, rallies: pd.DataFrame, drops: pd.DataFrame, n_days: int, threshold: float):
        """Print formatted output for rally/drop windows."""
        print("\n" + "="*60)
        print(f"{n_days}-DAY WINDOWS WITH >{threshold}% RALLIES")
        print("="*60)
        if not rallies.empty:
            print(f"\n{'End Date':<12} {'Start Date':<12} {'Start':>10} {'End':>10} {'Change %':>12}")
            print("-"*63)
            for date, row in rallies.iterrows():
                print(
                    f"{date.strftime('%Y-%m-%d'):<12} "
                    f"{row['Start_Date'].strftime('%Y-%m-%d'):<12} "
                    f"{row['Start_Close']:>10.2f} "
                    f"{row['End_Close']:>10.2f} "
                    f"{row['N_Day_Pct_Change']:>11.2f}%"
                )
            print(f"\nTotal: {len(rallies)} windows")
        else:
            print("None found.")

        print("\n" + "="*60)
        print(f"{n_days}-DAY WINDOWS WITH >{threshold}% DROPS")
        print("="*60)
        if not drops.empty:
            print(f"\n{'End Date':<12} {'Start Date':<12} {'Start':>10} {'End':>10} {'Change %':>12}")
            print("-"*63)
            for date, row in drops.iterrows():
                print(
                    f"{date.strftime('%Y-%m-%d'):<12} "
                    f"{row['Start_Date'].strftime('%Y-%m-%d'):<12} "
                    f"{row['Start_Close']:>10.2f} "
                    f"{row['End_Close']:>10.2f} "
                    f"{row['N_Day_Pct_Change']:>11.2f}%"
                )
            print(f"\nTotal: {len(drops)} windows")
        else:
            print("None found.")

    def find_related_news(
        self,
        event_dates: Optional[List] = None,
        window_days: int = 2,
        max_articles: int = 5,
        query_terms: Optional[List[str]] = None,
        event_type: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Find news articles around event dates.

        Parameters:
            event_dates: Iterable of event dates to search around
            window_days: Number of days after each event date to include in search window
            max_articles: Maximum number of articles to keep per event date
            query_terms: Optional list of search terms to use instead of inferred stock terms
            event_type: Optional label to attach to all rows (e.g., "rally" or "drop")
            
        Returns:
            DataFrame with news articles and metadata
        """
        if event_dates is None:
            print("No event dates supplied.")
            return pd.DataFrame()

        dates = pd.Series(pd.to_datetime(list(event_dates), errors='coerce')).dropna().dt.normalize().unique()
        terms = query_terms or self.stock_terms
        results = []
        seen_links = set()

        for event_date in dates:
            start_date = pd.Timestamp(event_date) - pd.Timedelta(days=1)
            end_date = pd.Timestamp(event_date) + pd.Timedelta(days=window_days + 1)
            start_str = start_date.strftime('%Y-%m-%d')
            end_str = end_date.strftime('%Y-%m-%d')

            # Search with the best stock term first, then fall back to the ticker root.
            for term in terms[:2]:
                query = f'{term} after:{start_str} before:{end_str}'
                try:
                    articles = self._search_google_news(query)
                except Exception as exc:
                    print(f"News search failed for {self.ticker} on {event_date.date()}: {exc}")
                    articles = []

                if not articles:
                    continue

                kept = 0
                for article in articles:
                    link = article['link']
                    if link in seen_links:
                        continue
                    seen_links.add(link)
                    results.append(
                        {
                            'Ticker': self.ticker,
                            'Event_Date': pd.Timestamp(event_date),
                            'Event_Type': event_type,
                            'Search_Start': start_date,
                            'Search_End': end_date,
                            'Query_Term': term,
                            **article,
                        }
                    )
                    kept += 1
                    if kept >= max_articles:
                        break

                if kept:
                    break

        news_df = pd.DataFrame(results)
        if news_df.empty:
            print(f"No news articles found for {self.ticker} around the supplied event dates.")
            return news_df

        news_df = news_df.sort_values(['Event_Date', 'published'], ascending=[False, False]).reset_index(drop=True)
        print(f"Found {len(news_df)} related articles for {self.ticker}.")
        return news_df

    def create_sentiment_tables(
        self,
        news_df: pd.DataFrame,
        event_date_col: str = "Event_Date",
        event_type_col: str = "Event_Type",
        filter_event_type: Optional[str] = None,
        title_col: str = "title",
        description_col: str = "description",
        top_n: int = 50,
        min_frequency: int = 1,
        score_threshold: float = 0.05,
        group_by: str = "date",
    ) -> Dict[Any, SentimentTableResult]:
        """
        Create sentiment word tables grouped by event date or event type.

        Parameters:
            news_df: DataFrame returned by find_related_news
            event_date_col: Column containing the event date
            event_type_col: Column containing the event label (e.g., 'rally', 'drop')
            filter_event_type: Optional event type to filter by
            title_col: Column containing article titles
            description_col: Column containing article descriptions
            top_n: Maximum rows per event table
            min_frequency: Minimum word frequency to include
            score_threshold: Absolute combined score needed to label sentiment
            group_by: "date" (separate table per event date) or "type" (aggregate by type)
            
        Returns:
            Dict mapping event keys to SentimentTableResult objects
        """
        if news_df is None or news_df.empty:
            print("No articles available to score.")
            return {}

        filtered = news_df.copy()
        if filter_event_type is not None and event_type_col in filtered.columns:
            filtered = filtered[filtered[event_type_col] == filter_event_type].copy()

        if filtered.empty:
            print("No articles matched the selected event type.")
            return {}

        tables = {}
        
        if group_by == "type":
            # Aggregate all articles per event type
            for event_type, group in filtered.groupby(event_type_col):
                word_df, article_df = self.score_articles(
                    group,
                    title_col=title_col,
                    description_col=description_col,
                    top_n=top_n,
                    min_frequency=min_frequency,
                    score_threshold=score_threshold,
                    return_articles=True,
                )
                tables[event_type] = SentimentTableResult(
                    word_table=word_df,
                    article_table=article_df,
                    article_count=len(group),
                )
        else:  # group_by == "date"
            # Create separate table for each event date
            for event_date, group in filtered.groupby(event_date_col):
                word_df, article_df = self.score_articles(
                    group,
                    title_col=title_col,
                    description_col=description_col,
                    top_n=top_n,
                    min_frequency=min_frequency,
                    score_threshold=score_threshold,
                    return_articles=True,
                )
                tables[pd.Timestamp(event_date)] = SentimentTableResult(
                    word_table=word_df,
                    article_table=article_df, 
                )

        return tables

    def score_articles(
        self,
        news_df: pd.DataFrame,
        title_col: str = "title",
        description_col: str = "description",
        top_n: int = 100,
        min_frequency: int = 1,
        score_threshold: float = 0.05,
        return_articles: bool = False,
    ) -> Tuple[pd.DataFrame, Optional[pd.DataFrame]]:
        """
        Score articles and words using VADER and TextBlob sentiment analysis.

        Parameters:
            news_df: DataFrame of articles to score
            title_col: Column containing article titles
            description_col: Column containing article descriptions
            top_n: Number of rows to return
            min_frequency: Minimum word frequency to include
            score_threshold: Absolute combined score threshold for sentiment labels
            return_articles: If True, also return article-level scores
            
        Returns:
            Tuple of (word_df, article_df) if return_articles=True, else (word_df, None)
        """
        try:
            from textblob import TextBlob  # type: ignore[import-not-found]
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ImportError(
                "textblob and vaderSentiment are required; install with: pip install textblob vaderSentiment"
            ) from exc

        if news_df is None or news_df.empty:
            print("No articles available to score.")
            return pd.DataFrame(), (pd.DataFrame() if return_articles else None)

        def _tokenize(text):
            text = str(text).lower()
            return re.findall(r"[a-z']+", text)

        analyzer = SentimentIntensityAnalyzer()
        stopwords = {
            "nab", "ax", "shares", "share", "bank", "banks", "australia", "australian",
            "business", "businesses", "news", "update", "says", "say", "said", "report",
            "reports", "announces", "announce", "announced", "new", "day", "week",
        }

        article_rows = []
        tokens = []

        for _, row in news_df.iterrows():
            title = row.get(title_col, "")
            description = row.get(description_col, "")
            text = f"{title} {description}"
            article_score = analyzer.polarity_scores(text)
            tb_score = cast(Any, TextBlob(text).sentiment).polarity
            combined_score = (article_score["compound"] + tb_score) / 2
            label = "positive" if combined_score > 0 else "negative" if combined_score < 0 else "neutral"

            article_rows.append(
                {
                    **row.to_dict(),
                    "vader_compound": article_score["compound"],
                    "textblob_polarity": tb_score,
                    "combined_score": combined_score,
                    "sentiment_label": label,
                }
            )
            tokens.extend(
                token
                for token in _tokenize(text)
                if token not in stopwords and len(token) > 2
            )

        article_df = pd.DataFrame(article_rows) if return_articles else None

        word_counts = Counter(tokens)
        word_rows = []
        for word, frequency in word_counts.items():
            if frequency < min_frequency:
                continue
            vader_score = analyzer.polarity_scores(word)["compound"]
            tb_score = cast(Any, TextBlob(word).sentiment).polarity
            combined_score = (vader_score + tb_score) / 2
            if combined_score >= score_threshold:
                sentiment_label = "positive"
            elif combined_score <= -score_threshold:
                sentiment_label = "negative"
            else:
                sentiment_label = "neutral"

            word_rows.append(
                SentimentScore(
                    word=word,
                    frequency=frequency,
                    vader_compound=vader_score,
                    textblob_polarity=tb_score,
                    combined_score=combined_score,
                    score_magnitude=abs(combined_score),
                    sentiment_label=sentiment_label,
                )
            )

        word_df = pd.DataFrame([vars(s) for s in word_rows])
        if not word_df.empty:
            word_df = word_df.sort_values(
                ["score_magnitude", "frequency", "combined_score"],
                ascending=[False, False, False],
            ).reset_index(drop=True)
            word_df = word_df.head(top_n)

        return word_df, article_df
