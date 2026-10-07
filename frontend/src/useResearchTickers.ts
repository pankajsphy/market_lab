import { useEffect, useState } from "react";
import { fetchHoldings, fetchWatchlist } from "./api";

export interface TickerChoice {
  ticker: string;
  /** Why it is being offered — shown as a group label in the picker. */
  source: "held" | "watchlist";
  market: string;
}

// The tickers worth offering on the research page: everything held, then
// everything watched.
//
// **Held first, and separately labelled.** A position you own is a different
// kind of candidate from a name you are only watching, and collapsing the two
// into one alphabetical list buries the handful you actually have money in.
//
// **Option contracts are excluded**, for the same reason `useOpenTickers`
// excludes them: NFLX261002P69000 is a contract, not an underlying, and every
// research path would fetch bars for a symbol that does not exist.
//
// Either source failing leaves the other usable — the picker is a shortcut,
// never a restriction, so a degraded list is better than a broken control.
export function useResearchTickers(): TickerChoice[] {
  const [choices, setChoices] = useState<TickerChoice[]>([]);

  useEffect(() => {
    let cancelled = false;

    void Promise.allSettled([fetchHoldings(), fetchWatchlist()]).then(([held, watched]) => {
      if (cancelled) return;

      const out: TickerChoice[] = [];
      const seen = new Set<string>();

      if (held.status === "fulfilled") {
        for (const h of held.value) {
          if (h.status !== "Open" || h.contract || seen.has(h.ticker)) continue;
          seen.add(h.ticker);
          out.push({ ticker: h.ticker, source: "held", market: "" });
        }
      }
      if (watched.status === "fulfilled") {
        for (const t of watched.value.tickers) {
          if (seen.has(t.ticker)) continue;
          seen.add(t.ticker);
          out.push({ ticker: t.ticker, source: "watchlist", market: t.market });
        }
      }
      setChoices(out);
    });

    return () => { cancelled = true; };
  }, []);

  return choices;
}
