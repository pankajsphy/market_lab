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
  // Whose position this is. Two people can hold the same ticker with
  // different cost bases, so (owner, ticker) is the key, not ticker.
  owner: string;
  ticker: string;
  status: HoldingStatus;
  shares: number;
  // Underlying shares per unit of `shares`: 100 for an option contract, 1
  // for equity. What makes 2 at 0.53 cost $106 rather than $1.06 -- the
  // money columns already have it applied; this is here so the row can say
  // so. `contract` is a readable expiry/strike/right, null for equity.
  multiplier: number;
  contract: string | null;
  // Derived from the ticker: ".AX" is AUD, everything else USD. Every money
  // field on this row is in it, and rows of different currencies are never
  // added together.
  currency: string;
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

// Totals for one currency. There is deliberately no combined figure: an
// ASX holding and a US one are different money, and the old single "$"
// total added A$49,554 to US$88 and reported $49,643.
export interface CurrencySummary {
  currency: string;
  market_value: number;
  cash: number;
  day_change_dollar: number;
  day_change_pct: number;
  unrealized_gl_dollar: number;
  unrealized_gl_pct: number;
  realized_gl_dollar: number;
  div_income: number;
}

export interface PortfolioSummary {
  by_currency: CurrencySummary[];
}

export type TradeSide = "BUY" | "SELL";

export interface Transaction {
  id: number;
  owner: string;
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
  // Combined ratio of the splits/consolidations after this trade (1 when none).
  // Shares and price stay as executed; the ledger replays shares × factor.
  split_factor?: number;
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

// -------------------------------------------------------- Daily direction forecast

/** Read-only, issued next-bar direction estimate; not a setup win rate. */
export interface DirectionForecast {
  symbol: string;
  market: string;
  timeframe: string;
  as_of: string | null;
  target_bar_end: string | null;
  p_up: number | null;
  p_not_up: number | null;
  model_version: string | null;
  /** Training rows behind this issued estimate. */
  coverage: number | null;
  /** `historical` is fixture replay; `as_of` is the issued-bar snapshot. */
  data_freshness: string;
  no_call_reason: string | null;
}

export interface DirectionForecastHistory extends DirectionForecast {
  outcome_up: boolean | null;
}

export interface DirectionForecastHistoryResponse {
  forecasts: DirectionForecastHistory[];
}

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
  // Strongest recent bullish divergence and its points. Null on rows from a
  // run that predates the component -- not measured, rather than zero.
  divergence?: string | null;
  divergence_points?: number | null;
  price: number | null;
  market_cap: number | null;
  sector: string | null;
  watchlist: number | null;
}

// ------------------------------------------------------------ Skills

/** One runnable skill in the picker. `setups`/`horizons`/`exit_rules` are
 *  only present on the skills that take them. */
export interface SkillInfo {
  id: string;
  name: string;
  description: string;
  params: string[];
  setups?: string[];
  horizons?: Record<string, { ktype: string; lookback_days: number; note: string }>;
  exit_rules?: string[];
}

export interface SkillRunRequest {
  skill: string;
  ticker: string;
  setup?: string;
  horizon?: string;
  exit_rule?: string;
  stop_atr?: number;
  target_atr?: number;
  account_balance?: number | null;
  risk_pct?: number;
  optimize?: boolean;
  compare_horizons?: boolean;
  no_sentiment?: boolean;
  setup_lookback?: number;
}

/** Mirrors `probabilities.measure.SetupMeasurement`. */
export interface SetupMeasurement {
  setup: string;
  horizon: string;
  variant: string;
  levels: number;
  entered: number;
  no_entry: number;
  wins: number;
  losses: number;
  timeouts: number;
  session_closes: number;
  win_rate: number | null;
  /** Wilson lower bound -- the honest floor on the win rate given the sample. */
  win_rate_lb: number | null;
  avg_r: number | null;
  total_r: number;
  max_dd_r: number | null;
  planned_rrr: number | null;
  bars: number;
  sessions: number;
  exit_rule: string;
  stop_atr_mult: number;
  target_atr_mult: number;
  note: string;
}

export interface TradePlan {
  direction: string;
  entry: number;
  stop: number | null;
  target: number | null;
  catastrophic: number | null;
  rrr: number | null;
  shares: number | null;
  detected: string;
  distance_pct: number;
}

