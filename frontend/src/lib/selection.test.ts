import { describe, expect, test } from "vitest";
import {
  compareUrl,
  clickSelection,
  FAVORITE_CELL,
  isRowClick,
  SELECT_CELL,
  parseCompareUrl,
  setIncluded,
  tickState,
  toggle,
  toggleAll,
  toggleRange,
} from "./selection";

describe("toggle", () => {
  test("adds an unselected run at the end and removes a selected one", () => {
    expect(toggle(["a"], "b")).toEqual(["a", "b"]);
    expect(toggle(["a", "b"], "a")).toEqual(["b"]);
  });
});

describe("setIncluded", () => {
  test("adds the item at the end, once", () => {
    expect(setIncluded(["a", "b"], "c", true)).toEqual(["a", "b", "c"]);
    expect(setIncluded(["a", "c"], "c", true)).toEqual(["a", "c"]);
  });

  test("removes the item, and leaves a list without it as it is", () => {
    expect(setIncluded(["a", "b"], "a", false)).toEqual(["b"]);
    expect(setIncluded(["b"], "a", false)).toEqual(["b"]);
  });
});

describe("toggleRange", () => {
  const order = ["a", "b", "c", "d"];

  test("selects the runs from the anchor to the clicked one", () => {
    expect(toggleRange([], order, "b", "d")).toEqual(["b", "c", "d"]);
  });

  test("works upwards and keeps runs already selected once", () => {
    expect(toggleRange(["c"], order, "d", "a")).toEqual(["c", "a", "b", "d"]);
  });

  test("unselects the range when the clicked run is selected", () => {
    expect(toggleRange(["a", "b", "c", "d"], order, "b", "c")).toEqual(["a", "d"]);
  });

  test("toggles only the clicked run when the anchor is not shown", () => {
    expect(toggleRange(["x"], order, "gone", "c")).toEqual(["x", "c"]);
  });
});

describe("compareUrl and parseCompareUrl", () => {
  test("encodes the IDs and keeps their order", () => {
    expect(compareUrl(["e/x/1", "e/x/2"])).toBe("/compare?ids=e%2Fx%2F1&ids=e%2Fx%2F2");
    expect(compareUrl(["b", "a"])).toBe("/compare?ids=b&ids=a");
  });

  test("the visualization for all runs comes after the IDs", () => {
    expect(compareUrl(["a", "b"], "mode_03.mp4")).toBe("/compare?ids=a&ids=b&visualization=mode_03.mp4");
  });

  test("parses the IDs back in order, and the visualization", () => {
    expect(parseCompareUrl("?ids=e%2Fx%2F1&ids=e%2Fx%2F2")).toEqual({ ids: ["e/x/1", "e/x/2"], visualization: null });
    expect(parseCompareUrl("/compare?ids=a&ids=b&visualization=mode_03.mp4".slice("/compare".length))).toEqual({
      ids: ["a", "b"],
      visualization: "mode_03.mp4",
    });
  });

  test("round-trips IDs and visualization names with spaces, ampersands and plus signs", () => {
    const ids = ["grid/exp/2026 run+1", "local/a&b/c=d"];
    expect(parseCompareUrl(compareUrl(ids, "a&b +c.mp4").slice("/compare".length))).toEqual({ ids, visualization: "a&b +c.mp4" });
  });

  test("leaves out empty and repeated IDs; an empty visualization is none", () => {
    expect(parseCompareUrl("ids=a&ids=&ids=b&ids=a&other=1&visualization=")).toEqual({ ids: ["a", "b"], visualization: null });
  });
});

describe("tickState and toggleAll (the header checkbox)", () => {
  const shown = ["a", "b", "c"];

  test("none, some or all of the shown runs selected; selected runs not shown do not count", () => {
    expect(tickState(["x"], shown)).toBe("none");
    expect(tickState(["b", "x"], shown)).toBe("some");
    expect(tickState(["c", "a", "b"], shown)).toBe("all");
    expect(tickState([], [])).toBe("none");
  });

  test("selects the shown runs not selected yet, in table order, after the selected ones", () => {
    expect(toggleAll(["x", "b"], shown)).toEqual(["x", "b", "a", "c"]);
  });

  test("with all shown runs selected, unselects them and keeps the ones not shown", () => {
    expect(toggleAll(["x", "a", "b", "c"], shown)).toEqual(["x"]);
  });
});

describe("isRowClick", () => {
  // A click target inside an element that `selector` matches.
  const inside = (match: string) => ({ closest: (selector: string) => (selector.split(", ").includes(match) ? {} : null) });
  const cell = { closest: () => null };

  test("a click on the row itself selects it", () => {
    expect(isRowClick(cell, "", false)).toBe(true);
  });

  test("a click on a link, button or checkbox in the row does not", () => {
    expect(isRowClick(inside("a"), "", false)).toBe(false);
    expect(isRowClick(inside("button"), "", false)).toBe(false);
    expect(isRowClick(inside("input"), "", false)).toBe(false);
  });

  test("a click in the checkbox cell or the favorite cell does not, even beside its control", () => {
    expect(isRowClick(inside(`.${SELECT_CELL}`), "", false)).toBe(false);
    expect(isRowClick(inside(`.${FAVORITE_CELL}`), "", false)).toBe(false);
  });

  test("the plain click that ends a text selection does not", () => {
    expect(isRowClick(cell, "g1_push", false)).toBe(false);
  });

  test("a Ctrl- or Shift-click counts while text is selected", () => {
    expect(isRowClick(cell, "g1_push", true)).toBe(true);
  });
});

describe("clickSelection", () => {
  const order = ["a", "b", "c", "d"];
  const plain = { ctrl: false, shift: false };

  test("a plain click selects only that run", () => {
    expect(clickSelection(["a", "b"], order, "a", "c", plain)).toEqual(["c"]);
    expect(clickSelection(["a", "b"], order, "a", "b", plain)).toEqual(["b"]);
    expect(clickSelection([], order, null, "c", plain)).toEqual(["c"]);
  });

  test("a plain click on the only selected run unselects it", () => {
    expect(clickSelection(["c"], order, "c", "c", plain)).toEqual([]);
  });

  test("Ctrl-click keeps the selection and toggles the run", () => {
    expect(clickSelection(["a"], order, "a", "c", { ctrl: true, shift: false })).toEqual(["a", "c"]);
    expect(clickSelection(["a", "c"], order, "a", "c", { ctrl: true, shift: false })).toEqual(["a"]);
  });

  test("Shift-click selects the range from the last row clicked, replacing the selection", () => {
    expect(clickSelection(["d"], order, "b", "d", { ctrl: false, shift: true })).toEqual(["b", "c", "d"]);
    expect(clickSelection(["a"], order, "c", "a", { ctrl: false, shift: true })).toEqual(["a", "b", "c"]);
    expect(clickSelection(["a"], order, "gone", "c", { ctrl: false, shift: true })).toEqual(["c"]);
    expect(clickSelection(["a"], order, null, "c", { ctrl: false, shift: true })).toEqual(["c"]);
  });

  test("Ctrl-Shift-click adds the range to the selection", () => {
    expect(clickSelection(["a"], order, "c", "d", { ctrl: true, shift: true })).toEqual(["a", "c", "d"]);
  });
});
