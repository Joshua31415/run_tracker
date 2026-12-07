import { describe, expect, test } from "vitest";
import type { Group, Run, SweepRow } from "../api/types";
import { runRow } from "../test/fixtures";
import { buildSweepTree, EMPTY_TREE } from "./sweepTree";
import {
  filterForProject,
  newestSweep,
  noProjectChosen,
  filterToParams,
  isSelected,
  itemKey,
  matchesFilter,
  matchesProject,
  matchesStatus,
  missingFilterText,
  parseFilter,
  parseProject,
  parseProjectGroup,
  sameFilter,
  treeFilter,
  treeItems,
  sweepDescription,
  parseStatuses,
  visibleRuns,
  withStatuses,
  ALL_RUNS,
  type RunFilter,
} from "./runFilters";

function run(id: string, overrides: Partial<Run["annotations"]> = {}, name = id, status: Run["status"] = "finished"): Run {
  return {
    run_id: `grid/${id}`,
    source: "grid",
    experiment: id.split("/")[0],
    dir_name: id.split("/")[1],
    run_name: name,
    display_name: name,
    started: null,
    status,
    status_as_of: null,
    last_iteration: null,
    max_iterations: null,
    scalar_tags: [],
    visualization_count: 0,
    job_id: null,
    sweep: null,
    sweep_by_hand: false,
    sweep_description: null,
    error: null,
    annotations: { favorite: false, hidden: false, note: "", baseline_run_id: null, tags: [], viewed: false, ...overrides },
    columns: {}, local: false, deletable: true,
    description: null,
  };
}

const runs = [
  run("exp_a/r1", { favorite: true, tags: ["promising"] }, "gait-k8"),
  run("exp_a/r2", { note: "Classifier collapses" }, "gait-k16", "timeout"),
  run("exp_b/r3", { hidden: true, tags: ["diverged"] }, "base", "failed"),
];
const ids = (rs: Run[]) => rs.map((r) => r.dir_name);

describe("parseFilter / filterToParams", () => {
  test("round trip through the URL", () => {
    for (const params of ["", "favorites=1", "group=3", "tag=a+b"]) {
      const filter = parseFilter(new URLSearchParams(params));
      expect(filterToParams(filter).toString()).toBe(params);
    }
  });

  test("a group that is not a number is no filter", () => {
    expect(parseFilter(new URLSearchParams("group=x"))).toEqual({ kind: "all" });
  });
});

describe("the project and the view filter together", () => {
  test("the project and a view filter from the same URL", () => {
    const params = new URLSearchParams("experiment=a&tag=t");
    expect(parseProject(params)).toBe("a");
    expect(parseFilter(params)).toEqual({ kind: "tag", name: "t" });
  });

  test("an old link with only the project: that project, all runs", () => {
    const params = new URLSearchParams("experiment=a");
    expect(parseProject(params)).toBe("a");
    expect(parseFilter(params)).toEqual({ kind: "all" });
  });

  test("no project, or an empty one, means all projects", () => {
    expect(parseProject(new URLSearchParams("tag=t"))).toBeNull();
    expect(parseProject(new URLSearchParams("experiment=&tag=t"))).toBeNull();
  });

  test("a project group is ?pgroup=<id>; a project wins over it, an invalid ID is none", () => {
    expect(parseProjectGroup(new URLSearchParams("pgroup=4&tag=t"))).toBe(4);
    expect(parseProjectGroup(new URLSearchParams("experiment=a&pgroup=4"))).toBeNull();
    expect(parseProjectGroup(new URLSearchParams("pgroup=x"))).toBeNull();
  });

  test("the project comes first in the URL", () => {
    expect(filterToParams({ kind: "tag", name: "t" }, "a").toString()).toBe("experiment=a&tag=t");
    expect(filterToParams({ kind: "all" }, "a").toString()).toBe("experiment=a");
    expect(filterToParams({ kind: "favorites" }, null).toString()).toBe("favorites=1");
  });
});

