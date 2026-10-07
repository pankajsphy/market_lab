import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import CardSettingsBar from "../components/CardSettingsBar";
import ChartCard from "../components/ChartCard";
import ClaudeChat from "../components/ClaudeChat";
import RefreshControls from "../components/RefreshControls";
import { useAutoRefresh } from "../useAutoRefresh";
import { useCardClipboard } from "../useCardClipboard";
import {
  createCard, createTab, deleteCard, deleteTab, fetchCards, fetchTabs,
  reorderCards, updateCard, updateTab,
} from "../api";
import type { ChartCardConfig, DashboardTab } from "../types";
import { useDocumentTitle } from "../useDocumentTitle";

const newId = () => crypto.randomUUID();

// The dashboard: a strip of tabs, each owning an independent set of chart
// cards. One tab might be a single full chart, the next a multi-timeframe
// study of one ticker, the next a different ticker entirely.
//
// The active tab lives in the URL (`/dashboard/:tabId`) rather than in
// state, so tabs are linkable and the back button moves between them.
export default function DashboardPage() {
  const { tabId } = useParams();
  const navigate = useNavigate();

  const [tabs, setTabs] = useState<DashboardTab[]>([]);
  const [cards, setCards] = useState<ChartCardConfig[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [selectedCardId, setSelectedCardId] = useState<string | null>(null);
  // Persisted so a dashboard left running keeps refreshing across reloads.
  const [live, setLive] = useState(() => localStorage.getItem("market_lab.live") !== "off");
  const [askOpen, setAskOpen] = useState(false);
  const { clipboard, copy } = useCardClipboard();

  const activeTab = tabs.find((t) => t.id === tabId) ?? null;

  // The dashboard tab's own name is what the user called this workspace, so
  // it leads; the ticker follows because two tabs can share a name.
  useDocumentTitle(
    activeTab
      ? [activeTab.name, activeTab.symbol].filter(Boolean).join(" · ")
      : "Dashboard",
  );
  const selectedCard = cards.find((c) => c.id === selectedCardId) ?? null;
  const { tokens, lastRefreshed, refreshAll } = useAutoRefresh(
    cards, activeTab?.symbol ?? "", live,
  );

  useEffect(() => {
    fetchTabs().then(setTabs).catch((err) => setError(err.message));
  }, []);

  // Land on the first tab when the URL names none (or names a tab that has
  // since been deleted), so the page is never blank.
  useEffect(() => {
    if (tabs.length === 0) return;
    if (!tabs.some((t) => t.id === tabId)) {
      navigate(`/dashboard/${tabs[0].id}`, { replace: true });
    }
  }, [tabs, tabId, navigate]);

  useEffect(() => {
    if (!activeTab) return;
    // Cards belong to a tab, so a selection cannot survive a tab switch.
    setSelectedCardId(null);
    fetchCards(activeTab.id)
      .then((loaded) => {
        setCards(loaded);
        // Start with the first card selected so the settings bar is useful
        // immediately rather than showing an empty prompt.
        setSelectedCardId(loaded[0]?.id ?? null);
      })
      .catch((err) => setError(err.message));
  }, [activeTab]);

  const patchCard = useCallback(
    (id: string, fields: Partial<ChartCardConfig>) => {
      // Applied locally first so resizing and toggling feel immediate; the
      // write-through is what survives the reload.
      setCards((prev) => prev.map((c) => (c.id === id ? { ...c, ...fields } : c)));
      updateCard(id, fields).catch((err) => setError(err.message));
    },
    [],
  );

  const addCard = useCallback(async () => {
    if (!activeTab) return;
    try {
      const created = await createCard(newId(), activeTab.id);
      setCards((prev) => [...prev, created]);
      setSelectedCardId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [activeTab]);

  // Paste the buffered card as a new one on the active tab. The buffer holds
  // a config, not an id, so this always creates rather than aliasing.
  const pasteCard = useCallback(async () => {
    if (!activeTab || !clipboard) return;
    try {
      const created = await createCard(newId(), activeTab.id, clipboard);
      setCards((prev) => [...prev, created]);
      setSelectedCardId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [activeTab, clipboard]);

  const removeCard = async (id: string) => {
    setCards((prev) => prev.filter((c) => c.id !== id));
    setSelectedCardId((current) => (current === id ? null : current));
    deleteCard(id).catch((err) => setError(err.message));
  };

  const moveCard = (id: string, direction: -1 | 1) => {
    setCards((prev) => {
      const index = prev.findIndex((c) => c.id === id);
      const target = index + direction;
      if (index < 0 || target < 0 || target >= prev.length) return prev;
      const next = [...prev];
      [next[index], next[target]] = [next[target], next[index]];
      reorderCards(next.map((c) => c.id)).catch((err) => setError(err.message));
      return next;
    });
  };

  // ⌘/Ctrl+C and ⌘/Ctrl+V on the dashboard itself. Typing in a field, or
  // copying selected text, must still do the normal thing -- so both are
  // skipped when focus is in an input or a real text selection exists.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey)) return;
      const key = event.key.toLowerCase();
      if (key !== "c" && key !== "v") return;

      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, select, [contenteditable='true']")) return;

      if (key === "c") {
        if (!selectedCard) return;
        if (!window.getSelection()?.isCollapsed) return;
        event.preventDefault();
        copy(selectedCard);
      } else {
        if (!clipboard) return;
        event.preventDefault();
        void pasteCard();
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedCard, clipboard, copy, pasteCard]);

  const addTab = async () => {
    try {
      const created = await createTab(newId(), `Tab ${tabs.length + 1}`, activeTab?.symbol);
      setTabs((prev) => [...prev, created]);
      navigate(`/dashboard/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const removeTab = async (id: string) => {
    const tab = tabs.find((t) => t.id === id);
    if (tab && !window.confirm(`Delete "${tab.name}" and its charts?`)) return;
    setTabs((prev) => prev.filter((t) => t.id !== id));
    deleteTab(id).catch((err) => setError(err.message));
  };

  const renameTab = (id: string, name: string) => {
    setTabs((prev) => prev.map((t) => (t.id === id ? { ...t, name } : t)));
    setRenaming(null);
    updateTab(id, { name }).catch((err) => setError(err.message));
  };

  const applyTabSymbol = useCallback(
    (ticker: string) => {
      if (!activeTab) return;
      const symbol = ticker.trim().toUpperCase();
      if (!symbol) return;
      setTabs((prev) => prev.map((t) => (t.id === activeTab.id ? { ...t, symbol } : t)));
      updateTab(activeTab.id, { symbol }).catch((err) => setError(err.message));
    },
    [activeTab],
  );

  return (
    <div className="dashboard">
      {/* Each tab is its own URL, so each is a real link: reachable by Tab,
          opened by Enter, and announced as the current page. It used to be a
          clickable <div> with the delete button nested inside it -- neither
          keyboard-reachable nor valid as an interactive element. Rename is
          double-click or F2; delete is a sibling button, not a child. */}
      <nav className="tab-strip" aria-label="Dashboard tabs">
        {tabs.map((tab) => (
          <div key={tab.id} className={tab.id === tabId ? "dash-tab active" : "dash-tab"}>
            {renaming === tab.id ? (
              <input
                autoFocus
                aria-label="Tab name"
                defaultValue={tab.name}
                onBlur={(event) => renameTab(tab.id, event.target.value.trim() || tab.name)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") event.currentTarget.blur();
                  if (event.key === "Escape") setRenaming(null);
                }}
              />
            ) : (
              <>
                <Link
                  to={`/dashboard/${tab.id}`}
                  className="dash-tab-link"
                  aria-current={tab.id === tabId ? "page" : undefined}
                  title="Double-click or press F2 to rename"
                  onDoubleClick={() => setRenaming(tab.id)}
                  onKeyDown={(event) => {
                    if (event.key === "F2") {
                      event.preventDefault();
                      setRenaming(tab.id);
                    }
                  }}
                >
                  <span>{tab.name}</span>
                  <span className="dash-tab-symbol">{tab.symbol}</span>
                </Link>
                {tabs.length > 1 && (
                  <button
                    type="button"
                    className="dash-tab-close"
                    aria-label={`Delete tab ${tab.name}`}
                    title="Delete tab"
                    onClick={() => removeTab(tab.id)}
                  >
                    ✕
                  </button>
                )}
              </>
            )}
          </div>
        ))}
        <button type="button" className="dash-tab-add" onClick={addTab} aria-label="New tab" title="New tab">+</button>
      </nav>

      {error && <p className="error">{error}</p>}

      {activeTab && (
        <>
          {/* One row, one ticker field. The tab-wide ticker used to have its
              own input beside the card's, but a tab typically holds several
              tickers at different timeframes, so the card's is the one in
              constant use -- the tab's is now the "to tab" action on the same
              field. */}
          <div className="dashboard-toolbar">
            <CardSettingsBar
              card={selectedCard}
              tabSymbol={activeTab.symbol}
              onChange={(fields) => selectedCard && patchCard(selectedCard.id, fields)}
              onApplyToTab={applyTabSymbol}
              onCopy={() => selectedCard && copy(selectedCard)}
              onPaste={() => void pasteCard()}
              canPaste={clipboard !== null}
            />
            <RefreshControls
              live={live}
              onToggleLive={() => {
                setLive((prev) => {
                  localStorage.setItem("market_lab.live", prev ? "off" : "on");
                  return !prev;
                });
              }}
              onRefreshAll={refreshAll}
              cards={cards}
              tabSymbol={activeTab.symbol}
              lastRefreshed={lastRefreshed}
            />
            <button
              type="button"
              className={askOpen ? "add-chart active" : "add-chart"}
              onClick={() => setAskOpen((prev) => !prev)}
              title="Ask Claude about the selected chart"
            >
              Ask Claude
            </button>
            <button type="button" className="add-chart" onClick={() => void addCard()}>
              + Add chart
            </button>
          </div>

          {/* Docked beside the grid rather than over it, and pointed at the
              selected card -- the same selection the settings bar acts on, so
              "is this a good entry?" needs no restating of which chart. */}
          {askOpen && (
            <div className="claude-dock">
              <ClaudeChat
                scope={selectedCard ? `card.${selectedCard.id}` : `tab.${activeTab.id}`}
                symbol={selectedCard ? (selectedCard.symbol ?? activeTab.symbol) : activeTab.symbol}
                ktype={selectedCard?.ktype ?? "daily"}
                lookbackDays={selectedCard?.lookback_days ?? null}
                indicators={selectedCard?.indicators ?? null}
                contextLabel={
                  selectedCard
                    ? `${selectedCard.symbol ?? activeTab.symbol} \u00b7 ${selectedCard.ktype}`
                    : "no card selected"
                }
              />
            </div>
          )}

          <div className="card-grid">
            {cards.map((card) => (
              <ChartCard
                key={card.id}
                card={card}
                tabSymbol={activeTab.symbol}
                selected={card.id === selectedCardId}
                refreshToken={tokens[card.id] ?? 0}
                onSelect={() => setSelectedCardId(card.id)}
                onChange={(fields) => patchCard(card.id, fields)}
                onDelete={() => removeCard(card.id)}
                onMove={(direction) => moveCard(card.id, direction)}
              />
            ))}
            {cards.length === 0 && (
              <p className="card-grid-empty">No charts yet — use “+ Add chart” to make one.</p>
            )}
          </div>
        </>
      )}
    </div>
  );
}
