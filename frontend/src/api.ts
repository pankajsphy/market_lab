import type {
  AccumulationReport,
  SwingJob,
  SwingPlan,
  SwingPlanSummary,
  ArchiveJob,
  ForecastCatalog,
  ArchiveStatus,
  BacktestCatalog,
  BacktestJob,
  BacktestRunRequest,
  CashEntry,
  CashOwner,
  CashType,
  ChartAnnotations,
  ChartCardConfig,
  ChartTemplate,
  ClaudeAskRequest,
  ClaudeEvent,
  ClaudeStatus,
  DashboardTab,
  Dividend,
  DirectionForecast,
  DirectionForecastHistoryResponse,
  Holding,
  Indicator,
  MoomooAccount,
  MoomooHealth,
  MoomooPosition,
  OptionContract,
  OptionPosition,
  OptionVolatility,
  OrderBook,
  PaperBook,
  PaperPosition,
  PlotlyFigure,
  PortfolioSummary,
  Reconciliation,
  ResearchNotes,
  ScreenerJob,
  ScreenerRow,
  ScreenerRunRequest,
  ShortInterest,
  ShortRefreshResult,
  SqueezeJob,
  StopRiskCached,
  StopRiskReading,
  SqueezeScreen,
  SimCatalog,
  SimEvaluation,
  SkillInfo,
  SkillRunRequest,
  SkillRunResponse,
  Snapshot,
  TradeSide,
  Transaction,
  UnusualOptionEvent,
  VolHistory,
  WatchlistTicker,
  WaveEntries,
  WordCloudData,
} from "./types";

export async function fetchIndicators(): Promise<Indicator[]> {
  const res = await fetch("/api/indicators");
  if (!res.ok) {
    throw new Error(`Failed to fetch indicators: ${res.status}`);
  }
  return res.json();
}

export interface ChartParams {
  symbol: string;
  ktype: string;
  lookbackDays: number;
  indicatorIds: string[];
  // Candle interval for the RSI/MACD/Volume Delta/CVD sub-charts, if
  // different from `ktype` -- e.g. main chart at "15min" with indicators
  // on "daily". Empty/undefined means "same as ktype".
  indicatorKtype?: string;
}

export async function fetchChart(params: ChartParams): Promise<PlotlyFigure> {
  const query = new URLSearchParams({
    symbol: params.symbol,
    ktype: params.ktype,
    lookback_days: String(params.lookbackDays),
    indicators: params.indicatorIds.join(","),
  });
  if (params.indicatorKtype) {
    query.set("indicator_ktype", params.indicatorKtype);
  }

  const res = await fetch(`/api/chart?${query.toString()}`);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `Failed to fetch chart: ${res.status}`);
  }
  return res.json();
}

// ------------------------------------------------------------- Portfolio

const PORTFOLIO_BASE = "/api/portfolio";

async function unwrap<T>(res: Response, action: string): Promise<T> {
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `${action} failed: ${res.status}`);
  }
  return res.json();
}

function send<T>(path: string, method: string, body?: unknown): Promise<T> {
  return fetch(`${PORTFOLIO_BASE}${path}`, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  }).then((res) => unwrap<T>(res, `${method} ${path}`));
}

export function fetchHoldings(owner?: string): Promise<Holding[]> {
  const query = owner ? `?owner=${encodeURIComponent(owner)}` : "";
  return fetch(`${PORTFOLIO_BASE}/holdings${query}`).then((res) => unwrap<Holding[]>(res, "Fetch holdings"));
}

export function fetchPortfolioSummary(): Promise<PortfolioSummary> {
  return fetch(`${PORTFOLIO_BASE}/summary`).then((res) => unwrap<PortfolioSummary>(res, "Fetch summary"));
}

export function fetchPortfolioPerformance(range: string, start?: string, end?: string): Promise<PlotlyFigure> {
  const query = new URLSearchParams({ range });
  if (start) query.set("start", start);
  if (end) query.set("end", end);
  return fetch(`${PORTFOLIO_BASE}/performance?${query.toString()}`).then((res) =>
    unwrap<PlotlyFigure>(res, "Fetch performance"),
  );
}

