import { useCallback, useState } from "react";
import type { ChartCardConfig } from "./types";

/** What a copied card carries. Identity (`id`), ownership (`tab_id`) and
 *  placement (`position`) are deliberately excluded: a pasted card is a new
 *  card on whichever tab is active, not a second reference to the original. */
export type CardClipboard = Omit<ChartCardConfig, "id" | "tab_id" | "position">;

const STORAGE_KEY = "market_lab.cardClipboard";

function read(): CardClipboard | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as CardClipboard) : null;
  } catch {
    // Private windows and blocked site-data both throw here rather than
    // returning null, and neither is a reason to break the dashboard.
    return null;
  }
}

/** Copy/paste buffer for chart cards.
 *
 * Backed by localStorage rather than component state so a card copied on one
 * tab can be pasted on another (each tab is its own route, so the dashboard
 * remounts in between) and so the buffer survives a reload. It is deliberately
 * NOT the system clipboard: the payload is a config object, and writing it to
 * the OS clipboard would clobber whatever text the user actually had there.
 */
export function useCardClipboard() {
  const [clipboard, setClipboard] = useState<CardClipboard | null>(read);

  const copy = useCallback((card: ChartCardConfig) => {
    const payload: CardClipboard = {
      symbol: card.symbol,
      ktype: card.ktype,
      indicator_ktype: card.indicator_ktype,
      lookback_days: card.lookback_days,
      indicators: [...card.indicators],
      width: card.width,
      height: card.height,
    };
    setClipboard(payload);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
    } catch {
      // Buffer still works for this session; it just won't outlive it.
    }
  }, []);

  return { clipboard, copy };
}
