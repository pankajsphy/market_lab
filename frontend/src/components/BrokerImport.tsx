import { useState } from "react";
import { fetchReconciliation, importFromBroker } from "../api";
import type { ImportRow } from "../api";
import type { ReconcileEntry, Reconciliation } from "../types";

interface Props {
  owner: string;
  onChanged: () => void;
}

function fmt(value: number | null, digits = 2): string {
  return value === null ? "--" : value.toFixed(digits);
}

// Fills the broker has that this owner's ledger doesn't, offered for import.
//
// Exists because the Portfolio page reads the hand-entered ledger while the
// broker feed is live, so every trade either of them makes is invisible here
// until someone types it in. This is the two-click version of that.
//
// Deliberately not automatic. The broker is the source of truth about what
// filled, but the ledger is the user's own record -- it also holds CMC trades
// OpenD cannot see, and rows whose quantities were entered combined. Writing
// to it without being asked would be the wrong kind of helpful.
export default function BrokerImport({ owner, onChanged }: Props) {
  const [report, setReport] = useState<Reconciliation | null>(null);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const key = (e: ReconcileEntry) => `${e.ticker}|${e.date}|${e.side}`;

  const load = async () => {
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      const next = await fetchReconciliation(owner);
      setReport(next);
      // Nothing pre-ticked: importing is a write to a financial record, and
      // the default should be that the user chose each row.
      setChosen(new Set());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const toggle = (entry: ReconcileEntry) => {
    setChosen((prev) => {
      const next = new Set(prev);
      const id = key(entry);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const missing = report?.broker_only ?? [];
  const uncovered = missing.filter((e) => e.uncovered_shares);
  const selected = missing.filter((e) => chosen.has(key(e)));

  const doImport = async () => {
    setBusy(true);
    setError(null);
    try {
      const rows: ImportRow[] = selected.map((e) => ({
        ticker: e.ticker,
        trade_date: e.date,
        side: e.side,
        shares: e.broker_shares ?? 0,
        price: e.broker_avg_price ?? 0,
        // Left at zero on purpose -- the broker's deal rows carry no fee, and
        // a plausible commission nobody checks is worse than a visible zero.
        commission: 0,
        note: `imported from ${e.broker_fills} broker fill(s)`,
      }));
      const result = await importFromBroker(owner, rows);
      setDone(`Imported ${result.imported} trade(s). Commission is 0 on each — edit if there was brokerage.`);
      setChosen(new Set());
      await load();
      onChanged();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <details className="broker-import">
      <summary>
        <span className="panel-title">Import from broker</span>
        <span className="panel-count">
          {report ? `${missing.length} not in the ledger` : "not checked"}
        </span>
      </summary>

      <div className="broker-import-body">
        <button type="button" onClick={load} disabled={busy}>
          {busy ? "Checking…" : "Check broker"}
        </button>

        {error && <p className="error">{error}</p>}
        {done && <p className="hint">{done}</p>}

        {report && (
          <p className="hint">
            {report.counts.agreed} agree · {report.counts.differing} differ ·{" "}
            {report.counts.ledger_only} only in the ledger ·{" "}
            {report.counts.other_broker} from another broker
            {report.broker_note ? ` · ${report.broker_note}` : ""}
          </p>
        )}

        {uncovered.length > 0 && (
          <p className="hint">
            {uncovered.map((e) => e.ticker).join(", ")}: the ledger has nothing to
            sell. Usually a broker promotional share — granted, never bought — so
            add a buy at price 0 dated before the sale, then import. Without it the
            whole batch is refused.
          </p>
        )}

        {missing.some((e) => e.possible_duplicate_of) && (
          <p className="hint">
            Rows marked “already in the ledger?” match an existing entry of the same
            shape within a few days — this ledger date-shifts and consolidates, so
            importing one would double the position. Check before ticking.
          </p>
        )}

        {report && missing.length === 0 && (
          <p className="hint">Nothing to import — the broker has no fills this ledger is missing.</p>
        )}

        {missing.length > 0 && (
          <>
            <table className="broker-import-table">
              <thead>
                <tr>
                  <th></th>
                  <th>Ticker</th>
                  <th>Date</th>
                  <th>Side</th>
                  <th>Shares</th>
                  <th>Avg price</th>
                  <th>Fills</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {missing.map((entry) => (
                  <tr
                    key={key(entry)}
                    className={
                      entry.possible_duplicate_of || entry.uncovered_shares ? "maybe-dup" : undefined
                    }
                  >
                    <td>
                      <input
                        type="checkbox"
                        checked={chosen.has(key(entry))}
                        onChange={() => toggle(entry)}
                      />
                    </td>
                    <td>{entry.ticker}</td>
                    <td>{entry.date}</td>
                    <td>{entry.side}</td>
                    <td>{fmt(entry.broker_shares, 0)}</td>
                    <td>{fmt(entry.broker_avg_price, 4)}</td>
                    {/* One ledger line per order, so several fills collapse
                        into one row -- worth showing, since the average price
                        is exactly that. */}
                    <td>{entry.broker_fills}</td>
                    {/* Left tickable, not disabled: the backend cannot know
                        for certain, and a row it is wrong about must still be
                        importable. Flagged loudly instead. */}
                    <td className="dup-warning">
                      {entry.possible_duplicate_of
                        ? `already in the ledger? dated ${entry.possible_duplicate_of}`
                        : entry.uncovered_shares
                          ? `nothing to sell — ${entry.uncovered_shares} not held`
                          : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <button type="button" onClick={doImport} disabled={busy || selected.length === 0}>
              Import {selected.length} selected
            </button>
          </>
        )}
      </div>
    </details>
  );
}
