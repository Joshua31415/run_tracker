// @vitest-environment happy-dom
import { describe, expect, test } from "vitest";
import type uPlot from "uplot";
import { chartTooltipPlugin, type TooltipRun } from "./chartTooltipPlugin";

/** As much of a uPlot chart as the plugin uses. */
function fakeChart(data: (number | null | undefined)[][]) {
  const root = document.createElement("div");
  const over = document.createElement("div");
  root.appendChild(over);
  const series = data.map(() => ({ show: true }));
  return { root, over, width: 400, height: 240, data, series, cursor: { idx: null, idxs: [], left: -10, top: -10 } } as unknown as uPlot & {
    cursor: { idx: number | null; idxs: (number | null)[]; left: number; top: number };
  };
}

function hover(u: ReturnType<typeof fakeChart>, plugin: uPlot.Plugin, idx: number | null) {
  u.cursor.idx = idx;
  u.cursor.idxs = u.data.map(() => idx);
  u.cursor.left = idx === null ? -10 : 100;
  u.cursor.top = idx === null ? -10 : 50;
  (plugin.hooks.setCursor as (u: uPlot) => void)(u);
}

const tip = (u: uPlot) => u.over.querySelector<HTMLElement>(".chart-tooltip")!;
const lines = (u: uPlot) => [...tip(u).querySelectorAll(".chart-tooltip-line")].map((l) => l.textContent);

const runs: TooltipRun[] = [
  { seriesIdx: 1, label: "run a", color: "#2f7fd8", dashed: false },
  { seriesIdx: 2, label: "run b", color: "#e8710a", dashed: true },
];

describe("chartTooltipPlugin", () => {
  test("shows x, then one line per run sorted by value; hides when the cursor leaves", () => {
    const u = fakeChart([
      [0, 10],
      [1, 2],
      [5, 0.5],
    ]);
    const plugin = chartTooltipPlugin(runs, "step");
    (plugin.hooks.init as (u: uPlot) => void)(u);
    expect(tip(u).hidden).toBe(true);

    hover(u, plugin, 1);
    expect(tip(u).hidden).toBe(false);
    expect(tip(u).querySelector(".chart-tooltip-x")?.textContent).toBe("Iteration 10");
    expect(lines(u)).toEqual(["run a2", "run b0.5"]);

    hover(u, plugin, null);
    expect(tip(u).hidden).toBe(true);
  });

  test("with one run: x and the value only", () => {
    const u = fakeChart([
      [0, 90],
      [1, 2],
    ]);
    const plugin = chartTooltipPlugin([runs[0]], "time");
    (plugin.hooks.init as (u: uPlot) => void)(u);
    hover(u, plugin, 1);
    expect(tip(u).querySelector(".chart-tooltip-x")?.textContent).toBe("Time 1.5 min");
    expect(lines(u)).toEqual(["2"]);
    expect(tip(u).textContent).not.toContain("run a");
  });

  test("a hidden run (a series uPlot does not show) has no line", () => {
    const u = fakeChart([
      [0, 10],
      [1, 2],
      [5, 0.5],
    ]);
    u.series[1].show = false;
    const plugin = chartTooltipPlugin(runs, "step");
    (plugin.hooks.init as (u: uPlot) => void)(u);
    hover(u, plugin, 1);
    expect(lines(u)).toEqual(["run b0.5"]);
  });

  test("hidden where no run has a value", () => {
    const u = fakeChart([[0], [null], [null]]);
    const plugin = chartTooltipPlugin(runs, "step");
    (plugin.hooks.init as (u: uPlot) => void)(u);
    hover(u, plugin, 0);
    expect(tip(u).hidden).toBe(true);
  });

  test("with more runs than fit in the chart's height, the highest values and a line '+N more'", () => {
    const many: TooltipRun[] = Array.from({ length: 16 }, (_, i) => ({ seriesIdx: i + 1, label: `run ${i}`, color: "#2f7fd8", dashed: false }));
    const u = fakeChart([[0, 10], ...many.map((_, i) => [0, i])]);
    const plugin = chartTooltipPlugin(many, "step");
    (plugin.hooks.init as (u: uPlot) => void)(u);
    hover(u, plugin, 1);
    expect(lines(u)).toHaveLength(14);
    expect(lines(u)[0]).toBe("run 1515");
    expect(tip(u).querySelector(".chart-tooltip-more")?.textContent).toBe("+2 more");
  });
});
