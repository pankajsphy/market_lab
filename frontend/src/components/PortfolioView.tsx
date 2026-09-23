import { Fragment, useEffect, useState } from "react";
import { addTransaction, fetchCash, fetchHoldings, fetchOwners, fetchPortfolioSummary } from "../api";
import { gainClass } from "../gain";
import type { CashEntry, CashOwner, CurrencySummary, Holding, PortfolioSummary, TradeSide } from "../types";
import HoldingsTable from "./HoldingsTable";
import PortfolioPerformanceChart from "./PortfolioPerformanceChart";
import BrokerImport from "./BrokerImport";
import CashPanel from "./CashPanel";
import SymbolInput from "./SymbolInput";
import { useDocumentTitle } from "../useDocumentTitle";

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

// A bare "$" cannot say which dollar, and this page shows two. Symbols are
// explicit rather than locale-inferred so an AUD figure never reads as USD
// on a US-locale browser -- the whole point of the split.
const CURRENCY_SYMBOL: Record<string, string> = { AUD: "A$", USD: "US$" };

function symbolFor(currency: string): string {
  return CURRENCY_SYMBOL[currency] ?? `${currency} `;
}

function CurrencyCards({ block }: { block: CurrencySummary }) {
  const unit = symbolFor(block.currency);
  return (
    <div className="portfolio-summary">
      <div className="summary-card summary-currency">
        <div className="summary-label">Currency</div>
        <div className="summary-value">{block.currency}</div>
      </div>
      <div className="summary-card">
        <div className="summary-label">Market Value</div>
        <div className="summary-value">{unit}{fmt(block.market_value)}</div>
      </div>
      <div className="summary-card">
        <div className="summary-label">Cash</div>
        <div className="summary-value">{unit}{fmt(block.cash)}</div>
      </div>
      <div className="summary-card">
        <div className="summary-label">Day Change</div>
        <div className={`summary-value ${gainClass(block.day_change_dollar)}`}>
          {fmtSigned(block.day_change_dollar)} ({fmtSigned(block.day_change_pct)}%)
        </div>
      </div>
      <div className="summary-card">
        <div className="summary-label">Unrealized G/L</div>
        <div className={`summary-value ${gainClass(block.unrealized_gl_dollar)}`}>
          {fmtSigned(block.unrealized_gl_dollar)} ({fmtSigned(block.unrealized_gl_pct)}%)
        </div>
      </div>
      <div className="summary-card">
        <div className="summary-label">Realized G/L</div>
        <div className={`summary-value ${gainClass(block.realized_gl_dollar)}`}>
          {fmtSigned(block.realized_gl_dollar)}
        </div>
      </div>
      <div className="summary-card">
        <div className="summary-label">Div Income</div>
        <div className="summary-value">{unit}{fmt(block.div_income)}</div>
      </div>
    </div>
  );
}

interface NewTransactionDraft {
  ticker: string;
  side: TradeSide;
  trade_date: string;
  shares: string;
  price: string;
  commission: string;
  owner: string;
}

const EMPTY_TRANSACTION_DRAFT: NewTransactionDraft = {
  ticker: "",
  side: "BUY",
  trade_date: "",
  shares: "",
  price: "",
  commission: "3",
  // Filled from the owner list once it loads. Deliberately blank rather than
  // defaulting to the first person: this form sits above both panels, so a
  // silent default would file trades under whoever happens to be first.
  owner: "",
};

