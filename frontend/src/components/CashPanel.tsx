import { useState } from "react";
import { addCash, deleteCash } from "../api";
import type { CashEntry, CashOwner, CashType } from "../types";

function fmt(value: number, digits = 2): string {
  return value.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

interface Props {
  owner: CashOwner;
  entries: CashEntry[];
  onChanged: () => void;
}

// One person's cash ledger, as a collapsible section. Each owner gets their
// own panel (see PortfolioView), so the add form lives here rather than in
// the parent -- that way a new transaction is attributed to the panel it was
// entered in and the owner can't be picked wrongly.
//
// Collapsed by default: the panels are reference material you open when
// reconciling, not something to scroll past on every visit. Native <details>
// keeps this to zero JS, matching the indicator categories in the Chart tab.
export default function CashPanel({ owner, entries, onChanged }: Props) {
  const [adding, setAdding] = useState(false);
  const [type, setType] = useState<CashType>("DEPOSIT");
  const [date, setDate] = useState("");
  const [amount, setAmount] = useState("");
  const [error, setError] = useState<string | null>(null);

  // Withdrawals count against deposits, so the header shows what this
  // person has actually put in rather than the gross of both directions.
  const net = entries.reduce((sum, e) => sum + (e.type === "DEPOSIT" ? e.amount : -e.amount), 0);

  const save = async () => {
    setError(null);
    try {
      await addCash({ owner, type, txn_date: date, amount: Number(amount) });
      setAdding(false);
      setDate("");
      setAmount("");
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const remove = async (id: number) => {
    setError(null);
    try {
      await deleteCash(id);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <details className="cash-panel">
      <summary>
        <span className="panel-title">{owner}</span>
        <span className="panel-value">${fmt(net)}</span>
        <span className="panel-count">
          {entries.length} {entries.length === 1 ? "transaction" : "transactions"}
        </span>
      </summary>

      {error && <p className="error">{error}</p>}

      <table>
        <thead>
          <tr>
            <th>Date</th>
            <th>Type</th>
            <th>Amount</th>
            <th>Note</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {entries.map((entry) => (
            <tr key={entry.id}>
              <td>{entry.txn_date}</td>
              <td>{entry.type === "DEPOSIT" ? "Deposit" : "Withdrawal"}</td>
              <td>{fmt(entry.amount)}</td>
              <td>{entry.note ?? ""}</td>
              <td>
                <button type="button" onClick={() => remove(entry.id)}>
                  Delete
                </button>
              </td>
            </tr>
          ))}
          {entries.length === 0 && !adding && (
            <tr>
              <td colSpan={5} className="cash-panel-empty">
                No cash transactions for {owner} yet.
              </td>
            </tr>
          )}
          {adding && (
            <tr>
              <td>
                <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
              </td>
              <td>
                <select value={type} onChange={(e) => setType(e.target.value as CashType)}>
                  <option value="DEPOSIT">Deposit</option>
                  <option value="WITHDRAWAL">Withdrawal</option>
                </select>
              </td>
              <td>
                <input type="number" value={amount} onChange={(e) => setAmount(e.target.value)} />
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
          Add Cash Transaction
        </button>
      )}
    </details>
  );
}
