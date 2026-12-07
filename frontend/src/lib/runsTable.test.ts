import { describe, expect, test } from "vitest";
import { alignRight, isNumericColumn, knownSorting } from "./runsTable";

describe("knownSorting", () => {
  const fallback = [{ id: "started", desc: true }];

  test("keeps a sorting whose columns all exist", () => {
    const sorting = [{ id: "scalar:x", desc: false }];
    expect(knownSorting(sorting, ["started", "scalar:x"], fallback)).toBe(sorting);
  });

  test("falls back when a sorted column is gone", () => {
    expect(knownSorting([{ id: "scalar:x", desc: false }], ["started"], fallback)).toBe(fallback);
  });
});

describe("isNumericColumn", () => {
  test("numbers, with missing values between them", () => {
    expect(isNumericColumn([1, undefined, 2.5, null])).toBe(true);
  });

  test("not with a string or a list among the values", () => {
    expect(isNumericColumn([1, "a"])).toBe(false);
    expect(isNumericColumn([[1, 2]])).toBe(false);
  });

  test("not when every value is missing", () => {
    expect(isNumericColumn([undefined, null])).toBe(false);
  });
});

describe("alignRight", () => {
  test("numbers are right-aligned, strings are not", () => {
    expect(alignRight(3, false)).toBe(true);
    expect(alignRight("mode_curriculum", true)).toBe(false);
  });

  test("a missing value follows its column", () => {
    expect(alignRight(undefined, true)).toBe(true);
    expect(alignRight(null, false)).toBe(false);
  });
});
