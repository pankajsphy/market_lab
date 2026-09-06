import { useEffect, useRef, type RefObject } from "react";
// Same import path react-plotly.js itself uses internally (see its
// dist/index.mjs: `import Plotly from "plotly.js/dist/plotly"`) -- the
// pre-built, browser-ready bundle. Importing the bare "plotly.js"
// specifier instead resolves to the raw, un-bundled source tree (all
// individual trace-type modules), which broke the production build:
// Rolldown then has to resolve trace types like `image` that pull in
// Node's `buffer` module, unlike this already-bundled file. Typed via
// `plotly-dist.d.ts` (no declaration exists for this exact subpath).
import Plotly from "plotly.js/dist/plotly";

// react-plotly.js's `useResizeHandler` only reacts to actual SIZE changes
// (via ResizeObserver) -- scrolling an ancestor container doesn't change
// the plot's size, so Plotly's own internally-cached geometry can go
// stale as the page scrolls. `Plotly.Plots.resize()` forces a full
// recompute, keeping that geometry fresh regardless of scroll position.
//
// Takes the SAME `graphDivRef` `useCrosshair` uses (rather than managing
// its own) -- `<Plot onInitialized>` only accepts one callback, and both
// hooks need the graph div reference for their own reasons.
// `useResizeHandler` on react-plotly.js's <Plot> redraws on **window**
// resize. That misses the case where the plot's own container changes size
// while the window doesn't -- opening the Ask Claude panel beside a full-size
// chart, for instance: the container shrinks, no window resize fires, and
// Plotly keeps painting at the old width. The SVG then overhangs its box and
// draws over whatever is next to it (measured: a 1468px SVG in a 1076px
// container).
//
// A ResizeObserver on the graph div itself catches every case, window resizes
// included, and `Plotly.Plots.resize` is idempotent so the overlap with
// <Plot>'s own handler costs nothing.
// Resizes the plot whenever its container changes size.
//
// `container` is a state-held node, not a ref, and that is the whole point:
// the wrapper only mounts once the figure has loaded (ChartView renders a
// "Loading chart…" placeholder until then), so an effect keyed on a ref runs
// once against `null` and never again -- it observes nothing and fails
// silently. A callback ref re-runs this effect when the node actually appears.
export function useContainerResize(
  container: HTMLElement | null,
  graphDivRef: RefObject<HTMLElement | null>,
) {
  useEffect(() => {
    const el = container;
    if (!el || typeof ResizeObserver === "undefined") return;

    let frame: number | null = null;
    const observer = new ResizeObserver(() => {
      // Coalesced into a frame: a flex reflow fires several entries, and
      // Plotly's resize is a full geometry recompute.
      if (frame !== null) return;
      frame = window.requestAnimationFrame(() => {
        frame = null;
        if (graphDivRef.current) Plotly.Plots.resize(graphDivRef.current);
      });
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
      if (frame !== null) window.cancelAnimationFrame(frame);
    };
  }, [container, graphDivRef]);
}

export function useScrollRefresh(graphDivRef: RefObject<HTMLElement | null>) {
  const rafRef = useRef<number | null>(null);

  useEffect(() => {
    const handleScroll = () => {
      if (rafRef.current !== null) return;
      rafRef.current = window.requestAnimationFrame(() => {
        rafRef.current = null;
        if (graphDivRef.current) {
          Plotly.Plots.resize(graphDivRef.current);
        }
      });
    };
    // `capture: true` -- scroll events don't bubble, but they DO
    // propagate during the capture phase, so this catches scrolling on
    // ANY ancestor scrollable element (e.g. `.multi-timeframe-view`), not
    // just the window itself.
    window.addEventListener("scroll", handleScroll, true);
    return () => {
      window.removeEventListener("scroll", handleScroll, true);
      if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current);
    };
  }, [graphDivRef]);
}
