import { useEffect, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { fetchArchiveStatus, fetchClaudeStatus, fetchMoomooHealth } from "../../api";
import { useTheme } from "../../useTheme";

// The frame every page renders inside: a fixed dark rail, a topbar naming
// where you are, and a strip that always says what the app is connected to.
// Layout follows cs_alerts; pages keep owning their own content and scrolling.

type NavEntry = { to: string; label: string; icon: string; section: string };

// Grouped by what you are doing, not by implementation. The section names
// double as the topbar crumb.
const NAV: NavEntry[] = [
  { to: "/dashboard", label: "Dashboard", icon: "▦", section: "Markets" },
  { to: "/screener", label: "Screener", icon: "⌕", section: "Markets" },
  { to: "/portfolio", label: "Portfolio", icon: "◫", section: "Portfolio" },
  { to: "/options", label: "Options", icon: "◇", section: "Portfolio" },
  { to: "/research", label: "Research", icon: "✎", section: "Research" },
  { to: "/analysis", label: "Analysis", icon: "◷", section: "Research" },
];

function currentEntry(pathname: string): NavEntry | undefined {
  return NAV.find((n) => pathname === n.to || pathname.startsWith(`${n.to}/`));
}

function Sidebar() {
  let lastSection = "";
  return (
    <aside className="sidebar" aria-label="Main navigation">
      <NavLink to="/dashboard" className="sidebar-brand">
        market<span>_</span>lab
      </NavLink>
      <nav>
        {NAV.map((n) => {
          const header = n.section !== lastSection ? n.section : null;
          lastSection = n.section;
          return (
            <div key={n.to}>
              {header && <p className="nav-label">{header}</p>}
              <NavLink to={n.to} className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
                <span className="nav-icon" aria-hidden="true">{n.icon}</span>
                <span className="nav-text">{n.label}</span>
              </NavLink>
            </div>
          );
        })}
      </nav>
      <div className="sidebar-foot">
        Local workspace
        <br />
        Not investment advice
      </div>
    </aside>
  );
}

const THEME_LABEL = { system: "Theme: system", light: "Theme: light", dark: "Theme: dark" } as const;
const THEME_ICON = { system: "◐", light: "☀", dark: "☾" } as const;

function Topbar() {
  const { pathname } = useLocation();
  const { choice, cycle } = useTheme();
  const entry = currentEntry(pathname);
  return (
    <header className="topbar">
      <div className="topbar-crumb">
        {entry ? (
          <>
            <span className="crumb-section">{entry.section}</span>
            <span className="divider" aria-hidden="true">/</span>
            {entry.label}
          </>
        ) : (
          "market_lab"
        )}
      </div>
      <div className="topbar-right">
        <button
          type="button"
          className="btn small icon"
          onClick={cycle}
          aria-label={`${THEME_LABEL[choice]}. Switch theme`}
          title={THEME_LABEL[choice]}
        >
          <span aria-hidden="true">{THEME_ICON[choice]}</span>
        </button>
      </div>
    </header>
  );
}

type Health = { label: string; tone: "good" | "warn" | "bad" | "neutral"; detail: string };

// What the app is connected to, and how fresh its data is -- stated on every
// page rather than discovered when something fails. Polled slowly: these are
// background facts, not live quotes, and the gateway is rate-limited.
function StatusStrip() {
  const [items, setItems] = useState<Health[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      const [gateway, claude, archive] = await Promise.allSettled([
        fetchMoomooHealth(), fetchClaudeStatus(), fetchArchiveStatus(),
      ]);
      if (cancelled) return;
      const next: Health[] = [];

      next.push(
        gateway.status === "fulfilled" && gateway.value.connected
          ? { label: "OpenD", tone: "good", detail: `connected · ${gateway.value.host}` }
          : { label: "OpenD", tone: "bad", detail: "unreachable — US quotes and option chains unavailable" },
      );
      next.push(
        claude.status === "fulfilled" && claude.value.available
          ? { label: "Claude", tone: "good", detail: claude.value.model ?? "available" }
          : { label: "Claude", tone: "warn", detail: "CLI not available — research and briefs disabled" },
      );
      if (archive.status === "fulfilled") {
        const a = archive.value;
        next.push(
          a.rows === 0
            ? { label: "Option archive", tone: "warn", detail: "nothing recorded yet" }
            : a.stale || a.dropped_symbols.length
              ? { label: "Option archive", tone: "warn", detail: a.detail }
              : { label: "Option archive", tone: "good", detail: `last session ${a.last_day}` },
        );
      }
      setItems(next);
    };
    void load();
    const timer = window.setInterval(() => void load(), 60_000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, []);

  return (
    <div className="status-strip" role="status" aria-live="polite">
      {items === null ? (
        <span>Checking connections…</span>
      ) : (
        items.map((h) => (
          <span key={h.label} className="status-item">
            <span className={`status-dot ${h.tone}`} aria-hidden="true" />
            <strong>{h.label}</strong>
            <span>{h.detail}</span>
          </span>
        ))
      )}
    </div>
  );
}

export default function AppShell({ children }: { children: ReactNode }) {
  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">Skip to content</a>
      <Sidebar />
      <div className="shell-body">
        <Topbar />
        <StatusStrip />
        <main id="main" className="shell-main" tabIndex={-1}>
          {children}
        </main>
      </div>
    </div>
  );
}
