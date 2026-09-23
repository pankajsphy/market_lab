import { useCallback, useEffect, useState } from "react";
import { deletePaperPosition, fetchPaperBook } from "../api";
import Term from "./Term";
import type { PaperBook } from "../types";

// Hypothetical positions, marked against the chain archive.
//
// **This is not money.** It is kept in its own database and never summed into
// the real portfolio's totals — the two appear on different pages for that
// reason.
//
// Marks come from the archive rather than a live quote, so this page costs no
// gateway calls at all. The consequence is that a stale archive means stale
// P&L, which is why a stale archive is called out here rather than left to be
// discovered — the archive's own panel, and the button that feeds it, live in
// ArchiveHealth.

function money(v: number | null | undefined): string {
  if (v === null || v === undefined) return "--";
  return `${v < 0 ? "-" : ""}$${Math.abs(v).toFixed(2)}`;
}

function signed(v: number | null | undefined): string {
  if (v === null || v === undefined) return "--";
  return `${v > 0 ? "+" : ""}${v.toFixed(2)}`;
}

function tone(v: number | null | undefined): string {
  if (v === null || v === undefined) return "";
  return v > 0 ? "gain-positive" : v < 0 ? "gain-negative" : "";
}

export default function PaperPositions({ refreshKey = 0 }: { refreshKey?: number }) {
  const [book, setBook] = useState<PaperBook | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    fetchPaperBook().then(setBook).catch((e) => setError((e as Error).message));
  }, []);

  useEffect(load, [load, refreshKey]);

  const remove = async (id: number) => {
    setBusy(true);
    try {
      await deletePaperPosition(id);
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (error) return <p className="error">{error}</p>;
  if (!book || book.positions.length === 0) return null;

  return (
    <section className="options-section">
      <div className="options-head">
        <span className="panel-title">Paper positions</span>
        <span className="hint">hypothetical — never counted as real money</span>
      </div>

      {book.archive.stale && (
        <p className="error">
          Marked to {book.archive.last_day ?? "never"}
          {book.archive.days_since_last !== null && `, ${book.archive.days_since_last} days ago`},
          not to today — see the chain archive panel below.
        </p>
      )}

      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th>Position</th>
              <th>Opened</th>
              <th><Term hint="What the position cost to open, at the prices quoted that day. Negative is a credit.">Cost</Term></th>
              <th><Term hint="What it is worth at the most recent archived marks, using the mid where there was a quote.">Value</Term></th>
              <th>P&amp;L</th>
              <th><Term hint="The day these marks come from. Marks are read from the archive, never fetched live, so this can lag today.">Marked</Term></th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {book.positions.map((p) => (
              <tr key={p.id}>
                <td>
                  {p.name}
                  <span className="hint"> {p.legs.length} legs · {p.symbol}</span>
                  {p.incomplete_mark && (
                    // A spread priced from one leg is a different position,
                    // so this says so rather than showing a plausible number.
                    <span className="hint"> · some legs unmarked, value partial</span>
                  )}
                </td>
                <td>
                  {p.opened_at}
                  {p.spot_at_open !== null && (
                    <span className="hint"> at {p.spot_at_open.toFixed(2)}</span>
                  )}
                </td>
                <td>{money(p.net_cost)}</td>
                <td>{money(p.value)}</td>
                <td className={tone(p.pnl)}>{signed(p.pnl)}</td>
                <td className="hint">{p.marked_to ?? "not archived"}</td>
                <td>
                  <button type="button" disabled={busy} onClick={() => void remove(p.id)}>
                    ✕
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">
        Marked from the archive, so history extends back to whenever archiving
        started — not to when the position was opened. A position whose contracts
        are outside the archived window is picked up on the next refresh.
      </p>
    </section>
  );
}
