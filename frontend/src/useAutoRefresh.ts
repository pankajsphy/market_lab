import { useCallback, useEffect, useRef, useState } from "react";
import { isMarketOpen } from "./marketHours";
import type { ChartCardConfig } from "./types";

/** Bar length in minutes, per chart timeframe. */
const MINUTES_PER_BAR: Record<string, number> = {
  "1min": 1, "5min": 5, "15min": 15, "30min": 30, "1h": 60, "4h": 240, daily: 1440,
};

/** A card refreshes once per bar, but never less often than hourly: a daily
 *  card's current bar keeps moving all session, so waiting a full day to
 *  redraw it would leave it visibly stale by lunchtime. */
export function refreshMinutes(ktype: string): number {
  return Math.min(MINUTES_PER_BAR[ktype] ?? 60, 60);
}

/** Seconds after a bar closes before fetching it. The provider needs a moment
 *  to publish the completed bar; asking at exactly :00 tends to return the
 *  previous one. */
const LAG_SECONDS = 20;

/** Cards are staggered by this much so nine of them don't hit the backend in
 *  the same tick at the top of the hour. */
const STAGGER_SECONDS = 2;

/** Milliseconds until the next boundary of `periodMinutes`, wall-clock
 *  aligned, plus lag and this card's stagger slot.
 *
 *  Wall-clock alignment is the point: a plain setInterval started at 10:02
 *  would fire at 10:07, 10:12, ... and every fetch would sit two minutes
 *  behind the bar it was meant to show.
 */
export function nextTickMs(periodMinutes: number, slot: number, now: Date = new Date()): number {
  const periodMs = periodMinutes * 60_000;
  const lagMs = (LAG_SECONDS + slot * STAGGER_SECONDS) * 1000;
  const sinceEpoch = now.getTime();
  // Align on the local-midnight grid so boundaries land on :00/:05/:15 etc.
  const midnight = new Date(now).setHours(0, 0, 0, 0);
  const elapsed = sinceEpoch - midnight;
  const next = Math.floor(elapsed / periodMs) * periodMs + periodMs;
  const target = midnight + next + lagMs;
  // If the lag pushed the target past the following boundary, take the next.
  return target > sinceEpoch ? target - sinceEpoch : target + periodMs - sinceEpoch;
}

export interface RefreshState {
  /** Bumped per card id; ChartView refetches when its token changes. */
  tokens: Record<string, number>;
  /** When each card last refreshed. */
  lastRefreshed: Record<string, number>;
  refreshCard: (id: string) => void;
  refreshAll: () => void;
}

/**
 * Per-card auto-refresh on each card's own timeframe.
 *
 * Refreshes are skipped -- not queued -- when the browser tab is hidden or
 * the card's market is closed. Skipping rather than catching up is deliberate:
 * a dashboard reopened after the weekend should fetch once on becoming
 * visible, not replay every tick it missed.
 */
export function useAutoRefresh(
  cards: ChartCardConfig[],
  tabSymbol: string,
  enabled: boolean,
): RefreshState {
  const [tokens, setTokens] = useState<Record<string, number>>({});
  const [lastRefreshed, setLastRefreshed] = useState<Record<string, number>>({});

  const refreshCard = useCallback((id: string) => {
    setTokens((prev) => ({ ...prev, [id]: (prev[id] ?? 0) + 1 }));
    setLastRefreshed((prev) => ({ ...prev, [id]: Date.now() }));
  }, []);

  // Held in a ref so the scheduling effect doesn't depend on the callback
  // identity -- it would otherwise tear down and rebuild every timer on each
  // refresh, which is how aligned schedules drift.
  const refreshRef = useRef(refreshCard);
  refreshRef.current = refreshCard;

  const refreshAll = useCallback(() => {
    for (const card of cards) refreshRef.current(card.id);
  }, [cards]);

  // One self-rescheduling timer per card. `setTimeout` rather than
  // `setInterval`: each tick recomputes its own alignment, so the schedule
  // cannot drift and survives the machine sleeping through several bars.
  const schedule = cards.map((c) => `${c.id}:${c.ktype}:${c.symbol ?? tabSymbol}`).join("|");

  useEffect(() => {
    if (!enabled || cards.length === 0) return;

    const timers: number[] = [];
    cards.forEach((card, index) => {
      const period = refreshMinutes(card.ktype);
      const symbol = card.symbol ?? tabSymbol;

      const arm = () => {
        const delay = nextTickMs(period, index);
        timers.push(
          window.setTimeout(() => {
            if (document.visibilityState === "visible" && isMarketOpen(symbol)) {
              refreshRef.current(card.id);
            }
            arm();
          }, delay),
        );
      };
      arm();
    });

    return () => timers.forEach((t) => window.clearTimeout(t));
    // `schedule` collapses the card list to the fields that affect timing, so
    // resizing or retitling a card doesn't restart every timer.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, schedule, tabSymbol]);

  // Catch up once when the tab becomes visible again, so a dashboard left in
  // a background window is current the moment it's looked at.
  useEffect(() => {
    if (!enabled) return;
    const onVisible = () => {
      if (document.visibilityState !== "visible") return;
      for (const card of cards) {
        if (isMarketOpen(card.symbol ?? tabSymbol)) refreshRef.current(card.id);
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [enabled, cards, tabSymbol]);

  return { tokens, lastRefreshed, refreshCard, refreshAll };
}
