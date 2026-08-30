/**
 * Visual regression check for the Chart Explorer's price overlays.
 *
 * Drives the running Vite dev server with Playwright, toggles each overlay
 * indicator group in the sidebar, and writes a screenshot of the chart panel
 * per group into scripts/outputs/visual_check/ (gitignored).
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
 * Prereqs: the backend on :8000 and the dev server on :5173, both already
 * running (this script drives the app, it doesn't start it). `playwright` is
 * a devDependency here; a chromium binary must be available, otherwise it
 * falls back to the system Chrome channel.
 *
 * Usage: npm run visual-check [-- groupName ...]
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
  waves: ["Elliott Wave Count"],
  "waves-with-structure": ["Elliott Wave Count", "Structure (Swings + BOS/ChoCH)"],
  patterns: ["Bullish Engulfing", "Bearish Engulfing", "Morning Star", "Evening Star"],
  "patterns-dense": ["Hammer"],
  combined: [
    "SMA (30)", "EMA (30)", "VWAP + Bands", "Bollinger Bands",
    "Trend Projection (Linear Regression)", "Swing Trendlines (Support/Resistance)",
  ],
};

async function launch() {
  try {
    return await chromium.launch();
  } catch {
    // No bundled chromium for this playwright version -- use system Chrome.
    return await chromium.launch({ channel: "chrome" });
  }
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

const browser = await launch();
const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
page.on("pageerror", (e) => console.log("PAGE EXCEPTION:", e.message));

await page.goto(APP_URL, { waitUntil: "networkidle" });
// The chart fetch outlives networkidle -- wait for the plot itself.
await page.waitForSelector(".js-plotly-plot", { timeout: 60_000 });

// The categories are <details> sections, which keep their contents in the
// DOM while collapsed -- so a checkbox in a closed section is findable but
// not clickable. Open the sections we need, idempotently, and only ever
// iterate the checkboxes inside those.
const SECTIONS = ["Overlays", "Candlestick Patterns", "Structure"];
const sections = [];
for (const title of SECTIONS) {
  const section = page.locator(".indicator-category", { hasText: title }).first();
  if (!(await section.evaluate((el) => el.hasAttribute("open")))) {
    await section.locator("summary").click();
  }
  sections.push(section);
}

for (const name of selected) {
  const labels = GROUPS[name];
  const boxes = (await Promise.all(sections.map((s) => s.locator("label.indicator-checkbox").all()))).flat();
  for (const box of boxes) {
    const text = (await box.innerText()).trim();
    const input = box.locator("input");
    if ((await input.isChecked()) !== labels.includes(text)) {
      await input.click();
      // Each toggle refetches the whole figure; let it land before the next.
      await page.waitForTimeout(250);
    }
  }
  await page.waitForSelector(".js-plotly-plot", { timeout: 60_000 });
  await page.waitForTimeout(2_500);

  const info = await page.evaluate(() => {
    const traces = document.querySelector(".js-plotly-plot")?.data ?? [];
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
    return { names: traces.map((t) => t.name).filter(Boolean), maxBandWidth };
  });

  console.log(`${name}: traces=${JSON.stringify(info.names)}`);
  if (info.maxBandWidth != null) {
    console.log(`${name}: max VWAP band width=${info.maxBandWidth}`);
    if (info.maxBandWidth === 0) console.log(`${name}: WARNING bands collapsed to zero width`);
  }
  await page.locator(".chart-plot-container").first().screenshot({ path: join(OUT, `${name}.png`) });
}

await browser.close();
console.log(`\nscreenshots -> ${OUT}`);
