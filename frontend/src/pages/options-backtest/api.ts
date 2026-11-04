// /api/options/backtest -- two-leg option strategy replays, saved runs, and
// read-only OpenD quote recordings. The engines' output is passed through
// as-is; these types name only the fields the page reads.

export type Strategy = string;   // a catalog key: "strangle", "iron_condor", ...
export type Mode = "demo" | "upload" | "opend";
export type OptionType = "call" | "put";

// What a strategy is made of, from /strategies (options/backtest/catalog.py).
export interface Role {
  name: string; label: string; option_type: OptionType | null; side: 1 | -1; count: number | null; expiry: "front" | "back";
}
export interface StrategySpec {
  key: Strategy; label: string; group: string; description: string; roles: Role[];
  strikes: [string, "<" | "=" | "!=", string][]; return_basis: "max_loss" | "capital" | "debit";
  typed: boolean; custom_counts: boolean; time_spread: boolean; independent_exits: boolean;
}
export interface Catalog { groups: string[]; strategies: StrategySpec[] }

export interface Structure {
  option_type?: OptionType | null; long_count?: number | null; short_count?: number | null; capital_basis: number;
}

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
  return_basis_kind?: StrategySpec["return_basis"];
  roles?: string[];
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

export interface Contract { code: string; option_type: OptionType; strike: number; expiry?: string; role?: string }
export interface Chain { contracts: Contract[]; spot: number; warning?: string }
export interface Quote {
  contract: string; bid: number | null; ask: number | null; bid_size: number | null; ask_size: number | null;
  iv_percent: number | null; delta: number | null; gamma: number | null; theta: number | null; vega: number | null;
  open_interest: number | null; volume: number | null; source_update_time: string | null; quality_issue: string | null;
}
export interface Preview {
  symbol: string; expiry: string; back_expiry?: string | null; spot: number; observed_at: string; contracts: Contract[]; quotes: Quote[];
}
export interface Recording {
  id: string; symbol: string; strategy: Strategy; structure: Partial<Structure>; status: string; created_at: string;
  samples: number; quote_rows: number; planned_exit_at: string; quality_issues: number; error: string | null;
  quantity: number; expiry: string; back_expiry?: string | null; contracts: Contract[];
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
  strategies: () => call<Catalog>("/strategies"),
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

/** Signed contracts per unit for each leg, with counts and types filled in from the structure. */
export function legsOf(spec: StrategySpec, structure: Structure) {
  return spec.roles.map((r) => {
    const count = r.count ?? (r.side > 0 ? structure.long_count : structure.short_count) ?? 1;
    return { ...r, option_type: (r.option_type ?? structure.option_type ?? "call") as OptionType, count };
  });
}

/** "Buy lower call" -> "Lower call"; a bare "Buy" (ratio spreads) -> "Calls". */
export function legName(label: string, type: string, count: number) {
  const name = label.replace(/^(Buy|Sell) ?/, "");
  return name ? name[0].toUpperCase() + name.slice(1) : `${type[0].toUpperCase()}${type.slice(1)}${count === 1 ? "" : "s"}`;
}

export function strategyName(spec: StrategySpec | undefined, structure?: Partial<Structure> | null, fallback = "") {
  if (!spec) return fallback.replaceAll("_", " ");
  if (!spec.custom_counts) return spec.label;
  return `${structure?.option_type === "put" ? "Put" : "Call"} ${spec.label.toLowerCase()} · buy ${structure?.long_count} / sell ${structure?.short_count}`;
}

/** The trade-entry columns a strategy's upload needs, mirroring packages.trade_columns. */
export function entryColumns(spec: StrategySpec) {
  if (spec.key === "strangle") return "trade_id, symbol, entry_at, exit_at, expiry_at, spot, call_contract, put_contract, call_strike, put_strike";
  const legs = spec.roles.flatMap((r) => [`${r.name}_contract`, `${r.name}_strike`]);
  const expiries = spec.time_spread ? spec.roles.map((r) => `${r.name}_expiry`) : ["expiry_at"];
  return ["trade_id", "symbol", "entry_at", "exit_at", "spot", ...legs, ...expiries].join(", ");
}

export const SPLIT_NAMES: Record<string, string> = {
  all: "All trades", training: "Earlier trades · training", validation: "Later trades · validation",
  purged: "Crossing the cutoff · excluded from selection",
};
export const BASIS_NAMES: Record<StrategySpec["return_basis"], string> = {
  max_loss: "maximum loss at expiry", capital: "reference capital", debit: "net debit paid",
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