export function fetchTransactions(ticker?: string, owner?: string): Promise<Transaction[]> {
  const params = new URLSearchParams();
  if (ticker) params.set("ticker", ticker);
  // Without this, one person's holding row lists both people's trades in
  // that ticker -- they are separate positions with separate cost bases.
  if (owner) params.set("owner", owner);
  const query = params.toString() ? `?${params}` : "";
  return fetch(`${PORTFOLIO_BASE}/transactions${query}`).then((res) => unwrap<Transaction[]>(res, "Fetch transactions"));
}

export interface TransactionInput {
  ticker: string;
  side: TradeSide;
  trade_date: string;
  shares: number;
  price: number;
  commission?: number;
  note?: string | null;
  owner?: string;
}

export function addTransaction(input: TransactionInput): Promise<{ id: number }> {
  return send("/transactions", "POST", input);
}

export function updateTransaction(id: number, fields: Partial<TransactionInput>): Promise<{ ok: boolean }> {
  return send(`/transactions/${id}`, "PUT", fields);
}

export function deleteTransaction(id: number): Promise<{ ok: boolean }> {
  return send(`/transactions/${id}`, "DELETE");
}

export function fetchDividends(ticker?: string): Promise<Dividend[]> {
  const query = ticker ? `?ticker=${encodeURIComponent(ticker)}` : "";
  return fetch(`${PORTFOLIO_BASE}/dividends${query}`).then((res) => unwrap<Dividend[]>(res, "Fetch dividends"));
}

export interface DividendInput {
  ticker: string;
  pay_date: string;
  amount: number;
  note?: string | null;
}

export function addDividend(input: DividendInput): Promise<{ id: number }> {
  return send("/dividends", "POST", input);
}

export function updateDividend(id: number, fields: Partial<DividendInput>): Promise<{ ok: boolean }> {
  return send(`/dividends/${id}`, "PUT", fields);
}

export function deleteDividend(id: number): Promise<{ ok: boolean }> {
  return send(`/dividends/${id}`, "DELETE");
}

export function fetchCashOwners(): Promise<CashOwner[]> {
  return fetch(`${PORTFOLIO_BASE}/cash/owners`).then((res) => unwrap<CashOwner[]>(res, "Fetch cash owners"));
}

// Everyone the ledger can attribute a holding or trade to. Same closed set
// as the cash owners -- kept as its own endpoint because cash and holdings
// are separate concerns and one could gain an owner the other lacks.
export function fetchOwners(): Promise<CashOwner[]> {
  return fetch(`${PORTFOLIO_BASE}/owners`).then((res) => unwrap<CashOwner[]>(res, "Fetch owners"));
}

export function fetchCash(): Promise<CashEntry[]> {
  return fetch(`${PORTFOLIO_BASE}/cash`).then((res) => unwrap<CashEntry[]>(res, "Fetch cash"));
}

// The broker's fills against this owner's ledger. Slow: it reaches OpenD,
// so the caller should expect seconds rather than milliseconds.
export function fetchReconciliation(
  owner: string,
  start?: string,
  end?: string,
): Promise<Reconciliation> {
  const params = new URLSearchParams({ owner });
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  return fetch(`${PORTFOLIO_BASE}/reconcile?${params}`).then((res) =>
    unwrap<Reconciliation>(res, "Reconcile against broker"),
  );
}

export interface ImportRow {
  ticker: string;
  trade_date: string;
  side: TradeSide;
  shares: number;
  price: number;
  commission?: number;
  note?: string | null;
}

// All or nothing: a rejected import writes none of the rows, so a failure
// here leaves the ledger exactly as it was.
export function importFromBroker(owner: string, rows: ImportRow[]): Promise<{ imported: number }> {
  return send("/import", "POST", { owner, rows });
}

export interface CashInput {
  owner?: CashOwner;
  type: CashType;
  txn_date: string;
  amount: number;
  note?: string | null;
}

export function addCash(input: CashInput): Promise<{ id: number }> {
  return send("/cash", "POST", input);
}

export function updateCash(id: number, fields: Partial<CashInput>): Promise<{ ok: boolean }> {
  return send(`/cash/${id}`, "PUT", fields);
}

