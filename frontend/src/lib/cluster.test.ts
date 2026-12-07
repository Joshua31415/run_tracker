import { describe, expect, test } from "vitest";
import { runRow } from "../test/fixtures";
import { gpuLabel, runIdForJob } from "./cluster";

describe("gpuLabel", () => {
  test("drops the vendor and brand prefixes of the model", () => {
    expect(gpuLabel("1× nvidia_geforce_rtx_4090")).toBe("1× rtx_4090");
    expect(gpuLabel("nvidia_a100_80gb_pcie")).toBe("a100_80gb_pcie");
    expect(gpuLabel("2× quadro_rtx_6000")).toBe("2× quadro_rtx_6000");
  });
});

describe("runIdForJob", () => {
  test("the run whose Slurm job is the job; null when none", () => {
    const runs = [{ ...runRow("grid/a/r1", "r1"), job_id: "100" }, { ...runRow("grid/a/r2", "r2"), job_id: null }];
    expect(runIdForJob("100", runs)).toBe("grid/a/r1");
    expect(runIdForJob("101", runs)).toBeNull();
  });
});
