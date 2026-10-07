import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Fetch now, then again every `intervalMs` while `active` -- and stop when
 * the tab is hidden, since a background tab polling the backend is quota
 * and log noise for nobody. `reload()` refetches at once after an action.
 *
 * The loader is held in a ref so callers can pass an inline arrow without
 * restarting the timer on every render.
 */
export function usePolled<T>(load: () => Promise<T>, intervalMs: number, active = true) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loader = useRef(load);
  loader.current = load;

  const reload = useCallback(() => {
    loader.current().then(
      (value) => { setData(value); setError(null); },
      (e: Error) => setError(e.message),
    );
  }, []);

  useEffect(() => {
    reload();
    if (!active) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") reload();
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [reload, intervalMs, active]);

  return { data, error, reload, setData };
}
