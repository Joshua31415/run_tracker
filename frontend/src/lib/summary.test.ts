import { describe, expect, test } from "vitest";
import { SCALAR_STATS } from "./scalarStats";
import { parseStat, sortRows, summaryColumns, withStat } from "./summary";

describe("summaryColumns", () => {
  test("one column of the runs API per curve, of the chosen value kind", () => {
    expect(summaryColumns(["Train/mean_reward", "Loss/value"], "mean")).toEqual([
      "scalar_mean:Train/mean_reward",
      "scalar_mean:Loss/value",
    ]);
    expect(summaryColumns(["Train/mean_reward"], "last")).toEqual(["scalar:Train/mean_reward"]);
    expect(summaryColumns(["Train/mean_reward"], "max")).toEqual(["scalar_max:Train/mean_reward"]);
    expect(summaryColumns(["Train/mean_reward"], "min")).toEqual(["scalar_min:Train/mean_reward"]);
    expect(summaryColumns([], "max")).toEqual([]);
  });
});

describe("sortRows", () => {
  const rows = [
    { id: "a", columns: { c: 2 } },
    { id: "b", columns: { c: null } },
    { id: "c", columns: { c: 3 } },
    { id: "d", columns: {} },
    { id: "e", columns: { c: -1 } },
  ];
  const ids = (sorted: { id: string }[]) => sorted.map((r) => r.id);

  test("sorts by the column; runs without a value come last in both directions, in their order", () => {
    expect(ids(sortRows(rows, "c", true))).toEqual(["c", "a", "e", "b", "d"]);
    expect(ids(sortRows(rows, "c", false))).toEqual(["e", "a", "c", "b", "d"]);
  });

  test("equal values keep their order; the input is not changed", () => {
    const tied = [
      { id: "x", columns: { c: 1 } },
      { id: "y", columns: { c: 1 } },
    ];
    expect(ids(sortRows(tied, "c", true))).toEqual(["x", "y"]);
    expect(ids(sortRows(tied, "c", false))).toEqual(["x", "y"]);
    sortRows(rows, "c", true);
    expect(ids(rows)).toEqual(["a", "b", "c", "d", "e"]);
  });
});

describe("parseStat and withStat", () => {
  test("the default (mean) is left out of the URL; the other kinds round-trip", () => {
    const params = new URLSearchParams("ids=a&ids=b&tags=Loss%2Fx");
    for (const { kind: stat } of SCALAR_STATS) {
      const next = withStat(params, stat);
      expect(parseStat(next)).toBe(stat);
      expect(next.has("stat")).toBe(stat !== "mean");
      expect(next.getAll("ids")).toEqual(["a", "b"]);
      expect(next.getAll("tags")).toEqual(["Loss/x"]);
    }
    expect(withStat(new URLSearchParams("stat=max"), "mean").toString()).toBe("");
    expect(params.toString()).toBe("ids=a&ids=b&tags=Loss%2Fx"); // the input is not changed
  });

  test("without a stat or with an unknown one: mean", () => {
    expect(parseStat(new URLSearchParams(""))).toBe("mean");
    expect(parseStat(new URLSearchParams("stat=median"))).toBe("mean");
  });
});