// Top-level Portfolio tab: Yahoo-Finance-style holdings summary. Fetches
// holdings/summary/cash on mount (and on any `reload()`, triggered by any
// child CRUD action) -- everything below is derived state, no local
// running totals kept in this component.
export default function PortfolioView() {
  useDocumentTitle("Portfolio");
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
    Promise.all([fetchHoldings(), fetchPortfolioSummary(), fetchCash(), fetchOwners()])
      .then(([h, s, c, o]) => {
        if (cancelled) return;
        setHoldings(h);
        setSummary(s);
        setCash(c);
        setOwners(o);
        // The select has to show someone; seeding it here rather than in
        // the constant keeps the default tied to the real owner list.
        setTxnDraft((d) => (d.owner ? d : { ...d, owner: o[0] ?? "" }));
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
        owner: txnDraft.owner,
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

      {/* One row of cards per currency. Never a combined total -- see
          `portfolio.currency` for why nothing here is converted. */}
      {summary?.by_currency.map((block) => (
        <CurrencyCards key={block.currency} block={block} />
      ))}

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
              value={txnDraft.owner}
              onChange={(e) => setTxnDraft({ ...txnDraft, owner: e.target.value })}
            >
              {owners.map((owner) => (
                <option key={owner} value={owner}>
                  {owner}
                </option>
              ))}
            </select>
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

      {/* One panel per owner. The ledger covers two people's accounts, and
          pooling them would average two different cost bases into a price
          neither of them paid -- so the split is in the data, not just the
          layout. Open by default: holdings are the main thing this tab is
          for, so it would look empty on arrival if collapsed. */}
      <section className="holdings-section">
        {owners.map((owner) => {
          const theirs = holdings.filter((h) => h.owner === owner);
          // A panel per owner *and* currency. Splitting only by owner put an
          // ASX and a US position in one table under one "$" subtotal, which
          // is a total in neither currency. Panels appear only for currencies
          // actually held, so a purely-ASX owner still sees just one.
          const codes = [...new Set(theirs.map((h) => h.currency))].sort();
          return (
            <Fragment key={owner}>
              {codes.map((code) => {
                const mine = theirs.filter((h) => h.currency === code);
                const unit = symbolFor(code);
                const open = mine.filter((h) => h.status === "Open");
                const closed = mine.filter((h) => h.status !== "Open");
                const openValue = open.reduce((sum, h) => sum + (h.market_value ?? 0), 0);
                return (
                  <details className="holdings-panel" key={`${owner}-${code}`} open>
                    <summary>
                      <span className="panel-title">{owner} · {code} Holdings</span>
                      <span className="panel-value">{unit}{fmtPanelTotal(openValue)}</span>
                      <span className="panel-count">
                        {open.length} open / {mine.length} total
                      </span>
                    </summary>
                    {/* Open and closed answer different questions -- what is
                        at risk now, versus what a past position ended up
                        making -- and the closed list only grows. Open stays
                        expanded; closed is there when you go looking. */}
                    <details className="holdings-subpanel" open>
                      <summary>
                        <span className="panel-title">Open</span>
                        <span className="panel-value">{unit}{fmtPanelTotal(openValue)}</span>
                        <span className="panel-count">{open.length}</span>
                      </summary>
                      {open.length > 0 ? (
                        <HoldingsTable holdings={open} onChanged={reload} />
                      ) : (
                        <p className="hint">Nothing open for {owner} in {code}.</p>
                      )}
                    </details>
                    <details className="holdings-subpanel">
                      <summary>
                        <span className="panel-title">Closed</span>
                        <span className="panel-value">
                          {fmtSigned(closed.reduce((sum, h) => sum + h.realized_gain, 0))}
                        </span>
                        <span className="panel-count">{closed.length}</span>
                      </summary>
                      {closed.length > 0 ? (
                        <HoldingsTable holdings={closed} onChanged={reload} />
                      ) : (
                        <p className="hint">Nothing closed for {owner} in {code} yet.</p>
                      )}
                    </details>
                  </details>
                );
              })}

              {theirs.length === 0 && (
                <p className="hint">No holdings recorded for {owner} yet.</p>
              )}

              {/* One per owner, deliberately outside the currency loop: OpenD
                  logs in as a person, not a market, so this reconciles the
                  whole account. Rendering it inside would put an identical
                  importer under every currency panel. */}
              <BrokerImport owner={owner} onChanged={reload} />
            </Fragment>
          );
        })}
      </section>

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
