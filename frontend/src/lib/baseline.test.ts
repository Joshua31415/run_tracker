import { describe, expect, test } from "vitest";
import type { ExperimentBaseline } from "../api/types";
import { baselineChoices, diffKeys, experimentBaselineOf, onlyDiffHint, onlyDiffLabel, type BaselineCandidate } from "./baseline";

const run = (run_id: string, display_name: string, started: string | null): BaselineCandidate => {
  const [source, experiment] = run_id.split("/");
  return { run_id, source, experiment, display_name, started };
};

const RUNS = [
  run("grid/gait/2026-11-18_05-44-18_k8-nowarmup", "k8-nowarmup", "2026-11-18T05:44:18"),
  run("grid/gait/2026-11-17_10-00-00_base-k1", "base-k1", "2026-11-17T10:00:00"),
  run("grid/other/2026-11-19_08-00-00_x", "x", "2026-11-19T08:00:00"),
  run("local/gait/2026-11-18_00-00-00_y", "y", "2026-11-18T00:00:00"),
  run("grid/gait/2026-11-18_09-00-00_k8-l0.004", "k8-l0.004", "2026-11-18T09:00:00"),
  run("grid/gait/nodate", "nodate", null),
];
const THIS = RUNS[0];

describe("baselineChoices", () => {
  test("runs of the same source and experiment first, each part newest first, without the run itself", () => {
    const { sameExperiment, others } = baselineChoices(RUNS, THIS, "");
    expect(sameExperiment.map((r) => r.display_name)).toEqual(["k8-l0.004", "base-k1", "nodate"]);
    expect(others.map((r) => r.display_name)).toEqual(["x", "y"]);
  });

  test("the search matches names and IDs, ignoring case", () => {
    const { sameExperiment, others } = baselineChoices(RUNS, THIS, "BASE");
    expect(sameExperiment.map((r) => r.display_name)).toEqual(["base-k1"]);
    expect(others).toEqual([]);
    expect(baselineChoices(RUNS, THIS, "local/").others.map((r) => r.display_name)).toEqual(["y"]);
  });
});

describe("experimentBaselineOf", () => {
  const baselines: ExperimentBaseline[] = [
    { source: "grid", experiment: "gait", run_id: "grid/gait/b" },
    { source: "local", experiment: "other", run_id: "local/other/c" },
  ];

  test("the baseline of the run's source and experiment", () => {
    expect(experimentBaselineOf(baselines, { source: "grid", experiment: "gait" })).toBe("grid/gait/b");
  });

  test("null when that experiment has none, also for the same experiment name in another source", () => {
    expect(experimentBaselineOf(baselines, { source: "local", experiment: "gait" })).toBeNull();
  });
});

describe("diffKeys, onlyDiffLabel and onlyDiffHint (the Config tab's \"only differences\" toggle)", () => {
  const rows = [{ key: "a.b", baseline: 1, value: 2 }];
  const diff = { baseline: "e/x/base", reference: "run" as const, reference_runs: 1, folds: [], sections: [], rows };

  test("with a baseline run: its differing keys, labelled as differences from the baseline", () => {
    const keys = diffKeys({ data: diff, isError: false });
    expect(keys).toEqual({ status: "ready", reference: "run", keys: ["a.b"] });
    expect(onlyDiffLabel(keys)).toBe("Only differences from baseline");
    expect(onlyDiffHint(keys)).toBeUndefined();
  });

  test("with the experiment's most common values: their differing keys, labelled so", () => {
    const keys = diffKeys({ data: { baseline: null, reference: "common", reference_runs: 16, folds: [], sections: [], rows }, isError: false });
    expect(keys).toEqual({ status: "ready", reference: "common", keys: ["a.b"] });
    expect(onlyDiffLabel(keys)).toBe("Only differences from the most common values");
    expect(onlyDiffHint(keys)).toBeUndefined();
  });

  test("no reference (alone in its experiment): off, with a hint", () => {
    const keys = diffKeys({ data: { baseline: null, reference: null, reference_runs: 0, folds: [], sections: [], rows: [] }, isError: false });
    expect(keys).toEqual({ status: "no-reference" });
    expect(onlyDiffLabel(keys)).toBe("Only differences from baseline");
    expect(onlyDiffHint(keys)).toBe("This run has no baseline to compare with");
  });

  test("loading and failed each say why the toggle is off", () => {
    const hints = [diffKeys({ data: undefined, isError: false }), diffKeys({ data: undefined, isError: true })].map(onlyDiffHint);
    expect(hints).toEqual(["Loading the differences…", "The differences could not be loaded"]);
  });

  test("a failed refetch keeps the loaded diff", () => {
    expect(diffKeys({ data: diff, isError: true }).status).toBe("ready");
  });
});