export interface BacktestResult {
  ticker: string;
  setup: string;
  horizon: { key: string; ktype: string; lookback_days: number; note: string };
  measurement: SetupMeasurement;
  pending: TradePlan[];
  optimize: Record<string, unknown>[];
  compare_horizons: Record<string, unknown>[];
  sentiment: unknown;
}

export interface TimeframeRead {
  ktype: string;
  lookback_days: number;
  bars: number;
  last_bar: string;
  last_close: number;
  trend_bias: string;
  trend_matrix: string;
  ema_stack: string;
  rsi14: number | null;
  atr14: number | null;
  atr_pct: number | null;
  swings: number;
  structure_events: string;
  range_position: number | null;
  resting_liquidity: Record<string, number>;
  nearest_liquidity: Record<string, number>;
  trendlines: Record<string, number>;
  wave: string | null;
  patterns_recent: string[];
  volume_profile: Record<string, number>;
  error: string | null;
}

export interface SetupStats {
  setup: string;
  historical_levels: number;
  entered: number;
  no_entry: number;
  win_rate: number | null;
  avg_r: number | null;
  total_r: number;
  note: string;
}

export interface LiveLevel {
  setup: string;
  direction: string;
  entry: number;
  stop: number | null;
  target: number | null;
  detected: string;
  distance_pct: number;
}

export interface TickerAnalysisResult {
  ticker: string;
  timeframes: TimeframeRead[];
  setups: SetupStats[];
  live_levels: LiveLevel[];
  sentiment: unknown;
}

export interface SkillRunResponse<T = unknown> {
  skill: string;
  result: T;
  /** Tail of the script's stderr -- stale-feed and connection warnings. */
  warnings: string[];
}

// ------------------------------------------------------------ Moomoo live

export interface MoomooHealth {
  connected: boolean;
  host: string;
  security_firm?: string;
  trd_market?: string;
  accounts?: Record<string, unknown>[];
  error?: string;
}

export interface MoomooPosition {
  code: string;
  stock_name: string;
  position_market: string;
  qty: number;
  can_sell_qty: number;
  cost_price: number;
  average_cost: number;
  nominal_price: number;
  market_val: number;
  pl_val: number;
  pl_ratio: number;
  unrealized_pl: number;
  realized_pl: number;
  currency: string;
  position_side: string;
}

export interface MoomooAccount {
  total_assets: number | null;
  cash: number | null;
  market_val: number | null;
  power: number | null;
  frozen_cash: number | null;
  currency: string | null;
}

export interface OrderBookLevel {
  price: number;
  volume: number;
  order_count: number | null;
}

export interface OrderBook {
  code: string;
  bids: OrderBookLevel[];
  asks: OrderBookLevel[];
}

export interface Snapshot {
  code: string;
  name: string;
  last_price: number | null;
  open_price: number | null;
  high_price: number | null;
  low_price: number | null;
  prev_close_price: number | null;
  volume: number | null;
  turnover: number | null;
  change_pct?: number;
  pe_ratio: number | null;
  pb_ratio: number | null;
  highest52weeks_price: number | null;
  lowest52weeks_price: number | null;
  update_time: string | null;
  sec_status: string | null;
}

/** State of the screener's background scan (see screener_routes). */
export interface ScreenerJob {
  status: "idle" | "running" | "done" | "failed";
  started_at?: string;
  params?: { top_k: number; universe_limit: number | null; force_refresh_fundamentals: boolean };
  run_date?: string | null;
  rows?: number;
  message?: string;
  error?: string;
  elapsed?: number;
}

export interface ScreenerRunRequest {
  top_k: number;
  universe_limit: number | null;
  force_refresh_fundamentals: boolean;
}

// ------------------------------------------------------- Claude bridge

export interface ClaudeStatus {
  available: boolean;
  model: string;
  /** True when the CLI runs with --restricted (no shell, no code execution). */
  restricted: boolean;
  sessions: Record<string, { turns: number; idle_seconds: number }>;
}

/** One streamed event from POST /api/claude/ask. */
export type ClaudeEvent =
  | { type: "session"; session_id: string }
  | { type: "text"; text: string }
  | { type: "tool"; name: string }
  | { type: "error"; error: string }
  | { type: "done"; duration_ms: number; is_error: boolean; session_id: string; turns: number };

