import { describe, expect, test } from "vitest";
import { ema, groupTags, splitTimeTags } from "./smoothing";

describe("ema", () => {
  test("debiased: a constant stays constant", () => {
    expect(ema([1, 1, 1], 0.6)).toEqual([1, 1, 1]);
  });

  test("weight 0 is no smoothing", () => {
    expect(ema([0, 10], 0)).toEqual([0, 10]);
  });

  test("null stays null and is skipped", () => {
    const s = ema([0, 10, null, 10], 0.5);
    expect(s[2]).toBeNull();
    expect(s[1]!).toBeCloseTo(6.667, 2);
    // the null does not count as a point: the last value continues from 6.667
    expect(s[3]!).toBeCloseTo((0.5 * 5 + 0.5 * 10) / (1 - 0.5 ** 3), 6);
  });

  test("leading nulls and an all-null series", () => {
    expect(ema([null, 4], 0.9)).toEqual([null, 4]);
    expect(ema([null, null], 0.5)).toEqual([null, null]);
    expect(ema([], 0.5)).toEqual([]);
  });
});

describe("groupTags", () => {
  test("by text before the first slash; tags without one go to other, which is last", () => {
    expect(groupTags(["Train/mean_reward", "Loss/value", "Train/x", "lr"])).toEqual([
      { prefix: "Loss", tags: ["Loss/value"] },
      { prefix: "Train", tags: ["Train/mean_reward", "Train/x"] },
      { prefix: "other", tags: ["lr"] },
    ]);
  });

  test("only the first slash counts", () => {
    expect(groupTags(["Train/a/b"])).toEqual([{ prefix: "Train", tags: ["Train/a/b"] }]);
  });
});

describe("splitTimeTags", () => {
  test("drops the wall-time series", () => {
    expect(splitTimeTags(["Train/mean_reward", "Train/mean_reward/time"])).toEqual(["Train/mean_reward"]);
  });
});
