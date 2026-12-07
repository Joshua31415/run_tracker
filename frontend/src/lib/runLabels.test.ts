import { describe, expect, test } from "vitest";
import { runLabels } from "./runLabels";

const NOW = new Date(2026, 10, 19);

function run(runId: string, displayName: string, started: string | null = "2026-11-18T05:44:18") {
  return { run_id: runId, display_name: displayName, source: runId.split("/")[0], started };
}

describe("runLabels", () => {
  test("unique names stay as they are", () => {
    const labels = runLabels([run("grid/exp/1_a", "a"), run("grid/exp/2_b", "b")], NOW);
    expect(labels.get("grid/exp/1_a")).toBe("a");
    expect(labels.get("grid/exp/2_b")).toBe("b");
  });

  test("the same name from two sources gets the source", () => {
    const labels = runLabels([run("grid/exp/r", "gait-base-k1"), run("local/exp/r", "gait-base-k1")], NOW);
    expect(labels.get("grid/exp/r")).toBe("gait-base-k1 (grid)");
    expect(labels.get("local/exp/r")).toBe("gait-base-k1 (local)");
  });

  test("the same name and source gets the start time", () => {
    const labels = runLabels(
      [run("grid/exp/1_k8", "gait-k8", "2026-11-18T05:44:18"), run("grid/exp/2_k8", "gait-k8", "2026-11-17T22:38:00")],
      NOW,
    );
    expect(labels.get("grid/exp/1_k8")).toBe("gait-k8 (Nov 18 05:44)");
    expect(labels.get("grid/exp/2_k8")).toBe("gait-k8 (Nov 17 22:38)");
  });

  test("the same name, source and start time falls back to the run's folder name", () => {
    const labels = runLabels([run("grid/exp_a/2026-11-18_05-44-18_k8", "k8"), run("grid/exp_b/2026-11-18_05-44-59_k8", "k8")], NOW);
    expect(labels.get("grid/exp_a/2026-11-18_05-44-18_k8")).toBe("k8 (2026-11-18_05-44-18_k8)");
    expect(labels.get("grid/exp_b/2026-11-18_05-44-59_k8")).toBe("k8 (2026-11-18_05-44-59_k8)");
  });

  test("runs alike in everything but the experiment are named by their run ID", () => {
    const labels = runLabels([run("grid/exp_a/r", "k8"), run("grid/exp_b/r", "k8")], NOW);
    expect(labels.get("grid/exp_a/r")).toBe("grid/exp_a/r");
    expect(labels.get("grid/exp_b/r")).toBe("grid/exp_b/r");
  });

  test("the same name and start time from two sources: each label names its source", () => {
    const labels = runLabels(
      [run("grid/exp/r", "k8"), run("local/exp/r", "k8"), run("grid/exp/s", "k8", "2026-11-17T08:00:00")],
      NOW,
    );
    expect(labels.get("local/exp/r")).toBe("k8 (local)");
    expect(labels.get("grid/exp/r")).toBe("k8 (grid, Nov 18 05:44)");
    expect(labels.get("grid/exp/s")).toBe("k8 (grid, Nov 17 08:00)");
  });
});
