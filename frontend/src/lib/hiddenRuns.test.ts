import { describe, expect, test } from "vitest";
import { parseHidden, solo, toggleHidden, withHidden } from "./hiddenRuns";

const IDS = ["s/e/a", "s/e/b", "s/e/c"];

describe("hidden runs", () => {
  test("parseHidden and withHidden round-trip in the given order; other parameters stay", () => {
    const params = withHidden(new URLSearchParams("ids=s/e/a&video=x"), ["s/e/c", "s/e/a"], IDS);
    expect(params.getAll("ids")).toEqual(["s/e/a"]);
    expect(params.get("video")).toBe("x");
    expect(parseHidden(params)).toEqual(["s/e/c", "s/e/a"]);
    expect(parseHidden(withHidden(params, [], IDS))).toEqual([]);
  });

  test("parseHidden leaves out empty and repeated IDs", () => {
    expect(parseHidden(new URLSearchParams("hide=s/e/a&hide=&hide=s/e/a&hide=s/e/b"))).toEqual(["s/e/a", "s/e/b"]);
  });

  test("withHidden drops IDs that are not among the compared runs", () => {
    expect(parseHidden(withHidden(new URLSearchParams(), ["s/e/gone", "s/e/b"], IDS))).toEqual(["s/e/b"]);
  });

  test("toggleHidden hides a shown run (at the end) and shows a hidden one", () => {
    expect(toggleHidden(["s/e/a"], "s/e/b")).toEqual(["s/e/a", "s/e/b"]);
    expect(toggleHidden(["s/e/a", "s/e/b"], "s/e/a")).toEqual(["s/e/b"]);
  });

  test("solo hides all runs but one; on the only shown run it shows all", () => {
    expect(solo([], IDS, "s/e/b")).toEqual(["s/e/a", "s/e/c"]);
    expect(solo(["s/e/a", "s/e/c"], IDS, "s/e/b")).toEqual([]);
    // another run is the only one shown: now this one is
    expect(solo(["s/e/a", "s/e/c"], IDS, "s/e/a")).toEqual(["s/e/b", "s/e/c"]);
    // a hidden ID that is not compared does not count
    expect(solo(["s/e/gone", "s/e/a", "s/e/c"], IDS, "s/e/b")).toEqual([]);
  });
});
