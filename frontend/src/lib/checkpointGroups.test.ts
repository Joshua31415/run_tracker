import { describe, expect, test } from "vitest";
import { checkpointGroup } from "../test/fixtures";
import {
  defaultGroup,
  groupForIteration,
  groupLabel,
  parseIterationParam,
  setRunIteration,
  sharedIterations,
} from "./checkpointGroups";

const LATEST = checkpointGroup(9999, ["mode_00.mp4"], { latest: true });
const EARLIER = checkpointGroup(7500, ["mode_00.mp4"]);
const OWN = checkpointGroup(null, ["mine.mp4"]);
const GROUPS = [LATEST, EARLIER, OWN];

describe("groupLabel", () => {
  test("the iteration, marked when it is the latest; the own files are other visualizations", () => {
    expect(GROUPS.map((g) => groupLabel(g, "iteration"))).toEqual(["Iteration 9999 (latest)", "Iteration 7500", "Other visualizations"]);
    expect(GROUPS.map((g) => groupLabel(g, "epoch"))).toEqual(["Epoch 9999 (latest)", "Epoch 7500", "Other visualizations"]);
  });
});

describe("defaultGroup", () => {
  test("the latest group, else the first", () => {
    expect(defaultGroup([EARLIER, LATEST, OWN])).toBe(LATEST);
    expect(defaultGroup([EARLIER, OWN])).toBe(EARLIER);
    expect(defaultGroup([OWN])).toBe(OWN);
    expect(defaultGroup([])).toBeUndefined();
  });
});

describe("groupForIteration", () => {
  test("the group of the iteration; null is the own files", () => {
    expect(groupForIteration(GROUPS, 7500)).toBe(EARLIER);
    expect(groupForIteration(GROUPS, null)).toBe(OWN);
  });

  test("the default group when the run has no such iteration or none is given", () => {
    expect(groupForIteration(GROUPS, 5000)).toBe(LATEST);
    expect(groupForIteration([LATEST, EARLIER], null)).toBe(LATEST);
    expect(groupForIteration(GROUPS, undefined)).toBe(LATEST);
    expect(groupForIteration([], 7500)).toBeUndefined();
  });
});

describe("sharedIterations", () => {
  test("the iterations at least two runs have, newest first; own files do not count", () => {
    const byRun = [
      [LATEST, checkpointGroup(5000, []), checkpointGroup(2500, []), OWN],
      [checkpointGroup(5000, []), checkpointGroup(2500, []), OWN],
      [checkpointGroup(9999, [], { latest: true }), EARLIER],
    ];
    expect(sharedIterations(byRun)).toEqual([9999, 5000, 2500]);
  });

  test("none when no two runs share one", () => {
    expect(sharedIterations([[LATEST], [EARLIER], []])).toEqual([]);
    expect(sharedIterations([])).toEqual([]);
  });
});

describe("parseIterationParam", () => {
  test("an iteration, null for the own files, undefined when not given or not readable", () => {
    expect(parseIterationParam("7500")).toBe(7500);
    expect(parseIterationParam("0")).toBe(0);
    expect(parseIterationParam("other")).toBeNull();
    expect(parseIterationParam(null)).toBeUndefined();
    for (const value of ["", "-1", "7.5", "x", "75 00"]) expect(parseIterationParam(value)).toBeUndefined();
  });
});

describe("setRunIteration", () => {
  const params = new URLSearchParams("id=a&tab=visualizations");

  test("the group's iteration, or other for the own files; other parameters stay", () => {
    expect(setRunIteration(params, GROUPS, EARLIER).toString()).toBe("id=a&tab=visualizations&iter=7500");
    expect(setRunIteration(params, GROUPS, OWN).toString()).toBe("id=a&tab=visualizations&iter=other");
  });

  test("left out for the default group", () => {
    const withIter = new URLSearchParams("id=a&iter=7500");
    expect(setRunIteration(withIter, GROUPS, LATEST).toString()).toBe("id=a");
    expect(setRunIteration(withIter, [EARLIER, OWN], EARLIER).toString()).toBe("id=a");
  });

  test("a parsed value finds the group again", () => {
    for (const group of GROUPS) {
      const iter = setRunIteration(params, GROUPS, group).get("iter");
      expect(groupForIteration(GROUPS, parseIterationParam(iter))).toBe(group);
    }
  });
});