export interface ChatTurn {
  role: "user" | "claude";
  text: string;
  /** Tools Claude used answering this turn, shown while it works. */
  tools?: string[];
  durationMs?: number;
  failed?: boolean;
}

export interface ClaudeAskRequest {
  question: string;
  /** "chart" = about the chart on screen; "research" = about the ticker
   *  (timeframe ladder, measured setup edges, news); "brief" = the same
   *  context as research, returned as the standing structured read rather
   *  than a conversational answer. */
  mode?: "chart" | "research" | "brief" | "swing_chat";
  session_id?: string | null;
  /** "swing_chat": the plan being asked about. */
  plan_id?: number | null;
  symbol?: string | null;
  ktype?: string | null;
  lookback_days?: number | null;
  indicators?: string[] | null;
}

// --------------------------------------------------------- Word cloud

export interface WordCloudTerm {
  term: string;
  count: number;
  /** 0..1, relative to the heaviest term -- what type size scales by. */
  weight: number;
}

export interface WordCloudData {
  ticker: string;
  period: "daily" | "weekly";
  start: string;
  end: string;
  documents: number;
  terms: WordCloudTerm[];
  generated_at: string;
  /** True when the sources were unreachable, so an empty cloud means
   *  "unknown", not "no news". */
  stale_sources: boolean;
  cached: boolean;
  archive_items: number;
}


// One (ticker, date, side) group from /api/portfolio/reconcile. The broker
// records every partial fill while the ledger holds one line per order, so
// the comparison is always on aggregates -- `broker_fills` says how many
// fills went into the figure.
export interface ReconcileEntry {
  ticker: string;
  date: string;
  side: TradeSide;
  ledger_shares: number | null;
  broker_shares: number | null;
  ledger_avg_price: number | null;
  broker_avg_price: number | null;
  broker_fills: number;
  // A ledger row of the same shape within a few days. This ledger
  // consolidates and date-shifts entries, so a "missing" fill is often
  // already recorded under a neighbouring date -- importing it would double
  // the position.
  possible_duplicate_of?: string | null;
  // A sell the ledger has nothing to cover. Usually a broker's promotional
  // share -- a position with no purchase behind it -- so importing the sale
  // alone strands it and the import is refused.
  uncovered_shares?: number | null;
  // The part of a partly-imported day still missing, and what it cost.
  // Non-null only on a `differing` row where the broker holds more than the
  // ledger; null when the ledger is the heavier side, since importing
  // cannot fix a double entry.
  remainder_shares: number | null;
  remainder_price: number | null;
}

export interface Reconciliation {
  owner: string;
  window: { start: string; end: string };
  broker_earliest_fill: string | null;
  broker_note: string | null;
  counts: {
    agreed: number;
    differing: number;
    ledger_only: number;
    broker_only: number;
    other_broker: number;
  };
  agreed: ReconcileEntry[];
  differing: ReconcileEntry[];
  ledger_only: ReconcileEntry[];
  broker_only: ReconcileEntry[];
  other_broker: { ticker: string; date: string; side: TradeSide; shares: number; broker: string }[];
}

// ------------------------------------------------------- ASIC short interest

export interface ShortInterest {
  symbol: string;
  /** False when neither feed covers this market -- ASX goes to ASIC, US and
   *  HK to moomoo, and nothing covers the rest. Not the same claim as
   *  "nobody is short". */
  covered: boolean;
  /** Which regime produced this. The two are different instruments with
   *  different lags and denominators, so the panel says which it is showing
   *  rather than presenting one number as if there were only one kind. */
  source?: "ASIC" | "moomoo";
  /** False when the product is absent from the latest report. Only products
   *  with a reported position appear, so this is "nothing reported", never
   *  "zero shorted". */
  reported: boolean;
  detail?: string;
  code?: string;
  name?: string;
  /** The date the positions are *as at* -- always about four business days
   *  behind today, because ASIC publishes in arrears. */
  report_date?: string;
  report_lag_days?: number;
  percent?: number;
  short_shares?: number;
  shares_on_issue?: number;
  /** 1 = most shorted product in that day's report. A level means nothing
   *  without it: 3% is top-15% on the ASX. */
  /** ASIC only -- 1 = most shorted product in that day's report. A level
   *  means nothing without it: 3% is top-15% on the ASX. The US feed has no
   *  cross-market ranking, so this is absent there rather than faked. */
  rank?: number;
  reported_products?: number;
  /** moomoo only. Short interest divided by average daily volume: how many
   *  days of normal trading it would take the short side to buy back. */
  days_to_cover?: number;
  avg_daily_share_volume?: number;
  /** moomoo only, and a *different measurement* from `percent` -- the share
   *  of one day's exchange volume that printed short, typically 10-15%,
   *  against `percent` which is the share of float held short. Never compare
   *  or average the two. */
  daily_short_percent?: number;
  daily_short_date?: string;
  /** moomoo only. The circulated squeeze score, with what it has been worth. */
  squeeze?: SqueezeReading;
  /** Percentage points, signed so that positive means shorts adding. */
  change_1w?: number | null;
  change_1m?: number | null;
  change_3m?: number | null;
  percentile?: number | null;
  observations?: number;
}

