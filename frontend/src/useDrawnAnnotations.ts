import { useCallback, useEffect, useRef, useState } from "react";
import type { Annotations, PlotMouseEvent, Shape } from "plotly.js";
import { fetchChartAnnotations, saveChartAnnotations } from "./api";
import type { ChartAnnotations } from "./types";

const SAVE_DEBOUNCE_MS = 800;

export type SaveStatus = "idle" | "saving" | "saved";

// react-plotly.js's own `Figure.layout: Partial<Plotly.Layout>` type
// resolves to `unknown` under this project's tsconfig (an interop quirk
// between @types/plotly.js and @types/react-plotly.js) even though
// `Plotly.Layout` resolves fine on its own -- sidestepped with this
// minimal local shape, matching `types.ts`'s existing convention of typing
// figures loosely since they're opaque JSON anyway.
interface UpdatedFigure {
  layout: {
    shapes?: Partial<Shape>[];
    annotations?: Partial<Annotations>[];
  };
}

// Manages the user's own drawn shapes/text notes for one (symbol, ktype)
// chart: loads any saved ones on mount/symbol-or-ktype change, and keeps
// them synced to the backend as the user draws/moves/erases things.
//
// The tricky part: `figure.layout.shapes`/`.annotations` also contain
// shapes the BACKEND drew for this figure (zone rectangles, order blocks,
// etc. -- see `core/plotly_charts.py`), which should never be persisted
// as if the user drew them. (The crosshair line is a plain HTML overlay,
// not a Plotly shape at all -- see `crosshair.ts` -- so it never appears
// here to begin with.) `setIndicatorCounts` records how many shapes/
// annotations came from the backend for the currently-loaded figure;
// `handleUpdate` (wired to react-plotly.js's `onUpdate`, which fires with
// the fully-resolved current figure after any interaction) slices
// everything past that boundary and treats it as "what the user drew."
export function useDrawnAnnotations(symbol: string, ktype: string) {
  const [userShapes, setUserShapes] = useState<Partial<Shape>[]>([]);
  const [userAnnotations, setUserAnnotations] = useState<Partial<Annotations>[]>([]);
  const [status, setStatus] = useState<SaveStatus>("idle");
  const [addingNote, setAddingNote] = useState(false);

  const indicatorShapeCount = useRef(0);
  const indicatorAnnotationCount = useRef(0);
  const lastSavedRef = useRef("");
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchChartAnnotations(symbol, ktype)
      .then((data) => {
        if (cancelled) return;
        setUserShapes(data.shapes as Partial<Shape>[]);
        setUserAnnotations(data.annotations as Partial<Annotations>[]);
        lastSavedRef.current = JSON.stringify(data);
      })
      .catch(() => {
        if (cancelled) return;
        setUserShapes([]);
        setUserAnnotations([]);
        lastSavedRef.current = JSON.stringify({ shapes: [], annotations: [] });
      });
    return () => {
      cancelled = true;
    };
  }, [symbol, ktype]);

  // Called by ChartView once per fetched figure, before it's rendered, so
  // the next `handleUpdate` knows where "backend-drawn" ends and
  // "user-drawn" begins for *this* figure.
  const setIndicatorCounts = useCallback((shapeCount: number, annotationCount: number) => {
    indicatorShapeCount.current = shapeCount;
    indicatorAnnotationCount.current = annotationCount;
  }, []);

  const persist = useCallback(
    (shapes: Partial<Shape>[], annotations: Partial<Annotations>[]) => {
      const payload: ChartAnnotations = {
        shapes: shapes as Record<string, unknown>[],
        annotations: annotations as Record<string, unknown>[],
      };
      const serialized = JSON.stringify(payload);
      if (serialized === lastSavedRef.current) return;
      lastSavedRef.current = serialized;
      setStatus("saving");
      saveChartAnnotations(symbol, ktype, payload)
        .then(() => setStatus("saved"))
        .catch(() => setStatus("idle"));
    },
    [symbol, ktype],
  );

  const handleUpdate = useCallback(
    (figure: Readonly<UpdatedFigure>) => {
      const allShapes = figure.layout.shapes ?? [];
      const allAnnotations = figure.layout.annotations ?? [];
      const newUserShapes = allShapes.slice(indicatorShapeCount.current);
      const newUserAnnotations = allAnnotations.slice(indicatorAnnotationCount.current);

      // `onUpdate` fires on every Plotly redraw, not just actual shape/
      // annotation edits -- including ones triggered by an UNRELATED
      // parent re-render handing <Plot> a new (but equivalent) `layout`
      // object. Setting state unconditionally here would re-render
      // ChartView with a fresh `layout` object every time, which Plotly
      // redraws, which fires `onUpdate` again -- an infinite loop. The
      // functional updater compares against the previous value and
      // returns the *same reference* when nothing changed, so React bails
      // out of re-rendering instead of feeding the cycle.
      let shapesChanged = false;
      let annotationsChanged = false;
      setUserShapes((prev) => {
        if (JSON.stringify(prev) === JSON.stringify(newUserShapes)) return prev;
        shapesChanged = true;
        return newUserShapes;
      });
      setUserAnnotations((prev) => {
        if (JSON.stringify(prev) === JSON.stringify(newUserAnnotations)) return prev;
        annotationsChanged = true;
        return newUserAnnotations;
      });
      if (!shapesChanged && !annotationsChanged) return;

      if (saveTimer.current) clearTimeout(saveTimer.current);
      saveTimer.current = setTimeout(() => persist(newUserShapes, newUserAnnotations), SAVE_DEBOUNCE_MS);
    },
    [persist],
  );

  const armAddNote = useCallback(() => setAddingNote(true), []);
  const cancelAddNote = useCallback(() => setAddingNote(false), []);

  // Wired to <Plot onClick>: while "Add Note" is armed, the next click on
  // the chart places a new text note at that point (Plotly has no native
  // "click to add annotation" tool -- only drag/resize/edit-text of
  // existing ones once `config.edits` is on).
  const handleChartClick = useCallback(
    (event: Readonly<PlotMouseEvent>) => {
      if (!addingNote) return;
      const point = event.points?.[0];
      if (!point) return;
      setAddingNote(false);

      setUserAnnotations((prev) => {
        const next: Partial<Annotations>[] = [
          ...prev,
          {
            x: point.x as string | number,
            y: point.y as string | number,
            text: "Note",
            showarrow: true,
            arrowhead: 2,
            bgcolor: "rgba(255, 255, 255, 0.9)",
            bordercolor: "rgba(120, 120, 120, 0.6)",
          },
        ];
        persist(userShapes, next);
        return next;
      });
    },
    [addingNote, persist, userShapes],
  );

  const clearDrawings = useCallback(() => {
    setUserShapes([]);
    setUserAnnotations([]);
    persist([], []);
  }, [persist]);

  return {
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
  };
}
