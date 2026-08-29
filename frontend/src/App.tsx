import { useState, type FormEvent } from "react";
import { Panel, PanelGroup, PanelResizeHandle } from "react-resizable-panels";
import IndicatorPanel from "./components/IndicatorPanel";
import ChartView from "./components/ChartView";
import MultiTimeframeView from "./components/MultiTimeframeView";
import PortfolioView from "./components/PortfolioView";
import SymbolInput from "./components/SymbolInput";
import "./App.css";

const KTYPE_OPTIONS = ["daily", "4h", "1h", "30min", "15min", "5min"];
// "" means "same as the main chart's Timeframe" -- the default, and the
// only option that skips the extra backend fetch for sub-chart indicators.
const INDICATOR_KTYPE_OPTIONS = ["", ...KTYPE_OPTIONS];

function App() {
  const [activeView, setActiveView] = useState<"single" | "multi" | "portfolio">("single");

  // 4DX.AX by default -- like any .AX symbol, it routes through yfinance,
  // not the Moomoo/Futu OpenD gateway, so the chart loads even when OpenD
  // isn't running (NASDAQ symbols like AAPL need OpenD; see
  // data.router.get_ohlcv).
  const [symbolInput, setSymbolInput] = useState("4DX.AX");
  const [symbol, setSymbol] = useState("4DX.AX");
  const [ktype, setKtype] = useState("daily");
  const [indicatorKtype, setIndicatorKtype] = useState("");
  const [lookbackDays, setLookbackDays] = useState(90);
  // "volume" is included by default so existing users don't lose the
  // always-on Volume panel they're used to -- it's a real, uncheckable
  // toggle now, just pre-selected. The four Marubozu/Engulfing patterns
  // join it as the price-action reads worth seeing on every chart; all of
  // these are ordinary toggles, so any of them can be unticked.
  const [selected, setSelected] = useState<Set<string>>(
    new Set([
      "structure",
      "volume",
      "bullish_marubozu",
      "bearish_marubozu",
      "bullish_engulfing",
      "bearish_engulfing",
      "volume_delta",
    ]),
  );

  const toggleIndicator = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  const commitSymbol = (raw: string) => {
    const trimmed = raw.trim().toUpperCase();
    if (trimmed) setSymbol(trimmed);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    commitSymbol(symbolInput);
  };

  // Picking a ticker from the dropdown loads it straight away -- it's an
  // explicit choice, so making it wait for the Load button looked like the
  // dropdown had done nothing. Typed text still waits for submit, since
  // every keystroke would otherwise fire a chart request.
  const handleSymbolPicked = (ticker: string) => {
    setSymbolInput(ticker);
    commitSymbol(ticker);
  };

  return (
    <div className="app-root">
      <nav className="tab-bar">
        <h1>market_lab explorer</h1>
        <button
          type="button"
          className={activeView === "single" ? "tab active" : "tab"}
          onClick={() => setActiveView("single")}
        >
          Chart Explorer
        </button>
        <button
          type="button"
          className={activeView === "multi" ? "tab active" : "tab"}
          onClick={() => setActiveView("multi")}
        >
          Multi-Timeframe Analysis
        </button>
        <button
          type="button"
          className={activeView === "portfolio" ? "tab active" : "tab"}
          onClick={() => setActiveView("portfolio")}
        >
          Portfolio
        </button>
      </nav>

      {activeView === "single" ? (
        <PanelGroup direction="horizontal" autoSaveId="chart-explorer-layout" className="app-layout">
          <Panel defaultSize={20} minSize={12} maxSize={40}>
            <aside className="sidebar">
              <form onSubmit={handleSubmit} className="symbol-form">
                {/* Caption is a sibling <label htmlFor>, not a wrapper: a
                    <label> forwards clicks inside it to its control, which
                    made SymbolInput's dropdown options unselectable. The
                    <select> fields below can safely wrap, having no popup. */}
                <div className="field">
                  <label htmlFor="symbol-input">Symbol</label>
                  <SymbolInput
                    id="symbol-input"
                    value={symbolInput}
                    onChange={setSymbolInput}
                    onCommit={handleSymbolPicked}
                    placeholder="AAPL, BHP.AX"
                  />
                </div>
                <label>
                  Timeframe
                  <select value={ktype} onChange={(event) => setKtype(event.target.value)}>
                    {KTYPE_OPTIONS.map((option) => (
                      <option key={option} value={option}>
                        {option}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Indicator Timeframe
                  <select value={indicatorKtype} onChange={(event) => setIndicatorKtype(event.target.value)}>
                    {INDICATOR_KTYPE_OPTIONS.map((option) => (
                      <option key={option || "same"} value={option}>
                        {option || "(same as chart)"}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Lookback (days)
                  <input
                    type="number"
                    min={10}
                    value={lookbackDays}
                    onChange={(event) => setLookbackDays(Number(event.target.value))}
                  />
                </label>
                <button type="submit">Load</button>
              </form>
              <IndicatorPanel selected={selected} onToggle={toggleIndicator} />
            </aside>
          </Panel>
          <PanelResizeHandle className="resize-handle resize-handle-horizontal" />
          <Panel>
            <main className="chart-area">
              <ChartView
                symbol={symbol}
                ktype={ktype}
                lookbackDays={lookbackDays}
                indicatorIds={[...selected]}
                indicatorKtype={indicatorKtype}
              />
            </main>
          </Panel>
        </PanelGroup>
      ) : activeView === "multi" ? (
        <MultiTimeframeView />
      ) : (
        <PortfolioView />
      )}
    </div>
  );
}

export default App;
