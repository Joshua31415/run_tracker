import { describe, expect, test } from "vitest";
import type { RenderProgress, RenderStatus } from "../api/types";
import { renderBar, renderSummary } from "./renderProgress";

const progress = (change: Partial<RenderProgress> = {}): RenderProgress => ({
  started_at: 1_795_000_000,
  total: 15,
  done: 7,
  failed: 0,
  visualizations_total: 120,
  visualizations_done: 37,
  current: ["grid/exp/2026-11-18_22-47-56_gait-k16-l0.001"],
  finished_at: null,
  ...change,
});
const status = (change: Partial<RenderStatus> = {}): RenderStatus => ({ enabled: true, running: true, progress: progress(), ...change });

describe("renderBar", () => {
  test("nothing while no render runs", () => {
    expect(renderBar(undefined)).toBeNull();
    expect(renderBar(status({ running: false }))).toBeNull();
  });

  test("the share of checkpoints done, and the run being rendered", () => {
    const bar = renderBar(status());
    expect(bar?.fraction).toBeCloseTo(7 / 15);
    expect(bar?.label).toBe("Rendering 8 of 15 checkpoints");
    expect(bar?.detail).toContain("7 of 15 checkpoints done, 37 of 120 visualizations.");
    expect(bar?.activity).toBe("Rendering now");
    expect(bar?.runs).toEqual(["2026-11-18_22-47-56_gait-k16-l0.001"]);
  });

  test("once the renders are done, the share of checkpoints evaluated, and the run being evaluated", () => {
    const evaluating = progress({ done: 15, failed: 1, visualizations_done: 110, current: [], evaluations_total: 20, evaluations_done: 3, evaluations_failed: 1, evaluating: ["grid/exp/run-b"] });
    const bar = renderBar(status({ progress: evaluating }));
    expect(bar?.fraction).toBeCloseTo(3 / 20);
    expect(bar?.label).toBe("Evaluating 4 of 20 checkpoints");
    expect(bar?.detail).toContain("14 of 15 checkpoints rendered, 1 failed, 110 visualizations. 2 of 20 checkpoints evaluated, 1 failed so far.");
    expect(bar?.activity).toBe("Evaluating now");
    expect(bar?.runs).toEqual(["run-b"]);
  });

  test("evaluations without a render before them name no render", () => {
    const alone = progress({ total: 0, done: 0, visualizations_total: 0, visualizations_done: 0, current: [], evaluations_total: 4, evaluations_done: 4 });
    const bar = renderBar(status({ progress: alone }));
    expect(bar?.label).toBe("Evaluating 4 of 4 checkpoints");
    expect(bar?.detail).toMatch(/^4 of 4 checkpoints evaluated so far\./);
  });

  test("failures are named", () => {
    expect(renderBar(status({ progress: progress({ failed: 2 }) }))?.detail).toContain("2 failed.");
  });

  test("an empty bar while the render has not written its progress yet", () => {
    expect(renderBar(status({ progress: null }))).toMatchObject({ fraction: 0, label: "Rendering…" });
    // the file still holds the previous, finished render
    expect(renderBar(status({ progress: progress({ finished_at: 1 }) }))).toMatchObject({ fraction: 0 });
  });

  test("the last checkpoint is not counted past the total", () => {
    expect(renderBar(status({ progress: progress({ done: 15, current: [] }) }))?.label).toBe("Rendering 15 of 15 checkpoints");
  });
});

describe("renderSummary", () => {
  test("running", () => {
    expect(renderSummary(status())).toMatch(/^Render: running\. 7 of 15 checkpoints done/);
    expect(renderSummary(status())).toContain("Rendering now: 2026-11-18_22-47-56_gait-k16-l0.001.");
  });

  test("the evaluations of the last render", () => {
    const done = progress({ done: 15, visualizations_done: 120, current: [], finished_at: 1_795_000_600, evaluations_total: 20, evaluations_done: 20, evaluations_failed: 2 });
    expect(renderSummary(status({ running: false, progress: done }))).toContain("15 of 15 checkpoints rendered, 120 visualizations; 18 of 20 checkpoints evaluated, 2 failed.");
    const only = progress({ total: 0, done: 0, visualizations_done: 0, current: [], finished_at: 5, evaluations_total: 3, evaluations_done: 3 });
    expect(renderSummary(status({ running: false, progress: only }))).toMatch(/: 3 of 3 checkpoints evaluated\.$/);
    const stopped = progress({ done: 15, current: [], evaluations_total: 20, evaluations_done: 6 });
    expect(renderSummary(status({ running: false, progress: stopped }))).toContain("was stopped after evaluating 6 of 20 checkpoints");
  });

  test("the last render when none runs", () => {
    const done = progress({ done: 15, failed: 1, visualizations_done: 110, current: [], finished_at: 1_795_000_600 });
    const text = renderSummary(status({ running: false, progress: done }));
    expect(text).toContain("14 of 15 checkpoints rendered, 1 failed, 110 visualizations.");
    expect(renderSummary(status({ running: false, progress: progress({ total: 0, done: 0, finished_at: 5 }) }))).toContain("nothing to render");
    expect(renderSummary(status({ running: false, progress: progress() }))).toContain("was stopped after 7 of 15 checkpoints");
    expect(renderSummary(status({ running: false, progress: null }))).toContain("none has run yet");
  });

  test("switched off, or not known", () => {
    expect(renderSummary(status({ enabled: false, running: false, progress: null }))).toContain("switched off");
    expect(renderSummary(undefined)).toBe("");
  });
});
