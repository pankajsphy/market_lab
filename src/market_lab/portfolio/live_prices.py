from typing import Dict, List, Optional

from market_lab.data import quote_provider

fetch_prices_resilient = quote_provider.fetch_prices_resilient
custom_futu_connection_status = quote_provider.futu_connection_status


def fetch_live_prices(tickers: List[str], timeout: int = 10) -> Dict[str, Optional[float]]:
    del timeout  # Handled internally by the custom provider chain.
    normalized = [str(t).strip().upper() for t in tickers]
    return fetch_prices_resilient(normalized)


def get_connection_status() -> Dict[str, object]:
    return custom_futu_connection_status()