export interface ShortRefreshResult {
  downloaded: number;
  already_cached: number;
  unavailable: number;
  report_dates: number;
  earliest: string | null;
  latest: string | null;
}

// ------------------------------------------------------- Cached research

export interface ResearchNote {
  id: number;
  symbol: string;
  question: string;
  /** Stored whole. Only the copy that rides into a prompt is truncated. */
  answer: string;
  asked_at: string;
  /** Close when the question was asked, so a stale conclusion can be read
   *  against what price has done since. Null when the fetch failed. */
  price_at_ask: number | null;
  pinned: number;
}

export interface ResearchNotes {
  symbol: string;
  count: number;
  notes: ResearchNote[];
  /** How many of them are carried into the next question. */
  context_limit: number;
}

// --------------------------------------------------------- Wave entries

export interface WaveEntryZone {
  kind: "wave_two" | "wave_four" | "correction_c";
  direction: "long" | "short";
  zone_low: number;
  zone_high: number;
  /** The "sometimes 78.6%" / "occasionally 50%" edge -- deeper than typical
   *  but still inside the rules. */
  deep_edge: number;
  /** As the Elliott rule gives it, never trimmed: a far invalidation means a
   *  smaller position, not a nearer stop. */
  invalidation: number;
  target: number;
  target_basis: string;
  rule: string;
  /** pending | reached | confirmed. Never collapse reached into confirmed --
   *  measured, a zone merely reached wins 49.6% against 63.0% for one
   *  followed by a lower-degree change of character. */
  status: string;
  depth: number | null;
  knowable_at: string;
  reached_at: string | null;
  confirmed_at: string | null;
  distance_pct: number;
}

export interface WaveEntries {
  symbol: string;
  ktype: string;
  last: number;
  /** How many are live in total; `entries` is the most relevant slice. */
  total: number;
  entries: WaveEntryZone[];
}

// ------------------------------------------------------ Chart templates

export interface ChartTemplate {
  id: string;
  name: string;
  ktype: string;
  /** Separate interval for the indicator panels; "" means same as ktype. */
  indicator_ktype: string;
  lookback_days: number;
  /** Indicators and setups together -- the catalog treats them as one list. */
  indicators: string[];
  created_at: string;
  updated_at: string;
  /** Ids the current catalog no longer knows. Reported, not removed: a
   *  template outlives the catalog it was saved against, and the chart
   *  renderer already ignores unknown ids. */
  unknown_ids: string[];
}

// ---------------------------------------------------------- Backtest grid

export interface BacktestCatalogSetup {
  key: string;
  name: string;
  family: string;
  /** Which timeframes this setup declares. The grid skips the others. */
  horizons: string[];
  notes: string;
}

export interface BacktestCatalog {
  setups: BacktestCatalogSetup[];
  horizons: { key: string; ktype: string; lookback_days: number; note: string }[];
  exit_rules: string[];
  stop_modes: string[];
  target_modes: string[];
  max_cells: number;
}

export interface BacktestRunRequest {
  ticker: string;
  setups: string[];
  horizons: string[];
  exit_rule: string;
  stop_mode: string;
  stop_value: number;
  target_mode: string;
  target_value: number;
  /** Round-trip cost in basis points per side. 0 reproduces the stored
   *  probability-sweep figures exactly; anything above reports net too. */
  cost_bps: number;
}

