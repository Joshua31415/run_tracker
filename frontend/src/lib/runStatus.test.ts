import { describe, expect, test } from "vitest";
import type { RunStatus } from "../api/types";
import { sortStatuses, statusHint, statusLabel } from "./runStatus";

describe("run status", () => {
  test("labels in plain words", () => {
    expect(statusLabel("timeout")).toBe("timed out");
    expect(statusLabel("stopped")).toBe("stopped early");
    expect(statusLabel("finished")).toBe("finished");
    expect(statusHint("timeout")).toContain("time limit");
  });

  test("a timeout names the job system only by the runs' own name for it", () => {
    expect(statusHint("timeout", "Slurm")).toBe("Slurm ended the job at its time limit, before the last iteration.");
    expect(statusHint("timeout", "PBS")).toBe("PBS ended the job at its time limit, before the last iteration.");
    expect(statusHint("timeout")).toBe("The scheduler ended the job at its time limit, before the last iteration.");
    expect(statusHint("failed", "Slurm")).toBe("The run's job ended with an error.");
  });

  test("a status from a newer server is shown as it is", () => {
    expect(statusLabel("paused" as RunStatus)).toBe("paused");
    expect(statusHint("paused" as RunStatus)).toBe("");
  });

  test("statuses in a fixed order, once each; unknown ones last", () => {
    const statuses = ["failed", "paused", "running", "failed", "unknown", "finished"] as RunStatus[];
    expect(sortStatuses(statuses)).toEqual(["running", "finished", "failed", "unknown", "paused"]);
  });
});
