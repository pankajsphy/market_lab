import { useEffect, useState } from "react";
import { fetchHoldings } from "./api";

// Tickers with an open position, for the Symbol field's autocomplete
// suggestions -- a quick way to pick a stock you actually hold, without
// giving up free-text entry for anything else.
//
// **Option contracts are excluded.** Holding NFLX261002P69000 does not make
// it a symbol you can chart, analyse or look options up on -- it is a
// contract, not an underlying, and every one of those paths would fetch bars
// for a symbol that does not exist. `contract` is non-null exactly for
// options, so that is the filter rather than a regex over the ticker.
export function useOpenTickers(): string[] {
  const [tickers, setTickers] = useState<string[]>([]);

  useEffect(() => {
    let cancelled = false;
    fetchHoldings()
      .then((holdings) => {
        if (cancelled) return;
        const open = holdings
          .filter((h) => h.status === "Open" && !h.contract)
          .map((h) => h.ticker);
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