/** One cell: a setup measured on one timeframe. Mirrors SetupMeasurement plus
 *  the ktype and display name, or a short row when the fetch failed. */
export interface BacktestRow {
  setup: string;
  name?: string;
  horizon?: string;
  ktype?: string;
  levels: number;
  entered: number;
  no_entry?: number;
  wins?: number;
  losses?: number;
  win_rate?: number | null;
  win_rate_lb?: number | null;
  avg_r?: number | null;
  total_r?: number;
  max_dd_r?: number | null;
  planned_rrr?: number | null;
  cost_bps?: number;
  /** Null unless cost_bps > 0 -- an absent net figure is not the same claim
   *  as one that happened to equal its gross. */
  win_rate_net?: number | null;
  avg_r_net?: number | null;
  note?: string;
}

export interface BacktestJob {
  status: "idle" | "running" | "done" | "failed";
  ticker?: string;
  total?: number;
  done?: number;
  rows?: BacktestRow[];
  elapsed?: number;
  error?: string;
  params?: BacktestRunRequest;
}

// -------------------------------------------------------------- options
// Everything below is US/HK only -- this account's gateway has no AU options
// feed. An uncovered symbol comes back with `covered: false` and a reason,
// the same envelope the shorts panel uses.

/** One held option contract, priced live. */
export interface OptionPosition {
  code: string;
  ticker: string;
  owner: string;
  /** "NFLX 02 Oct 2026 69 put" -- the OCC symbol in words. */
  describes: string;
  contracts: number;
  option_type: string;
  option_strike_price: number | null;
  last_price: number | null;
  option_implied_volatility: number | null;
  option_delta: number | null;
  option_gamma: number | null;
  option_vega: number | null;
  option_theta: number | null;
  option_open_interest: number | null;
  option_expiry_date_distance: number | null;
  avg_cost: number | null;
  total_cost: number | null;
  market_value: number | null;
  /** Delta x contracts x 100: how much underlying this behaves like, which
   *  the premium never shows. */
  delta_exposure: number | null;
  /** What the position loses to time decay in a day, in dollars. */
  theta_per_day: number | null;
  multiplier_assumed: number;
  multiplier_reported: number | null;
  /** True when the broker reports a multiplier other than the 100 the ledger
   *  assumes -- a mini or split-adjusted contract. Every money figure on the
   *  position is wrong until it is reconciled, so this is shown loudly. */
  multiplier_disagrees: boolean;
  earnings?: EarningsDate | null;
  /** True when the next report lands on or before this contract expires.
   *  False means the option expires without ever seeing the event it is
   *  partly priced in anticipation of. */
  earnings_before_expiry?: boolean;
}

export interface EarningsDate {
  date: string;
  days_away: number | null;
  /** BEFORE the open moves that morning's bar; AFTER the close moves the
   *  next one -- one session of exposure versus two. */
  pub_type: string | null;
  period: string | null;
  eps_estimate: number | null;
}

export interface OptionVolatility {
  symbol: string;
  covered: boolean;
  listed?: boolean;
  detail?: string;
  iv?: number | null;
  /** Position between the 52-week IV low and high. */
  iv_rank?: number | null;
  /** Share of days in the year when IV was *lower*. A different question
   *  from rank, and the two are routinely swapped. */
  iv_percentile?: number | null;
  hv_30d?: number | null;
  hv_30d_percentile?: number | null;
  /** Implied minus 30-day realised: what the option market charges over what
   *  the stock has actually been doing. */
  iv_minus_hv30?: number | null;
  call_volume?: number | null;
  put_volume?: number | null;
  call_open_interest?: number | null;
  put_open_interest?: number | null;
  put_call_volume_ratio?: number | null;
  put_call_oi_ratio?: number | null;
  earnings?: EarningsDate | null;
}

export interface OptionContract {
  code: string;
  option_type: string;
  option_strike_price: number | null;
  last_price: number | null;
  option_implied_volatility: number | null;
  option_delta: number | null;
  option_gamma: number | null;
  option_vega: number | null;
  option_theta: number | null;
  option_open_interest: number | null;
  volume: number | null;
}

