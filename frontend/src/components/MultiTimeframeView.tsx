import { useState, type FormEvent } from "react";
import SymbolInput from "./SymbolInput";
import TimeframePanel from "./TimeframePanel";

// A classic top-down HTF -> LTF cascade by default -- the user can change
// each panel's own Timeframe dropdown independently afterward.
const DEFAULT_PANELS = [
  { label: "Chart 1", ktype: "daily" },
  { label: "Chart 2", ktype: "1h" },
  { label: "Chart 3", ktype: "15min" },
];

const DEFAULT_SELECTED = ["structure", "volume"];

// Three independent charts for comparing one symbol across timeframes.
// Symbol is the only thing shared between them (one form, at the top) --
// each chart's own timeframe and indicator selection is fully independent,
// via its own `TimeframePanel`.
export default function MultiTimeframeView() {
  const [symbolInput, setSymbolInput] = useState("BHP.AX");
  const [symbol, setSymbol] = useState("BHP.AX");

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = symbolInput.trim().toUpperCase();
    if (trimmed) setSymbol(trimmed);
  };

  return (
    <div className="multi-timeframe-view">
      <form onSubmit={handleSubmit} className="symbol-form multi-symbol-form">
        <label>
          Symbol
          <SymbolInput value={symbolInput} onChange={setSymbolInput} placeholder="AAPL, BHP.AX" />
        </label>
        <button type="submit">Load</button>
      </form>
      {/* Each panel below gets its OWN native resize handle (CSS `resize:
          vertical`, bottom-right corner) rather than a shared drag-budget
          between siblings (react-resizable-panels' <PanelGroup>, tried
          first) -- that model can't grow the LAST panel independently,
          since there's nothing below it to trade space with. Native
          resize has no such limit: every panel, including the last, is
          freely resizable on its own. The page scrolls
          (`.multi-timeframe-view`'s `overflow-y: auto`) to reach
          whatever total height results. */}
      <div className="timeframe-panel-stack">
        {DEFAULT_PANELS.map((panel) => (
          <TimeframePanel
            key={panel.label}
            symbol={symbol}
            label={panel.label}
            defaultKtype={panel.ktype}
            defaultSelected={DEFAULT_SELECTED}
          />
        ))}
      </div>
    </div>
  );
}
