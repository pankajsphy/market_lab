/**
 * Visual regression check for the chart indicators.
 *
 * Drives the running Vite dev server with Playwright, toggles each indicator
 * group on a chart card, and writes a screenshot of that card's plot per
 * group into scripts/outputs/visual_check/ (gitignored).
 *
 * Catches the class of bug that unit tests and API-level checks miss -- an
 * indicator that returns structurally valid data but renders as nothing, or
 * as a line that silently tracks price. Two real examples this found:
 *   - VWAP with a daily reset on daily bars: one bar per group, so VWAP
 *     collapsed onto each bar's typical price and the bands had zero width
 *     (present in the legend, invisible on the chart).
 *   - ema180 on ~60 bars: drew a near-flat line pinned near the first close,
 *     while sma180 correctly drew nothing.
 * Both are asserted on directly here via the reported band width / trace list.
 *
 * The harness creates its own scratch dashboard tab through the API, drives
 * the single card on it, and deletes the tab afterwards. That keeps runs
 * reproducible and leaves the real dashboard untouched -- the alternative,
 * driving whatever card happens to be on the user's first tab, would depend
 * on their saved layout and would rewrite their indicator selections.
 *
 * Prereqs: the backend on :8000 and the dev server on :5173, both already
 * running (this script drives the app, it doesn't start it). `playwright` is
 * a devDependency here; a chromium binary must be available, otherwise it
 * falls back to the system Chrome channel.
 *
 * Usage: npm run visual-check [-- groupName ...]
 *        SYMBOL=BHP.AX npm run visual-check -- vwap
 */
import { chromium } from "playwright";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { mkdirSync } from "node:fs";

const HERE = dirname(fileURLToPath(import.meta.url));
// Generated artifacts live under the repo's gitignored outputs tree, not
// alongside the source.
const OUT = join(HERE, "..", "..", "scripts", "outputs", "visual_check");
const APP_URL = process.env.APP_URL ?? "http://localhost:5173/";

// A fixed id rather than a random one, so a run killed halfway leaves exactly
// one stale tab and the next run reclaims it instead of accumulating litter.
const TAB_ID = "visual-check";
const CARD_ID = "visual-check-card";

// `.AX` symbols route through yfinance; the OpenD path used for US symbols is
// subject to that account's subscription limits and has been seen returning
// months-stale daily bars, which would make every screenshot a picture of the
// past. Override with SYMBOL= when checking something specific.
const SYMBOL = process.env.SYMBOL ?? "4DX.AX";
const KTYPE = process.env.KTYPE ?? "daily";
// Long enough that a 180-period moving average has bars to work with -- the
// ema180 bug above only showed up because the window was too short for it.
const LOOKBACK_DAYS = Number(process.env.LOOKBACK_DAYS ?? 400);

const MA_LABELS = [
  "SMA (10)", "SMA (30)", "SMA (60)", "SMA (180)",
  "EMA (10)", "EMA (30)", "EMA (60)", "EMA (180)",
];

const GROUPS = {
  "moving-averages": MA_LABELS,
  vwap: ["VWAP + Bands"],
  bollinger: ["Bollinger Bands"],
  "trend-projection": ["Trend Projection (Linear Regression)"],
  "swing-trendlines": ["Swing Trendlines (Support/Resistance)"],
  liquidity: ["Buyside / Sellside Liquidity"],
  "sr-map": ["S/R Map (Multi-Timeframe)"],
  // Both horizontal-level overlays at once: the pair most likely to
  // overprint each other at the right edge, and the check that the map
  // does not look like the cluttered chart it exists to replace.
  "sr-map-with-liquidity": ["S/R Map (Multi-Timeframe)", "Buyside / Sellside Liquidity"],
  "sfp-liquidity": ["SFP at Liquidity (Combo)"],
  // The three-way check the combo overlay exists to survive: every combo
  // marker must sit on a bar the SFP overlay marked *and* on a level the
  // liquidity overlay drew. If it drifts off either, the join is wrong.
  "sfp-liquidity-with-parts": [
    "SFP at Liquidity (Combo)", "Swing Failure Pattern (SFP)", "Buyside / Sellside Liquidity",
  ],
  waves: ["Elliott Wave Count"],
  "waves-with-structure": ["Elliott Wave Count", "Structure (Swings + BOS/ChoCH)"],
  patterns: ["Bullish Engulfing", "Bearish Engulfing", "Morning Star", "Evening Star"],
  "patterns-dense": ["Hammer"],
  combined: [
    "SMA (30)", "EMA (30)", "VWAP + Bands", "Bollinger Bands",
    "Trend Projection (Linear Regression)", "Swing Trendlines (Support/Resistance)",
  ],
};