export interface UnusualOptionEvent {
  option_code: string;
  symbol: string;
  fill_time: string;
  option_type: string;
  strike_price: number | null;
  price: number | null;
  volume: number | null;
  turnover: number | null;
  dte: number | null;
  iv: number | null;
  /** Volume over open interest. Above 1 means the day's trading exceeded the
   *  whole standing book -- new positioning, not churn. */
  vo_ratio: number | null;
  sentiment: string | null;
  underlying_price: number | null;
}

// ---------------------------------------------------------- options simulator
export interface SimLeg {
  code: string;
  describes: string;
  quantity: number;
  price: number;
  /** Which of bid/ask/last/mid the price came from. `mid` values a position;
   *  `ask`/`bid` is what opening it would actually cost. */
  price_basis: string;
  cost: number;
  bid: number | null;
  ask: number | null;
  iv: number | null;
  delta: number | null;
}

export interface SimEvaluation {
  symbol: string;
  covered: boolean;
  listed?: boolean;
  detail?: string;
  spot?: number | null;
  expiry?: string | null;
  /** Negative for a credit -- you were paid to open it. */
  net_cost?: number;
  prices?: number[];
  expiry_pnl?: number[];
  breakevens?: number[];
  /** null means unbounded, not zero -- a long call has no maximum gain, and
   *  quoting one would be an artefact of where the chart stopped. */
  max_gain?: number | null;
  max_loss?: number | null;
  unbounded_up?: boolean;
  unbounded_down?: boolean;
  greeks?: Record<string, number | string[]>;
  legs?: SimLeg[];
  warnings?: string[];
  assumptions?: Record<string, string | number>;
  /** Days from now for the value-before-expiry curve. */
  target_days?: number;
  /** P&L before expiry. **Null when a leg has no usable implied volatility**
   *  -- borrowing the chain average for the one contract nobody will quote
   *  would invent a price. The expiry curve is unaffected; it needs no vol. */
  target_pnl?: number[] | null;
  outlook?: {
    /** Under the risk-neutral measure: what the market's pricing implies,
     *  NOT a forecast. The name is where the misreading happens. */
    chance_of_profit: number;
    expected_pnl: number;
    sigma: number;
    sigma_source: string;
    measure: string;
    /** The same question under other defensible volatilities. The answer
     *  moves several points, and the spread is the honest presentation. */
    alternatives: Record<string, number>;
  } | null;
}

export interface SimCatalog {
  strategies: { id: string; name: string; legs: Record<string, unknown>[] }[];
  price_bases: string[];
  max_legs: number;
  notes: Record<string, string>;
}

export interface PaperMark {
  as_of: string;
  value: number;
  pnl: number;
  spot: number | null;
  /** False when some leg had no mark that day. A spread priced from one leg
   *  is a different position, not a cheap approximation. */
  complete: boolean;
}

export interface PaperPosition {
  id: number;
  name: string;
  symbol: string;
  currency: string;
  opened_at: string;
  status: string;
  note: string | null;
  net_cost: number;
  /** Frozen at open so any past mark can be reproduced exactly. */
  spot_at_open: number | null;
  rate_at_open: number | null;
  rate_source: string | null;
  legs: { code: string; quantity: number; entry_price: number }[];
  marks: PaperMark[];
  value: number | null;
  pnl: number | null;
  marked_to: string | null;
  incomplete_mark: boolean;
}

export interface PaperBook {
  positions: PaperPosition[];
  /** A stale archive means every P&L above is stale too, and nothing else on
   *  the page would say so. */
  archive: { last_day: string | null; days_since_last: number | null; stale: boolean };
}

/** One stretch the chain archive does not cover.
 *
 * `definite` is the distinction that matters. A day nobody ran is
 * indistinguishable from a market holiday without a trading calendar, which
 * the backend does not have. A symbol missing on a day other symbols *were*
 * recorded is unambiguous — and is the quieter failure, because the row count
 * keeps rising while one ticker stops having a history. */
export interface ArchiveGap {
  first: string;
  last: string;
  weekdays: number;
  definite: boolean;
  symbol: string | null;
}

export interface ArchiveStatus {
  rows: number;
  symbols: number;
  first_day: string | null;
  last_day: string | null;
  days_since_last: number | null;
  stale: boolean;
  gaps: ArchiveGap[];
  dropped_symbols: string[];
  detail: string;
}

