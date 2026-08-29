import { useEffect, useState } from "react";
import { fetchIndicators } from "../api";
import type { Indicator, IndicatorCategory } from "../types";

const CATEGORY_LABELS: Record<IndicatorCategory, string> = {
  portfolio: "My Portfolio",
  pattern: "Candlestick Patterns",
  overlay: "Overlays",
  zone: "Zones",
  setup_level: "Setup Levels",
  structure: "Structure",
  volume_profile: "Volume Profile",
  subchart: "Sub-charts",
  smc_luxalgo: "LuxAlgo SMC",
};

// Fixed display order -- object key iteration order would otherwise depend
// on whatever order categories first appear in the fetched catalog.
// "pattern" (candlestick price-action shapes) and "overlay" (moving
// averages, VWAP, Bollinger Bands, trendlines) lead, being the most
// commonly-toggled types. "subchart" (RSI/MACD/Volume Delta/CVD) is listed
// last -- each one adds its own panel at the bottom of the chart, so it
// reads naturally as the final, most "additive" section. "smc_luxalgo"
// groups LuxAlgo's own "Smart Money Concepts" toggles together, right
// before it -- a self-contained set of indicators that use a different
// pivot model from this repo's own Structure/zone detectors above.
const CATEGORY_ORDER: IndicatorCategory[] = [
  "portfolio",
  "pattern",
  "overlay",
  "zone",
  "setup_level",
  "structure",
  "volume_profile",
  "smc_luxalgo",
  "subchart",
];

interface Props {
  selected: Set<string>;
  onToggle: (id: string) => void;
}

export default function IndicatorPanel({ selected, onToggle }: Props) {
  const [indicators, setIndicators] = useState<Indicator[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchIndicators()
      .then(setIndicators)
      .catch((err) => setError(err.message));
  }, []);

  if (error) {
    return <p className="error">Failed to load indicators: {error}</p>;
  }

  const byCategory = new Map<IndicatorCategory, Indicator[]>();
  for (const indicator of indicators) {
    const bucket = byCategory.get(indicator.category) ?? [];
    bucket.push(indicator);
    byCategory.set(indicator.category, bucket);
  }

  return (
    <div className="indicator-panel">
      <h2>Indicators</h2>
      {CATEGORY_ORDER.filter((category) => byCategory.has(category)).map((category) => (
        <details key={category} className="indicator-category">
          <summary>{CATEGORY_LABELS[category]}</summary>
          {byCategory.get(category)!.map((indicator) => (
            <label key={indicator.id} title={indicator.description} className="indicator-checkbox">
              <input
                type="checkbox"
                checked={selected.has(indicator.id)}
                onChange={() => onToggle(indicator.id)}
              />
              {indicator.label}
            </label>
          ))}
        </details>
      ))}
    </div>
  );
}