describe("visibleRuns", () => {
  const options = { search: "", showHidden: false };

  test("hidden runs are left out unless shown", () => {
    expect(ids(visibleRuns(runs, options))).toEqual(["r1", "r2"]);
    expect(ids(visibleRuns(runs, { ...options, showHidden: true }))).toEqual(["r1", "r2", "r3"]);
  });

  test("search matches run name, tags and note, ignoring case", () => {
    expect(ids(visibleRuns(runs, { ...options, search: "K16" }))).toEqual(["r2"]);
    expect(ids(visibleRuns(runs, { ...options, search: "promis" }))).toEqual(["r1"]);
    expect(ids(visibleRuns(runs, { ...options, search: "collapses" }))).toEqual(["r2"]);
  });

  test("search matches run ID, source, experiment and the status as shown", () => {
    const all = { ...options, showHidden: true };
    expect(ids(visibleRuns(runs, { ...all, search: "exp_a/r2" }))).toEqual(["r2"]);
    expect(ids(visibleRuns(runs, { ...all, search: "GRID" }))).toEqual(["r1", "r2", "r3"]);
    expect(ids(visibleRuns(runs, { ...all, search: "exp_b" }))).toEqual(["r3"]);
    expect(ids(visibleRuns(runs, { ...all, search: "timed out" }))).toEqual(["r2"]);
  });

  test("search matches the run's description", () => {
    const described = [{ ...runs[0], description: "Ablation: Curriculum off (k = 8)" }, runs[1]];
    expect(ids(visibleRuns(described, { ...options, search: "curriculum" }))).toEqual(["r1"]);
  });
});

describe("matchesFilter", () => {
  const matching = (filter: RunFilter) => ids(runs.filter((r) => matchesFilter(r, filter)));

  test("sidebar filters", () => {
    expect(matching({ kind: "all" })).toEqual(["r1", "r2", "r3"]);
    expect(matching({ kind: "favorites" })).toEqual(["r1"]);
    expect(matching({ kind: "tag", name: "promising" })).toEqual(["r1"]);
  });
});

describe("matchesProject", () => {
  test("the runs of the project; all runs for all projects", () => {
    expect(ids(runs.filter((r) => matchesProject(r, "exp_a")))).toEqual(["r1", "r2"]);
    expect(ids(runs.filter((r) => matchesProject(r, null)))).toEqual(["r1", "r2", "r3"]);
  });

  test("the runs of any of a group's projects", () => {
    expect(ids(runs.filter((r) => matchesProject(r, new Set(["exp_a", "gone"]))))).toEqual(["r1", "r2"]);
    expect(ids(runs.filter((r) => matchesProject(r, new Set())))).toEqual([]);
  });
});

describe("matchesStatus", () => {
  test("the run's status is one of those selected; none selected means every status", () => {
    expect(ids(runs.filter((r) => matchesStatus(r, ["failed", "timeout"])))).toEqual(["r2", "r3"]);
    expect(ids(runs.filter((r) => matchesStatus(r, [])))).toEqual(["r1", "r2", "r3"]);
  });
});

describe("parseStatuses / withStatuses", () => {
  test("round trip through the URL", () => {
    expect(parseStatuses(new URLSearchParams("status=failed&status=timeout"))).toEqual(["failed", "timeout"]);
    expect(withStatuses(new URLSearchParams(), ["failed", "timeout"]).toString()).toBe("status=failed&status=timeout");
  });

  test("the rest of the URL is kept; no status removes the parameter", () => {
    const params = new URLSearchParams("tag=x&status=failed&q=k8");
    expect(withStatuses(params, ["running"]).toString()).toBe("tag=x&q=k8&status=running");
    expect(withStatuses(params, []).toString()).toBe("tag=x&q=k8");
    expect(params.toString()).toBe("tag=x&status=failed&q=k8");
  });

  test("empty and repeated entries are left out", () => {
    expect(parseStatuses(new URLSearchParams("status=&status=failed&status=failed"))).toEqual(["failed"]);
  });
});

