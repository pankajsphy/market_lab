import { useCallback, useEffect, useState } from "react";

export type ThemeChoice = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

const STORAGE_KEY = "market_lab.theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

// Storage can be unavailable (private windows, blocked site data) and must
// never take the page down with it -- the theme just falls back to "system".
function readChoice(): ThemeChoice {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

function writeChoice(choice: ThemeChoice) {
  try {
    if (choice === "system") window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    /* preference simply isn't remembered */
  }
}

/** Stamp the explicit choice on <html>, or remove it for "system".
 *  tokens.css keys every theme off this attribute. Called once before the
 *  first render (see main.tsx) so a dark-mode user never sees a white flash. */
export function applyTheme(choice: ThemeChoice = readChoice()) {
  const root = document.documentElement;
  if (choice === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", choice);
}

function resolve(choice: ThemeChoice): ResolvedTheme {
  if (choice !== "system") return choice;
  return window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
}

/** The current theme choice, what it resolves to, and a setter.
 *
 *  `resolved` is what components need to react to -- Plotly in particular,
 *  which bakes colours into the figure rather than reading CSS -- and it
 *  changes when the OS flips while the choice is "system". */
export function useTheme() {
  const [choice, setChoice] = useState<ThemeChoice>(readChoice);
  const [resolved, setResolved] = useState<ResolvedTheme>(() => resolve(readChoice()));

  useEffect(() => {
    applyTheme(choice);
    writeChoice(choice);
    setResolved(resolve(choice));
    // Other mounted instances (and other tabs) follow the same choice.
    window.dispatchEvent(new CustomEvent("market_lab:theme", { detail: choice }));
  }, [choice]);

  useEffect(() => {
    const media = window.matchMedia(DARK_QUERY);
    const onSystem = () => setResolved(resolve(readChoice()));
    const onChoice = (event: Event) => {
      const next = (event as CustomEvent<ThemeChoice>).detail;
      setChoice((current) => (current === next ? current : next));
    };
    media.addEventListener("change", onSystem);
    window.addEventListener("market_lab:theme", onChoice);
    return () => {
      media.removeEventListener("change", onSystem);
      window.removeEventListener("market_lab:theme", onChoice);
    };
  }, []);

  const cycle = useCallback(() => {
    setChoice((c) => (c === "system" ? "light" : c === "light" ? "dark" : "system"));
  }, []);

  return { choice, resolved, setChoice, cycle };
}

/** Read a token's computed value. Only meaningful after styles load. */
export function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
