import { useEffect, useState } from "react";
import { fetchHoldings } from "./api";

// Tickers with an open position, for the Symbol field's autocomplete
// suggestions -- a quick way to pick a stock you actually hold, without
// giving up free-text entry for anything else.
export function useOpenTickers(): string[] {
  const [tickers, setTickers] = useState<string[]>([]);

  useEffect(() => {
    let cancelled = false;
    fetchHoldings()
      .then((holdings) => {
        if (cancelled) return;
        const open = holdings.filter((h) => h.status === "Open").map((h) => h.ticker);
        setTickers([...new Set(open)].sort());
      })
      .catch(() => {
        if (!cancelled) setTickers([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return tickers;
}
