import { useEffect, useState } from "react";
import { fetchForecastHistory, fetchForecastLatest } from "../api";
import type { DirectionForecast, DirectionForecastHistory } from "../types";

type ForecastState = {
  symbol: string;
  latest: DirectionForecast | null;
  history: DirectionForecastHistory[];
  latestError: string | null;
  historyError: string | null;
};

function percent(value: number | null): string {
  return value === null || !Number.isFinite(value) ? "—" : `${(value * 100).toFixed(1)}%`;
}

function freshnessLabel(value: string): string {
  if (value === "historical") return "Historical fixture replay — not a live forecast";
  if (value === "as_of") return "As-of issuance — not a live feed";
  return value || "Not reported";
}

/** Issued direction estimates only; never a trading recommendation or setup win rate. */
export default function ForecastPanel({ symbol }: { symbol: string | null }) {
  const [state, setState] = useState<ForecastState | null>(null);

  useEffect(() => {
    if (!symbol) return;
    const controller = new AbortController();
    let active = true;

    void Promise.allSettled([
      fetchForecastLatest(symbol, controller.signal),
      fetchForecastHistory(symbol, controller.signal),
    ]).then(([latest, history]) => {
      // Aborting alone does not protect against a response that settled just
      // before cleanup; the symbol-tagged render guard also hides old data.
      if (!active) return;
      setState({
        symbol,
        latest: latest.status === "fulfilled" ? latest.value : null,
        latestError: latest.status === "rejected" ? String(latest.reason) : null,
        history: history.status === "fulfilled" && Array.isArray(history.value.forecasts)
          ? history.value.forecasts : [],
        historyError: history.status === "rejected" ? String(history.reason) : null,
      });
    });

    return () => { active = false; controller.abort(); };
  }, [symbol]);

  if (!symbol) return null;
  const current = state?.symbol === symbol ? state : null;
  const latest = current?.latest;
  const noCall = latest && (latest.p_up === null || latest.no_call_reason !== null);
  const recent = [...(current?.history ?? [])]
    .sort((a, b) => (b.as_of ?? "").localeCompare(a.as_of ?? ""))
    .slice(0, 8);

  return (
    <section className="forecast-panel" aria-label={`Daily direction forecast for ${symbol}`}>
      <h2>{symbol} · next-bar direction forecast</h2>
      <p className="hint">Experimental, currently uncalibrated baseline probabilities — not setup win rates or trading advice.</p>
      {!current ? (
        <p role="status">Loading forecast…</p>
      ) : (
        <>
          {current.latestError && <p className="error" role="alert">Latest forecast unavailable: {current.latestError}</p>}
          {latest && (
            <>
              {noCall ? (
                <p className="forecast-no-call" role="status">No call — {latest.no_call_reason || "probability unavailable"}</p>
              ) : (
                <div className="forecast-probabilities">
                  <div><span className="hint">P(up)</span><strong>{percent(latest.p_up)}</strong></div>
                  <div><span className="hint">P(not up)</span><strong>{percent(latest.p_not_up)}</strong></div>
                </div>
              )}
              <dl className="forecast-details">
                <div><dt>Market · timeframe</dt><dd>{latest.market} · {latest.timeframe}</dd></div>
                <div><dt>As of</dt><dd>{latest.as_of ?? "—"}</dd></div>
                <div><dt>Target bar end</dt><dd>{latest.target_bar_end ?? "Pending calendar confirmation"}</dd></div>
                <div><dt>Model</dt><dd>{latest.model_version ?? "—"}</dd></div>
                <div><dt>Sample coverage</dt><dd>{latest.coverage === null ? "Not reported" : `${latest.coverage.toLocaleString()} training rows`}</dd></div>
                <div><dt>Data freshness</dt><dd className={latest.data_freshness === "historical" ? "forecast-stale" : undefined}>
                  {freshnessLabel(latest.data_freshness)}
                </dd></div>
              </dl>
            </>
          )}
          <h3>Recent issued predictions</h3>
          {current.historyError && <p className="error" role="alert">Forecast history unavailable: {current.historyError}</p>}
          {!current.historyError && recent.length === 0 && <p className="hint">No issued predictions yet.</p>}
          {recent.length > 0 && (
            <div className="forecast-history-scroll" role="region" aria-label="Recent forecast history" tabIndex={0}>
              <table className="data-table">
                <thead><tr><th scope="col">As of</th><th scope="col">Target bar end</th><th scope="col">P(up)</th><th scope="col">Outcome</th></tr></thead>
                <tbody>
                  {recent.map((item, index) => (
                    <tr key={`${item.as_of}-${item.target_bar_end}-${index}`}>
                      <td>{item.as_of ?? "—"}</td>
                      <td>{item.target_bar_end ?? "—"}</td>
                      <td>{item.p_up === null || item.no_call_reason ? "No call" : percent(item.p_up)}</td>
                      <td>{item.outcome_up === null ? "Pending" : item.outcome_up ? "Up" : "Not up"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
