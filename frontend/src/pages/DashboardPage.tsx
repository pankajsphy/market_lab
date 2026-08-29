import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import ChartCard from "../components/ChartCard";
import SymbolInput from "../components/SymbolInput";
import {
  createCard, createTab, deleteCard, deleteTab, fetchCards, fetchTabs,
  reorderCards, updateCard, updateTab,
} from "../api";
import type { ChartCardConfig, DashboardTab } from "../types";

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
  const [symbolDraft, setSymbolDraft] = useState("");

  const activeTab = tabs.find((t) => t.id === tabId) ?? null;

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
    setSymbolDraft(activeTab.symbol);
    fetchCards(activeTab.id).then(setCards).catch((err) => setError(err.message));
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

  const addCard = async () => {
    if (!activeTab) return;
    try {
      const created = await createCard(newId(), activeTab.id);
      setCards((prev) => [...prev, created]);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const removeCard = async (id: string) => {
    setCards((prev) => prev.filter((c) => c.id !== id));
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

  const commitTabSymbol = (event: FormEvent) => {
    event.preventDefault();
    if (!activeTab) return;
    const symbol = symbolDraft.trim().toUpperCase();
    if (!symbol) return;
    setTabs((prev) => prev.map((t) => (t.id === activeTab.id ? { ...t, symbol } : t)));
    updateTab(activeTab.id, { symbol }).catch((err) => setError(err.message));
  };

  return (
    <div className="dashboard">
      <div className="tab-strip">
        {tabs.map((tab) => (
          <div
            key={tab.id}
            className={tab.id === tabId ? "dash-tab active" : "dash-tab"}
            onClick={() => navigate(`/dashboard/${tab.id}`)}
            onDoubleClick={() => setRenaming(tab.id)}
          >
            {renaming === tab.id ? (
              <input
                autoFocus
                defaultValue={tab.name}
                onBlur={(event) => renameTab(tab.id, event.target.value.trim() || tab.name)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") event.currentTarget.blur();
                  if (event.key === "Escape") setRenaming(null);
                }}
                onClick={(event) => event.stopPropagation()}
              />
            ) : (
              <>
                <span>{tab.name}</span>
                <span className="dash-tab-symbol">{tab.symbol}</span>
                {tabs.length > 1 && (
                  <button
                    type="button"
                    className="dash-tab-close"
                    title="Delete tab"
                    onClick={(event) => {
                      event.stopPropagation();
                      removeTab(tab.id);
                    }}
                  >
                    ✕
                  </button>
                )}
              </>
            )}
          </div>
        ))}
        <button type="button" className="dash-tab-add" onClick={addTab} title="New tab">+</button>
      </div>

      {error && <p className="error">{error}</p>}

      {activeTab && (
        <>
          <div className="dashboard-toolbar">
            <form className="dashboard-symbol-form" onSubmit={commitTabSymbol}>
              <label htmlFor="tab-symbol">Ticker</label>
              <SymbolInput
                id="tab-symbol"
                value={symbolDraft}
                onChange={setSymbolDraft}
                onCommit={(ticker) => {
                  setSymbolDraft(ticker);
                  setTabs((prev) => prev.map((t) => (t.id === activeTab.id ? { ...t, symbol: ticker } : t)));
                  updateTab(activeTab.id, { symbol: ticker }).catch((err) => setError(err.message));
                }}
                placeholder="AAPL, BHP.AX"
              />
              <button type="submit">Apply</button>
            </form>
            <button type="button" onClick={addCard}>+ Add chart</button>
          </div>

          <div className="card-grid">
            {cards.map((card) => (
              <ChartCard
                key={card.id}
                card={card}
                tabSymbol={activeTab.symbol}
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
