import { useCallback, useEffect, useState } from "react";
import { fetchShortInterest, refreshShortInterest } from "../api";
import type { ShortInterest as ShortInterestData } from "../types";

interface Props {
  symbol: string | null;
}

// Reported short interest -- who is positioned against the stock. ASIC's
// disclosure regime for ASX names, moomoo's consolidated report for US ones.
//
// Two regimes, one panel, and the source is always named. They answer the
// same question but are not the same instrument: ASIC ranks a product across
// the whole market and publishes four business days late; the US report has
// no ranking, arrives twice monthly, and adds days-to-cover. Showing either
// unlabelled would invite comparing a number against the wrong baseline.
//
// Two numbers, never one. The level says how crowded the short side is, but
// only against the market: the ASX median is 0.29% and the 99th percentile
// 11.13%, so a bare percent is unreadable and the rank is what makes it mean
// something. The direction says what that crowd is doing, and high-but-falling
// (covering) argues the opposite of high-and-rising (conviction being added).
//
// The date is not decoration. ASIC publishes a day's positions four business
// days later, so this panel is always showing last week's positioning and says
// so on every render. Nothing here can answer "are shorts covering today".
//
// Reading is cache-only and instant. Refresh is the one control that downloads,
// which is why it is a button and not something a page load does.
function pp(value: number | null | undefined): string {
  return value === null || value === undefined ? "--" : `${value >= 0 ? "+" : ""}${value.toFixed(2)}pp`;
}

function direction(value: number | null | undefined): string {
  if (value === null || value === undefined) return "";
  if (value > 0.05) return "gain-negative"; // shorts adding
  if (value < -0.05) return "gain-positive"; // covering
  return "";
}

export default function ShortInterest({ symbol }: Props) {
  const [data, setData] = useState<ShortInterestData | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!symbol) return;
    setBusy(true);
    setError(null);
    try {
      setData(await fetchShortInterest(symbol));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }, [symbol]);

  useEffect(() => {
    setNote(null);
    void load();
  }, [load]);

  const doRefresh = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await refreshShortInterest();
      setNote(
        result.downloaded > 0
          ? `${result.downloaded} new report(s) — now ${result.report_dates} dates to ${result.latest}`
          : `already current — ${result.report_dates} dates to ${result.latest}`,
      );
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!symbol) return null;

  // Silent where neither feed reaches, rather than announcing its own
  // absence: a permanent "not available" box on every such name is noise.
  if (data && !data.covered) return null;

  const isAsic = data?.source !== "moomoo";

  return (
    <div className="short-interest">
      <div className="short-interest-head">
        <span className="claude-target">{symbol} short interest</span>
        {data?.source && <span className="hint">{data.source}</span>}
        {/* Refresh tops up a disk cache, and only the ASIC path has one --
            the gateway is read live, so there is nothing to refresh. */}
        {isAsic && (
          <button type="button" onClick={() => void doRefresh()} disabled={busy}>
            {busy ? "…" : "Refresh"}
          </button>
        )}
      </div>

      {error && <p className="error">{error}</p>}
      {note && <p className="hint">{note}</p>}

      {data && data.covered && !data.reported && (
        <p className="hint">
          Nothing reported for {data.code ?? symbol} in the latest report. Only
          products with a reported position appear, so this is “not reported”, not
          “zero shorted”.
        </p>
      )}

      {data && data.reported && (
        <>
          <div className="short-interest-figures">
            <span className="short-interest-percent">{data.percent?.toFixed(2)}%</span>
            <span className="hint">
              of {((data.shares_on_issue ?? 0) / 1e6).toFixed(0)}M on issue ·{" "}
              {((data.short_shares ?? 0) / 1e6).toFixed(1)}M short
            </span>
          </div>

          <p className="hint">
            {data.rank !== undefined ? (
              <>
                Ranked <strong>{data.rank}</strong> of {data.reported_products} products
                reported
              </>
            ) : (
              <>
                <strong>{data.days_to_cover?.toFixed(1)}</strong> days to cover at
                average volume
              </>
            )}
            {data.percentile !== null &&
              data.percentile !== undefined &&
              (data.observations ?? 0) >= 20 &&
              ` · ${data.percentile.toFixed(0)}th percentile of its own last ${data.observations} readings`}
          </p>

          <div className="short-interest-changes">
            {([
              ["1w", data.change_1w],
              ["1m", data.change_1m],
              ["3m", data.change_3m],
            ] as const).map(([label, value]) => (
              <span key={label} className={direction(value)}>
                {label} {pp(value)}
              </span>
            ))}
          </div>
          <p className="hint">Rising = shorts adding, falling = covering.</p>

          {/* Stated every render, deliberately. Without it this reads as
              today's positioning, which it never is under either regime. */}
          {isAsic ? (
            <p className="hint">
              As at {data.report_date} — {data.report_lag_days} business days stale.
              ASIC publishes four days in arrears, so this is not today’s book.
            </p>
          ) : (
            <p className="hint">
              As at {data.report_date}. Settlement-date short interest is reported
              about twice a month, so this is not today’s book.
            </p>
          )}

          {/* A different measurement, kept apart on purpose: this is the share
              of one day's volume that printed short (typically 10-15%), not
              the share of float held short above. Averaging them is the
              classic error and is wrong by an order of magnitude. */}
          {data.daily_short_percent !== undefined && (
            <p className="hint">
              Separately, {data.daily_short_percent.toFixed(1)}% of volume printed
              short on {data.daily_short_date} — a share of the day’s trading, not
              of the float.
            </p>
          )}
        </>
      )}
    </div>
  );
}
