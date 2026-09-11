import { useEffect, useState } from "react";
import ChartTemplates from "./ChartTemplates";
import IndicatorPanel from "./IndicatorPanel";
import SymbolInput from "./SymbolInput";
import type { ChartCardConfig } from "../types";

const KTYPE_OPTIONS = ["daily", "4h", "1h", "30min", "15min", "5min", "1min"];
const INDICATOR_KTYPE_OPTIONS = ["", ...KTYPE_OPTIONS];

// Coarser timeframes need a longer calendar span to show a useful number of
// bars; finer ones would take forever to fetch at the same lookback. Moved
// here from ChartCard along with the rest of the card's settings.
const DEFAULT_LOOKBACK_BY_KTYPE: Record<string, number> = {
  daily: 180,
  "4h": 45,
  "1h": 20,
  "30min": 15,
  "15min": 10,
  "5min": 5,
  "1min": 3,
};

interface Props {
  /** The selected card, or null when nothing is selected. */
  card: ChartCardConfig | null;
  tabSymbol: string;
  onChange: (fields: Partial<ChartCardConfig>) => void;
  /** Set the tab-wide ticker, which every card that hasn't pinned its own
   *  follows. Kept as a second action on the one ticker field rather than a
   *  second field. Omitted where there is no tab to apply to -- the
   *  full-size chart page shows one card and nothing else. */
  onApplyToTab?: (ticker: string) => void;
  /** Card copy/paste, omitted where there is no grid to paste into. */
  onCopy?: () => void;
  onPaste?: () => void;
  canPaste?: boolean;
}

