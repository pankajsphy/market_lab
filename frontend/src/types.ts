export type IndicatorCategory =
  | "portfolio"
  | "pattern"
  | "overlay"
  | "zone"
  | "setup_level"
  | "structure"
  | "volume_profile"
  | "subchart"
  | "smc_luxalgo";

export interface Indicator {
  id: string;
  label: string;
  category: IndicatorCategory;
  description: string;
}

// Plotly figures are plain data (data/layout arrays+dicts) -- typed loosely
// here rather than pulling in plotly.js's own type definitions, since the
// figure is opaque JSON passed straight through from the backend to <Plot />.
export interface PlotlyFigure {
  data: unknown[];
  layout: Record<string, unknown>;
}

// ------------------------------------------------------------- Portfolio

export type HoldingStatus = "Open" | "Closed";

// One row per ticker ever traded, from GET /api/portfolio/holdings --
// null fields (last_price, market_value, etc.) mean "Closed, nothing
// current to show" (matches the screenshot's "--" cells).
export interface Holding {
  ticker: string;
  status: HoldingStatus;
  shares: number;
  last_price: number | null;
  avg_cost: number | null;
  total_cost: number | null;
  market_value: number | null;
  div_income: number;
  day_gain_dollar: number | null;
  day_gain_pct: number | null;
  total_gain_dollar: number | null;
  total_gain_pct: number | null;
  realized_gain: number;
}

export interface PortfolioSummary {
  market_value: number;
  cash: number;
  day_change_dollar: number;
  day_change_pct: number;
  unrealized_gl_dollar: number;
  unrealized_gl_pct: number;
  realized_gl_dollar: number;
  div_income: number;
}

export type TradeSide = "BUY" | "SELL";

export interface Transaction {
  id: number;
  ticker: string;
  side: TradeSide;
  trade_date: string;
  shares: number;
  price: number;
  commission: number;
  note: string | null;
  created_at: string;
  updated_at: string;
  total_value: number;
  // null for BUY rows -- only a SELL realizes a gain.
  realized_gain: number | null;
  realized_gain_pct: number | null;
}

export interface Dividend {
  id: number;
  ticker: string;
  pay_date: string;
  amount: number;
  note: string | null;
  created_at: string;
}

export type CashType = "DEPOSIT" | "WITHDRAWAL";

// Whose money a cash transaction is. The Portfolio tab renders one
// collapsible panel per owner; the backend validates against the same
// closed set (see portfolio.db.CASH_OWNERS) and serves it from
// /api/portfolio/cash/owners.
export type CashOwner = string;

export interface CashEntry {
  id: number;
  owner: CashOwner;
  type: CashType;
  txn_date: string;
  amount: number;
  note: string | null;
  created_at: string;
}

export const PERFORMANCE_RANGES = ["1D", "5D", "1M", "6M", "YTD", "1Y", "All"] as const;
export type PerformanceRange = (typeof PERFORMANCE_RANGES)[number];

// -------------------------------------------------------- Chart drawings

// User-drawn shapes/annotations for one (symbol, ktype) pair. Raw Plotly
// shape/annotation JSON, typed loosely (like PlotlyFigure) since these
// pass straight through to/from the backend and into <Plot layout={}>.
export interface ChartAnnotations {
  shapes: Record<string, unknown>[];
  annotations: Record<string, unknown>[];
}

// ----------------------------------------------------------- Dashboard

export interface DashboardTab {
  id: string;
  name: string;
  /** The tab's ticker. Cards with no symbol of their own follow it. */
  symbol: string;
  position: number;
}

export interface ChartCardConfig {
  id: string;
  tab_id: string;
  position: number;
  /** `null` means "follow the tab's symbol"; a value pins this card. */
  symbol: string | null;
  ktype: string;
  indicator_ktype: string;
  lookback_days: number;
  indicators: string[];
  width: number;
  height: number;
}

export interface ScreenerRow {
  run_date: string;
  ticker: string;
  market: string;
  score: number;
  trend_bias: string | null;
  trend_points: number | null;
  n_active_long_levels: number | null;
  confluence_points: number | null;
  profile_shape: string | null;
  value_area_position: string | null;
  value_area_points: number | null;
  rsi: number | null;
  rsi_points: number | null;
  price: number | null;
  market_cap: number | null;
  sector: string | null;
  watchlist: number | null;
}
