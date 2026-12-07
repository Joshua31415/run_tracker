import { describe, expect, test } from "vitest";
import { SCALAR_STATS, scalarColumn } from "./scalarStats";

describe("SCALAR_STATS", () => {
  test("the statistics, in order, with their column prefixes and labels", () => {
    expect(SCALAR_STATS.map(({ kind, prefix, short, label }) => [kind, prefix, short, label])).toEqual([
      ["last", "scalar:", "", "Latest"],
      ["max", "scalar_max:", "max", "Max"],
      ["min", "scalar_min:", "min", "Min"],
      ["mean", "scalar_mean:", "mean100", "Mean of last 100"],
    ]);
  });

  test("a statistic's column of a tag", () => {
    expect(scalarColumn("last", "Train/mean_reward")).toBe("scalar:Train/mean_reward");
    expect(scalarColumn("mean", "Train/mean_reward")).toBe("scalar_mean:Train/mean_reward");
  });
});
