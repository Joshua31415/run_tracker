import { describe, expect, test } from "vitest";
import type { Group, Run, SweepRow } from "../api/types";
import { runRow } from "../test/fixtures";
import type { TreeItem } from "./runFilters";
import {
  ancestors,
  buildSweepTree,
  canDrop,
  canDropRuns,
  groupOfSweep,
  groupPath,
  movable,
  newSweepName,
  runsDragBlocked,
  subtree,
} from "./sweepTree";

const g = (id: number, name: string, parent_id: number | null): Group => ({ id, name, description: "", parent_id });
const s = (name: string, group_id: number | null): SweepRow => ({ name, group_id, description: "", takeaway: "" });

const groups = [g(1, "push-bonus", null), g(3, "lambda", 1), g(2, "classifier", 1)];
const tree = buildSweepTree(groups, [s("clf-box", 2), s("seeds", 1), s("orphan", 99), s("loose", null)]);

describe("buildSweepTree", () => {
  test("paths and subtrees", () => {
    expect(groupPath(tree, 2)).toBe("push-bonus / classifier");
    expect(groupPath(tree, null)).toBe("");
    expect([...subtree(tree, 1)].sort()).toEqual([1, 2, 3]);
    expect(ancestors(tree, 2)).toEqual([2, 1]);
    expect(ancestors(tree, null)).toEqual([]);
    expect(tree.childGroups.get(1)!.map((x) => x.name)).toEqual(["classifier", "lambda"]);
    expect(tree.childGroups.get(null)!.map((x) => x.name)).toEqual(["push-bonus"]);
  });

  test("a sweep whose group is gone, or that is not filed, is top level", () => {
    expect(groupOfSweep(tree, "orphan")).toBeNull();
    expect(groupOfSweep(tree, "loose")).toBeNull();
    expect(groupOfSweep(tree, "unknown")).toBeNull();
    expect(groupOfSweep(tree, "clf-box")).toBe(2);
    expect(tree.sweepGroup.has("orphan")).toBe(false);
    expect(tree.sweepRows.get("orphan")?.group_id).toBe(99);
  });

  test("a group whose parent is gone, or that sits in a parent cycle, is top level", () => {
    // 10 → 99 (gone); 11 → 12 → 11 (a cycle), 13 → 12 (into the cycle)
    const t = buildSweepTree([g(10, "lost", 99), g(11, "a", 12), g(12, "b", 11), g(13, "c", 12)], [s("x", 12)]);
    expect(t.childGroups.get(null)!.map((x) => x.id)).toEqual([11, 10]); // by name: "a", "lost"
    expect(t.childGroups.get(11)!.map((x) => x.id)).toEqual([12]);
    expect(t.childGroups.get(12)!.map((x) => x.id)).toEqual([13]);
    expect(t.groups.get(10)!.parent_id).toBeNull();
    expect(t.groups.get(11)!.parent_id).toBeNull();
    expect(ancestors(t, 13)).toEqual([13, 12, 11]);
    expect(ancestors(t, 11)).toEqual([11]);
    expect(groupPath(t, 12)).toBe("a / b");
  });

  test("groups with the same name are ordered by id", () => {
    const t = buildSweepTree([g(5, "a", null), g(4, "a", null)], []);
    expect(t.childGroups.get(null)!.map((x) => x.id)).toEqual([4, 5]);
  });
});

