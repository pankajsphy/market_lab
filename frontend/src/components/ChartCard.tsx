import { useEffect, useRef, useState } from "react";
import ChartView from "./ChartView";
import IndicatorPanel from "./IndicatorPanel";
import SymbolInput from "./SymbolInput";
import type { ChartCardConfig } from "../types";

const KTYPE_OPTIONS = ["daily", "4h", "1h", "30min", "15min", "5min", "1min"];
const INDICATOR_KTYPE_OPTIONS = ["", ...KTYPE_OPTIONS];

// Coarser timeframes need a longer calendar span to show a useful number of
// bars; finer ones would take forever to fetch at the same lookback. Carried
// over from the Multi-Timeframe panel this card replaces.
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
  card: ChartCardConfig;
  /** The tab's symbol, used whenever this card hasn't pinned its own. */
  tabSymbol: string;
  onChange: (fields: Partial<ChartCardConfig>) => void;
  onDelete: () => void;
  onMove: (direction: -1 | 1) => void;
}

// One chart plus its own controls, as a resizable card on the dashboard
// grid. All of its configuration lives in the `card` prop rather than local
// state: cards can be deleted and reordered, and local state would be
// destroyed on unmount, so deleting card 2 would silently reset card 3.
export default function ChartCard({ card, tabSymbol, onChange, onDelete, onMove }: Props) {
  const [showSettings, setShowSettings] = useState(false);
  // Kept local while typing so each keystroke doesn't fire a save; committed
  // on submit, the same convention as the old Chart Explorer form.
  const [symbolDraft, setSymbolDraft] = useState(card.symbol ?? "");
  const frameRef = useRef<HTMLElement | null>(null);

  const symbol = card.symbol ?? tabSymbol;

  useEffect(() => {
    setSymbolDraft(card.symbol ?? "");
  }, [card.symbol]);

  // Native CSS resize fires no event, so the size is read back off the
  // element once the drag ends. Without this the card would reset on every
  // reload -- which is exactly what the Multi-Timeframe panels did.
  //
  // Height is a plain pixel value, but width is snapped to a whole number of
  // grid columns: a grid item is stretched to its `1fr` track, so an inline
  // width can only shrink it within one column, never widen it across two.
  // Snapping to a span is what makes dragging wider actually work.
  useEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;

    const persist = () => {
      const rect = frame.getBoundingClientRect();
      const height = Math.round(rect.height);
      let width = card.width;

      const grid = frame.parentElement;
      if (grid) {
        const styles = getComputedStyle(grid);
        // Resolved to real pixels, e.g. "480px 480px 480px" -- one entry per
        // column, however the `auto-fill` template worked out at this width.
        const tracks = styles.gridTemplateColumns
          .split(" ")
          .map(Number.parseFloat)
          .filter((n) => !Number.isNaN(n));
        const gap = Number.parseFloat(styles.columnGap) || 0;

        if (tracks.length > 0) {
          let best = 1;
          let bestDelta = Number.POSITIVE_INFINITY;
          for (let span = 1; span <= tracks.length; span += 1) {
            const spanned =
              tracks.slice(0, span).reduce((sum, t) => sum + t, 0) + gap * (span - 1);
            const delta = Math.abs(spanned - rect.width);
            if (delta < bestDelta) {
              bestDelta = delta;
              best = span;
            }
          }
          width = best;
        }
      }

      // The browser writes an inline width while dragging. The span owns
      // width from here, so clear it or the two fight and the card snaps
      // back to the dragged pixel value on the next render.
      frame.style.width = "";

      if (height > 0 && (height !== card.height || width !== card.width)) {
        onChange({ height, width });
      }
    };

    frame.addEventListener("mouseup", persist);
    return () => frame.removeEventListener("mouseup", persist);
  }, [card.height, card.width, onChange]);

  const toggleIndicator = (id: string) => {
    const next = new Set(card.indicators);
    if (next.has(id)) {
      next.delete(id);
    } else {
      next.add(id);
    }
    onChange({ indicators: [...next] });
  };

  const changeKtype = (ktype: string) => {
    onChange({ ktype, lookback_days: DEFAULT_LOOKBACK_BY_KTYPE[ktype] ?? 180 });
  };

  return (
    <section
      className="chart-card"
      style={{ height: `${card.height}px`, gridColumn: `span ${card.width}` }}
      ref={frameRef}
    >
      <header className="chart-card-header">
        <span className="chart-card-title">
          {symbol}
          <span className="chart-card-ktype">{card.ktype}</span>
          {card.symbol === null && <span className="chart-card-inherited">follows tab</span>}
        </span>
        <div className="chart-card-actions">
          <button type="button" onClick={() => onMove(-1)} title="Move left">←</button>
          <button type="button" onClick={() => onMove(1)} title="Move right">→</button>
          <button
            type="button"
            className={showSettings ? "active" : undefined}
            onClick={() => setShowSettings((prev) => !prev)}
            title="Settings"
          >
            ⚙
          </button>
          <button type="button" onClick={onDelete} title="Delete card">✕</button>
        </div>
      </header>

      <div className="chart-card-body">
        {showSettings && (
          <aside className="chart-card-settings">
            <form
              className="symbol-form"
              onSubmit={(event) => {
                event.preventDefault();
                // Empty releases the card back to following the tab.
                onChange({ symbol: symbolDraft.trim().toUpperCase() });
              }}
            >
              <div className="field">
                <label htmlFor={`symbol-${card.id}`}>Symbol (blank follows tab)</label>
                <SymbolInput
                  id={`symbol-${card.id}`}
                  value={symbolDraft}
                  onChange={setSymbolDraft}
                  onCommit={(ticker) => onChange({ symbol: ticker })}
                  placeholder={tabSymbol}
                />
              </div>
              <label>
                Timeframe
                <select value={card.ktype} onChange={(event) => changeKtype(event.target.value)}>
                  {KTYPE_OPTIONS.map((option) => (
                    <option key={option} value={option}>{option}</option>
                  ))}
                </select>
              </label>
              <label>
                Indicator Timeframe
                <select
                  value={card.indicator_ktype}
                  onChange={(event) => onChange({ indicator_ktype: event.target.value })}
                >
                  {INDICATOR_KTYPE_OPTIONS.map((option) => (
                    <option key={option || "same"} value={option}>{option || "(same as chart)"}</option>
                  ))}
                </select>
              </label>
              <label>
                Lookback (days)
                <input
                  type="number"
                  min={3}
                  value={card.lookback_days}
                  onChange={(event) => onChange({ lookback_days: Number(event.target.value) })}
                />
              </label>
              <button type="submit">Apply symbol</button>
            </form>
            <IndicatorPanel selected={new Set(card.indicators)} onToggle={toggleIndicator} />
          </aside>
        )}
        <div className="chart-card-chart">
          <ChartView
            symbol={symbol}
            ktype={card.ktype}
            lookbackDays={card.lookback_days}
            indicatorIds={card.indicators}
            indicatorKtype={card.indicator_ktype}
          />
        </div>
      </div>
    </section>
  );
}
