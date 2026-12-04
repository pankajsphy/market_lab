import { useEffect, useState } from "react";
import { addTransaction, deleteTransaction, fetchTransactions, updateTransaction } from "../api";
import { gainClass } from "../gain";
import type { Transaction, TradeSide } from "../types";
import { useSort } from "../useSort";
import SortableHeader from "./SortableHeader";

interface Props {
  ticker: string;
  // Whose book this ticker's trades come from. Without it the table would
  // list both people's trades under one person's holding row, and a new
  // trade entered here would land on the default owner rather than the
  // panel it was typed into.
  owner: string;
  // Bumped by the parent whenever a change here should also refresh the
  // Holdings table (which shows this ticker's aggregate numbers).
  onChanged: () => void;
}

interface DraftRow {
  side: TradeSide;
  trade_date: string;
  shares: string;
  price: string;
  commission: string;
  note: string;
}

const EMPTY_DRAFT: DraftRow = { side: "BUY", trade_date: "", shares: "", price: "", commission: "3", note: "" };

function fmt(value: number | null, digits = 2): string {
  return value === null ? "--" : value.toFixed(digits);
}

type SortKey = "trade_date" | "side" | "shares" | "price" | "commission" | "total_value" | "realized_gain" | "note";

const TRANSACTION_COLUMNS: { key: SortKey; label: string }[] = [
  { key: "trade_date", label: "Date" },
  { key: "side", label: "Type" },
  { key: "shares", label: "Shares" },
  { key: "price", label: "Cost/Share" },
  { key: "commission", label: "Commn" },
  { key: "total_value", label: "Total Cost" },
  { key: "realized_gain", label: "Realized Gain" },
  { key: "note", label: "Note" },
];