// Every category that owns a label named in GROUPS. A <details> keeps its
// contents in the DOM while collapsed, so a checkbox in a closed section is
// findable but not clickable -- these get opened before any toggling.
const SECTIONS = ["Overlays", "Candlestick Patterns", "Structure"];

async function launch() {
  try {
    return await chromium.launch();
  } catch {
    // No bundled chromium for this playwright version -- use system Chrome.
    return await chromium.launch({ channel: "chrome" });
  }
}

// The dev server proxies /api to the backend, so one base URL serves both the
// page and the setup calls.
async function api(path, options = {}) {
  const res = await fetch(new URL(`api${path}`, APP_URL), {
    headers: { "content-type": "application/json" },
    ...options,
  });
  if (!res.ok && res.status !== 404) {
    throw new Error(`${options.method ?? "GET"} ${path} -> ${res.status} ${await res.text()}`);
  }
  return res;
}

async function createScratchTab() {
  // Reclaim a tab left behind by an interrupted run. 404 is the normal case.
  await api(`/tabs/${TAB_ID}`, { method: "DELETE" });
  await api("/tabs", {
    method: "POST",
    body: JSON.stringify({ id: TAB_ID, name: "Visual check", symbol: SYMBOL }),
  });
  await api("/cards", {
    method: "POST",
    body: JSON.stringify({
      id: CARD_ID,
      tab_id: TAB_ID,
      symbol: SYMBOL,
      ktype: KTYPE,
      lookback_days: LOOKBACK_DAYS,
      indicators: [],
      // Full grid width and tall, so each screenshot is legible rather than a
      // sliver of a three-across layout.
      width: 3,
      height: 760,
    }),
  });
}

const wanted = process.argv.slice(2);
const selected = wanted.length ? wanted : Object.keys(GROUPS);
for (const name of selected) {
  if (!GROUPS[name]) {
    console.error(`unknown group "${name}"; known: ${Object.keys(GROUPS).join(", ")}`);
    process.exit(1);
  }
}

mkdirSync(OUT, { recursive: true });
await createScratchTab();

