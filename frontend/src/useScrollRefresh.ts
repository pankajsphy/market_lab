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