describe("missingFilterText", () => {
  const tags = [{ name: "promising", count: 1 }];
  const groups = [{ id: 3, name: "sweep", description: "", parent_id: null }];

  test("a tag or group that does not exist", () => {
    expect(missingFilterText({ kind: "tag", name: "x" }, groups, tags)).toBe('The tag "x" no longer exists.');
    expect(missingFilterText({ kind: "group", id: 9 }, groups, tags)).toBe("The group no longer exists.");
  });

  test("null when it exists, for other filters, and while the lists load", () => {
    expect(missingFilterText({ kind: "tag", name: "promising" }, groups, tags)).toBeNull();
    expect(missingFilterText({ kind: "group", id: 3 }, groups, tags)).toBeNull();
    expect(missingFilterText({ kind: "favorites" }, groups, tags)).toBeNull();
    expect(missingFilterText({ kind: "tag", name: "x" }, groups, undefined)).toBeNull();
    expect(missingFilterText({ kind: "group", id: 9 }, undefined, tags)).toBeNull();
  });
});

describe("noProjectChosen", () => {
  const chosen = (q: string) => !noProjectChosen(new URLSearchParams(q));
  test("the bare URL and an empty project are the start, with nothing chosen", () => {
    expect(chosen("")).toBe(false);
    expect(chosen("experiment=")).toBe(false);
    expect(chosen("hidden=1&sort=status%3Aasc")).toBe(false);
  });

  test("a project, All projects, a view filter, a status or a search is a choice", () => {
    for (const q of ["experiment=a", "pgroup=1", "all=1", "favorites=1", "group=2", "tag=t", "status=failed", "q=k8"]) {
      expect(chosen(q)).toBe(true);
    }
  });
});

describe("the sweep filter", () => {
  const run = (sweep: string | null) => ({ ...runRow("grid/e/1", "one"), sweep });
  test("is ?sweep=<name> in the URL and matches the runs of that sweep", () => {
    const filter = parseFilter(new URLSearchParams("experiment=e&sweep=kxl-grid"));
    expect(filter).toEqual({ kind: "sweep", name: "kxl-grid" });
    expect(filterToParams(filter, "e").toString()).toBe("experiment=e&sweep=kxl-grid");
    expect(matchesFilter(run("kxl-grid"), filter)).toBe(true);
    expect(matchesFilter(run(null), filter)).toBe(false);
    expect(noProjectChosen(new URLSearchParams("sweep=kxl-grid"))).toBe(false);
  });

  test("a sweep no run has is reported as missing", () => {
    const filter = { kind: "sweep", name: "gone" } as const;
    expect(missingFilterText(filter, [], [], [run("kxl-grid")])).toBe('The sweep "gone" has no runs.');
    expect(missingFilterText(filter, [], [], [run("gone")])).toBeNull();
    expect(missingFilterText(filter, [], [], undefined)).toBeNull(); // while the runs load
  });

  test("the search matches the sweep", () => {
    expect(visibleRuns([run("kxl-grid")], { search: "KXL", showHidden: false })).toHaveLength(1);
  });

  test("the search matches the sweep description", () => {
    const described = { ...run("kxl-grid"), sweep_description: "k x lambda grid" };
    expect(visibleRuns([described], { search: "LAMBDA", showHidden: false })).toHaveLength(1);
  });

  test("a sweep's description: its newest run's text, runs without a start newest", () => {
    const r = (id: string, sweep: string, text: string | null, started: string | null): Run => ({
      ...runRow(`grid/e/${id}`, id), sweep, sweep_description: text, started,
    });
    const runs = [
      r("1", "grid", "A", "2026-11-24T10:00:00"),
      r("2", "grid", "B", "2026-11-24T11:00:00"),
      r("3", "grid", null, "2026-11-24T12:00:00"),
      r("4", "other", "D", "2026-11-24T13:00:00"),
      r("5", "queued", "E", "2026-11-24T09:00:00"),
      r("6", "queued", "F", null),
    ];
    expect(sweepDescription(runs, "grid")).toBe("B");
    expect(sweepDescription(runs, "queued")).toBe("F");
    expect(sweepDescription(runs, "gone")).toBeNull();
  });
});

