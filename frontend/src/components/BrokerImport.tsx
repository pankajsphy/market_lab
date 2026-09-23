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

  // Two kinds of importable row, and leaving the second out was a real bug:
  // a day the ledger has *nothing* for, and a day it has only *part* of.
  // An import run mid-session records the fills that existed then, so a
  // later order on the same date lands in `differing` rather than
  // `broker_only`. That used to be a number on screen with no way to act on
  // it -- Shivani's 4DX.AX sat 635 shares short of the broker that way.
  const partial = (report?.differing ?? []).filter((e) => e.remainder_shares);
  const missing = [...(report?.broker_only ?? []), ...partial];
  const uncovered = missing.filter((e) => e.uncovered_shares);
  const selected = missing.filter((e) => chosen.has(key(e)));

  // What a given row would actually write: the whole broker side for a day
  // the ledger never saw, only the shortfall for one it half saw.
  const importable = (e: ReconcileEntry) => ({
    shares: e.remainder_shares ?? e.broker_shares ?? 0,
    price: e.remainder_shares ? (e.remainder_price ?? 0) : (e.broker_avg_price ?? 0),
  });

  const doImport = async () => {
    setBusy(true);
    setError(null);
    try {
      const rows: ImportRow[] = selected.map((e) => ({
        ticker: e.ticker,
        trade_date: e.date,
        side: e.side,
        ...importable(e),
        // Left at zero on purpose -- the broker's deal rows carry no fee, and
        // a plausible commission nobody checks is worse than a visible zero.
        commission: 0,
        note: e.remainder_shares
          ? `the ${e.remainder_shares} shares of ${e.date} the earlier import missed`
          : `imported from ${e.broker_fills} broker fill(s)`,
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
          {report ? `${missing.length} to import` : "not checked"}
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
                    {/* What this row would write, which for a partly-imported
                        day is the shortfall -- not the broker's whole day. */}
                    <td>{fmt(importable(entry).shares, 0)}</td>
                    <td>{fmt(importable(entry).price, 4)}</td>
                    {/* One ledger line per order, so several fills collapse
                        into one row -- worth showing, since the average price
                        is exactly that. */}
                    <td>{entry.broker_fills}</td>
                    {/* Left tickable, not disabled: the backend cannot know
                        for certain, and a row it is wrong about must still be
                        importable. Flagged loudly instead. */}
                    <td className="dup-warning">
                      {entry.remainder_shares
                        ? `tops up ${fmt(entry.ledger_shares, 0)} already recorded of the broker's ${fmt(entry.broker_shares, 0)}`
                        : entry.possible_duplicate_of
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
