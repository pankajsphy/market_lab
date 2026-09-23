import { Fragment, useEffect, useState } from "react";
import { addDividend, deleteDividend, fetchDividends } from "../api";
import { gainClass } from "../gain";
import type { Dividend, Holding } from "../types";
import { useSort } from "../useSort";
import SortableHeader from "./SortableHeader";
import TransactionsTable from "./TransactionsTable";

interface Props {
  holdings: Holding[];
  onChanged: () => void;
}

function fmt(value: number | null, digits = 2): string {
  return value === null ? "--" : value.toFixed(digits);
}

function GainCell({ dollar, pct }: { dollar: number | null; pct: number | null }) {
  if (dollar === null) return <>--</>;
  return (
    <span className={gainClass(dollar)}>
      {dollar.toFixed(2)}
      {pct !== null && ` (${pct.toFixed(1)}%)`}
    </span>
  );
}

type SortKey =
  | "ticker"
  | "status"
  | "shares"
  | "last_price"
  | "avg_cost"
  | "total_cost"
  | "market_value"
  | "div_income"
  | "day_gain_dollar"
  | "total_gain_dollar"
  | "realized_gain";

const HOLDINGS_COLUMNS: { key: SortKey; label: string }[] = [
  { key: "ticker", label: "Symbol" },
  { key: "status", label: "Status" },
  { key: "shares", label: "Shares" },
  { key: "last_price", label: "Last Price" },
  { key: "avg_cost", label: "AC/Share" },
  { key: "total_cost", label: "Total Cost" },
  { key: "market_value", label: "Market Value" },
  { key: "div_income", label: "Tot Div Income" },
  { key: "day_gain_dollar", label: "Day Gain UNRL" },
  { key: "total_gain_dollar", label: "Tot Gain UNRL" },
  { key: "realized_gain", label: "Realized Gain" },
];

function DividendsPanel({ ticker, onChanged }: { ticker: string; onChanged: () => void }) {
  const [rows, setRows] = useState<Dividend[]>([]);
  const [loading, setLoading] = useState(true);
  const [adding, setAdding] = useState(false);
  const [payDate, setPayDate] = useState("");
  const [amount, setAmount] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    fetchDividends(ticker)
      .then(setRows)
      .finally(() => setLoading(false));
  };

  useEffect(load, [ticker]);

  const save = async () => {
    setError(null);
    try {
      await addDividend({ ticker, pay_date: payDate, amount: Number(amount) });
      setAdding(false);
      setPayDate("");
      setAmount("");
      load();
      onChanged();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const remove = async (id: number) => {
    await deleteDividend(id);
    load();
    onChanged();
  };

  if (loading) return <p>Loading dividends…</p>;

  return (
    <div className="dividends-panel">
      {error && <p className="error">{error}</p>}
      <table>
        <thead>
          <tr>
            <th>Pay Date</th>
            <th>Amount</th>
            <th>Note</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <td>{row.pay_date}</td>
              <td>{fmt(row.amount)}</td>
              <td>{row.note ?? ""}</td>
              <td>
                <button type="button" onClick={() => remove(row.id)}>
                  Delete
                </button>
              </td>
            </tr>
          ))}
          {adding && (
            <tr>
              <td>
                <input type="date" value={payDate} onChange={(e) => setPayDate(e.target.value)} />
              </td>
              <td>
                <input
                  type="number"
                  placeholder="Amount"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                />
              </td>
              <td colSpan={2}>
                <button type="button" onClick={save}>
                  Save
                </button>
                <button type="button" onClick={() => setAdding(false)}>
                  Cancel
                </button>
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {!adding && (
        <button type="button" onClick={() => setAdding(true)}>
          Add Dividend
        </button>
      )}
    </div>
  );
}

export default function HoldingsTable({ holdings, onChanged }: Props) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const [detailTab, setDetailTab] = useState<"transactions" | "dividends">("transactions");
  const { sorted: sortedHoldings, sortKey, sortDir, handleSort } = useSort<Holding, SortKey>(
    holdings,
    (row, key) => row[key],
    "ticker",
  );

  const toggle = (ticker: string) => {
    if (expanded === ticker) {
      setExpanded(null);
    } else {
      setExpanded(ticker);
      setDetailTab("transactions");
    }
  };

  if (holdings.length === 0) {
    return <p>No holdings yet -- add a transaction to get started.</p>;
  }

  return (
    <table className="holdings-table">
      <thead>
        <tr>
          <th></th>
          <SortableHeader columns={HOLDINGS_COLUMNS} sortKey={sortKey} sortDir={sortDir} onSort={handleSort} />
        </tr>
      </thead>
      <tbody>
        {sortedHoldings.map((h) => (
          <Fragment key={`${h.owner}-${h.ticker}`}>
            <tr className="holdings-row" onClick={() => toggle(h.ticker)}>
              <td>{expanded === h.ticker ? "▾" : "▸"}</td>
              <td>
                {h.ticker}
                {h.contract && <span className="contract-tag" title={h.contract}>OPT</span>}
              </td>
              <td>{h.status}</td>
              <td>
                {h.shares}
                {/* The price columns are per underlying share, the money
                    columns are per contract; without this the row looks
                    like an arithmetic error. */}
                {h.multiplier > 1 && <span className="hint"> x{h.multiplier}</span>}
              </td>
              <td>{fmt(h.last_price)}</td>
              <td>{fmt(h.avg_cost)}</td>
              <td>{fmt(h.total_cost)}</td>
              <td>{fmt(h.market_value)}</td>
              <td>{fmt(h.div_income)}</td>
              <td>
                <GainCell dollar={h.day_gain_dollar} pct={h.day_gain_pct} />
              </td>
              <td>
                <GainCell dollar={h.total_gain_dollar} pct={h.total_gain_pct} />
              </td>
              <td className={gainClass(h.realized_gain)}>{fmt(h.realized_gain)}</td>
            </tr>
            {expanded === h.ticker && (
              <tr className="holdings-detail-row">
                <td colSpan={12}>
                  <div className="detail-tab-bar">
                    <button
                      type="button"
                      className={detailTab === "transactions" ? "tab active" : "tab"}
                      onClick={() => setDetailTab("transactions")}
                    >
                      Transactions
                    </button>
                    <button
                      type="button"
                      className={detailTab === "dividends" ? "tab active" : "tab"}
                      onClick={() => setDetailTab("dividends")}
                    >
                      Dividends
                    </button>
                  </div>
                  {detailTab === "transactions" ? (
                    <TransactionsTable ticker={h.ticker} owner={h.owner} onChanged={onChanged} />
                  ) : (
                    <DividendsPanel ticker={h.ticker} onChanged={onChanged} />
                  )}
                </td>
              </tr>
            )}
          </Fragment>
        ))}
      </tbody>
    </table>
  );
}
