import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Panel, PanelGroup, PanelResizeHandle } from "react-resizable-panels";
import ClaudeChat from "../components/ClaudeChat";
import ResearchNotes from "../components/ResearchNotes";
import AccumulationReport from "../components/AccumulationReport";
import ShortInterest from "../components/ShortInterest";
import TickerBrief from "../components/TickerBrief";
import WaveEntries from "../components/WaveEntries";
import WordCloud from "../components/WordCloud";
import { useResearchTickers } from "../useResearchTickers";
import { useWideViewport } from "../useWideViewport";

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
  // `?symbol=` opens the page on a ticker -- how a task's run links to the
  // brief it wrote. The field stays free to change after that.
  const [params] = useSearchParams();
  const [ticker, setTicker] = useState(params.get("symbol") ?? "");
  const [notesKey, setNotesKey] = useState(0);
  const choices = useResearchTickers();
  const wide = useWideViewport();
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
        /* Sizes persist per split via `autoSaveId` (the library's own
           localStorage), so a layout someone drags to suit their screen
           survives a reload. Below 1100px the group turns vertical rather
           than disabling: a stacked split is still worth dragging, and
           `direction` is a prop no media query can reach. */
        <PanelGroup
          direction={wide ? "horizontal" : "vertical"}
          autoSaveId={`research-split-${wide ? "wide" : "narrow"}`}
          className="research-grid"
        >
          {/* The documents: the standing read, then the conversation. */}
          <Panel defaultSize={68} minSize={30} className="research-pane">
            <PanelGroup direction="vertical" autoSaveId="research-documents">
              <Panel defaultSize={45} minSize={12} className="research-pane">
                {/* The scroll lives on a child, not on the Panel: the library
                    sets `overflow: hidden` inline on every Panel, which beats
                    any class rule, so a long brief was clipped with no way to
                    reach the rest of it. */}
                <div className="research-scroll">
                  <TickerBrief symbol={symbol} onSaved={() => setNotesKey((n) => n + 1)} />
                </div>
              </Panel>
              <PanelResizeHandle className="resize-handle resize-handle-vertical" />
              <Panel defaultSize={55} minSize={20} className="research-pane research-chat">
                <ClaudeChat
                  mode="research"
                  onTurnFinished={() => setNotesKey((n) => n + 1)}
                  scope={`research.${symbol}`}
                  symbol={symbol}
                  placeholder="Ask about this ticker…"
                  contextLabel={`research on ${symbol}`}
                />
              </Panel>
            </PanelGroup>
          </Panel>

          <PanelResizeHandle
            className={`resize-handle ${wide ? "resize-handle-horizontal" : "resize-handle-vertical"}`}
          />

          {/* The measurements the documents argue from. */}
          <Panel defaultSize={32} minSize={15} className="research-pane">
            <aside className="research-side research-scroll">
              <WordCloud symbol={symbol} />
              <ShortInterest symbol={symbol} />
              <AccumulationReport symbol={symbol} />
              <WaveEntries symbol={symbol} />
              <ResearchNotes symbol={symbol} refreshKey={notesKey} />
            </aside>
          </Panel>
        </PanelGroup>
      )}
    </div>
  );
}
