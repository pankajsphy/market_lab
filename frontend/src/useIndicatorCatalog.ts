import { useEffect, useState } from "react";
import { fetchIndicators } from "./api";
import type { Indicator } from "./types";

// The indicator catalog is static for the life of the page, but
// `IndicatorPanel` used to fetch it on every mount -- three Multi-Timeframe
// panels already fired three identical requests, and a dashboard of a dozen
// cards would fire a dozen. One module-level promise, shared by every
// caller, so the request happens exactly once however many cards exist.
let inFlight: Promise<Indicator[]> | null = null;

function loadCatalog(): Promise<Indicator[]> {
  if (inFlight === null) {
    // Reset on failure so a transient error doesn't poison every later
    // mount with the same rejected promise.
    inFlight = fetchIndicators().catch((err) => {
      inFlight = null;
      throw err;
    });
  }
  return inFlight;
}

export function useIndicatorCatalog(): { indicators: Indicator[]; error: string | null } {
  const [indicators, setIndicators] = useState<Indicator[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadCatalog()
      .then((rows) => {
        if (!cancelled) setIndicators(rows);
      })
      .catch((err) => {
        if (!cancelled) setError(err.message);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return { indicators, error };
}
