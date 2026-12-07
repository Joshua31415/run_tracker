import { describe, expect, test } from "vitest";
import { ApiError } from "../api/client";
import { checkpointGroup } from "../test/fixtures";
import {
  addCompareTag,
  addableTags,
  compareIteration,
  compareTags,
  differsFromFirst,
  groupShownOnCompare,
  removedPinnedTags,
  removeCompareId,
  removeCompareTag,
  resolveCompareRuns,
  setCompareIteration,
  setCompareVisualization,
  sharedVisualizationNames,
  visualizationForRun,
} from "./compare";

describe("removeCompareId", () => {
  test("removes one run and keeps the order of the others and the added curves", () => {
    const params = new URLSearchParams("ids=a&ids=b%2Fc&ids=d&tags=Loss%2Fx");
    const next = removeCompareId(params, "b/c");
    expect(next.getAll("ids")).toEqual(["a", "d"]);
    expect(next.getAll("tags")).toEqual(["Loss/x"]);
    expect(params.getAll("ids")).toEqual(["a", "b/c", "d"]); // the input is not changed
  });
});

describe("compareTags, addCompareTag and removeCompareTag", () => {
  test("added curves are kept in order, without empty or repeated ones", () => {
    expect(compareTags(new URLSearchParams("ids=a&tags=B&tags=&tags=A&tags=B"))).toEqual(["B", "A"]);
  });

  test("adding appends once and keeps the runs", () => {
    const params = new URLSearchParams("ids=a&ids=b&tags=X");
    const next = addCompareTag(params, "Loss/y");
    expect(next.getAll("tags")).toEqual(["X", "Loss/y"]);
    expect(next.getAll("ids")).toEqual(["a", "b"]);
    expect(addCompareTag(next, "X").getAll("tags")).toEqual(["X", "Loss/y"]);
    expect(params.getAll("tags")).toEqual(["X"]);
  });

  test("removing drops the tag only", () => {
    const next = removeCompareTag(new URLSearchParams("ids=a&tags=X&tags=Y"), "X");
    expect(next.toString()).toBe("ids=a&tags=Y");
  });

  test("removing a pinned tag lists it as removed (once); adding it again takes it off that list", () => {
    const params = new URLSearchParams("ids=a&tags=X");
    const removed = removeCompareTag(removeCompareTag(params, "P", true), "P", true);
    expect(removed.toString()).toBe("ids=a&tags=X&removed=P");
    expect(removedPinnedTags(removed)).toEqual(["P"]);
    expect(addCompareTag(removed, "P").toString()).toBe("ids=a&tags=X&tags=P");
  });
});

describe("addableTags", () => {
  test("the union of the runs' tags without the shown ones and the /time series, sorted", () => {
    const runs = [{ scalar_tags: ["Train/r", "Loss/a", "Train/r/time"] }, { scalar_tags: ["Loss/b", "Train/r"] }];
    expect(addableTags(runs, ["Train/r"])).toEqual(["Loss/a", "Loss/b"]);
  });
});

describe("differsFromFirst", () => {
  test("marks the values that are not the first run's", () => {
    const values = { a: 500, b: 0, c: 500, d: "__missing__" };
    expect(differsFromFirst(values, ["a", "b", "c", "d"])).toEqual([false, true, false, true]);
  });

  test("compares lists and objects by content", () => {
    const values = { a: [1, 2], b: [1, 2], c: { k: 1 }, d: { k: 1 } };
    expect(differsFromFirst(values, ["a", "b"])).toEqual([false, false]);
    expect(differsFromFirst(values, ["c", "d", "a"])).toEqual([false, false, true]);
  });

  test("a run the row does not list counts as missing", () => {
    expect(differsFromFirst({ a: "__missing__" }, ["a", "b"])).toEqual([false, false]);
  });
});

describe("resolveCompareRuns", () => {
  const a = { run_id: "a" };
  const c = { run_id: "c" };

  test("found runs in URL order; a 404 means the run is not in the index", () => {
    const result = resolveCompareRuns(["a", "b", "c"], {
      runs: [a, undefined, c],
      errors: [null, new ApiError(404, "unknown run 'b'"), null],
    });
    expect(result).toEqual({ runs: [a, c], missing: ["b"], failure: null, refreshError: null });
  });

  test("a run whose refetch found it gone is missing, though its old data is kept", () => {
    const result = resolveCompareRuns(["a", "c"], { runs: [a, c], errors: [new ApiError(404, "gone"), null] });
    expect(result).toEqual({ runs: [c], missing: ["a"], failure: null, refreshError: null });
  });

  test("any other error of a run without data is a failure, not a missing run", () => {
    const boom = new ApiError(500, "boom");
    const result = resolveCompareRuns(["a", "b"], { runs: [a, undefined], errors: [null, boom] });
    expect(result).toEqual({ runs: [a], missing: [], failure: boom, refreshError: null });
  });

  test("any other error of a run with data is a failed refresh: the run stays", () => {
    const boom = new TypeError("Failed to fetch");
    const result = resolveCompareRuns(["a", "c"], { runs: [a, c], errors: [boom, null] });
    expect(result).toEqual({ runs: [a, c], missing: [], failure: null, refreshError: boom });
  });
});