describe("the group and nosweep filters", () => {
  const g = (id: number, name: string, parent_id: number | null): Group => ({ id, name, description: "", parent_id });
  const s = (name: string, group_id: number | null): SweepRow => ({ name, group_id, description: "", takeaway: "" });
  const run = (sweep: string | null) => ({ ...runRow("grid/e/1", "one"), sweep });
  const tree = buildSweepTree([g(1, "push-bonus", null), g(2, "classifier", 1), g(3, "lambda", 1)], [
    s("clf-box", 2),
    s("seeds", 1),
  ]);

  test("group filter matches sweeps at any depth", () => {
    expect(matchesFilter(run("clf-box"), { kind: "group", id: 1 }, tree)).toBe(true);
    expect(matchesFilter(run("clf-box"), { kind: "group", id: 3 }, tree)).toBe(false);
    expect(matchesFilter(run(null), { kind: "group", id: 1 }, tree)).toBe(false);
    expect(matchesFilter(run(null), { kind: "nosweep" })).toBe(true);
    expect(matchesFilter(run("seeds"), { kind: "nosweep" })).toBe(false);
  });

  test("group filter follows a moved-up sweep", () => {
    const after = buildSweepTree([g(1, "push-bonus", null), g(3, "lambda", 1)], [s("clf-box", 1)]); // group 2 deleted
    expect(matchesFilter(run("clf-box"), { kind: "group", id: 1 }, after)).toBe(true);
  });

  test("nosweep round-trips through the URL", () => {
    expect(parseFilter(filterToParams({ kind: "nosweep" }))).toEqual({ kind: "nosweep" });
    expect(filterToParams({ kind: "nosweep" }, "e").toString()).toBe("experiment=e&nosweep=1");
    expect(noProjectChosen(new URLSearchParams("nosweep=1"))).toBe(false);
  });
});

describe("the tree filter (several sweeps and groups)", () => {
  const g = (id: number, name: string, parent_id: number | null): Group => ({ id, name, description: "", parent_id });
  const s = (name: string, group_id: number | null): SweepRow => ({ name, group_id, description: "", takeaway: "" });
  const run = (sweep: string | null) => ({ ...runRow("grid/e/1", "one"), sweep });
  const tree = buildSweepTree([g(3, "lambda", null)], [s("a", 3), s("b", null)]);

  test("parses the sweep, group and nosweep parameters in URL order", () => {
    expect(parseFilter(new URLSearchParams("?sweep=a&group=3&sweep=b&nosweep=1"))).toEqual({
      kind: "tree",
      items: [
        { kind: "sweep", name: "a" },
        { kind: "group", id: 3 },
        { kind: "sweep", name: "b" },
        { kind: "nosweep" },
      ],
    });
  });

  test("one item is its own filter; repeats and invalid group IDs are dropped", () => {
    expect(parseFilter(new URLSearchParams("?sweep=a"))).toEqual({ kind: "sweep", name: "a" });
    expect(parseFilter(new URLSearchParams("?sweep=a&sweep=a"))).toEqual({ kind: "sweep", name: "a" });
    expect(parseFilter(new URLSearchParams("?group=x&sweep=a"))).toEqual({ kind: "sweep", name: "a" });
  });

  test("favorites win, and the items win over a tag", () => {
    expect(parseFilter(new URLSearchParams("?sweep=a&favorites=1"))).toEqual({ kind: "favorites" });
    expect(parseFilter(new URLSearchParams("?tag=t&sweep=a"))).toEqual({ kind: "sweep", name: "a" });
  });

  test("the URL round trip keeps the order", () => {
    const p = "sweep=b&group=3&sweep=a";
    expect(filterToParams(parseFilter(new URLSearchParams(p))).toString()).toBe(p);
  });

  test("sameFilter ignores the order of the items", () => {
    const a = treeFilter([{ kind: "sweep", name: "a" }, { kind: "group", id: 3 }]);
    const b = treeFilter([{ kind: "group", id: 3 }, { kind: "sweep", name: "a" }]);
    expect(sameFilter(a, b)).toBe(true);
    expect(sameFilter(a, treeFilter([{ kind: "sweep", name: "a" }, { kind: "sweep", name: "b" }]))).toBe(false);
  });

  test("matches the union of the items", () => {
    const f = treeFilter([{ kind: "group", id: 3 }, { kind: "sweep", name: "a" }, { kind: "nosweep" }]);
    expect(matchesFilter(run("a"), f, tree)).toBe(true);
    expect(matchesFilter(run(null), f, tree)).toBe(true);
    expect(matchesFilter(run("b"), f, tree)).toBe(false);
    expect(matchesFilter(run("b"), treeFilter([{ kind: "sweep", name: "b" }, { kind: "sweep", name: "c" }]), tree)).toBe(true);
  });

  test("treeFilter: none is all runs, one is that item, repeats are dropped", () => {
    expect(treeFilter([])).toEqual(ALL_RUNS);
    expect(treeFilter([{ kind: "group", id: 3 }])).toEqual({ kind: "group", id: 3 });
    expect(treeFilter([{ kind: "sweep", name: "a" }, { kind: "sweep", name: "a" }])).toEqual({ kind: "sweep", name: "a" });
  });

  test("itemKey, treeItems and isSelected", () => {
    expect(itemKey({ kind: "sweep", name: "a" })).toBe("sweep:a");
    expect(itemKey({ kind: "group", id: 3 })).toBe("group:3");
    expect(itemKey({ kind: "nosweep" })).toBe("nosweep");
    const f = treeFilter([{ kind: "sweep", name: "a" }, { kind: "nosweep" }]);
    expect(treeItems(f)).toHaveLength(2);
    expect(treeItems({ kind: "group", id: 3 })).toEqual([{ kind: "group", id: 3 }]);
    expect(treeItems(ALL_RUNS)).toEqual([]);
    expect(treeItems({ kind: "tag", name: "t" })).toEqual([]);
    expect(isSelected(f, { kind: "nosweep" })).toBe(true);
    expect(isSelected(f, { kind: "sweep", name: "b" })).toBe(false);
    expect(isSelected({ kind: "favorites" }, { kind: "nosweep" })).toBe(false);
  });

  test("missingFilterText is null", () => {
    const f = treeFilter([{ kind: "sweep", name: "gone" }, { kind: "group", id: 99 }]);
    expect(missingFilterText(f, [], [], [])).toBeNull();
  });
});

