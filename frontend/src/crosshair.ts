import { useCallback, useRef } from "react";
import type { PlotHoverEvent, PlotMouseEvent } from "plotly.js";

// A full-height vertical line that tracks the cursor across every stacked
// subchart panel (see ChartView.tsx for why this can't just be Plotly's
// native x-axis spike -- that's confined to whichever single panel it
// belongs to).
//
// Implemented as a plain absolutely-positioned HTML overlay, moved by
// directly mutating its DOM style on each hover event -- NOT via React
// state feeding into a Plotly `shapes` entry (tried first). That approach
// caused visible flicker: every hover tick set state, which produced a
// new `layout` object, which forced react-plotly.js's <Plot> (a
// PureComponent) to run a FULL `Plotly.react()` relayout -- recomputing
// margins, axis ticks, everything -- just to move one line. A plain DOM
// element's `left` style is a direct, synchronous paint with no React
// re-render and no Plotly relayout involved, which is the same technique
// Plotly's own native spike lines use internally (and why THEY don't
// flicker).
//
// `overlayRef` must be attached to a `position: absolute` element whose
// nearest positioned ancestor exactly bounds the plot (see the
// `.chart-plot-container` wrapper in ChartView.tsx/PortfolioPerformanceChart.tsx).
export function useCrosshair() {
  const overlayRef = useRef<HTMLDivElement | null>(null);

  const onHover = useCallback((event: Readonly<PlotHoverEvent>) => {
    const overlay = overlayRef.current;
    const container = overlay?.parentElement;
    const mouseEvent = event.event;
    if (!overlay || !container || !mouseEvent) return;
    const rect = container.getBoundingClientRect();
    overlay.style.left = `${mouseEvent.clientX - rect.left}px`;
    overlay.style.visibility = "visible";
  }, []);

  const onUnhover = useCallback((_event: Readonly<PlotMouseEvent>) => {
    if (overlayRef.current) overlayRef.current.style.visibility = "hidden";
  }, []);

  const resetCrosshair = useCallback(() => {
    if (overlayRef.current) overlayRef.current.style.visibility = "hidden";
  }, []);

  return { overlayRef, onHover, onUnhover, resetCrosshair };
}
