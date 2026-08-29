import { useEffect, useState } from "react";
import { addTransaction, fetchCash, fetchCashOwners, fetchHoldings, fetchPortfolioSummary } from "../api";
import { gainClass } from "../gain";
import type { CashEntry, CashOwner, Holding, PortfolioSummary, TradeSide } from "../types";
import HoldingsTable from "./HoldingsTable";
import PortfolioPerformanceChart from "./PortfolioPerformanceChart";
import CashPanel from "./CashPanel";
import SymbolInput from "./SymbolInput";

function fmt(value: number, digits = 2): string {
  return value.toFixed(digits);
}

// Thousands-separated, for the collapsible panel headers only -- they sit
// directly above the Cash panel headers, which format the same way. `fmt`
// above stays as-is for the summary cards and tables.
function fmtPanelTotal(value: number, digits = 2): string {
  return value.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function fmtSigned(value: number, digits = 2): string {
  return `${value > 0 ? "+" : ""}${value.toFixed(digits)}`;
}

interface NewTransactionDraft {
  ticker: string;
  side: TradeSide;
  trade_date: string;
  shares: string;
  price: string;
  commission: string;
}

const EMPTY_TRANSACTION_DRAFT: NewTransactionDraft = {
  ticker: "",
  side: "BUY",
  trade_date: "",
  shares: "",
  price: "",
  commission: "3",
};

// Top-level Portfolio tab: Yahoo-Finance-style holdings summary. Fetches
// holdings/summary/cash on mount (and on any `reload()`, triggered by any
// child CRUD action) -- everything below is derived state, no local
// running totals kept in this component.
export default function PortfolioView() {
  const [holdings, setHoldings] = useState<Holding[]>([]);
  const [summary, setSummary] = useState<PortfolioSummary | null>(null);
  const [cash, setCash] = useState<CashEntry[]>([]);
  const [owners, setOwners] = useState<CashOwner[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const [addingTxn, setAddingTxn] = useState(false);
  const [txnDraft, setTxnDraft] = useState<NewTransactionDraft>(EMPTY_TRANSACTION_DRAFT);


  // Summary figures for the Holdings section header. Closed positions are
  // still listed (for their realized gain) but hold no market value, so the
  // headline number counts only what's still open.
  const openHoldings = holdings.filter((h) => h.status === "Open");
  const openCount = openHoldings.length;
  const openMarketValue = openHoldings.reduce((sum, h) => sum + (h.market_value ?? 0), 0);

  const reload = () => setRefreshKey((k) => k + 1);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    Promise.all([fetchHoldings(), fetchPortfolioSummary(), fetchCash(), fetchCashOwners()])
      .then(([h, s, c, o]) => {
        if (cancelled) return;
        setHoldings(h);
        setSummary(s);
        setCash(c);
        setOwners(o);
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
  }, [refreshKey]);

  const saveNewTransaction = async () => {
    setError(null);
    try {
      await addTransaction({
        ticker: txnDraft.ticker,
        side: txnDraft.side,
        trade_date: txnDraft.trade_date,
        shares: Number(txnDraft.shares),
        price: Number(txnDraft.price),
        commission: Number(txnDraft.commission),
      });
      setAddingTxn(false);
      setTxnDraft(EMPTY_TRANSACTION_DRAFT);
      reload();
    } catch (err) {
      setError((err as Error).message);
    }
  };



  if (loading && !summary) return <p>Loading portfolio…</p>;

  return (
    <div className="portfolio-view">
      {error && <p className="error">{error}</p>}

      {summary && (
        <div className="portfolio-summary">
          <div className="summary-card">
            <div className="summary-label">Market Value</div>
            <div className="summary-value">${fmt(summary.market_value)}</div>
          </div>
          <div className="summary-card">
            <div className="summary-label">Cash</div>
            <div className="summary-value">${fmt(summary.cash)}</div>
          </div>
          <div className="summary-card">
            <div className="summary-label">Day Change</div>
            <div className={`summary-value ${gainClass(summary.day_change_dollar)}`}>
              {fmtSigned(summary.day_change_dollar)} ({fmtSigned(summary.day_change_pct)}%)
            </div>
          </div>
          <div className="summary-card">
            <div className="summary-label">Unrealized G/L</div>
            <div className={`summary-value ${gainClass(summary.unrealized_gl_dollar)}`}>
              {fmtSigned(summary.unrealized_gl_dollar)} ({fmtSigned(summary.unrealized_gl_pct)}%)
            </div>
          </div>
          <div className="summary-card">
            <div className="summary-label">Realized G/L</div>
            <div className={`summary-value ${gainClass(summary.realized_gl_dollar)}`}>
              {fmtSigned(summary.realized_gl_dollar)}
            </div>
          </div>
          <div className="summary-card">
            <div className="summary-label">Div Income</div>
            <div className="summary-value">${fmt(summary.div_income)}</div>
          </div>
        </div>
      )}

      <PortfolioPerformanceChart />

      <div className="portfolio-actions">
        {!addingTxn ? (
          <button type="button" onClick={() => setAddingTxn(true)}>
            Add Transaction
          </button>
        ) : (
          <div className="new-transaction-form">
            <SymbolInput
              value={txnDraft.ticker}
              onChange={(value) => setTxnDraft({ ...txnDraft, ticker: value })}
              placeholder="Symbol (e.g. AAPL, BHP.AX)"
            />
            <select
              value={txnDraft.side}
              onChange={(e) => setTxnDraft({ ...txnDraft, side: e.target.value as TradeSide })}
            >
              <option value="BUY">Buy</option>
              <option value="SELL">Sell</option>
            </select>
            <input
              type="date"
              value={txnDraft.trade_date}
              onChange={(e) => setTxnDraft({ ...txnDraft, trade_date: e.target.value })}
            />
            <input
              type="number"
              placeholder="Shares"
              value={txnDraft.shares}
              onChange={(e) => setTxnDraft({ ...txnDraft, shares: e.target.value })}
            />
            <input
              type="number"
              placeholder="Price"
              value={txnDraft.price}
              onChange={(e) => setTxnDraft({ ...txnDraft, price: e.target.value })}
            />
            <input
              type="number"
              placeholder="Commission"
              value={txnDraft.commission}
              onChange={(e) => setTxnDraft({ ...txnDraft, commission: e.target.value })}
            />
            <button type="button" onClick={saveNewTransaction}>
              Save
            </button>
            <button type="button" onClick={() => setAddingTxn(false)}>
              Cancel
            </button>
          </div>
        )}
      </div>

      {/* Open by default, unlike the Cash panels below: holdings are the
          main thing this tab is for, so the tab would look empty on arrival
          if this started collapsed. */}
      <details className="holdings-panel" open>
        <summary>
          <span className="panel-title">Holdings</span>
          <span className="panel-value">${fmtPanelTotal(openMarketValue)}</span>
          <span className="panel-count">
            {openCount} open / {holdings.length} total
          </span>
        </summary>
        <HoldingsTable holdings={holdings} onChanged={reload} />
      </details>

      <section className="cash-section">
        <h2>Cash</h2>
        {owners.map((owner) => (
          <CashPanel
            key={owner}
            owner={owner}
            entries={cash.filter((c) => c.owner === owner)}
            onChanged={reload}
          />
        ))}
      </section>
    </div>
  );
}