export default function TransactionsTable({ ticker, owner, onChanged }: Props) {
  const [rows, setRows] = useState<Transaction[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState<DraftRow>(EMPTY_DRAFT);
  const [addingRow, setAddingRow] = useState(false);
  const [addDraft, setAddDraft] = useState<DraftRow>(EMPTY_DRAFT);
  const { sorted: sortedRows, sortKey, sortDir, handleSort } = useSort<Transaction, SortKey>(
    rows,
    (row, key) => row[key],
    "trade_date",
  );

  const load = () => {
    setLoading(true);
    fetchTransactions(ticker, owner)
      .then(setRows)
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(load, [ticker, owner]);

  const startEdit = (row: Transaction) => {
    setEditingId(row.id);
    setEditDraft({
      side: row.side,
      trade_date: row.trade_date,
      shares: String(row.shares),
      price: String(row.price),
      commission: String(row.commission),
      note: row.note ?? "",
    });
  };

  const saveEdit = async (id: number) => {
    setError(null);
    try {
      await updateTransaction(id, {
        side: editDraft.side,
        trade_date: editDraft.trade_date,
        shares: Number(editDraft.shares),
        price: Number(editDraft.price),
        commission: Number(editDraft.commission),
        note: editDraft.note || null,
      });
      setEditingId(null);
      load();
      onChanged();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const remove = async (id: number) => {
    setError(null);
    try {
      await deleteTransaction(id);
      load();
      onChanged();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const saveAdd = async () => {
    setError(null);
    try {
      await addTransaction({
        ticker,
        owner,
        side: addDraft.side,
        trade_date: addDraft.trade_date,
        shares: Number(addDraft.shares),
        price: Number(addDraft.price),
        commission: Number(addDraft.commission),
        note: addDraft.note || null,
      });
      setAddingRow(false);
      setAddDraft(EMPTY_DRAFT);
      load();
      onChanged();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  if (loading) return <p>Loading transactions…</p>;

  return (
    <div className="transactions-table">
      {error && <p className="error">{error}</p>}
      {/* Above the table, with the draft row: a ledger grows over time, so a
          control pinned under the last row drifts further off-screen with
          every trade added. */}
      {!addingRow && (
        <button type="button" className="add-transaction" onClick={() => setAddingRow(true)}>
          Add Transaction
        </button>
      )}
      <table>
        <thead>
          <tr>
            <SortableHeader columns={TRANSACTION_COLUMNS} sortKey={sortKey} sortDir={sortDir} onSort={handleSort} />
            <th></th>
          </tr>
        </thead>
        <tbody>
          {addingRow && (
            <tr>
              <td>
                <input
                  type="date"
                  value={addDraft.trade_date}
                  onChange={(e) => setAddDraft({ ...addDraft, trade_date: e.target.value })}
                />
              </td>
              <td>
                <select
                  value={addDraft.side}
                  onChange={(e) => setAddDraft({ ...addDraft, side: e.target.value as TradeSide })}
                >
                  <option value="BUY">Buy</option>
                  <option value="SELL">Sell</option>
                </select>
              </td>
              <td>
                <input
                  type="number"
                  placeholder="Shares"
                  value={addDraft.shares}
                  onChange={(e) => setAddDraft({ ...addDraft, shares: e.target.value })}
                />
              </td>
              <td>
                <input
                  type="number"
                  placeholder="Price"
                  value={addDraft.price}
                  onChange={(e) => setAddDraft({ ...addDraft, price: e.target.value })}
                />
              </td>
              <td>
                <input
                  type="number"
                  value={addDraft.commission}
                  onChange={(e) => setAddDraft({ ...addDraft, commission: e.target.value })}
                />
              </td>
              <td colSpan={2}>
                <input
                  value={addDraft.note}
                  placeholder="Note"
                  onChange={(e) => setAddDraft({ ...addDraft, note: e.target.value })}
                />
              </td>
              <td colSpan={2}>
                <button type="button" onClick={saveAdd}>
                  Save
                </button>
                <button type="button" onClick={() => setAddingRow(false)}>
                  Cancel
                </button>
              </td>
            </tr>
          )}
          {sortedRows.map((row) =>
            editingId === row.id ? (
              <tr key={row.id}>
                <td>
                  <input
                    type="date"
                    value={editDraft.trade_date}
                    onChange={(e) => setEditDraft({ ...editDraft, trade_date: e.target.value })}
                  />
                </td>
                <td>
                  <select
                    value={editDraft.side}
                    onChange={(e) => setEditDraft({ ...editDraft, side: e.target.value as TradeSide })}
                  >
                    <option value="BUY">Buy</option>
                    <option value="SELL">Sell</option>
                  </select>
                </td>
                <td>
                  <input
                    type="number"
                    value={editDraft.shares}
                    onChange={(e) => setEditDraft({ ...editDraft, shares: e.target.value })}
                  />
                </td>
                <td>
                  <input
                    type="number"
                    value={editDraft.price}
                    onChange={(e) => setEditDraft({ ...editDraft, price: e.target.value })}
                  />
                </td>
                <td>
                  <input
                    type="number"
                    value={editDraft.commission}
                    onChange={(e) => setEditDraft({ ...editDraft, commission: e.target.value })}
                  />
                </td>
                <td colSpan={2}>
                  <input
                    value={editDraft.note}
                    placeholder="Note"
                    onChange={(e) => setEditDraft({ ...editDraft, note: e.target.value })}
                  />
                </td>
                <td colSpan={2}>
                  <button type="button" onClick={() => saveEdit(row.id)}>
                    Save
                  </button>
                  <button type="button" onClick={() => setEditingId(null)}>
                    Cancel
                  </button>
                </td>
              </tr>
            ) : (
              <tr key={row.id}>
                <td>{row.trade_date}</td>
                <td>{row.side === "BUY" ? "Buy" : "Sell"}</td>
                <td>
                  {row.shares}
                  {row.split_factor != null && row.split_factor !== 1 && (
                    <span className="hint" title="Recorded as executed. A later split or consolidation changed the share count; holdings use the adjusted figures.">
                      {" "}→ {+(row.shares * row.split_factor).toFixed(4)} after split
                    </span>
                  )}
                </td>
                <td>
                  {fmt(row.price)}
                  {row.split_factor != null && row.split_factor !== 1 && (
                    <span className="hint"> → {fmt(row.price / row.split_factor)}</span>
                  )}
                </td>
                <td>{fmt(row.commission)}</td>
                <td>{fmt(row.total_value)}</td>
                <td className={gainClass(row.realized_gain)}>
                  {row.realized_gain === null
                    ? "--"
                    : `${fmt(row.realized_gain)} (${fmt(row.realized_gain_pct, 1)}%)`}
                </td>
                <td>{row.note ?? ""}</td>
                <td>
                  <button type="button" onClick={() => startEdit(row)}>
                    Edit
                  </button>
                  <button type="button" onClick={() => remove(row.id)}>
                    Delete
                  </button>
                </td>
              </tr>
            ),
          )}
        </tbody>
      </table>
    </div>
  );
}
