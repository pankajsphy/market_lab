// /api/options/backtest -- two-leg option strategy replays, saved runs, and
// read-only OpenD quote recordings. The engines' output is passed through
// as-is; these types name only the fields the page reads.

export type Strategy = "strangle" | "ratio_spread" | "backspread";
export type Mode = "demo" | "upload" | "opend";

export interface Structure { option_type: "call" | "put"; long_count: number; short_count: number; capital_basis: number }

export interface Metrics {
  trades: number;
  mean_net_return: number | null;
  mean_net_pnl: number | null;
  position_win_rate: number | null;
  both_targets_hit_rate?: number | null;
  package_target_hit_rate?: number | null;
  worst_5pct_mean_return: number | null;
}

export interface ScoreRow { split: string; take_profit: number; paired_metrics: Metrics; by_symbol: Record<string, Metrics> }

export interface Summary {
  run_id: string;
  created_at: string;
  source: "synthetic_mechanics_only" | "user_supplied_contract_quotes" | "moomoo_opend_recording";
  strategy?: Strategy;
  structure?: Structure;
  input_symbols: string[];
  input_trades: number;
  targets: number[];
  scores: ScoreRow[];
  paired_differences: Record<string, { target: number; baseline_target: number; mean_net_return_difference: number;
                                       interval_95: [number, number] | null }[]>;
  selected_target_from_training: number | null;
  validation_start: string | null;
  data_quality: Record<string, number>;
  rules: Record<string, number | string | null>;
  notes: string[];
  seed: number;
  recording_id?: string;
}

export type LedgerRow = Record<string, string | number | boolean | null>;

export interface RunResult { summary: Summary; ledger: LedgerRow[]; downloads: { summary: string; trades: string } }

export interface RunListing {
  run_id: string; created_at: string; source: Summary["source"]; input_symbols: string[]; input_trades: number;
  targets: number[]; strategy?: Strategy; structure?: Structure;
}

export interface Contract { code: string; option_type: "call" | "put"; strike: number }
export interface Chain { contracts: Contract[]; spot: number; warning?: string }
export interface Quote {
  contract: string; bid: number | null; ask: number | null; bid_size: number | null; ask_size: number | null;
  iv_percent: number | null; delta: number | null; gamma: number | null; theta: number | null; vega: number | null;
  open_interest: number | null; volume: number | null; source_update_time: string | null; quality_issue: string | null;
}
export interface Preview { symbol: string; expiry: string; spot: number; observed_at: string; contracts: Contract[]; quotes: Quote[] }
export interface Recording {
  id: string; symbol: string; strategy: Strategy; structure: Partial<Structure>; status: string; created_at: string;
  samples: number; quote_rows: number; planned_exit_at: string; quality_issues: number; error: string | null;
  quantity: number; expiry: string; contracts: Contract[];
}

const BASE = "/api/options/backtest";

async function call<T>(path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(BASE + path, body === undefined ? undefined : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
  } catch {
    throw new Error("The market_lab backend is unavailable. Start it and reload this page.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (data as { detail?: unknown }).detail;
    throw new Error(typeof detail === "string" ? detail
      : Array.isArray(detail) ? detail.map((d: { msg: string }) => d.msg).join("; ")
        : `Request failed (${res.status})`);
  }
  return data as T;
}

const q = (params: Record<string, string>) => "?" + new URLSearchParams(params).toString();

export const backtestApi = {
  run: (payload: unknown) => call<RunResult>("/run", payload),
  runs: () => call<RunListing[]>("/runs"),
  load: (id: string) => call<RunResult>(`/runs/${encodeURIComponent(id)}`),
  exampleUrl: (name: string, params: Record<string, string>) => `${BASE}/examples/${name}.csv${q(params)}`,
  stocks: (query: string) => call<{ stocks: { symbol: string; name: string }[] }>(`/opend/stocks${q({ query })}`),
  expiries: (symbol: string) =>
    call<{ name: string; spot: number; stock_updated_at: string | null; expiries: string[] }>(`/opend/expiries${q({ symbol })}`),
  chain: (symbol: string, expiry: string) => call<Chain>(`/opend/chain${q({ symbol, expiry })}`),
  preview: (selection: unknown) => call<Preview>("/opend/preview", selection),
  recordings: () => call<Recording[]>("/opend/recordings"),
  recording: (id: string) => call<Recording>(`/opend/recordings/${id}`),
  recordingFile: (id: string, name: string) => `${BASE}/opend/recordings/${id}/${name}.csv`,
  start: (selection: unknown) => call<Recording>("/opend/recordings/start", selection),
  stop: (id: string) => call<Recording>("/opend/recordings/stop", { recording_id: id }),
};

// ---------------------------------------------------------------- words

export const pct = (n: number | null | undefined, d = 2) => (n == null ? "—" : `${(100 * n).toFixed(d)}%`);
export const money = (n: number | null | undefined) =>
  n == null ? "—" : new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(n);
export const isSpread = (s: Strategy | undefined) => s === "ratio_spread" || s === "backspread";

export function strategyName(strategy: Strategy | undefined, structure?: Partial<Structure>) {
  if (!isSpread(strategy)) return "Long strangle";
  return `${structure?.option_type === "put" ? "Put" : "Call"} ${strategy === "backspread" ? "backspread" : "ratio spread"}`
    + ` · buy ${structure?.long_count} / sell ${structure?.short_count}`;
}

export const SPLIT_NAMES: Record<string, string> = {
  all: "All trades", training: "Earlier trades · training", validation: "Later trades · validation",
  purged: "Crossing the cutoff · excluded from selection",
};
export const EXIT_NAMES: Record<string, string> = {
  take_profit: "Profit target", stop_loss: "Stop loss", time_exit: "Final time exit", remaining_close: "Other leg closed",
  remaining_time_exit: "Time after first exit", breakeven_stop: "Breakeven stop",
};
export const EARNINGS_NAMES: Record<string, string> = {
  unknown: "Earnings date unknown", inside_planned_window: "Earnings within holding window",
  outside_planned_window: "Known earnings outside window",
};
export const SOURCE_NAMES: Record<Summary["source"], string> = {
  synthetic_mechanics_only: "Synthetic demo", user_supplied_contract_quotes: "Uploaded quotes",
  moomoo_opend_recording: "OpenD recording",
};
