import { useState } from "react";
import ClaudeChat from "../components/ClaudeChat";
import ResearchNotes from "../components/ResearchNotes";
import ShortInterest from "../components/ShortInterest";
import TickerBrief from "../components/TickerBrief";
import WaveEntries from "../components/WaveEntries";
import WordCloud from "../components/WordCloud";
import { useResearchTickers } from "../useResearchTickers";

// Everything about one ticker, on one page.
//
// **Its own route rather than a panel on Analysis.** The research panel used
// to live inside `.claude-panel`, which caps at 900px and 70vh — fine for a
// chat box, wrong for a structured brief with tables. This page spends the
// full width: the documents get a readable column, the supporting measurements
// sit beside them instead of pushing them off screen.
//
// The ticker is picked once, at the top, and every panel below follows it.

export default function ResearchPage() {
  const [ticker, setTicker] = useState("");
  const [notesKey, setNotesKey] = useState(0);
  const choices = useResearchTickers();
  const symbol = ticker.trim().toUpperCase() || null;

  const held = choices.filter((c) => c.source === "held");
  const watched = choices.filter((c) => c.source === "watchlist");

  return (
    <div className="research-page">
      <header className="research-bar">
        <label htmlFor="research-symbol">Ticker</label>
        {/* A select for the two lists that matter, and a free-text field
            beside it — the list is a shortcut, never a restriction, so an
            unlisted name is still researchable. */}
        <select
          id="research-symbol"
          value={choices.some((c) => c.ticker === symbol) ? symbol ?? "" : ""}
          onChange={(e) => setTicker(e.target.value)}
        >
          <option value="">Choose…</option>
          {held.length > 0 && (
            <optgroup label="Held">
              {held.map((c) => <option key={c.ticker} value={c.ticker}>{c.ticker}</option>)}
            </optgroup>
          )}
          {watched.length > 0 && (
            <optgroup label="Watchlist">
              {watched.map((c) => (
                <option key={c.ticker} value={c.ticker}>
                  {c.ticker}{c.market ? ` · ${c.market}` : ""}
                </option>
              ))}
            </optgroup>
          )}
        </select>
        <input
          aria-label="Or type any ticker"
          placeholder="or type any ticker…"
          value={ticker}
          onChange={(e) => setTicker(e.target.value)}
        />
        {!symbol && <span className="hint">pick or type one — every panel below follows it</span>}
      </header>

      {!symbol ? (
        <p className="hint research-empty">
          Choose a ticker to gather its timeframe ladder, measured setup edges,
          structure, news and prior research.
        </p>
      ) : (
        <div className="research-grid">
          {/* The documents: the standing read, then the conversation. */}
          <div className="research-main">
            <TickerBrief symbol={symbol} onSaved={() => setNotesKey((n) => n + 1)} />
            <section className="research-chat">
              <ClaudeChat
                mode="research"
                onTurnFinished={() => setNotesKey((n) => n + 1)}
                scope={`research.${symbol}`}
                symbol={symbol}
                placeholder="Ask about this ticker…"
                contextLabel={`research on ${symbol}`}
              />
            </section>
          </div>

          {/* The measurements the documents argue from. */}
          <aside className="research-side">
            <WordCloud symbol={symbol} />
            <ShortInterest symbol={symbol} />
            <WaveEntries symbol={symbol} />
            <ResearchNotes symbol={symbol} refreshKey={notesKey} />
          </aside>
        </div>
      )}
    </div>
  );
}