describe("canDrop", () => {
  // push-bonus (1) ⊃ classifier (2), lambda (3); clf-box in classifier, loose at the top
  const sw = (...sweeps: string[]) => ({ groups: [], sweeps });
  const gr = (...ids: number[]) => ({ groups: ids, sweeps: [] });
  test.each([
    ["a sweep into its own group", sw("clf-box"), 2, false],
    ["a sweep into another group", sw("clf-box"), 3, true],
    ["a sweep to the top level from a group", sw("clf-box"), null, true],
    ["a top-level sweep to the top level", sw("loose"), null, false],
    ["a group into itself", gr(1), 1, false],
    ["a group into a child", gr(1), 2, false],
    ["a group into its current parent", gr(2), 1, false],
    ["a group into a sibling", gr(2), 3, true],
    ["a group to the top level from a child", gr(2), null, true],
    ["a top-level group to the top level", gr(1), null, false],
    ["nothing", gr(), 3, false],
    ["a sweep already there and one not", sw("clf-box", "seeds"), 2, true],
    ["a group already there and a sweep not", { groups: [2], sweeps: ["loose"] }, 1, true],
    ["two sweeps already there", sw("clf-box", "clf-box"), 2, false],
    ["a group and a target inside another dragged group", { groups: [1, 3], sweeps: [] }, 2, false],
    ["a group and a sweep into an unknown group", { groups: [2], sweeps: [] }, 99, false],
  ] as const)("%s", (_, item, target, expected) => {
    expect(canDrop(tree, { groups: [...item.groups], sweeps: [...item.sweeps] }, target)).toBe(expected);
  });
});

describe("movable", () => {
  const it = (...items: TreeItem[]) => movable(tree, items);
  test("drops No sweep", () => {
    expect(it({ kind: "nosweep" }, { kind: "sweep", name: "loose" })).toEqual({ groups: [], sweeps: ["loose"] });
  });
  test("drops a sweep below a selected group, at any depth", () => {
    expect(it({ kind: "group", id: 1 }, { kind: "sweep", name: "clf-box" }, { kind: "sweep", name: "seeds" })).toEqual({
      groups: [1],
      sweeps: [],
    });
  });
  test("drops a subgroup of a selected group", () => {
    expect(it({ kind: "group", id: 2 }, { kind: "group", id: 1 }, { kind: "group", id: 3 })).toEqual({ groups: [1], sweeps: [] });
  });
  test("skips a group that no longer exists", () => {
    expect(it({ kind: "group", id: 99 }, { kind: "sweep", name: "loose" })).toEqual({ groups: [], sweeps: ["loose"] });
  });
  test("keeps unrelated items in order", () => {
    expect(it({ kind: "group", id: 2 }, { kind: "sweep", name: "seeds" }, { kind: "sweep", name: "loose" })).toEqual({
      groups: [2],
      sweeps: ["seeds", "loose"],
    });
  });
});

describe("dropping runs", () => {
  const run = (sweep: string | null, sweep_by_hand = false): Run => ({ ...runRow(`grid/p/${sweep}`, "r"), sweep, sweep_by_hand });

  test("runsDragBlocked names the runs with a job-script sweep", () => {
    expect(runsDragBlocked([run(null), run("a", true)])).toBeNull();
    expect(runsDragBlocked([run("a"), run(null)])).toBe("1 run has a sweep from its job and cannot move");
    expect(runsDragBlocked([run("a"), run("b")])).toBe("2 runs have a sweep from their job and cannot move");
  });

  test("canDropRuns: only where something changes, never with a job-script sweep", () => {
    const sweep = (name: string) => ({ kind: "sweep", name }) as const;
    expect(canDropRuns([run("a", true)], sweep("a"))).toBe(false);
    expect(canDropRuns([run("a", true), run(null)], sweep("a"))).toBe(true);
    expect(canDropRuns([run(null)], { kind: "nosweep" })).toBe(false);
    expect(canDropRuns([run("a", true)], { kind: "nosweep" })).toBe(true);
    expect(canDropRuns([run(null)], { kind: "new", groupId: null })).toBe(true);
    expect(canDropRuns([run("a")], { kind: "new", groupId: 1 })).toBe(false);
    expect(canDropRuns([], { kind: "new", groupId: 1 })).toBe(false);
  });

  test("newSweepName trims, and refuses a blank or taken name", () => {
    const taken = new Set(["a"]);
    expect(newSweepName(null, taken)).toBeNull();
    expect(newSweepName("  ", taken)).toBeNull();
    expect(newSweepName(" b ", taken)).toEqual({ name: "b" });
    expect(newSweepName("a", taken)).toEqual({ problem: "A sweep named a exists already; drop the runs on its row to add them to it." });
  });
});
