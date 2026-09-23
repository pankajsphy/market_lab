import { useEffect, useState } from "react";

// A value that settles before anything acts on it.
//
// A symbol field fires a request per keystroke otherwise, so typing "NFLX"
// asks the gateway about "N", "NF", "NFL" and "NFLX" -- three questions about
// symbols that do not exist, each a round trip, and on the options routes
// each one an error banner that flickers away as the next letter lands.
//
// Deliberately trailing-edge only: there is no value in asking about a
// prefix, so the first keystroke should wait too.
export function useDebounced<T>(value: T, delayMs = 400): T {
  const [settled, setSettled] = useState(value);

  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);

  return settled;
}
