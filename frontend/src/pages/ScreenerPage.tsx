import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import SortableHeader from "../components/SortableHeader";
import { createCard, fetchScreenerRun, fetchScreenerRuns, fetchTabs } from "../api";
import { useSort } from "../useSort";
import type { ScreenerRow } from "../types";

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
// port 8502. The batch job in scripts/run_screener.py remains the only
// writer -- nothing here re-runs a scan.
export default function ScreenerPage() {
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