export interface ArchiveJob {
  status: "idle" | "running" | "done" | "failed";
  as_of?: string;
  rows?: number;
  by_symbol?: Record<string, number>;
  notes?: string[];
  first_run?: boolean;
  exported?: string[];
  elapsed?: number;
  error?: string;
}

export interface WatchlistTicker {
  ticker: string;
  market: string;
  name: string;
}

/** Stored IV history for one underlying -- `/api/options/vol-history`. */
export interface VolHistorySummary {
  sessions: number;
  first_session?: string;
  last_session?: string;
  ranked_over?: number;
  iv?: number | null;
  iv_rank?: number | null;
  iv_percentile?: number | null;
  iv_change_5d?: number | null;
  iv_year_low?: number | null;
  iv_year_high?: number | null;
  hv30?: number | null;
  hv30_percentile?: number | null;
  iv_minus_hv30?: number | null;
  spread_percentile?: number | null;
  spread_median_year?: number | null;
  vrp?: {
    forward_sessions: number;
    median_year: number | null;
    share_overpriced_year: number | null;
    samples_year: number;
    median_all: number | null;
    samples_all: number;
    latest: { priced_on: string; iv_then: number | null; realised: number | null; premium: number | null } | null;
  };
  put_call_oi?: number | null;
  put_call_oi_session?: string;
  put_call_oi_percentile?: number | null;
  put_call_volume_5d?: number | null;
}

export interface VolHistoryPoint {
  session: string;
  iv: number | null;
  hv30: number | null;
  realised_after: number | null;
  underlying_price: number | null;
}

export interface VolHistory {
  symbol: string;
  covered: boolean;
  listed?: boolean;
  detail?: string;
  note?: string | null;
  summary?: VolHistorySummary;
  series?: VolHistoryPoint[];
}


/** A band's measured rate -- a row of `squeeze_stats`. */
export interface SqueezeBand {
  band: string;
  n: number;
  hits: number;
  rate: number;
  lb: number | null;
  base_rate: number;
  tickers: number;
  thin: number;
}

/** The squeeze score is a score; the only rates here are measured ones. */
export interface SqueezeReading {
  score: number | null;
  score_band: string | null;
  conditions: { name: string; met: boolean; value: number | boolean | null; display: string | null }[];
  conditions_met: number;
  realised_vol: number | null;
  vol_band: string | null;
  measured: {
    run_date: string | null;
    definition: string;
    base: SqueezeBand | null;
    score_band: SqueezeBand | null;
    conditions_met: SqueezeBand | null;
    vol_band: SqueezeBand | null;
    score_within_vol: SqueezeBand | null;
  } | null;
}

/** One row of the squeeze screen -- `/api/screener/squeeze`. */
export interface SqueezeScreenRow {
  position: number;
  symbol: string;
  name: string | null;
  price: number | null;
  short_percent: number | null;
  days_to_cover: number | null;
  score: number | null;
  change_5d: number | null;
  report_date: string | null;
}

export interface SqueezeScreen {
  source: "market" | "watchlist";
  screened_at: string | null;
  rows: SqueezeScreenRow[];
  /** Names at the 100 cap across the whole screen, not just the rows shown. */
  capped: number;
  measured: {
    run_date: string | null;
    bands: { dimension: string; band: string; n: number; hits: number; rate: number; lb: number | null;
             base_rate: number; tickers: number; thin: number }[];
  } | null;
}

export interface SqueezeJob {
  status: "idle" | "running" | "done" | "failed";
  source?: string;
  rows?: number;
  elapsed?: number;
  error?: string;
}

// ---------------------------------------------------------------- stop risk

export interface StopRiskRate { rate: number; n: number; hits: number; lb: number | null; from: string; to: string }

export interface StopRiskPnl { p5: number; p25: number; p50: number; p75: number; p95: number; mean: number; cvar5: number }

export interface StopRiskStrategy {
  label: string;
  touch: number | null;
  time_to_stop: { median: number; p25: number; p75: number } | null;
  gap_fills: number | null;
  max_adverse: { median: number; p95: number };
  pnl: StopRiskPnl;
  histogram: number[];
  histogram_edges: number[];
}

export interface StopRiskOutcome {
  short_stop: StopRiskStrategy;
  stop_and_reverse: StopRiskStrategy;
  no_stop: StopRiskStrategy;
  touch: number;
  fan: Record<string, number[]>;
  high_fan: Record<string, number[]>;
}

