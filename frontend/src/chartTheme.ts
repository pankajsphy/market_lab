import { token, type ResolvedTheme } from "./useTheme";

// Plotly bakes colours into the figure instead of reading CSS, and the
// backend's figures set no template at all -- so every chart rendered white
// on a dark page. This merges the current theme's tokens into a layout on the
// client, which keeps the backend unaware that themes exist.
//
// Only *chrome* is themed: backgrounds, gridlines, axis text, legend, hover.
// Trace colours are left alone -- they encode meaning (up/down candles,
// indicator identity) that a theme must not reassign.

type Layout = Record<string, unknown>;

const AXIS_KEY = /^[xy]axis\d*$/;

export function themedLayout(layout: Layout, _theme: ResolvedTheme): Layout {
  // `_theme` is unused in the body but is the memo's real dependency: the
  // token values below change when it does.
  const bg = token("--chart-bg") || "#ffffff";
  const grid = token("--chart-grid") || "#eeeeee";
  const ink = token("--chart-ink") || "#333333";
  const line = token("--line") || "#dddddd";

  const out: Layout = {
    ...layout,
    paper_bgcolor: bg,
    plot_bgcolor: bg,
    font: { ...(layout.font as Layout | undefined), color: ink },
    legend: { ...(layout.legend as Layout | undefined), font: { color: ink } },
    hoverlabel: {
      ...(layout.hoverlabel as Layout | undefined),
      bgcolor: bg,
      bordercolor: line,
      font: { color: ink },
    },
  };

  // Every axis, including the numbered ones the subcharts use (yaxis2,
  // yaxis3, ...). Keys the figure did not define are left undefined rather
  // than created, so a single-axis chart doesn't sprout phantom axes.
  for (const key of Object.keys(layout)) {
    if (!AXIS_KEY.test(key)) continue;
    const axis = (layout[key] as Layout | undefined) ?? {};
    out[key] = {
      ...axis,
      gridcolor: grid,
      linecolor: line,
      zerolinecolor: grid,
      tickfont: { ...(axis.tickfont as Layout | undefined), color: ink },
      title: typeof axis.title === "object" && axis.title !== null
        ? { ...(axis.title as Layout), font: { ...((axis.title as Layout).font as Layout | undefined), color: ink } }
        : axis.title,
    };
  }
  return out;
}
