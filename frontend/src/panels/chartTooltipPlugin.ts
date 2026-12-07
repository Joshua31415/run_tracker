import type uPlot from "uplot";
import { capTooltipLines, tooltipLineLimit, tooltipLines, tooltipPosition } from "../lib/chartTooltip";
import { dotStyle } from "../lib/colors";
import { formatDuration, type XAxis } from "../lib/curveData";
import { formatValue } from "../lib/format";

/** A run in a chart: the uPlot series of its (smoothed) line, and how it is named and drawn. */
export interface TooltipRun {
  seriesIdx: number;
  label: string;
  color: string;
  dashed: boolean;
}

const xText = (xAxis: XAxis, v: number) => (xAxis === "time" ? `Time ${formatDuration(v)}` : `Iteration ${v}`);

function span(className: string, text = ""): HTMLSpanElement {
  const el = document.createElement("span");
  el.className = className;
  el.textContent = text;
  return el;
}

/** The tooltip at the cursor: the x value, then one line per run (dot, label, value), highest
 * value first; with one run, only its value. A hidden run (its line not shown) has no line. Lines
 * that do not fit in the chart's height are counted in a last line "+N more". It stays inside the
 * chart and hides when the cursor leaves or no run has a value there. It also shows at the cursor
 * another chart of the group put here (see `lib/chartSync.ts`). Styled in CurvePanel.css. */
export function chartTooltipPlugin(runs: TooltipRun[], xAxis: XAxis): uPlot.Plugin {
  const tip = document.createElement("div");
  tip.className = "chart-tooltip";
  tip.hidden = true;

  const show = (u: uPlot) => {
    const { idx, idxs, left, top } = u.cursor;
    if (idx === null || idx === undefined || left === undefined || top === undefined || left < 0) return false;
    const valueAt = (seriesIdx: number) => {
      const i = idxs?.[seriesIdx];
      return i === null || i === undefined ? null : u.data[seriesIdx][i];
    };
    const shown = runs.filter((r) => u.series[r.seriesIdx].show !== false); // not the hidden runs
    const all = tooltipLines(shown.map((r) => ({ ...r, value: valueAt(r.seriesIdx) })));
    if (all.length === 0) return false;
    const { lines, more } = capTooltipLines(all, tooltipLineLimit(u.height));

    const rows = lines.map((line) => {
      const row = span("chart-tooltip-line");
      if (runs.length > 1) {
        const dot = span("chart-tooltip-dot");
        Object.assign(dot.style, dotStyle({ color: line.color, hollow: line.dashed }));
        row.append(dot, span("chart-tooltip-label", line.label));
      }
      row.append(span("chart-tooltip-value", formatValue(line.value)));
      return row;
    });
    const grid = document.createElement("div");
    grid.className = "chart-tooltip-lines";
    grid.append(...rows);
    if (more > 0) grid.append(span("chart-tooltip-more", `+${more} more`));
    tip.replaceChildren(span("chart-tooltip-x", xText(xAxis, u.data[0][idx])), grid);
    tip.hidden = false;
    // In the coordinates of `u.over` (the plot area), bounded by the whole chart.
    const { offsetLeft, offsetTop } = u.over;
    const bounds = { left: -offsetLeft, top: -offsetTop, right: u.width - offsetLeft, bottom: u.height - offsetTop };
    const at = tooltipPosition({ left, top }, { width: tip.offsetWidth, height: tip.offsetHeight }, bounds);
    tip.style.transform = `translate(${at.left}px, ${at.top}px)`;
    return true;
  };

  return {
    hooks: {
      init: (u: uPlot) => void u.over.appendChild(tip),
      setCursor: (u: uPlot) => {
        if (!show(u)) tip.hidden = true;
      },
    },
  };
}