describe("switching projects", () => {
  const run = (id: string, sweep: string | null, started: string | null): Run => ({ ...runRow(id, id), sweep, started });
  const runs = [
    run("grid/a/1", "a1", "2026-11-20T10:00:00"),
    run("grid/b/2", "b-old", "2026-11-19T10:00:00"),
    run("grid/b/3", "b-new", "2026-11-21T10:00:00"),
    run("grid/b/4", "b-tie", "2026-11-21T10:00:00"),
    run("grid/b/5", null, "2026-11-23T10:00:00"),
  ];

  test("newestSweep: the sweep with the latest run, ties by name, null without sweeps", () => {
    expect(newestSweep(runs)).toBe("b-new");
    expect(newestSweep([run("grid/x/1", "s", null)])).toBe("s");
    expect(newestSweep([run("grid/x/1", null, "2026-11-23T10:00:00")])).toBeNull();
  });

  test("filterForProject replaces only a tree selection with no runs in the project", () => {
    const sweep = { kind: "sweep", name: "a1" } as const;
    expect(filterForProject(sweep, runs, "b", EMPTY_TREE)).toEqual({ kind: "sweep", name: "b-new" });
    expect(filterForProject(sweep, runs, "a", EMPTY_TREE)).toBe(sweep);
    expect(filterForProject(sweep, runs, null, EMPTY_TREE)).toBe(sweep);
    expect(filterForProject(sweep, runs, "z", EMPTY_TREE)).toEqual(ALL_RUNS);
    expect(filterForProject(sweep, undefined, "b", EMPTY_TREE)).toBe(sweep); // runs still loading
    const tag = { kind: "tag", name: "t" } as const;
    expect(filterForProject(tag, runs, "b", EMPTY_TREE)).toBe(tag);
    expect(filterForProject({ kind: "nosweep" }, runs, "a", EMPTY_TREE)).toEqual({ kind: "sweep", name: "a1" });
    const both = treeFilter([sweep, { kind: "sweep", name: "b-old" }]);
    expect(filterForProject(both, runs, "b", EMPTY_TREE)).toBe(both); // one of them has runs in b
  });
});