export function deleteCash(id: number): Promise<{ ok: boolean }> {
  return send(`/cash/${id}`, "DELETE");
}

// ---------------------------------------------------------- Chart drawings

function annotationsUrl(symbol: string, ktype: string): string {
  const query = new URLSearchParams({ symbol, ktype });
  return `/api/annotations?${query.toString()}`;
}

export function fetchChartAnnotations(symbol: string, ktype: string): Promise<ChartAnnotations> {
  return fetch(annotationsUrl(symbol, ktype)).then((res) => unwrap<ChartAnnotations>(res, "Fetch chart annotations"));
}

export function saveChartAnnotations(symbol: string, ktype: string, data: ChartAnnotations): Promise<{ ok: boolean }> {
  return fetch(annotationsUrl(symbol, ktype), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  }).then((res) => unwrap<{ ok: boolean }>(res, "Save chart annotations"));
}

export function clearChartAnnotations(symbol: string, ktype: string): Promise<{ ok: boolean }> {
  return fetch(annotationsUrl(symbol, ktype), { method: "DELETE" }).then((res) =>
    unwrap<{ ok: boolean }>(res, "Clear chart annotations"),
  );
}

// ----------------------------------------------------------- Dashboard

export function fetchTabs(): Promise<DashboardTab[]> {
  return fetch("/api/tabs").then((res) => unwrap<DashboardTab[]>(res, "Fetch tabs"));
}

function sendJson<T>(path: string, method: string, body?: unknown): Promise<T> {
  return fetch(path, {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  }).then((res) => unwrap<T>(res, `${method} ${path}`));
}

export function createTab(id: string, name: string, symbol?: string): Promise<DashboardTab> {
  return sendJson("/api/tabs", "POST", { id, name, symbol });
}

export function updateTab(id: string, fields: Partial<Pick<DashboardTab, "name" | "symbol">>): Promise<{ ok: boolean }> {
  return sendJson(`/api/tabs/${id}`, "PUT", fields);
}

export function deleteTab(id: string): Promise<{ ok: boolean }> {
  return sendJson(`/api/tabs/${id}`, "DELETE");
}

export function reorderTabs(ids: string[]): Promise<{ ok: boolean }> {
  return sendJson("/api/tabs/order", "PUT", { ids });
}

export function fetchCards(tabId: string): Promise<ChartCardConfig[]> {
  return fetch(`/api/tabs/${tabId}/cards`).then((res) => unwrap<ChartCardConfig[]>(res, "Fetch cards"));
}

export type NewCard = Partial<Omit<ChartCardConfig, "id" | "tab_id" | "position">>;

export function createCard(id: string, tabId: string, fields: NewCard = {}): Promise<ChartCardConfig> {
  return sendJson("/api/cards", "POST", { id, tab_id: tabId, ...fields });
}

export function fetchCard(id: string): Promise<ChartCardConfig> {
  return fetch(`/api/cards/${id}`).then((res) => unwrap<ChartCardConfig>(res, "Fetch card"));
}

export function updateCard(id: string, fields: NewCard): Promise<{ ok: boolean }> {
  return sendJson(`/api/cards/${id}`, "PUT", fields);
}

export function deleteCard(id: string): Promise<{ ok: boolean }> {
  return sendJson(`/api/cards/${id}`, "DELETE");
}

export function reorderCards(ids: string[]): Promise<{ ok: boolean }> {
  return sendJson("/api/cards/order", "PUT", { ids });
}

// ------------------------------------------------------------ Screener

export function fetchScreenerRuns(): Promise<string[]> {
  return fetch("/api/screener/runs").then((res) => unwrap<string[]>(res, "Fetch screener runs"));
}

export function fetchScreenerRun(runDate: string): Promise<ScreenerRow[]> {
  return fetch(`/api/screener/runs/${encodeURIComponent(runDate)}`).then((res) =>
    unwrap<ScreenerRow[]>(res, "Fetch screener run"),
  );
}

// -------------------------------------------------------- Daily direction forecast

export function fetchForecastLatest(symbol: string, signal?: AbortSignal): Promise<DirectionForecast> {
  const query = new URLSearchParams({ symbol });
  return fetch(`/api/forecasting/direction/latest?${query}`, { signal }).then((res) =>
    unwrap<DirectionForecast>(res, "Fetch latest forecast"),
  );
}

