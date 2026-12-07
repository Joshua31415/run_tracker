import { describe, expect, test } from "vitest";
import { columnLabel, formatClock, formatDiffValue, formatDiffValues, formatStarted, formatUnixTime, formatValue, plural, runUrl } from "./format";

describe("formatValue", () => {
  test("numbers have 4 significant digits", () => {
    expect(formatValue(0.004)).toBe("0.004");
    expect(formatValue(1234.5678)).toBe("1235");
  });

  test("integers are shown in full", () => {
    expect(formatValue(10000)).toBe("10000");
    expect(formatValue(123456)).toBe("123456");
  });

  test("null and undefined are a dash", () => {
    expect(formatValue(null)).toBe("–");
    expect(formatValue(undefined)).toBe("–");
  });

  test("arrays and objects are compact JSON", () => {
    expect(formatValue([0, 0, -9.81])).toBe("[0,0,-9.81]");
    expect(formatValue({ a: 1 })).toBe('{"a":1}');
  });

  test("strings and booleans are shown as they are", () => {
    expect(formatValue("mode_curriculum")).toBe("mode_curriculum");
    expect(formatValue(true)).toBe("true");
  });
});

describe("formatStarted", () => {
  const now = new Date(2026, 10, 19, 12, 0);

  test("month, day and time without seconds", () => {
    expect(formatStarted("2026-11-18T05:44:18", now)).toBe("Nov 18 05:44");
  });

  test("a date in the current year has no year; another year has it", () => {
    expect(formatStarted("2026-11-18T22:38:00", now)).toBe("Nov 18 22:38");
    expect(formatStarted("2025-11-18T22:38:00", now)).toBe("Nov 18 2025 22:38");
  });

  test("null is a dash", () => {
    expect(formatStarted(null)).toBe("–");
  });
});

describe("formatUnixTime", () => {
  test("a time in another year has the year", () => {
    const now = new Date(2026, 10, 19);
    const lastYear = new Date(2025, 0, 2, 7, 5).getTime() / 1000;
    const thisYear = new Date(2026, 0, 2, 7, 5).getTime() / 1000;
    expect(formatUnixTime(lastYear, now)).toBe("Jan 2 2025 07:05");
    expect(formatUnixTime(thisYear, now)).toBe("Jan 2 07:05");
  });
});

describe("runUrl", () => {
  test("the run ID is one encoded query parameter", () => {
    expect(runUrl("grid/exp/2026-11-18_05-44-18_a b")).toBe("/run?id=grid%2Fexp%2F2026-11-18_05-44-18_a%20b");
  });
});

describe("columnLabel", () => {
  test("strips the column kind", () => {
    expect(columnLabel("config:agent.algorithm.warmup_iterations")).toBe("agent.algorithm.warmup_iterations");
    expect(columnLabel("scalar:Train/mean_reward")).toBe("Train/mean_reward");
  });

  test("the scalar statistics name the statistic", () => {
    expect(columnLabel("scalar_max:Train/mean_reward")).toBe("max Train/mean_reward");
    expect(columnLabel("scalar_min:Train/mean_reward")).toBe("min Train/mean_reward");
    expect(columnLabel("scalar_mean:Train/mean_reward")).toBe("mean100 Train/mean_reward");
  });

  test("Claude's line about the run is the Description", () => {
    expect(columnLabel("description")).toBe("Description");
  });
});

describe("formatDiffValue", () => {
  test("a missing key is (not set); other values as formatValue", () => {
    expect(formatDiffValue("__missing__")).toBe("(not set)");
    expect(formatDiffValue(0)).toBe("0");
    expect(formatDiffValue(0.004)).toBe("0.004");
    expect(formatDiffValue(null)).toBe("–");
  });
});

describe("formatDiffValues", () => {
  test("numbers get enough digits to tell them apart", () => {
    expect(formatDiffValues([0.99975, 0.99979])).toEqual(["0.99975", "0.99979"]);
    expect(formatDiffValues([0.001, 0.003])).toEqual(["0.001", "0.003"]);
    expect(formatDiffValues([1.23456789, 1.2345678, 1.2])).toEqual(["1.2345679", "1.2345678", "1.2"]);
  });

  test("integers are shown whole", () => {
    expect(formatDiffValues([8, 16])).toEqual(["8", "16"]);
    expect(formatDiffValues([8, 7.99996])).toEqual(["8", "7.99996"]);
  });

  test("at most 12 significant digits; values equal after that stay equal", () => {
    expect(formatDiffValues([0.1 + 0.2, 0.3])).toEqual(["0.3", "0.3"]);
    expect(formatDiffValues([1.0000000000001, 1.0000000000002, 2.5])).toEqual(["1", "1", "2.5"]);
  });

  test("other values as formatDiffValue", () => {
    expect(formatDiffValues(["__missing__", null, [1, 2], "adam", 0.123456])).toEqual(["(not set)", "–", "[1,2]", "adam", "0.1235"]);
  });
});

describe("plural", () => {
  test("the count and the word, with an s unless the count is 1", () => {
    expect(plural(1, "run")).toBe("1 run");
    expect(plural(0, "run")).toBe("0 runs");
    expect(plural(3, "deleted run")).toBe("3 deleted runs");
  });
});

describe("formatClock", () => {
  test("m:ss.cc", () => {
    expect(formatClock(0)).toBe("0:00.00");
    expect(formatClock(1.52)).toBe("0:01.52");
    expect(formatClock(0.839)).toBe("0:00.83"); // cut, not rounded: never ahead of the frame shown
    expect(formatClock(75.5)).toBe("1:15.50");
  });

  test("a time not known yet", () => {
    expect(formatClock(NaN)).toBe("–:––");
    expect(formatClock(Infinity)).toBe("–:––");
  });
});
