import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { fetchForecastCatalog, fetchForecastReport } from "../api";
import ForecastPanel from "../components/ForecastPanel";
import type { ForecastCatalog } from "../types";
import { useDocumentTitle } from "../useDocumentTitle";
import { useTheme } from "../useTheme";
import "../styles/sim.css";

// market_lab_sim's "Saved forecasts" library: every saved report listed by
// stock, the chosen one open beside the list. Saved reports retain all of
// their existing charts, horizon controls and evidence. Scripts are isolated
// from the dashboard by an opaque iframe.
export default function ForecastsPage() {
  const [params, setParams] = useSearchParams();
  const { resolved: theme } = useTheme();
  const [catalog, setCatalog] = useState<ForecastCatalog | null>(null);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const [document, setDocument] = useState<{ key: string; html: string } | null>(null);
  const [reportError, setReportError] = useState<{ key: string; message: string } | null>(null);
  const [frameSize, setFrameSize] = useState<{ key: string; height: number } | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setCatalogError(null);
    fetchForecastCatalog(controller.signal).then((next) => {
      if (!controller.signal.aborted) setCatalog(next);
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setCatalogError(error.message);
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [revision]);

  const requestedSymbol = params.get("symbol")?.trim().toUpperCase();
  const symbolCode = requestedSymbol && !requestedSymbol.startsWith("US.") ? `US.${requestedSymbol}` : requestedSymbol;
  const symbol = symbolCode ? catalog?.symbols.find((s) => s.symbol === symbolCode) : catalog?.symbols[0];
  const requestedReport = params.get("report");
  const report = requestedReport ? symbol?.reports.find((r) => r.id === requestedReport) : symbol?.reports[0];
  const latestSession = symbol?.reports.map((r) => r.as_of_session).sort().at(-1);
  const key = report ? `${report.filename}:${report.generated_at}:${theme}:${revision}` : "";
  useDocumentTitle(symbol ? `${symbol.symbol} forecasts` : "Saved forecasts");

  useEffect(() => {
    if (!report) return;
    const controller = new AbortController();
    fetchForecastReport(report.url, theme, controller.signal).then((html) => {
      if (!controller.signal.aborted) setDocument({ key, html });
    }).catch((error: Error) => {
      if (!controller.signal.aborted) setReportError({ key, message: error.message });
    });
    return () => controller.abort();
  }, [key, report, theme]);

  useEffect(() => {
    const receive = (event: MessageEvent) => {
      // The sandbox has an opaque origin, so authenticate the source window.
      if (event.source !== frame.current?.contentWindow || event.data?.type !== "market-lab-forecast-height") return;
      const height: unknown = event.data.height;
      if (typeof height === "number" && Number.isFinite(height)) {
        setFrameSize({ key, height: Math.min(50000, Math.max(450, Math.ceil(height))) });
      }
    };
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, [key]);

  const currentError = reportError?.key === key ? reportError.message : null;
  const html = document?.key === key ? document.html : null;
  const ticker = (code: string) => code.replace(/^US\./, "");

  return (
    <div className="sim">
      <div className="s-workspace">
        <div className="s-page-heading">
          <div>
            <p className="s-eyebrow">Research library</p>
            <h1>Saved forecasts</h1>
            <p className="s-muted">Your stock forecasts and model comparisons: compare model accuracy, explore price probabilities, and review calibration evidence.</p>
          </div>
          <div className="s-actions">
            <Link className="s-button" to="/tasks/new?kind=refresh_price_forecasts">Schedule refresh</Link>
            <button type="button" className="s-button" disabled={loading} onClick={() => setRevision((v) => v + 1)}>
              {loading ? "Refreshing…" : "Refresh reports"}
            </button>
          </div>
        </div>
        {catalogError && <p className="s-message s-error" role="alert">{catalogError}</p>}
        {loading && !catalog && <p className="s-hint">Loading saved reports…</p>}

        {catalog && !catalog.symbols.length && (
          <section className="s-panel">
            <h2>No saved reports yet</h2>
            <p className="s-hint">Existing forecast commands will add them here. Schedule a forecast refresh in Tasks, or run{" "}
              <code>uv run python -m market_lab.forecasting.distribution forecast --symbols AAPL</code>, then refresh this page.</p>
            {catalog.detail && <p className="s-hint">{catalog.detail}</p>}
          </section>
        )}

        {catalog && catalog.symbols.length > 0 && (
          <div className="s-workspace-grid">
            <aside>
              <section className="s-panel" aria-label="Saved reports">
                {catalog.symbols.map((s) => (
                  <div className="s-report-group" key={s.symbol}>
                    <h3>{ticker(s.symbol)}</h3>
                    <div className="s-report-list">
                      {s.reports.map((r) => (
                        <button type="button" key={r.id} className="s-report-link"
                                aria-current={s.symbol === symbol?.symbol && r.id === report?.id ? "true" : undefined}
                                onClick={() => setParams({ symbol: s.symbol, report: r.id })}>
                          <div>{r.label}<small>Data through {r.as_of_session}</small></div>
                          <span>Open report →</span>
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
                {catalog.detail && <p className="s-hint">{catalog.detail}</p>}
                <p className="s-hint">Saved research results. Refresh loads the latest saved reports; it does not rerun the models.</p>
                <p className="s-hint"><Link to="/tasks/new?kind=evaluate_price_forecasts">Schedule evaluation and calibration</Link>
                  {" · "}<Link to="/tasks">View jobs and run history</Link></p>
              </section>
            </aside>

            <div className="s-results-column">
              {!symbol ? (
                <section className="s-panel"><h2>No saved reports for this ticker</h2><p className="s-hint">Choose a report from the list.</p></section>
              ) : !report ? (
                <section className="s-panel"><h2>This report is not available</h2><p className="s-hint">Choose another report for {ticker(symbol.symbol)}.</p></section>
              ) : (
                <section className="s-panel">
                  <div className="s-result-heading">
                    <div>
                      <p className="s-eyebrow">{ticker(symbol.symbol)} · saved forecast</p>
                      <h2>{report.label}</h2>
                      <p className="s-hint">Data through {report.as_of_session} · report saved {new Date(report.generated_at).toLocaleString()}</p>
                    </div>
                    <a className="s-text-link" href={report.url} target="_blank" rel="noopener noreferrer">Open full report ↗</a>
                  </div>
                  {latestSession && report.as_of_session < latestSession && (
                    <p className="s-message s-warning">
                      This report uses data through {report.as_of_session}. Newer saved forecasts use data through {latestSession}.
                    </p>
                  )}
                  {currentError ? <p className="s-message s-error" role="alert">{currentError}</p> : !html ?
                    <p className="s-hint">Loading {report.label.toLowerCase()}…</p> :
                    <iframe ref={frame} key={key} className="s-report-frame" title={`${symbol.symbol} · ${report.label}`}
                            sandbox="allow-scripts" referrerPolicy="no-referrer" srcDoc={html}
                            style={{ height: frameSize?.key === key ? frameSize.height : 1000 }} />}
                </section>
              )}
              {symbol && (
                <section className="s-panel">
                  <div className="s-section-heading">
                    <div><p className="s-eyebrow">Experimental</p><h2>{ticker(symbol.symbol)} · next-session direction</h2></div>
                    <span className="s-pill s-soft">Not a signal</span>
                  </div>
                  <p className="s-message s-info">Walk-forward, this classifier has not beaten the base rate (Brier 0.2514 vs 0.2505; the interval spans zero), so treat it as a baseline. Its probabilities are uncalibrated and are not setup win rates or trading advice.</p>
                  <ForecastPanel key={symbol.symbol} symbol={ticker(symbol.symbol)} />
                </section>
              )}
            </div>
          </div>
        )}
        <footer className="s-footer"><span className="s-live">Local research</span> · saved model output, not a recommendation.</footer>
      </div>
    </div>
  );
}
