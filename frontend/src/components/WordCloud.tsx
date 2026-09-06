import { useCallback, useEffect, useState } from "react";
import { fetchWordCloud } from "../api";
import type { WordCloudData } from "../types";

interface Props {
  symbol: string | null;
}

// What a ticker's coverage is about, as a tag cloud.
//
// Type size is scaled by each term's weight rather than plotted into an image:
// the terms stay selectable text, the panel reflows with the layout, and it
// needs no rendering dependency. The trade is that it is a ranked tag list
// rather than the packed-shape kind of word cloud.
//
// Loads from the server's cache only. A rebuild reaches moomoo's news endpoint,
// which is slow and often down, so refreshing is an explicit button rather than
// something a page load triggers.
export default function WordCloud({ symbol }: Props) {
  const [data, setData] = useState<WordCloudData | null>(null);
  const [period, setPeriod] = useState<"daily" | "weekly">("weekly");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (refresh: boolean) => {
      if (!symbol) return;
      setBusy(true);
      setError(null);
      try {
        setData(await fetchWordCloud(symbol, period, refresh));
      } catch (err) {
        setError((err as Error).message);
      } finally {
        setBusy(false);
      }
    },
    [symbol, period],
  );

  useEffect(() => {
    void load(false);
  }, [load]);

  if (!symbol) return null;

  return (
    <div className="word-cloud">
      <div className="word-cloud-head">
        <span className="claude-target">{symbol} chatter</span>
        <div className="word-cloud-periods">
          {(["daily", "weekly"] as const).map((p) => (
            <button
              key={p}
              type="button"
              className={period === p ? "active" : undefined}
              onClick={() => setPeriod(p)}
            >
              {p}
            </button>
          ))}
        </div>
        <button type="button" onClick={() => void load(true)} disabled={busy}>
          {busy ? "…" : "Refresh"}
        </button>
      </div>

      {error && <p className="error">{error}</p>}

      {data && data.terms.length > 0 && (
        <>
          <div className="word-cloud-terms">
            {data.terms.slice(0, 40).map((t) => (
              <span
                key={t.term}
                title={`${t.count} mentions`}
                // 11px at the lightest, 30px at the heaviest.
                style={{ fontSize: `${11 + t.weight * 19}px`, opacity: 0.45 + t.weight * 0.55 }}
              >
                {t.term}
              </span>
            ))}
          </div>
          <p className="hint">
            {data.documents} items · {data.start} to {data.end}
            {data.cached && " · cached"}
            {data.archive_items > 0 && ` · ${data.archive_items} archived`}
          </p>
        </>
      )}

      {data && data.terms.length === 0 && (
        <p className="hint">
          {data.stale_sources
            ? "The moomoo news service didn't respond, so nothing could be gathered — this is unknown, not an absence of news. The archive fills in whenever the service is reachable."
            : `Nothing published for ${symbol} in this window.`}
        </p>
      )}
    </div>
  );
}
