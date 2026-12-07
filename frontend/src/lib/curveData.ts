/** Turns scalar series into the column arrays uPlot draws. */

import uPlot from "uplot";
import type { ScalarSeries } from "../api/types";
import type { RunStyle } from "./colors";
import { ema } from "./smoothing";

export type XAxis = "step" | "time";

/** One run's series of one tag, as `CurvePanel` takes it. */
export interface CurveSeries {
  runId: string;
  label: string;
  color: string;
  dash?: number[]; // a dashed line (see `styleFor`)
  steps: number[];
  wallTimes: number[]; // unix seconds; NaN where unknown
  values: (number | null)[];
}

export interface PlotOptions {
  smoothing: number; // 0 to 0.99
  xAxis: XAxis;
  logY: boolean;
}

/** The smoothing and axes a page's curves start with. */
export const DEFAULT_CURVE_CONTROLS: PlotOptions = { smoothing: 0.6, xAxis: "step", logY: false };

export function toCurveSeries(runId: string, label: string, style: RunStyle, s: ScalarSeries): CurveSeries {
  const { color, dash } = style;
  return { runId, label, color, dash, steps: s.steps, wallTimes: s.wall_times.map((t) => t ?? NaN), values: s.values };
}

/** Why a chart has nothing to draw. */
export type EmptyChart = "no data" | "no positive values";

export interface PlotData {
  data: uPlot.AlignedData;
  empty: EmptyChart | null; // null when there is a point to draw
}

/** `data` is `[x, ...y]` for uPlot: per run the raw line when smoothing is on (first, so it is
 * drawn under the other), then the smoothed line.
 * x is the step, or the seconds since the run's first point (points without a wall time are left
 * out). Null values stay null, which uPlot draws as a gap; with a log y axis, values at or below
 * zero become null too. Runs are aligned on one x axis, and an x a run has no point at is
 * `undefined`, which uPlot draws over rather than as a gap.
 * `empty` says why nothing would be drawn: no points at all, or none above zero on a log axis. */
export function plotData(series: CurveSeries[], { smoothing, xAxis, logY }: PlotOptions): PlotData {
  if (series.length === 0) return { data: [[]], empty: "no data" };
  const shown = (v: number | null) => (v === null || (logY && v <= 0) ? null : v);
  let anyValue = false;
  let anyShown = false;
  const tables = series.map((s): uPlot.AlignedData => {
    let x = s.steps;
    let values = s.values;
    if (xAxis === "time") {
      const keep = s.wallTimes.map(Number.isFinite);
      const start = s.wallTimes.find(Number.isFinite) ?? 0;
      x = s.wallTimes.filter((_, i) => keep[i]).map((t) => t - start);
      values = values.filter((_, i) => keep[i]);
    }
    anyValue ||= values.some((v) => v !== null);
    anyShown ||= values.some((v) => shown(v) !== null);
    const lines = smoothing > 0 ? [values, ema(values, smoothing)] : [values];
    return [x, ...lines.map((line) => line.map(shown))];
  });
  const empty = anyShown ? null : anyValue ? "no positive values" : "no data";
  return { data: uPlot.join(tables), empty };
}

/** A y axis tick: up to 3 significant digits, or `1.2e-5` / `2.5e5` for very small or large values. */
export function formatTick(v: number): string {
  const abs = Math.abs(v);
  if (abs !== 0 && (abs < 1e-3 || abs >= 1e5)) return v.toExponential(1).replace(".0e", "e").replace("e+", "e");
  return String(Number(v.toPrecision(3)));
}

const oneDecimal = (n: number) => String(Number(n.toFixed(1)));

/** Seconds as `45 s`, `12.5 min` or `1.5 h`, for the wall-clock x axis. */
export function formatDuration(seconds: number): string {
  if (Math.abs(seconds) < 60) return `${Math.round(seconds)} s`;
  if (Math.abs(seconds) < 3600) return `${oneDecimal(seconds / 60)} min`;
  return `${oneDecimal(seconds / 3600)} h`;
}
