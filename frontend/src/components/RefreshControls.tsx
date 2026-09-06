import { useEffect, useState } from "react";
import { isMarketOpen, marketLabel } from "../marketHours";
import { refreshMinutes } from "../useAutoRefresh";
import type { ChartCardConfig } from "../types";

interface Props {
  live: boolean;
  onToggleLive: () => void;
  onRefreshAll: () => void;
  cards: ChartCardConfig[];
  tabSymbol: string;
  lastRefreshed: Record<string, number>;
}

function ago(ts: number | undefined, now: number): string {
  if (!ts) return "—";
  const secs = Math.round((now - ts) / 1000);
  if (secs < 60) return `${secs}s ago`;
  if (secs < 3600) return `${Math.round(secs / 60)}m ago`;
  return `${Math.round(secs / 3600)}h ago`;
}

// Live-refresh state for the tab: the toggle, a manual refresh, and an
// honest read on whether anything is actually going to happen.
//
// The status line matters more than it looks. Auto-refresh is silent when it
// is doing nothing -- outside market hours there is no new data to fetch --
// and without saying so, a still chart is indistinguishable from a broken
// timer.
export default function RefreshControls({
  live, onToggleLive, onRefreshAll, cards, tabSymbol, lastRefreshed,
}: Props) {
  // Drives the "30s ago" text; one timer for the tab, not one per card.
  // Lazy initializer, and every clock read below goes through this state --
  // calling Date.now()/new Date() during render is impure and would make the
  // component render differently on two identical passes.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 15_000);
    return () => window.clearInterval(id);
  }, []);

  const symbols = [...new Set(cards.map((c) => c.symbol ?? tabSymbol).filter(Boolean))];
  const asOf = new Date(now);
  const open = symbols.filter((s) => isMarketOpen(s, asOf));
  const closed = symbols.filter((s) => !isMarketOpen(s, asOf));
  const newest = Math.max(0, ...Object.values(lastRefreshed));

  // The distinct cadences in play, e.g. "5m · 15m · 1h".
  const cadences = [...new Set(cards.map((c) => refreshMinutes(c.ktype)))]
    .sort((a, b) => a - b)
    .map((m) => (m >= 60 ? `${m / 60}h` : `${m}m`))
    .join(" · ");

  const closedMarkets = [...new Set(closed.map(marketLabel))].join("/");

  return (
    <div className="refresh-controls">
      <label className="live-toggle" title="Refresh each card on its own timeframe">
        <input type="checkbox" checked={live} onChange={onToggleLive} />
        Live
      </label>
      <button type="button" onClick={onRefreshAll} title="Refresh every card now">
        Refresh
      </button>
      <span className="refresh-status">
        {!live
          ? "paused"
          : open.length === 0
            ? `${closedMarkets || "market"} closed`
            : `${cadences} · ${ago(newest || undefined, now)}`}
      </span>
    </div>
  );
}
