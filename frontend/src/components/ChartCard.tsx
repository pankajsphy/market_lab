import { useEffect, useRef } from "react";
import ChartView from "./ChartView";
import type { ChartCardConfig } from "../types";

interface Props {
  card: ChartCardConfig;
  /** The tab's symbol, used whenever this card hasn't pinned its own. */
  tabSymbol: string;
  /** Selected cards are the target of the tab's shared settings bar. */
  selected: boolean;
  /** Auto-refresh counter for this card; forwarded to the chart. */
  refreshToken: number;
  onSelect: () => void;
  onChange: (fields: Partial<ChartCardConfig>) => void;
  onDelete: () => void;
  onMove: (direction: -1 | 1) => void;
}

// One chart as a resizable card on the dashboard grid. All of its
// configuration lives in the `card` prop rather than local state: cards can
// be deleted and reordered, and local state would be destroyed on unmount,
// so deleting card 2 would silently reset card 3.
//
// The card no longer carries its own settings panel -- editing happens in
// the tab's single `CardSettingsBar`, which acts on whichever card is
// selected. This card only reports that it was clicked.
export default function ChartCard({
  card, tabSymbol, selected, refreshToken, onSelect, onChange, onDelete, onMove,
}: Props) {
  const frameRef = useRef<HTMLElement | null>(null);

  const symbol = card.symbol ?? tabSymbol;

  // Opened as a real browser tab, not an in-page overlay: that's what allows
  // dragging it to a second monitor or flicking between charts with the
  // browser's own tab switching.
  const openFullSize = () => window.open(`/chart/${card.id}`, "_blank", "noopener");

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

  return (
    <section
      className={selected ? "chart-card selected" : "chart-card"}
      style={{ height: `${card.height}px`, gridColumn: `span ${card.width}` }}
      ref={frameRef}
      onMouseDown={onSelect}
    >
      {/* Double-click lives on the header, NOT the card: inside the plot,
          double-click is Plotly's own "reset axes" gesture, and hijacking it
          would make the zoom un-resettable. */}
      <header className="chart-card-header" onDoubleClick={openFullSize}>
        <span className="chart-card-title">
          {symbol}
          <span className="chart-card-ktype">{card.ktype}</span>
          {card.symbol === null && <span className="chart-card-inherited">follows tab</span>}
        </span>
        <div className="chart-card-actions">
          <button type="button" onClick={() => onMove(-1)} title="Move left">←</button>
          <button type="button" onClick={() => onMove(1)} title="Move right">→</button>
          <button type="button" onClick={openFullSize} title="Open full size in a new tab">⤢</button>
          <button type="button" onClick={onDelete} title="Delete card">✕</button>
        </div>
      </header>

      <div className="chart-card-body">
        <div className="chart-card-chart">
          <ChartView
            symbol={symbol}
            ktype={card.ktype}
            lookbackDays={card.lookback_days}
            indicatorIds={card.indicators}
            indicatorKtype={card.indicator_ktype}
            refreshToken={refreshToken}
          />
        </div>
      </div>
    </section>
  );
}