// The selected card's settings, as a group of controls inside the
// dashboard's single toolbar row.
//
// This replaces the per-card gear panel. With several cards open, that meant
// hunting for the right gear, and each open panel stole width from its own
// chart -- the settings for a 4h card were rendered inside the 4h card,
// squeezing the thing being configured. Here the controls sit still and the
// selection moves.
//
// Rendered as a fragment, not a wrapper: it shares one flex row with the
// tab's own ticker field, so a container here would break that row in two.
export default function CardSettingsBar({
  card, tabSymbol, onChange, onApplyToTab, onCopy, onPaste, canPaste = false,
}: Props) {
  const [showIndicators, setShowIndicators] = useState(false);
  const [symbolDraft, setSymbolDraft] = useState(card?.symbol ?? "");

  // Follow the selection: switching cards must reload the draft, otherwise
  // the field keeps showing the previously selected card's symbol.
  useEffect(() => {
    setSymbolDraft(card?.symbol ?? "");
  }, [card?.id, card?.symbol]);

  if (!card) {
    if (!onApplyToTab) return null;
    return (
      <>
        <form
          className="settings-field"
          onSubmit={(event) => {
            event.preventDefault();
            onApplyToTab(symbolDraft.trim().toUpperCase());
          }}
        >
          <label htmlFor="card-symbol">Ticker</label>
          <SymbolInput
            id="card-symbol"
            value={symbolDraft}
            onChange={setSymbolDraft}
            onCommit={(ticker) => onApplyToTab(ticker)}
            placeholder={tabSymbol}
          />
          <button type="submit" title="Set the tab's ticker">Apply to tab</button>
        </form>
        <span className="toolbar-divider" />
        <span className="hint">
          Select a chart to edit it{canPaste ? ", or paste one" : ""}.
        </span>
        {canPaste && onPaste && (
          <div className="settings-clipboard">
            <button type="button" onClick={onPaste}>Paste</button>
          </div>
        )}
      </>
    );
  }

  const toggleIndicator = (id: string) => {
    const next = new Set(card.indicators);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onChange({ indicators: [...next] });
  };

  return (
    <>
      {/* One ticker field, not two. It edits the selected card -- which is
          what actually carries a ticker in practice, since a tab typically
          holds several tickers at different timeframes. "Apply to tab" sets
          the tab-wide default that unpinned cards follow. Blank releases the
          card back to following the tab. */}
      <form
        className="settings-field"
        onSubmit={(event) => {
          event.preventDefault();
          onChange({ symbol: symbolDraft.trim().toUpperCase() });
        }}
      >
        <label htmlFor="card-symbol">Ticker</label>
        <SymbolInput
          id="card-symbol"
          value={symbolDraft}
          onChange={setSymbolDraft}
          onCommit={(ticker) => onChange({ symbol: ticker })}
          placeholder={`${tabSymbol} (follows tab)`}
        />
        <button type="submit" title="Set this card's ticker">Apply</button>
        {onApplyToTab && (
          <button
            type="button"
            title="Set the tab's ticker, which unpinned cards follow"
            onClick={() => onApplyToTab((symbolDraft.trim() || tabSymbol).toUpperCase())}
          >
            to tab
          </button>
        )}
      </form>

      <span className="toolbar-divider" />
      <span className="settings-target" title="The card these settings apply to">
        {card.symbol ?? tabSymbol}
        <span className="chart-card-ktype">{card.ktype}</span>
      </span>

      <label className="settings-field">
        Timeframe
        <select
          value={card.ktype}
          onChange={(event) => {
            const ktype = event.target.value;
            onChange({ ktype, lookback_days: DEFAULT_LOOKBACK_BY_KTYPE[ktype] ?? 180 });
          }}
        >
          {KTYPE_OPTIONS.map((option) => (
            <option key={option} value={option}>{option}</option>
          ))}
        </select>
      </label>

      <label className="settings-field">
        Indicator TF
        <select
          value={card.indicator_ktype}
          onChange={(event) => onChange({ indicator_ktype: event.target.value })}
        >
          {INDICATOR_KTYPE_OPTIONS.map((option) => (
            <option key={option || "same"} value={option}>{option || "(same)"}</option>
          ))}
        </select>
      </label>

      <label className="settings-field">
        Lookback
        <input
          type="number"
          min={3}
          value={card.lookback_days}
          onChange={(event) => onChange({ lookback_days: Number(event.target.value) })}
        />
      </label>

      {/* Anchored popover rather than a row of its own -- the catalog is
          long, and a third stacked row would push the charts down the page
          every time it opened. */}
      <div className="indicator-anchor">
        <button
          type="button"
          className={showIndicators ? "active" : undefined}
          onClick={() => setShowIndicators((prev) => !prev)}
        >
          Indicators ({card.indicators.length})
        </button>
        {showIndicators && (
          <>
            <div className="popover-backdrop" onClick={() => setShowIndicators(false)} />
            <div className="settings-indicator-drawer">
              <IndicatorPanel selected={new Set(card.indicators)} onToggle={toggleIndicator} />
            </div>
          </>
        )}
      </div>

      {/* Next to the indicator picker, because a template is mostly a saved
          indicator selection and that is where you have just been. */}
      <ChartTemplates
        current={{
          ktype: card.ktype,
          indicator_ktype: card.indicator_ktype ?? "",
          lookback_days: card.lookback_days,
          indicators: card.indicators,
        }}
        onApply={(template) =>
          onChange({
            ktype: template.ktype,
            indicator_ktype: template.indicator_ktype,
            lookback_days: template.lookback_days,
            // Applying replaces the selection rather than merging with it:
            // a template is a complete way of looking, and merging would
            // leave whatever was already ticked silently on top of it.
            indicators: template.indicators,
          })
        }
      />

      {onCopy && onPaste && (
        <div className="settings-clipboard">
          <button type="button" onClick={onCopy} title="Copy this chart (⌘/Ctrl+C)">Copy</button>
          <button type="button" onClick={onPaste} disabled={!canPaste} title="Paste as a new chart (⌘/Ctrl+V)">
            Paste
          </button>
        </div>
      )}
    </>
  );
}
