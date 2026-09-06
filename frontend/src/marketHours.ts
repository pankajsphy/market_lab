// Is the exchange behind a symbol trading right now?
//
// Auto-refresh polls a live feed, and outside a session there is nothing new
// to fetch -- without this the dashboard would re-request Friday's closing
// bars all weekend. The repo has session logic inside the intraday setups,
// but nothing reusable that answers this question, and it is a browser-side
// concern here (the timers live in the browser), so it lives in the frontend.
//
// Deliberately coarse: regular session only, no half-days and no exchange
// holiday calendar. The failure mode is a handful of wasted requests on a
// holiday, which is far cheaper than shipping a holiday table that silently
// goes stale.

type Exchange = "ASX" | "US";

interface Session {
  timeZone: string;
  /** Minutes from midnight, local to the exchange. */
  open: number;
  close: number;
}

const SESSIONS: Record<Exchange, Session> = {
  // 10:00-16:00 AEST/AEDT. The IANA zone handles daylight saving itself.
  ASX: { timeZone: "Australia/Sydney", open: 10 * 60, close: 16 * 60 },
  // 09:30-16:00 ET, regular hours only -- pre/post market bars are not what
  // these charts draw.
  US: { timeZone: "America/New_York", open: 9 * 60 + 30, close: 16 * 60 },
};

export function exchangeOf(symbol: string): Exchange {
  const upper = symbol.toUpperCase();
  return upper.endsWith(".AX") || upper.startsWith("AU.") ? "ASX" : "US";
}

/** Weekday (0=Sun) and minutes-from-midnight, as read in `timeZone`. */
function localParts(now: Date, timeZone: string): { weekday: number; minutes: number } {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(now);

  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  const weekday = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].indexOf(get("weekday"));
  // "24" is how some locales render midnight in hour12:false.
  const hour = Number(get("hour")) % 24;
  return { weekday, minutes: hour * 60 + Number(get("minute")) };
}

export function isMarketOpen(symbol: string, now: Date = new Date()): boolean {
  const session = SESSIONS[exchangeOf(symbol)];
  const { weekday, minutes } = localParts(now, session.timeZone);
  if (weekday === 0 || weekday === 6) return false;
  return minutes >= session.open && minutes < session.close;
}

/** Human label for the refresh indicator, e.g. "ASX closed". */
export function marketLabel(symbol: string): string {
  return exchangeOf(symbol);
}