export function fetchForecastHistory(symbol: string, signal?: AbortSignal): Promise<DirectionForecastHistoryResponse> {
  const query = new URLSearchParams({ symbol });
  return fetch(`/api/forecasting/direction/history?${query}`, { signal }).then((res) =>
    unwrap<DirectionForecastHistoryResponse>(res, "Fetch forecast history"),
  );
}

// -------------------------------------------------------------- Skills

export function fetchSkills(): Promise<SkillInfo[]> {
  return fetch("/api/skills").then((res) => unwrap<SkillInfo[]>(res, "Fetch skills"));
}

/** Run one skill's script. Slow by nature -- a ticker-analysis walks four
 *  timeframes and backtests the whole registry -- so callers should show a
 *  pending state rather than assume this returns quickly. */
export function runSkill<T>(req: SkillRunRequest): Promise<SkillRunResponse<T>> {
  return sendJson<SkillRunResponse<T>>("/api/skills/run", "POST", req);
}

// -------------------------------------------------------- Moomoo live

export function fetchMoomooHealth(): Promise<MoomooHealth> {
  return fetch("/api/moomoo/health").then((res) => unwrap<MoomooHealth>(res, "Moomoo health"));
}

export function fetchMoomooAccount(): Promise<{ acc_id: number; account: MoomooAccount }> {
  return fetch("/api/moomoo/account").then((res) =>
    unwrap<{ acc_id: number; account: MoomooAccount }>(res, "Moomoo account"),
  );
}

export function fetchMoomooPositions(): Promise<{ acc_id: number; positions: MoomooPosition[] }> {
  return fetch("/api/moomoo/positions").then((res) =>
    unwrap<{ acc_id: number; positions: MoomooPosition[] }>(res, "Moomoo positions"),
  );
}

export function fetchOrderBook(code: string, num = 10): Promise<OrderBook> {
  const query = new URLSearchParams({ code, num: String(num) });
  return fetch(`/api/moomoo/orderbook?${query}`).then((res) => unwrap<OrderBook>(res, "Order book"));
}

export function fetchSnapshot(codes: string[]): Promise<Snapshot[]> {
  const query = new URLSearchParams({ codes: codes.join(",") });
  return fetch(`/api/moomoo/snapshot?${query}`).then((res) => unwrap<Snapshot[]>(res, "Snapshot"));
}

export function startScreenerRun(body: ScreenerRunRequest): Promise<ScreenerJob> {
  return sendJson<ScreenerJob>("/api/screener/runs", "POST", body);
}

export function fetchScreenerJob(): Promise<ScreenerJob> {
  return fetch("/api/screener/job").then((res) => unwrap<ScreenerJob>(res, "Fetch screener job"));
}

// ------------------------------------------------------- Claude bridge

export function fetchClaudeStatus(): Promise<ClaudeStatus> {
  return fetch("/api/claude/status").then((res) => unwrap<ClaudeStatus>(res, "Claude status"));
}

/**
 * Ask Claude about a chart, streaming the answer.
 *
 * Server-Sent Events over POST, so `EventSource` (GET-only) can't be used --
 * this reads the body stream directly. A turn can take minutes when the
 * backend is computing a chart digest, which is the whole reason it streams
 * rather than resolving with one blob at the end.
 */
export async function askClaude(
  body: ClaudeAskRequest,
  onEvent: (event: ClaudeEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch("/api/claude/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail ?? `Ask Claude failed: ${res.status}`);
  }
  if (!res.body) throw new Error("Ask Claude returned no stream");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // SSE frames are separated by a blank line; a frame can arrive split
    // across reads, so only whole ones are consumed and the rest kept.
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      const line = frame.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue;
      try {
        onEvent(JSON.parse(line.slice(6)) as ClaudeEvent);
      } catch {
        // A malformed frame shouldn't kill the rest of the answer.
      }
    }
  }
}

// ----------------------------------------------------------- Word cloud

