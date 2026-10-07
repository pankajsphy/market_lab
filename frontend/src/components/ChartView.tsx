import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Plot from "react-plotly.js";
import type { ModeBarDefaultButtons } from "plotly.js";
import { fetchChart } from "../api";
import { useCrosshair } from "../crosshair";
import { useDrawnAnnotations } from "../useDrawnAnnotations";
import { useContainerResize, useScrollRefresh } from "../useScrollRefresh";
import type { PlotlyFigure } from "../types";
import { themedLayout } from "../chartTheme";
import { useTheme } from "../useTheme";

interface Props {
  symbol: string;
  ktype: string;
  lookbackDays: number;
  indicatorIds: string[];
  indicatorKtype?: string;
  /** Bumped by the dashboard's auto-refresh to force a refetch of the same
   *  chart. Any change to it re-runs the fetch effect. */
  refreshToken?: number;
}

// Modebar draw tools: freehand lines/shapes the user can draw directly on
// the chart. Plotly ships these natively -- see the plan doc for why this
// was chosen over migrating charting libraries.
const DRAW_MODEBAR_BUTTONS: ModeBarDefaultButtons[] = [
  "drawline",
  "drawopenpath",
  "drawclosedpath",
  "drawcircle",
  "drawrect",
  "eraseshape",
];

// Hoisted to a stable reference (never depends on props/state). react-
// plotly.js's <Plot> is a PureComponent -- a new `config` object here on
// every render would defeat its shallow prop comparison for no reason,
// same concern as the `layout` object memoized below.
const PLOT_CONFIG = {
  responsive: true,
  modeBarButtonsToAdd: DRAW_MODEBAR_BUTTONS,
  edits: { shapePosition: true, annotationPosition: true, annotationText: true },
  // Mouse wheel zooms the chart under the cursor. Note the trade-off this
  // buys: the wheel no longer scrolls the *page* while the pointer is over a
  // plot, and on a dashboard of tall cards the plots are most of the
  // viewport. Scroll using the gaps between cards, the scrollbar, or the
  // keyboard; double-click a plot to reset its zoom.
  //
  // Independent of `useScrollRefresh`, which listens for `scroll` (not
  // `wheel`) to keep Plotly's cached geometry fresh as the page moves.
  scrollZoom: true,
};

