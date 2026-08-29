import type {
  CashEntry,
  CashOwner,
  CashType,
  ChartAnnotations,
  Dividend,
  Holding,
  Indicator,
  PlotlyFigure,
  PortfolioSummary,
  TradeSide,
  Transaction,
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

export function fetchHoldings(): Promise<Holding[]> {
  return fetch(`${PORTFOLIO_BASE}/holdings`).then((res) => unwrap<Holding[]>(res, "Fetch holdings"));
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

export function fetchTransactions(ticker?: string): Promise<Transaction[]> {
  const query = ticker ? `?ticker=${encodeURIComponent(ticker)}` : "";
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

export function fetchCash(): Promise<CashEntry[]> {
  return fetch(`${PORTFOLIO_BASE}/cash`).then((res) => unwrap<CashEntry[]>(res, "Fetch cash"));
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