export function fetchWordCloud(
  symbol: string,
  period: "daily" | "weekly" = "weekly",
  refresh = false,
): Promise<WordCloudData> {
  const query = new URLSearchParams({ symbol, period, refresh: String(refresh) });
  return fetch(`/api/wordcloud?${query}`).then((res) => unwrap<WordCloudData>(res, "Word cloud"));
}

// -------------------------------------------------- accumulation report

export function fetchAccumulation(symbol: string): Promise<AccumulationReport> {
  const query = new URLSearchParams({ symbol });
  return fetch(`/api/accumulation?${query}`).then((res) => unwrap<AccumulationReport>(res, "Accumulation"));
}

// ------------------------------------------------------------ swing plans

export function fetchSwingPlans(): Promise<{ plans: SwingPlanSummary[]; universe: string[]; job: SwingJob }> {
  return fetch("/api/swing/plans").then((res) => unwrap(res, "Swing plans"));
}

export function fetchSwingPlan(id: number): Promise<SwingPlan> {
  return fetch(`/api/swing/plans/${id}`).then((res) => unwrap<SwingPlan>(res, "Swing plan"));
}

export function fetchSwingHistory(symbol: string): Promise<{ symbol: string; plans: SwingPlanSummary[] }> {
  return fetch(`/api/swing/history?${new URLSearchParams({ symbol })}`).then((res) => unwrap(res, "Plan history"));
}

export function fetchSwingJob(): Promise<SwingJob> {
  return fetch("/api/swing/refresh").then((res) => unwrap<SwingJob>(res, "Refresh status"));
}

/** Queue plans for `symbols`, or for the whole universe when omitted. */
export function refreshSwingPlans(symbols?: string[]): Promise<SwingJob> {
  return fetch("/api/swing/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbols: symbols ?? null }),
  }).then((res) => unwrap<SwingJob>(res, "Refresh"));
}

export function deleteSwingPlan(id: number): Promise<{ id: number; deleted: boolean }> {
  return fetch(`/api/swing/plans/${id}`, { method: "DELETE" }).then((res) => unwrap(res, "Delete plan"));
}

// -------------------------------------------------- ASIC short interest

export function fetchShortInterest(symbol: string): Promise<ShortInterest> {
  const query = new URLSearchParams({ symbol });
  return fetch(`/api/shorts?${query}`).then((res) => unwrap<ShortInterest>(res, "Short interest"));
}

// POST, not GET: this one writes to the report cache and is the only path in
// the app that downloads from ASIC. Reading is always cache-only.
export function refreshShortInterest(days = 30): Promise<ShortRefreshResult> {
  const query = new URLSearchParams({ days: String(days) });
  return fetch(`/api/shorts/refresh?${query}`, { method: "POST" }).then((res) =>
    unwrap<ShortRefreshResult>(res, "Short interest refresh"),
  );
}

// ------------------------------------------------------ Cached research

export function fetchResearchNotes(symbol: string): Promise<ResearchNotes> {
  const query = new URLSearchParams({ symbol });
  return fetch(`/api/claude/research-notes?${query}`).then((res) =>
    unwrap<ResearchNotes>(res, "Research notes"),
  );
}

export function pinResearchNote(id: number, pinned: boolean): Promise<unknown> {
  const query = new URLSearchParams({ pinned: String(pinned) });
  return fetch(`/api/claude/research-notes/${id}?${query}`, { method: "PATCH" }).then((res) =>
    unwrap<unknown>(res, "Pin note"),
  );
}

export function deleteResearchNote(id: number): Promise<unknown> {
  return fetch(`/api/claude/research-notes/${id}`, { method: "DELETE" }).then((res) =>
    unwrap<unknown>(res, "Delete note"),
  );
}

export function clearResearchNotes(symbol: string): Promise<{ deleted: number }> {
  const query = new URLSearchParams({ symbol });
  return fetch(`/api/claude/research-notes?${query}`, { method: "DELETE" }).then((res) =>
    unwrap<{ deleted: number }>(res, "Clear notes"),
  );
}

// -------------------------------------------------------- Wave entries

export function fetchWaveEntries(symbol: string, limit = 8): Promise<WaveEntries> {
  const query = new URLSearchParams({ symbol, limit: String(limit) });
  return fetch(`/api/wave-entries?${query}`).then((res) =>
    unwrap<WaveEntries>(res, "Wave entries"),
  );
}

