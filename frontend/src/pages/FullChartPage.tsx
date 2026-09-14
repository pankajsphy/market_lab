import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import CardSettingsBar from "../components/CardSettingsBar";
import ChartView from "../components/ChartView";
import ClaudeChat from "../components/ClaudeChat";
import { fetchCard, fetchTabs, updateCard } from "../api";
import { useDocumentTitle } from "../useDocumentTitle";
import type { ChartCardConfig } from "../types";

// One card's chart, filling the window.
//
// A standalone route rather than a modal so it can be opened in a real
// browser tab: the point is to put one chart on a second monitor, or flick
// between full-size charts with the browser's own tab switching, neither of
// which an in-page overlay can do. It reads the card straight from the API
// by id, so the URL is shareable and survives a reload with no dashboard
// state behind it.
export default function FullChartPage() {
  const { cardId } = useParams();
  const [card, setCard] = useState<ChartCardConfig | null>(null);
  const [askOpen, setAskOpen] = useState(false);
  // Cards that haven't pinned a symbol inherit their tab's.
  const [tabSymbol, setTabSymbol] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!cardId) return;
    let cancelled = false;
    fetchCard(cardId)
      .then(async (loaded) => {
        if (cancelled) return;
        setCard(loaded);
        // Fetched even when this card pins its own symbol -- the settings
        // bar shows the tab's ticker as the "follows tab" placeholder.
        const tabs = await fetchTabs();
        if (!cancelled) setTabSymbol(tabs.find((t) => t.id === loaded.tab_id)?.symbol ?? "");
      })
      .catch((err) => {
        if (!cancelled) setError(err.message);
      });
    return () => {
      cancelled = true;
    };
  }, [cardId]);

  // Applied locally first so toggling an indicator redraws immediately, then
  // written through -- the same card the dashboard shows, so a change made
  // here is not a separate copy.
  const patch = (fields: Partial<ChartCardConfig>) => {
    setCard((prev) => (prev ? { ...prev, ...fields } : prev));
    if (card) updateCard(card.id, fields).catch((err) => setError(err.message));
  };

  // Two full charts of the same ticker are usually two intervals, so the
  // interval is what tells those tabs apart.
  const titleSymbol = card?.symbol ?? tabSymbol;
  useDocumentTitle(titleSymbol ? `${titleSymbol} · ${card?.ktype ?? ""}`.trim() : null);

  if (error) return <p className="error">{error}</p>;
  if (!card) return <p>Loading chart…</p>;

  const symbol = card.symbol ?? tabSymbol;
  if (!symbol) return <p>Loading chart…</p>;

  return (
    <div className="full-chart-page">
      <header className="full-chart-header">
        <h1>
          {symbol}
          <span className="chart-card-ktype">{card.ktype}</span>
        </h1>
        <span className="full-chart-meta">
          {card.indicators.length} indicators · {card.lookback_days}d
          {card.indicator_ktype && ` · indicators on ${card.indicator_ktype}`}
        </span>
        <button
          type="button"
          className={askOpen ? "tab active" : "tab"}
          onClick={() => setAskOpen((prev) => !prev)}
        >
          Ask Claude
        </button>
        <Link to={`/dashboard/${card.tab_id}`} className="tab">← Dashboard</Link>
      </header>
      {/* The same settings bar the dashboard uses, minus the controls that
          need a card grid behind them (copy/paste, "to tab"). Edits write
          through to this very card, so the dashboard reflects them. */}
      <div className="dashboard-toolbar full-chart-toolbar">
        <CardSettingsBar card={card} tabSymbol={tabSymbol} onChange={patch} />
      </div>

      <div className={askOpen ? "full-chart-body with-chat" : "full-chart-body"}>
        <div className="full-chart-plot">
          <ChartView
            symbol={symbol}
            ktype={card.ktype}
            lookbackDays={card.lookback_days}
            indicatorIds={card.indicators}
            indicatorKtype={card.indicator_ktype}
          />
        </div>
        {askOpen && (
          <aside className="full-chart-chat">
            {/* Same scope as the card's dock on the dashboard, so opening a
                chart full size continues the conversation you already had
                about it rather than starting a blank one. */}
            <ClaudeChat
              scope={`card.${card.id}`}
              symbol={symbol}
              ktype={card.ktype}
              lookbackDays={card.lookback_days}
              indicators={card.indicators}
              contextLabel={`${symbol} \u00b7 ${card.ktype}`}
            />
          </aside>
        )}
      </div>
    </div>
  );
}
