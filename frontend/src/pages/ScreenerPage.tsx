import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import SortableHeader from "../components/SortableHeader";
import SqueezeScreen from "../components/SqueezeScreen";
import {
  createCard, fetchScreenerJob, fetchScreenerRun, fetchScreenerRuns, fetchTabs, startScreenerRun,
} from "../api";
import { useSort } from "../useSort";
import type { ScreenerJob, ScreenerRow } from "../types";
import { useDocumentTitle } from "../useDocumentTitle";

// Ported from the Streamlit viewer's own sidebar bands.
const MARKET_CAP_BANDS: { label: string; min: number; max: number }[] = [
  { label: "All", min: 0, max: Infinity },
  { label: "Micro (<$300M)", min: 0, max: 300e6 },
  { label: "Small ($300M-$2B)", min: 300e6, max: 2e9 },
  { label: "Mid ($2B-$10B)", min: 2e9, max: 10e9 },
  { label: "Large (>$10B)", min: 10e9, max: Infinity },
];

type SortKey =
  | "ticker" | "market" | "score" | "trend_bias" | "n_active_long_levels"
  | "profile_shape" | "rsi" | "price" | "market_cap" | "sector";

const COLUMNS: { key: SortKey; label: string }[] = [
  { key: "ticker", label: "Ticker" },
  { key: "market", label: "Market" },
  { key: "score", label: "Score" },
  { key: "trend_bias", label: "Trend" },
  { key: "n_active_long_levels", label: "Levels" },
  { key: "profile_shape", label: "Profile" },
  { key: "rsi", label: "RSI" },
  { key: "price", label: "Price" },
  { key: "market_cap", label: "Mkt Cap" },
  { key: "sector", label: "Sector" },
];

function fmt(value: number | null, digits = 2): string {
  return value === null ? "--" : value.toLocaleString(undefined, {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  });
}

function fmtCap(value: number | null): string {
  if (value === null) return "--";
  if (value >= 1e12) return `${(value / 1e12).toFixed(2)}T`;
  if (value >= 1e9) return `${(value / 1e9).toFixed(2)}B`;
  if (value >= 1e6) return `${(value / 1e6).toFixed(0)}M`;
  return value.toFixed(0);
}

// A viewer over the screener's saved runs, replacing the Streamlit app on
// port 8502, plus a control to start a new scan.
//
// A scan takes minutes, so it runs as a background job on the backend and
// this page polls for the result; `scripts/run_screener.py` still writes the
// same table the same way, for cron or a terminal.
// Two screens on one page: the setup scan (minutes, over the whole universe)
// and squeeze scores (seconds, from moomoo's short-interest rank). `?view=`
// keeps the choice in the URL so either can be linked to.
export default function ScreenerPage() {
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "squeeze" ? "squeeze" : "setups";
  return (
    <>
      <div className="screener-views">
        <div className="segmented" role="radiogroup" aria-label="Screen">
          {([["setups", "Setup scan"], ["squeeze", "Squeeze scores"]] as const).map(([v, l]) => (
            <button key={v} type="button" role="radio" aria-checked={view === v} className={view === v ? "on" : ""}
                    onClick={() => setParams(v === "setups" ? {} : { view: v })}>
              {l}
            </button>
          ))}
        </div>
      </div>
      {view === "squeeze" ? <SqueezeScreen /> : <SetupScreener />}
    </>
  );
}

