import { useCallback, useEffect, useState } from "react";
import { fetchWaveEntries } from "../api";
import type { WaveEntryZone } from "../types";

interface Props {
  symbol: string | null;
}

// Live Elliott wave entry zones, each with the rule that invalidates it
// (BigBeluga Wave Analysis lesson 13).
//
// The lesson's framing is why this panel shows what it shows: "a wave count is
// not a signal -- it is a map of where you are", and its value is that it
// "identifies invalidation levels before entry". So the invalidation is given
// the same weight as the zone, never a footnote.
//
// **Reached and confirmed are drawn differently on purpose.** "The zone says
// where. Structure says when" -- and on this watchlist that distinction is the
// entire edge: a zone price merely touched wins 49.6% over 7,821 trades, while
// one followed by a lower-degree change of character wins 63.0% over 308. A
// panel that showed only "price is in the zone" would be advertising the coin
// flip.
//
// Invalidated zones are never listed. The count itself discarded them, and a
// list of discarded levels is the "constant relabeling" the lesson refuses to
// support.
const KIND_LABELS: Record<string, string> = {
  wave_two: "Wave 2",
  wave_four: "Wave 4",
  correction_c: "Correction C",
};

function statusClass(status: string): string {
  if (status === "confirmed") return "wave-confirmed";
  if (status === "reached") return "wave-reached";
  return "wave-pending";
}

export default function WaveEntries({ symbol }: Props) {
  const [entries, setEntries] = useState<WaveEntryZone[]>([]);
  const [total, setTotal] = useState(0);
  const [last, setLast] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!symbol) {
      setEntries([]);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const data = await fetchWaveEntries(symbol);
      setEntries(data.entries);
      setTotal(data.total);
      setLast(data.last);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }, [symbol]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!symbol) return null;
  if (!busy && !error && entries.length === 0) return null;

  const confirmed = entries.filter((e) => e.status === "confirmed").length;

  return (
    <details className="wave-entries">
      <summary>
        <span className="panel-title">Wave entries</span>
        <span className="panel-count">
          {busy ? "checking…" : `${confirmed} confirmed of ${total} live`}
        </span>
      </summary>

      <div className="wave-entries-body">
        {error && <p className="error">{error}</p>}

        <p className="hint">
          A zone is not a trade. Reaching one wins 49.6% on this watchlist;
          reaching it <em>and</em> getting a lower-degree change of character wins
          63.0%. Only “confirmed” is the setup.
        </p>

        <ul>
          {entries.map((entry) => (
            <li key={`${entry.kind}-${entry.knowable_at}-${entry.zone_low}`}>
              <div className="wave-entry-head">
                <span className={`wave-status ${statusClass(entry.status)}`}>
                  {entry.status}
                </span>
                <span className="panel-title">
                  {KIND_LABELS[entry.kind] ?? entry.kind} {entry.direction}
                </span>
                <span className="hint">{entry.distance_pct.toFixed(1)}% away</span>
              </div>
              <div className="wave-entry-levels">
                <span>
                  zone <strong>{entry.zone_low.toFixed(4)}–{entry.zone_high.toFixed(4)}</strong>
                </span>
                {/* Same visual weight as the zone: the lesson's point is that
                    this is the only objective part of the idea. */}
                <span className="wave-invalidation">
                  invalid beyond <strong>{entry.invalidation.toFixed(4)}</strong>
                </span>
                <span>target {entry.target.toFixed(4)}</span>
              </div>
              <p className="hint">
                {entry.rule || entry.target_basis}
                {entry.depth !== null && ` · retraced ${(entry.depth * 100).toFixed(0)}%`}
                {entry.kind === "wave_four" &&
                  " · target is wave 5, usually smaller than wave 3"}
              </p>
            </li>
          ))}
        </ul>

        {last !== null && (
          <p className="hint">
            Last {last.toFixed(4)}. A far invalidation means a smaller position, not a
            nearer stop.
          </p>
        )}
      </div>
    </details>
  );
}