export default function ChartView({
  symbol, ktype, lookbackDays, indicatorIds, indicatorKtype, refreshToken = 0,
}: Props) {
  const [figure, setFigure] = useState<PlotlyFigure | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const graphDivRef = useRef<HTMLElement | null>(null);
  // State, not a ref: the wrapper only mounts once the figure has loaded, and
  // a ref wouldn't re-run the observer effect when it finally appears.
  const [plotContainer, setPlotContainer] = useState<HTMLDivElement | null>(null);
  const onInitialized = useCallback((_figure: unknown, graphDiv: HTMLElement) => {
    graphDivRef.current = graphDiv;
  }, []);
  const { overlayRef, onHover, onUnhover, resetCrosshair } = useCrosshair();
  useScrollRefresh(graphDivRef);
  useContainerResize(plotContainer, graphDivRef);
  const {
    userShapes,
    userAnnotations,
    setIndicatorCounts,
    handleUpdate,
    handleChartClick,
    armAddNote,
    cancelAddNote,
    addingNote,
    clearDrawings,
    status,
  } = useDrawnAnnotations(symbol, ktype);

  // indicatorIds is a new array reference on every render, so effects key
  // off its joined string form -- otherwise this would refetch every render.
  const indicatorKey = indicatorIds.join(",");

  useEffect(() => {
    if (!symbol) return;
    let cancelled = false;

    setLoading(true);
    setError(null);
    fetchChart({
      symbol,
      ktype,
      lookbackDays,
      indicatorIds: indicatorKey ? indicatorKey.split(",") : [],
      indicatorKtype,
    })
      .then((fig) => {
        if (!cancelled) {
          setFigure(fig);
          resetCrosshair();
          // Record where "backend-drawn" ends for THIS figure, before the
          // user's own shapes/notes get merged in below -- see
          // useDrawnAnnotations.ts for why this boundary matters.
          setIndicatorCounts(
            (fig.layout.shapes as unknown[] | undefined)?.length ?? 0,
            (fig.layout.annotations as unknown[] | undefined)?.length ?? 0,
          );
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol, ktype, lookbackDays, indicatorKey, indicatorKtype, refreshToken, resetCrosshair, setIndicatorCounts]);

  // Merge onto the figure's own shapes/annotations (zone rectangles, order
  // blocks, etc.) rather than replacing them -- the user's drawings are
  // additive. Memoized: react-plotly.js's <Plot> is a PureComponent, so as
  // long as this stays the SAME reference when nothing relevant changed,
  // an unrelated parent re-render won't make it redraw. That matters here
  // specifically: `onUpdate` (wired below) fires on every redraw and can
  // update state in useDrawnAnnotations.ts -- a fresh `layout` object from
  // an unrelated re-render would otherwise trigger another redraw, firing
  // `onUpdate` again, forever. (The crosshair line is deliberately NOT
  // part of this object -- see crosshair.ts for why: merging its position
  // in here on every mouse-move was the very thing causing that problem.)
  const { resolved: theme } = useTheme();
  const layout = useMemo(() => {
    if (!figure) return null;
    const existingShapes = (figure.layout.shapes as unknown[] | undefined) ?? [];
    const existingAnnotations = (figure.layout.annotations as unknown[] | undefined) ?? [];
    // Drop the backend's own fixed height/width: this component always
    // renders inside a container sized by CSS (see `useResizeHandler`
    // below), and re-asserting an explicit height on every redraw fights
    // that -- Plotly reverts to the backend's "natural" height, which can
    // be much taller than the actual container (e.g. one of three stacked
    // panels in Multi-Timeframe) and gets clipped, hiding whatever's
    // lowest -- typically the Volume subchart.
    const { height: _height, width: _width, ...restLayout } = figure.layout;
    return themedLayout({
      ...restLayout,
      autosize: true,
      shapes: [...existingShapes, ...userShapes],
      annotations: [...existingAnnotations, ...userAnnotations],
    }, theme);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [figure, userShapes, userAnnotations, theme]);

  if (error) {
    return <p className="error">{error}</p>;
  }
  // Only the FIRST load blocks. A refresh keeps the existing figure mounted:
  // swapping in a placeholder would unmount the <Plot>, and Plotly's pan/zoom
  // state lives on that DOM node -- so an auto-refresh would reset the view
  // on every tick no matter what `uirevision` says.
  if (!figure || !layout) {
    return <p>Loading chart…</p>;
  }

  return (
    <div className="chart-with-toolbar">
      <div className="chart-toolbar">
        <button type="button" className={addingNote ? "tab active" : "tab"} onClick={addingNote ? cancelAddNote : armAddNote}>
          {addingNote ? "Click chart to place note…" : "Add Note"}
        </button>
        <button type="button" onClick={clearDrawings}>
          Clear my drawings
        </button>
        {loading && <span className="save-status">Updating…</span>}
        {status !== "idle" && <span className="save-status">{status === "saving" ? "Saving…" : "Saved"}</span>}
      </div>
      <div className="chart-plot-container" ref={setPlotContainer}>
        <Plot
          data={figure.data as never}
          layout={layout}
          style={{ width: "100%", height: "100%" }}
          useResizeHandler
          config={PLOT_CONFIG}
          onHover={onHover}
          onUnhover={onUnhover}
          // react-plotly.js's Figure.layout type resolves to `unknown`
          // under this project's tsconfig (see useDrawnAnnotations.ts) --
          // cast at this one prop boundary, same as `data={figure.data as
          // never}` above.
          onUpdate={handleUpdate as never}
          onClick={handleChartClick}
          onInitialized={onInitialized}
        />
        <div ref={overlayRef} className="crosshair-overlay" />
      </div>
    </div>
  );
}