// ----------------------------------------------------- Chart templates

export function fetchTemplates(): Promise<ChartTemplate[]> {
  return fetch("/api/templates").then((res) => unwrap<ChartTemplate[]>(res, "Templates"));
}

export interface TemplateBody {
  id: string;
  name: string;
  ktype: string;
  indicator_ktype: string;
  lookback_days: number;
  indicators: string[];
}

export function createTemplate(body: TemplateBody): Promise<ChartTemplate> {
  return fetch("/api/templates", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then((res) => unwrap<ChartTemplate>(res, "Save template"));
}

export function updateTemplate(
  id: string,
  fields: Partial<Omit<TemplateBody, "id">>,
): Promise<ChartTemplate> {
  return fetch(`/api/templates/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  }).then((res) => unwrap<ChartTemplate>(res, "Update template"));
}

export function deleteTemplate(id: string): Promise<unknown> {
  return fetch(`/api/templates/${id}`, { method: "DELETE" }).then((res) =>
    unwrap<unknown>(res, "Delete template"),
  );
}

// --------------------------------------------------------- Backtest grid

export function fetchBacktestCatalog(): Promise<BacktestCatalog> {
  return fetch("/api/backtest/catalog").then((res) =>
    unwrap<BacktestCatalog>(res, "Backtest catalog"),
  );
}

export function startBacktestRun(body: BacktestRunRequest): Promise<BacktestJob> {
  return sendJson<BacktestJob>("/api/backtest/runs", "POST", body);
}

export function fetchBacktestJob(): Promise<BacktestJob> {
  return fetch("/api/backtest/job").then((res) => unwrap<BacktestJob>(res, "Backtest job"));
}

// ------------------------------------------------------------- options
// Read live, never cached: Greeks go stale in seconds and a cached delta is
// worse than no delta.

export function fetchOptionPositions(): Promise<{ positions: OptionPosition[]; detail?: string }> {
  return fetch("/api/options/positions").then((res) =>
    unwrap<{ positions: OptionPosition[]; detail?: string }>(res, "Option positions"));
}

export function fetchOptionVolatility(symbol: string): Promise<OptionVolatility> {
  const query = new URLSearchParams({ symbol });
  return fetch(`/api/options/volatility?${query}`).then((res) =>
    unwrap<OptionVolatility>(res, "Option volatility"));
}

export function fetchVolHistory(symbol: string, sessions = 252): Promise<VolHistory> {
  const query = new URLSearchParams({ symbol, sessions: String(sessions) });
  return fetch(`/api/options/vol-history?${query}`).then((res) =>
    unwrap<VolHistory>(res, "Volatility history"));
}

export function fetchOptionExpirations(
  symbol: string,
): Promise<{ covered: boolean; detail?: string; expirations?: string[] }> {
  const query = new URLSearchParams({ symbol });
  return fetch(`/api/options/expirations?${query}`).then((res) =>
    unwrap<{ covered: boolean; detail?: string; expirations?: string[] }>(res, "Option expirations"));
}

export function fetchOptionChain(
  symbol: string,
  expiry: string,
): Promise<{ covered: boolean; detail?: string; contracts?: OptionContract[] }> {
  const query = new URLSearchParams({ symbol, expiry });
  return fetch(`/api/options/chain?${query}`).then((res) =>
    unwrap<{ covered: boolean; detail?: string; contracts?: OptionContract[] }>(res, "Option chain"));
}

export function fetchUnusualOptions(count = 30): Promise<{ events: UnusualOptionEvent[] }> {
  const query = new URLSearchParams({ count: String(count) });
  return fetch(`/api/options/unusual?${query}`).then((res) =>
    unwrap<{ events: UnusualOptionEvent[] }>(res, "Unusual option activity"));
}

export function fetchSimCatalog(): Promise<SimCatalog> {
  return fetch("/api/options/sim/catalog").then((res) =>
    unwrap<SimCatalog>(res, "Simulator catalog"));
}

export function evaluatePosition(body: {
  symbol: string;
  expiry: string;
  legs: { code?: string; kind?: string; quantity: number; price?: number }[];
  price_basis?: string;
}): Promise<SimEvaluation> {
  return fetch("/api/options/sim/evaluate", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  }).then((res) => unwrap<SimEvaluation>(res, "Evaluate position"));
}

export function fetchPaperBook(): Promise<PaperBook> {
  return fetch("/api/options/sim/paper").then((res) =>
    unwrap<PaperBook>(res, "Paper positions"));
}

export function openPaperPosition(body: {
  name: string;
  symbol: string;
  expiry: string;
  legs: { code: string; quantity: number }[];
  price_basis?: string;
  note?: string;
}): Promise<PaperPosition> {
  return fetch("/api/options/sim/paper", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  }).then((res) => unwrap<PaperPosition>(res, "Open paper position"));
}

export function deletePaperPosition(id: number): Promise<{ deleted: boolean }> {
  return fetch(`/api/options/sim/paper/${id}`, { method: "DELETE" }).then((res) =>
    unwrap<{ deleted: boolean }>(res, "Delete paper position"));
}

export function fetchArchiveStatus(): Promise<ArchiveStatus> {
  return fetch("/api/options/sim/marks/status").then((res) =>
    unwrap<ArchiveStatus>(res, "Chain archive status"));
}

export function startArchiveRefresh(): Promise<ArchiveJob> {
  return fetch("/api/options/sim/marks/refresh", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: "{}",
  }).then((res) => unwrap<ArchiveJob>(res, "Archive refresh"));
}

export function fetchArchiveJob(): Promise<ArchiveJob> {
  return fetch("/api/options/sim/marks/refresh").then((res) =>
    unwrap<ArchiveJob>(res, "Archive refresh"));
}

export function fetchWatchlist(): Promise<{ tickers: WatchlistTicker[]; detail: string | null }> {
  return fetch("/api/watchlist").then((res) =>
    unwrap<{ tickers: WatchlistTicker[]; detail: string | null }>(res, "Watchlist"));
}

export function fetchSqueezeScreen(source: "market" | "watchlist"): Promise<SqueezeScreen> {
  return fetch(`/api/screener/squeeze?source=${source}`).then((res) => unwrap<SqueezeScreen>(res, "Squeeze screen"));
}

export function startSqueezeScreen(source: "market" | "watchlist", k: number): Promise<SqueezeJob> {
  return fetch(`/api/screener/squeeze?source=${source}&k=${k}`, { method: "POST" })
    .then((res) => unwrap<SqueezeJob>(res, "Start squeeze screen"));
}

export function fetchSqueezeJob(): Promise<SqueezeJob> {
  return fetch("/api/screener/squeeze/job").then((res) => unwrap<SqueezeJob>(res, "Squeeze screen job"));
}

export function fetchStopRisk(symbol: string, opts: { stop: number; sessions: number; borrowBps: number; refresh?: boolean }):
  Promise<StopRiskReading> {
  const q = new URLSearchParams({ symbol, stop: String(opts.stop), sessions: String(opts.sessions),
                                  borrow_bps: String(opts.borrowBps), refresh: String(Boolean(opts.refresh)) });
  return fetch(`/api/shorts/stop-risk?${q}`).then((res) => unwrap<StopRiskReading>(res, "Stop risk"));
}

export function fetchStopRiskCached(symbols: string[]): Promise<Record<string, StopRiskCached>> {
  const q = new URLSearchParams({ symbols: symbols.join(",") });
  return fetch(`/api/shorts/stop-risk/cached?${q}`).then((res) =>
    unwrap<Record<string, StopRiskCached>>(res, "Cached stop risk"));
}


export async function fetchForecastCatalog(signal?: AbortSignal): Promise<ForecastCatalog> {
  const response = await fetch("/api/forecasts", { signal, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? "Saved forecast reports could not be loaded.");
  }
  return response.json();
}

export async function fetchForecastReport(url: string, theme: "light" | "dark", signal?: AbortSignal): Promise<string> {
  const response = await fetch(`${url}?embedded=true&theme=${theme}`, { signal, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail ?? "This saved report could not be loaded. Refresh the report list.");
  }
  return response.text();
}
