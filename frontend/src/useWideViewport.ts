import { useEffect, useState } from "react";

// Whether there is room for a side-by-side split.
//
// The research page stacks its panels below this width, and the resizable
// group has to change `direction` to match — that is a JS prop, not something
// a CSS media query can reach, which is why this exists rather than a
// breakpoint in App.css. The value matches the 1100px breakpoint already used
// there, so the two cannot disagree.
const SIDE_BY_SIDE = "(min-width: 1101px)";

export function useWideViewport(): boolean {
  const [wide, setWide] = useState(
    () => typeof window !== "undefined" && window.matchMedia(SIDE_BY_SIDE).matches,
  );

  useEffect(() => {
    const query = window.matchMedia(SIDE_BY_SIDE);
    const update = (e: MediaQueryListEvent) => setWide(e.matches);
    query.addEventListener("change", update);
    setWide(query.matches);
    return () => query.removeEventListener("change", update);
  }, []);

  return wide;
}
