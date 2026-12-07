import { describe, expect, test } from "vitest";
import { formatDuration, formatTick, plotData, toCurveSeries, type CurveSeries } from "./curveData";

const run = (over: Partial<CurveSeries> = {}): CurveSeries => ({
  runId: "r",
  label: "r",
  color: "#000000",
  steps: [0, 1, 2],
  wallTimes: [1000, 1010, 1030],
  values: [1, null, 3],
  ...over,
});

describe("plotData", () => {
  test("x is the step; without smoothing only the values, nulls kept as gaps", () => {
    expect(plotData([run()], { smoothing: 0, xAxis: "step", logY: false }).data).toEqual([
      [0, 1, 2],
      [1, null, 3],
    ]);
  });

  test("with smoothing: the raw line (drawn first, so it is underneath), then the smoothed line", () => {
    const [x, raw, smoothed] = plotData([run({ values: [0, 10, null] })], { smoothing: 0.5, xAxis: "step", logY: false }).data;
    expect(x).toEqual([0, 1, 2]);
    expect(smoothed[1]).toBeCloseTo(6.667, 2);
    expect(smoothed[2]).toBeNull();
    expect(raw).toEqual([0, 10, null]);
  });

  test("time axis: seconds since the first point", () => {
    expect(plotData([run()], { smoothing: 0, xAxis: "time", logY: false }).data[0]).toEqual([0, 10, 30]);
  });

  test("time axis: points without a wall time are left out", () => {
    const { data } = plotData([run({ wallTimes: [NaN, 1010, 1030] })], { smoothing: 0, xAxis: "time", logY: false });
    expect(data).toEqual([
      [0, 20],
      [null, 3],
    ]);
  });

  test("log y: values at or below zero become gaps", () => {
    const { data } = plotData([run({ values: [0, -1, 2] })], { smoothing: 0, xAxis: "step", logY: true });
    expect(data[1]).toEqual([null, null, 2]);
  });

  test("several runs share one x axis; a step a run lacks is undefined, not a gap", () => {
    const a = run({ steps: [0, 2], values: [1, 2], wallTimes: [0, 1] });
    const b = run({ steps: [1, 2], values: [5, null], wallTimes: [0, 1] });
    expect(plotData([a, b], { smoothing: 0, xAxis: "step", logY: false }).data).toEqual([
      [0, 1, 2],
      [1, undefined, 2],
      [undefined, 5, null],
    ]);
  });

  test("no runs give an empty x axis", () => {
    expect(plotData([], { smoothing: 0, xAxis: "step", logY: false })).toEqual({ data: [[]], empty: "no data" });
  });

  test("a chart with points is not empty", () => {
    expect(plotData([run()], { smoothing: 0, xAxis: "step", logY: true }).empty).toBeNull();
  });

  test("runs without points, or without wall times on the time axis, have no data", () => {
    expect(plotData([run({ steps: [], wallTimes: [], values: [] })], { smoothing: 0, xAxis: "step", logY: false }).empty).toBe("no data");
    const noTimes = run({ wallTimes: [NaN, NaN, NaN] });
    expect(plotData([noTimes], { smoothing: 0, xAxis: "time", logY: false }).empty).toBe("no data");
  });

  test("log y without a value above zero says so", () => {
    const negative = run({ values: [0, -1, null] });
    expect(plotData([negative], { smoothing: 0.5, xAxis: "step", logY: true }).empty).toBe("no positive values");
    expect(plotData([negative], { smoothing: 0.5, xAxis: "step", logY: false }).empty).toBeNull();
  });
});

describe("toCurveSeries", () => {
  test("missing wall times become NaN", () => {
    const s = toCurveSeries("id", "name", { color: "#000000", hollow: false }, { steps: [0], wall_times: [null], values: [1] });
    expect(s.wallTimes).toEqual([NaN]);
    expect(s).toMatchObject({ runId: "id", label: "name", steps: [0], values: [1] });
  });

  test("takes the run's color and dash", () => {
    const s = toCurveSeries("id", "name", { color: "#123456", dash: [6, 3], hollow: true }, { steps: [], wall_times: [], values: [] });
    expect(s).toMatchObject({ color: "#123456", dash: [6, 3] });
  });
});

describe("formatTick", () => {
  test("plain numbers with up to 3 significant digits", () => {
    expect(formatTick(0)).toBe("0");
    expect(formatTick(0.25)).toBe("0.25");
    expect(formatTick(1234.5)).toBe("1230");
    expect(formatTick(-20)).toBe("-20");
  });

  test("very small or large numbers in short exponent form", () => {
    expect(formatTick(0.000012)).toBe("1.2e-5");
    expect(formatTick(100000)).toBe("1e5");
    expect(formatTick(250000)).toBe("2.5e5");
  });
});

describe("formatDuration", () => {
  test("seconds, minutes or hours", () => {
    expect(formatDuration(0)).toBe("0 s");
    expect(formatDuration(45)).toBe("45 s");
    expect(formatDuration(90)).toBe("1.5 min");
    expect(formatDuration(3600)).toBe("1 h");
    expect(formatDuration(5400)).toBe("1.5 h");
  });
});