export interface StopRiskMethodScore {
  method: string; n: number; brier: number; skill: number | null; mean_predicted: number; observed: number;
  delta: number | null; delta_lo: number | null; delta_hi: number | null; beats_history: boolean;
}

export interface StopRiskReading {
  symbol: string;
  as_of: string;
  close: number;
  stop: number;
  sessions: number;
  borrow_bps: number;
  cached: boolean;
  _computed_at?: string;
  regime: {
    today: string; names: string[]; counts: number[][]; probabilities: number[][]; prior: number[][] | null;
    band: string | null; realised_vol: number;
  };
  history: { all: StopRiskRate | null; regime: StopRiskRate | null };
  closed_form: { iv: number | null; at_iv: number | null; at_realised: number | null };
  model: {
    variant: string; flags: Record<string, boolean>; paths: number;
    real: StopRiskOutcome; implied: StopRiskOutcome | null;
    notes: string[]; earnings_step: number | null; next_report: string | null; earnings_pool: number;
  };
  verdict: {
    run_date: string; scope: string; best_method: string; best_skill: number | null; best_beats_history: boolean;
    chosen_variant: string;
    methods: StopRiskMethodScore[]; best_in_regime: string | null;
    reliability: Record<string, { bin: string; n: number; predicted: number; observed: number }[]>;
  } | null;
}

export interface StopRiskCached {
  as_of: string; history: number | null; history_regime: number | null; model: number; regime: string;
}


// Saved stock-probability reports generated by market_lab_sim.
export interface ForecastReport {
  id: string;
  label: string;
  filename: string;
  url: string;
  as_of_session: string;
  generated_at: string;
}
export interface ForecastCatalog {
  symbols: { symbol: string; reports: ForecastReport[] }[];
  detail: string | null;
}

// -------------------------------------------------- accumulation report

export interface AccumulationReading { value: number | null; percentile: number | null }

/** /api/accumulation: price-volume flow over completed sessions, sector-relative return, short interest. */
export interface AccumulationReport {
  symbol: string;
  market: "AU" | "US";
  session: string;          // the last *completed* session the readings describe
  close: number;
  volume: number;
  window: number;
  sessions: number;
  readings: Partial<Record<"clv" | "cmf" | "up_down_volume" | "volume_contraction" | "stock_return"
    | "benchmark_return" | "relative_return", AccumulationReading>>;
  benchmark: { symbol: string; name: string; sector: string | null; broad: boolean; available: boolean };
  price: { date: string; close: number }[];
  shorts: { available: boolean; source: "ASIC" | "moomoo"; detail?: string; lag?: string;
            points?: { date: string; percent: number }[] };
}

// ---------------------------------------------------------- swing plans

export interface SwingBand {
  low: number;
  high: number;
  side: "resistance" | "support" | "pivot";
  sources: string[];
  families: number;
  distance_atr: number | null;
  distance_pct: number;
}

export interface SwingProfile {
  session: string;
  sessions: number;
  decimals: number;
  price: number;
  prev_close: number;
  change_pct: number;
  day_high: number;
  day_low: number;
  streak: number;
  atr: number;
  atr_pct: number;
  gap_share: number | null;
  mas: Record<string, { value: number | null; slope: string; slope_pct: number | null; above: boolean | null }>;
  rsi: number;
  macd: { histogram: number | null; sign: string | null; sessions_since_flip: number | null };
  volume: { last: number | null; avg20: number | null; avg50: number | null; ratio20: number | null };
  range_52w: { high: number; high_date: string; low: number; low_date: string; position_pct: number | null };
  box: { high: number; low: number; sessions: number };
  beta: number | null;
  ladder: { above: SwingBand[]; below: SwingBand[]; at: SwingBand[] };
}

export interface SwingPlanSummary {
  id: number;
  symbol: string;
  session: string;
  written_at: string;
  price: number | null;
  title: string;
}

export interface SwingPlan extends SwingPlanSummary {
  text: string;
  profile: SwingProfile;
  duration_ms: number | null;
}

export interface SwingJob {
  running: boolean;
  queue: string[];
  current: string | null;
  done: { symbol: string; plan_id: number; title: string }[];
  failed: { symbol: string; error: string }[];
  started_at: string | null;
  finished_at: string | null;
}