function SetupScreener() {
  useDocumentTitle("Screener");
  const navigate = useNavigate();
  const [runDates, setRunDates] = useState<string[]>([]);
  const [runDate, setRunDate] = useState("");
  const [rows, setRows] = useState<ScreenerRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const [markets, setMarkets] = useState<Set<string>>(new Set());
  const [sectors, setSectors] = useState<Set<string>>(new Set());
  const [minScore, setMinScore] = useState(0);
  const [band, setBand] = useState("All");

  const [job, setJob] = useState<ScreenerJob | null>(null);
  const [topK, setTopK] = useState(20);
  const [universeLimit, setUniverseLimit] = useState("");
  const [forceRefresh, setForceRefresh] = useState(false);

  useEffect(() => {
    fetchScreenerRuns()
      .then((dates) => {
        setRunDates(dates);
        if (dates.length > 0) setRunDate(dates[0]);
        else setLoading(false);
      })
      .catch((err) => {
        setError(err.message);
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    if (!runDate) return;
    setLoading(true);
    fetchScreenerRun(runDate)
      .then((data) => {
        setRows(data);
        // Every market/sector starts selected, so the run is fully visible
        // before any filtering -- the Streamlit sidebar did the same.
        setMarkets(new Set(data.map((r) => r.market).filter(Boolean)));
        setSectors(new Set(data.map((r) => r.sector ?? "Unknown")));
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [runDate]);

  // Pick up a run already in flight -- started before this page was opened,
  // or still going after a reload.
  useEffect(() => {
    fetchScreenerJob().then(setJob).catch(() => setJob(null));
  }, []);

  // Poll only while something is actually running.
  useEffect(() => {
    if (job?.status !== "running") return;
    const id = window.setInterval(() => {
      fetchScreenerJob()
        .then((next) => {
          setJob(next);
          if (next.status === "done" && next.run_date) {
            // Show the new run straight away rather than making the user
            // hunt for today's date in the picker.
            fetchScreenerRuns().then((dates) => {
              setRunDates(dates);
              setRunDate(next.run_date!);
            });
          }
        })
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(id);
  }, [job?.status]);

  const runScreener = async () => {
    setError(null);
    try {
      setJob(await startScreenerRun({
        top_k: topK,
        universe_limit: universeLimit.trim() === "" ? null : Number(universeLimit),
        force_refresh_fundamentals: forceRefresh,
      }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const running = job?.status === "running";

  const allMarkets = useMemo(
    () => [...new Set(rows.map((r) => r.market).filter(Boolean))].sort(),
    [rows],
  );
  const allSectors = useMemo(
    () => [...new Set(rows.map((r) => r.sector ?? "Unknown"))].sort(),
    [rows],
  );

  const filtered = useMemo(() => {
    const range = MARKET_CAP_BANDS.find((b) => b.label === band) ?? MARKET_CAP_BANDS[0];
    return rows.filter((r) => {
      if (!markets.has(r.market)) return false;
      if (!sectors.has(r.sector ?? "Unknown")) return false;
      if (r.score < minScore) return false;
      // A row with no market cap only survives the unfiltered "All" band --
      // it can't be proven to sit inside a specific one.
      if (range.label !== "All") {
        if (r.market_cap === null) return false;
        if (r.market_cap < range.min || r.market_cap >= range.max) return false;
      }
      return true;
    });
  }, [rows, markets, sectors, minScore, band]);

  const { sorted, sortKey, sortDir, handleSort } = useSort<ScreenerRow, SortKey>(
    filtered,
    (row, key) => row[key] ?? null,
    "score",
  );

  const toggle = (set: Set<string>, apply: (next: Set<string>) => void, value: string) => {
    const next = new Set(set);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    apply(next);
  };

  // The screener's job is to point at a chart, so a row opens one -- which
  // is what the Streamlit viewer's bespoke detail pane did, except here it
  // becomes a real card you keep.
  const openAsCard = async (ticker: string) => {
    try {
      const tabs = await fetchTabs();
      const tab = tabs[0];
      await createCard(crypto.randomUUID(), tab.id, { symbol: ticker });
      navigate(`/dashboard/${tab.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="screener">
      <aside className="screener-filters">
        <div className="screener-run">
          <button type="button" className="run-btn" onClick={() => void runScreener()} disabled={running}>
            {running ? "Scanning…" : "Run screener"}
          </button>
          <label>
            Top K
            <input type="number" min={1} max={500} value={topK}
                   onChange={(e) => setTopK(Number(e.target.value))} disabled={running} />
          </label>
          <label title="Blank scans the whole universe; a small number is a quick smoke test">
            Universe limit
            <input type="number" min={1} placeholder="all" value={universeLimit}
                   onChange={(e) => setUniverseLimit(e.target.value)} disabled={running} />
          </label>
          <label className="indicator-checkbox" title="Ignore the fundamentals cache TTL and refetch">
            <input type="checkbox" checked={forceRefresh}
                   onChange={(e) => setForceRefresh(e.target.checked)} disabled={running} />
            Refetch fundamentals
          </label>
          {job && job.status !== "idle" && (
            <p className={job.status === "failed" ? "error" : "hint"}>
              {job.status === "running"
                ? "Scanning the universe — this takes a few minutes. Safe to leave the page."
                : job.status === "failed"
                  ? job.error
                  : `${job.message} (${job.elapsed}s)`}
            </p>
          )}
        </div>

        <label>
          Run date
          <select value={runDate} onChange={(e) => setRunDate(e.target.value)}>
            {runDates.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </label>

        <label>
          Min score: {minScore}
          <input
            type="range" min={0} max={100} step={1} value={minScore}
            onChange={(e) => setMinScore(Number(e.target.value))}
          />
        </label>

        <label>
          Market cap
          <select value={band} onChange={(e) => setBand(e.target.value)}>
            {MARKET_CAP_BANDS.map((b) => <option key={b.label} value={b.label}>{b.label}</option>)}
          </select>
        </label>

        <details className="screener-facet" open>
          <summary>Market</summary>
          {allMarkets.map((m) => (
            <label key={m} className="indicator-checkbox">
              <input type="checkbox" checked={markets.has(m)} onChange={() => toggle(markets, setMarkets, m)} />
              {m}
            </label>
          ))}
        </details>

        <details className="screener-facet">
          <summary>Sector</summary>
          {allSectors.map((s) => (
            <label key={s} className="indicator-checkbox">
              <input type="checkbox" checked={sectors.has(s)} onChange={() => toggle(sectors, setSectors, s)} />
              {s}
            </label>
          ))}
        </details>
      </aside>

      <main className="screener-results">
        {error && <p className="error">{error}</p>}
        {loading ? (
          <p>Loading…</p>
        ) : runDates.length === 0 ? (
          <p>
            No screener runs saved yet — run <code>scripts/run_screener.py</code> to create one.
          </p>
        ) : (
          <>
            <p className="screener-count">
              {sorted.length} of {rows.length} results — click a row to open it as a chart
            </p>
            <table className="holdings-table">
              <thead>
                <tr>
                  <SortableHeader columns={COLUMNS} sortKey={sortKey} sortDir={sortDir} onSort={handleSort} />
                </tr>
              </thead>
              <tbody>
                {sorted.map((row) => (
                  <tr key={row.ticker} className="holdings-row" onClick={() => openAsCard(row.ticker)}>
                    <td>{row.ticker}</td>
                    <td>{row.market}</td>
                    <td>{fmt(row.score, 1)}</td>
                    <td>{row.trend_bias ?? "--"}</td>
                    <td>{row.n_active_long_levels ?? "--"}</td>
                    <td>{row.profile_shape ?? "--"}</td>
                    <td>{fmt(row.rsi, 1)}</td>
                    <td>{fmt(row.price)}</td>
                    <td>{fmtCap(row.market_cap)}</td>
                    <td>{row.sector ?? "--"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </main>
    </div>
  );
}