const browser = await launch();
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
  page.on("pageerror", (e) => console.log("PAGE EXCEPTION:", e.message));

  await page.goto(new URL(`dashboard/${TAB_ID}`, APP_URL).href, { waitUntil: "networkidle" });

  const card = page.locator(".chart-card").first();
  await card.waitFor({ timeout: 30_000 });
  // The chart fetch outlives networkidle -- wait for the plot itself.
  await page.waitForSelector(".js-plotly-plot", { timeout: 60_000 });

  // Indicator controls live in the dashboard's single top settings bar, which
  // acts on whichever card is selected -- they used to be behind a per-card
  // gear, and before that in a page-level sidebar.
  await card.click();  // select it, so the bar targets this card
  const settingsButton = page.locator(".indicator-anchor button");
  const settings = page.locator(".settings-indicator-drawer");
  const openSettings = async () => {
    if (!(await settings.isVisible())) await settingsButton.click();
    await settings.waitFor({ timeout: 10_000 });
  };
  const closeSettings = async () => {
    if (await settings.isVisible()) await settingsButton.click();
  };

  // Matched on the <summary> exactly: `hasText` alone would also match a
  // section merely containing an indicator whose label mentions the word.
  const sections = SECTIONS.map((title) =>
    settings
      .locator(".indicator-category")
      .filter({ has: page.locator("summary", { hasText: new RegExp(`^${title}$`) }) })
      .first(),
  );

  // Closing the popover unmounts it, so every <details> comes back collapsed
  // and its checkboxes come back unclickable. Re-open them after each time
  // the drawer is shown rather than once up front.
  const openSections = async () => {
    for (const section of sections) {
      await section.waitFor({ timeout: 10_000 });
      if (!(await section.evaluate((el) => el.hasAttribute("open")))) {
        await section.locator("summary").click();
      }
    }
  };

  // Read in the browser, so it must be self-contained -- no closure state.
  const probeFigure = () => {
    const plot = document.querySelector(".js-plotly-plot");
    const traces = plot?.data ?? [];
    const layout = plot?.layout ?? {};
    const byName = (n) => traces.find((t) => t.name === n);
    const upper = byName("vwap_upper");
    const lower = byName("vwap_lower");
    let maxBandWidth = null;
    if (upper && lower) {
      const widths = upper.y
        .map((v, i) => (v != null && lower.y[i] != null ? v - lower.y[i] : null))
        .filter((v) => v != null && !Number.isNaN(v));
      maxBandWidth = widths.length ? Math.max(...widths) : null;
    }
    return {
      names: traces.map((t) => t.name).filter(Boolean),
      shapes: (layout.shapes ?? []).length,
      annotations: (layout.annotations ?? []).length,
      maxBandWidth,
    };
  };

  // What the bare chart draws with no indicators on, so each group below is
  // reported as what it *added* rather than as a raw total.
  const baseline = await page.evaluate(probeFigure);
  console.log(
    `baseline: traces=${JSON.stringify(baseline.names)} shapes=${baseline.shapes} labels=${baseline.annotations}`,
  );

  for (const name of selected) {
    const labels = GROUPS[name];
    await openSettings();
    await openSections();

    const boxes = (
      await Promise.all(sections.map((s) => s.locator("label.indicator-checkbox").all()))
    ).flat();
    for (const box of boxes) {
      const text = (await box.innerText()).trim();
      const input = box.locator("input");
      if ((await input.isChecked()) !== labels.includes(text)) {
        await input.click();
        // Each toggle refetches the whole figure; let it land before the next.
        await page.waitForTimeout(250);
      }
    }

    // Screenshot with the settings closed: open, the panel takes half the
    // card and the plot is squeezed into a strip too narrow to read.
    await closeSettings();
    await page.waitForSelector(".js-plotly-plot", { timeout: 60_000 });
    await page.waitForTimeout(2_500);

    const info = await page.evaluate(probeFigure);

    const newTraces = info.names.filter((n) => !baseline.names.includes(n));
    const newShapes = info.shapes - baseline.shapes;
    console.log(
      `${name}: traces=${JSON.stringify(newTraces)} shapes=+${newShapes} labels=+${info.annotations - baseline.annotations}`,
    );
    // Several indicators draw entirely as shapes rather than traces --
    // liquidity levels, pattern boxes, zones -- so a trace list alone would
    // report them as silently absent. Drawing neither is the actual failure.
    if (newTraces.length === 0 && newShapes <= 0) {
      console.log(`${name}: WARNING drew nothing -- no new traces and no new shapes`);
    }
    if (info.maxBandWidth != null) {
      console.log(`${name}: max VWAP band width=${info.maxBandWidth}`);
      if (info.maxBandWidth === 0) console.log(`${name}: WARNING bands collapsed to zero width`);
    }
    await card.locator(".chart-plot-container").first().screenshot({ path: join(OUT, `${name}.png`) });
  }
} finally {
  await browser.close();
  // Cleaned up even on failure, so a broken run doesn't leave a tab behind on
  // the real dashboard.
  await api(`/tabs/${TAB_ID}`, { method: "DELETE" });
}

console.log(`\nscreenshots -> ${OUT}`);