describe("sharedVisualizationNames", () => {
  test("the names that at least two runs have, sorted", () => {
    const names = [
      ["mode_02.mp4", "mode_00.mp4", "mode_01.mp4"],
      ["mode_00.mp4", "mode_01.mp4"],
      ["mode_01.mp4", "play.mp4", "mode_02.mp4"],
    ];
    expect(sharedVisualizationNames(names)).toEqual(["mode_00.mp4", "mode_01.mp4", "mode_02.mp4"]);
  });

  test("a run without visualizations does not shrink the list", () => {
    expect(sharedVisualizationNames([["mode_01.mp4", "mode_00.mp4"], [], ["mode_00.mp4", "mode_01.mp4"]])).toEqual([
      "mode_00.mp4",
      "mode_01.mp4",
    ]);
  });

  test("none when no two runs share a name", () => {
    expect(sharedVisualizationNames([["mode_00.mp4"], []])).toEqual([]);
    expect(sharedVisualizationNames([["mode_00.mp4"], ["play.mp4"]])).toEqual([]);
    expect(sharedVisualizationNames([["mode_00.mp4"]])).toEqual([]);
    expect(sharedVisualizationNames([])).toEqual([]);
  });
});

describe("visualizationForRun", () => {
  const names = ["mode_00.mp4", "mode_01.mp4", "mode_02.mp4"];

  test("the visualization for all runs when the run has it", () => {
    expect(visualizationForRun("mode_02.mp4", "mode_01.mp4", names)).toBe("mode_02.mp4");
  });

  test("else the run's own choice", () => {
    expect(visualizationForRun("mode_09.mp4", "mode_01.mp4", names)).toBe("mode_01.mp4");
    expect(visualizationForRun(null, "mode_01.mp4", names)).toBe("mode_01.mp4");
  });

  test("else its first; a run without visualizations has none", () => {
    expect(visualizationForRun(null, undefined, names)).toBe("mode_00.mp4");
    expect(visualizationForRun("mode_09.mp4", "gone.mp4", names)).toBe("mode_00.mp4");
    expect(visualizationForRun("mode_00.mp4", undefined, [])).toBeUndefined();
  });
});

describe("setCompareVisualization", () => {
  test("sets the visualization for all runs and keeps the rest of the URL", () => {
    const params = new URLSearchParams("ids=a&ids=b&tags=X&visualization=mode_00.mp4");
    expect(setCompareVisualization(params, "mode_03.mp4").toString()).toBe("ids=a&ids=b&tags=X&visualization=mode_03.mp4");
    expect(params.get("visualization")).toBe("mode_00.mp4"); // the input is not changed
  });

  test("null removes it", () => {
    expect(setCompareVisualization(new URLSearchParams("ids=a&visualization=play.mp4"), null).toString()).toBe("ids=a");
  });
});

describe("compareIteration and setCompareIteration", () => {
  test("the iteration for all runs; null (latest of each) when not given or not readable", () => {
    expect(compareIteration(new URLSearchParams("ids=a&iter=5000"))).toBe(5000);
    for (const search of ["ids=a", "ids=a&iter=", "ids=a&iter=other", "ids=a&iter=x"]) {
      expect(compareIteration(new URLSearchParams(search))).toBeNull();
    }
  });

  test("sets it and keeps the rest of the URL; null removes it", () => {
    const params = new URLSearchParams("ids=a&ids=b&visualization=mode_00.mp4&iter=2500");
    expect(setCompareIteration(params, 5000).toString()).toBe("ids=a&ids=b&visualization=mode_00.mp4&iter=5000");
    expect(setCompareIteration(params, null).toString()).toBe("ids=a&ids=b&visualization=mode_00.mp4");
    expect(params.get("iter")).toBe("2500"); // the input is not changed
  });
});

describe("groupShownOnCompare", () => {
  const latest = checkpointGroup(9999, ["mode_00.mp4"], { latest: true });
  const earlier = checkpointGroup(5000, ["mode_00.mp4"]);
  const own = checkpointGroup(null, ["mine.mp4"]);

  test("latest of each: the run's latest group, else its first (the own files when it has nothing else)", () => {
    expect(groupShownOnCompare([latest, earlier, own], null)).toBe(latest);
    expect(groupShownOnCompare([earlier, own], null)).toBe(earlier);
    expect(groupShownOnCompare([own], null)).toBe(own);
    expect(groupShownOnCompare([], null)).toBeUndefined();
  });

  test("an iteration: the run's group of it, none when the run does not have it", () => {
    expect(groupShownOnCompare([latest, earlier, own], 5000)).toBe(earlier);
    expect(groupShownOnCompare([latest, own], 5000)).toBeUndefined();
  });
});
