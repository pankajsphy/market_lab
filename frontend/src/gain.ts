// Shared sign-to-CSS-class mapping for gain/loss figures (Day Gain, Total
// Gain, Realized Gain, Day Change, Unrealized G/L) -- keeps the
// green-for-gain/red-for-loss convention consistent across the Holdings
// table, Transactions table, and summary cards.
export function gainClass(value: number | null): string {
  if (value === null || value === 0) return "";
  return value > 0 ? "gain-positive" : "gain-negative";
}
