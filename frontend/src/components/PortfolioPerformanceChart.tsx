import { useEffect, useState } from "react";
import Plot from "react-plotly.js";
import { fetchPortfolioPerformance } from "../api";
import { useCrosshair } from "../crosshair";
import { PERFORMANCE_RANGES, type PerformanceRange, type PlotlyFigure } from "../types";

export default function PortfolioPerformanceChart() {
  const [range, setRange] = useState<PerformanceRange>("6M");
  const [figure, setFigure] = useState<PlotlyFigure | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { overlayRef, onHover, onUnhover, resetCrosshair } = useCrosshair();

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetchPortfolioPerformance(range)
      .then((fig) => {
        if (!cancelled) {
          setFigure(fig);
          resetCrosshair();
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
  }, [range, resetCrosshair]);

  return (
    <div className="performance-chart">
      <div className="performance-range-buttons">
        {PERFORMANCE_RANGES.map((r) => (
          <button
            key={r}
            type="button"
            className={r === range ? "range-button active" : "range-button"}
            onClick={() => setRange(r)}
          >
            {r}
          </button>
        ))}
      </div>
      {error ? (
        <p className="error">{error}</p>
      ) : loading || !figure ? (
        <p>Loading…</p>
      ) : (
        <div className="chart-plot-container" style={{ height: "260px" }}>
          <Plot
            data={figure.data as never}
            layout={{ ...figure.layout, autosize: true }}
            style={{ width: "100%", height: "100%" }}
            useResizeHandler
            config={{ displayModeBar: false, responsive: true }}
            onHover={onHover}
            onUnhover={onUnhover}
          />
          <div ref={overlayRef} className="crosshair-overlay" />
        </div>
      )}
    </div>
  );
}
