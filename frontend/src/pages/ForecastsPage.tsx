import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { fetchForecastCatalog, fetchForecastReport } from "../api";
import { Select } from "../components/ui/controls";
import ForecastPanel from "../components/ForecastPanel";
import { Callout, EmptyState, Page, PageHeader, Panel, QuietNote, Section } from "../components/ui/primitives";
import type { ForecastCatalog } from "../types";
import { useDocumentTitle } from "../useDocumentTitle";
import { useTheme } from "../useTheme";
import "./ForecastsPage.css";

// Saved reports retain all of their existing charts, horizon controls and
// evidence. Scripts are isolated from the dashboard by an opaque iframe.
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
  useDocumentTitle(symbol ? `${symbol.symbol} forecasts` : "Forecasts");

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

  const selectSymbol = (code: string) => {
    const next = catalog?.symbols.find((s) => s.symbol === code);
    const nextReport = next?.reports.find((r) => r.id === report?.id) ?? next?.reports[0];
    setParams({ symbol: code, ...(nextReport ? { report: nextReport.id } : {}) });
  };
  const currentError = reportError?.key === key ? reportError.message : null;
  const html = document?.key === key ? document.html : null;

  return (
    <Page>
      <PageHeader eyebrow="Probability research" title="Forecasts"
        subtitle="Compare model accuracy, explore price probabilities, and review calibration evidence."
        actions={<>
          <Link className="btn" to="/tasks/new?kind=refresh_price_forecasts">Schedule refresh</Link>
          <button type="button" className="btn" disabled={loading} onClick={() => setRevision((v) => v + 1)}>
            {loading ? "Refreshing…" : "Refresh reports"}
          </button>
          {report && <a className="btn" href={report.url} target="_blank" rel="noopener noreferrer">Open full report ↗</a>}
        </>} />
      {catalogError && <Callout tone="bad">{catalogError}</Callout>}
      {loading && !catalog && <QuietNote>Loading saved reports…</QuietNote>}
      {catalog && <>
        {catalog.symbols.length > 0 && <div className="forecast-toolbar">
          <div className="forecast-field"><span>Ticker</span><Select label="Forecast ticker" value={symbol?.symbol ?? ""}
            onChange={selectSymbol} options={catalog.symbols.map((s) => ({ value: s.symbol, label: s.symbol }))} /></div>
          {symbol && <div className="forecast-field"><span>Report</span><Select label="Forecast report" value={report?.id ?? ""}
            onChange={(id) => setParams({ symbol: symbol.symbol, report: id })}
            options={symbol.reports.map((r) => ({ value: r.id, label: r.label }))} /></div>}
          {report && <p className="forecast-dates">Data through <strong>{report.as_of_session}</strong>
            <span>Report saved {new Date(report.generated_at).toLocaleString()}</span></p>}
        </div>}
        {catalog.detail && <QuietNote>{catalog.detail}</QuietNote>}
        {symbol && (
          <Panel title="Next-session direction" subtitle="Experimental. Walk-forward, it has not beaten the base rate (Brier 0.2514 vs 0.2505; interval spans zero), so treat it as a baseline, not a signal.">
            <Section><ForecastPanel key={symbol.symbol} symbol={symbol.symbol.replace(/^US\./, "")} /></Section>
          </Panel>
        )}
        {!catalog.symbols.length ? <EmptyState title="No forecast reports yet">
          <p>Schedule a forecast refresh in Tasks, or run <code>uv run python -m market_lab.forecasting.distribution forecast --symbols AAPL</code>, then refresh this page.</p>
        </EmptyState> : !symbol ? <EmptyState title="No saved reports for this ticker">
          <p>Choose a ticker from the available reports above.</p>
        </EmptyState> : !report ? <EmptyState title="This report is not available">
          <p>Choose another report for {symbol.symbol}.</p>
        </EmptyState> : <>
          {latestSession && report.as_of_session < latestSession && <Callout tone="warn">
            This report uses data through {report.as_of_session}. Newer saved forecasts use data through {latestSession}.
          </Callout>}
          <QuietNote><Link to="/tasks/new?kind=evaluate_price_forecasts">Schedule evaluation and calibration</Link> · <Link to="/tasks">View jobs and run history</Link></QuietNote>
          <QuietNote>Saved research results. Refresh loads the latest saved reports; it does not rerun the models.</QuietNote>
          {currentError ? <Callout tone="bad">{currentError}</Callout> : !html ?
            <QuietNote>Loading {report.label.toLowerCase()}…</QuietNote> :
            <iframe ref={frame} key={key} className="forecast-report" title={`${symbol.symbol} · ${report.label}`}
              sandbox="allow-scripts" referrerPolicy="no-referrer" srcDoc={html}
              style={{ height: frameSize?.key === key ? frameSize.height : 1000 }} />}
        </>}
      </>}
    </Page>
  );
}
