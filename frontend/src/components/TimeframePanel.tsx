import { useState } from "react";
import { Panel, PanelGroup, PanelResizeHandle } from "react-resizable-panels";
import IndicatorPanel from "./IndicatorPanel";
import ChartView from "./ChartView";

const KTYPE_OPTIONS = ["daily", "4h", "1h", "30min", "15min", "5min", "1min"];
// "" means "same as this panel's own Timeframe" -- see App.tsx's single-chart
// view for the same convention.
const INDICATOR_KTYPE_OPTIONS = ["", ...KTYPE_OPTIONS];

// Coarser timeframes need a longer calendar span to show a useful number
// of bars; finer ones would take forever to fetch/render at the same
// lookback, so each gets its own sensible default. Switching Timeframe
// resets Lookback to the new one's default -- still freely editable
// afterward. 4h/30min aren't explicitly specified by the user; interpolated
// to keep the sequence monotonically decreasing.
const DEFAULT_LOOKBACK_BY_KTYPE: Record<string, number> = {
  daily: 180,
  "4h": 45,
  "1h": 20,
  "30min": 15,
  "15min": 10,
  "5min": 5,
  "1min": 3,
};

interface Props {
  symbol: string;
  label: string;
  defaultKtype: string;
  defaultSelected: string[];
}

// One independent chart + its own timeframe/indicator controls -- used
// three times (side by side vertically) by MultiTimeframeView so each can be
// on a different timeframe with a completely separate indicator selection.
// Only `symbol` is shared with siblings (passed down from the parent); every
// other control here is local state, deliberately not lifted up.
export default function TimeframePanel({ symbol, label, defaultKtype, defaultSelected }: Props) {
  const [ktype, setKtype] = useState(defaultKtype);
  const [indicatorKtype, setIndicatorKtype] = useState("");
  const [lookbackDays, setLookbackDays] = useState(DEFAULT_LOOKBACK_BY_KTYPE[defaultKtype] ?? 180);
  const [selected, setSelected] = useState<Set<string>>(new Set(defaultSelected));

  const handleKtypeChange = (newKtype: string) => {
    setKtype(newKtype);
    setLookbackDays(DEFAULT_LOOKBACK_BY_KTYPE[newKtype] ?? 180);
  };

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

  return (
    // Plain wrapper carrying the vertical resize/height CSS (see
    // .timeframe-panel in App.css) -- NOT applied directly to <PanelGroup>
    // below, since that sets its own inline `height: 100%`, which would
    // silently override a CSS class's height/resize properties on the
    // same element.
    <section className="timeframe-panel">
      <PanelGroup direction="horizontal" autoSaveId={`timeframe-panel-${label}`}>
        <Panel defaultSize={30} minSize={15} maxSize={50}>
          <aside className="timeframe-panel-sidebar">
            <h2>{label}</h2>
            <div className="symbol-form">
              <label>
                Timeframe
                <select value={ktype} onChange={(event) => handleKtypeChange(event.target.value)}>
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
            </div>
            <IndicatorPanel selected={selected} onToggle={toggleIndicator} />
          </aside>
        </Panel>
        <PanelResizeHandle className="resize-handle resize-handle-horizontal" />
        <Panel>
          <div className="timeframe-panel-chart">
            <ChartView
              symbol={symbol}
              ktype={ktype}
              lookbackDays={lookbackDays}
              indicatorIds={[...selected]}
              indicatorKtype={indicatorKtype}
            />
          </div>
        </Panel>
      </PanelGroup>
    </section>
  );
}
