// @vitest-environment happy-dom
import { useRef, useState } from "react";
import { act, createEvent, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, test, vi } from "vitest";
import type { Group, Run, RunStatus, SweepRow } from "../api/types";
import { ALL_RUNS, type FilterChange, type RunFilter, type TreeItem } from "../lib/runFilters";
import { buildSweepTree, type SweepTree } from "../lib/sweepTree";
import { fakeApi, HttpError } from "../test/fakeApi";
import { bareServerInfo, runRow, serverInfo } from "../test/fixtures";
import { renderAt } from "../test/render";
import { Sidebar } from "./Sidebar";

function row(id: string, status: RunStatus, annotations: Partial<Run["annotations"]> = {}, sweep: string | null = null): Run {
  const r = runRow(id, id);
  return { ...r, status, sweep, annotations: { ...r.annotations, ...annotations } };
}

const group = (id: number, name: string, parent_id: number | null = null, description = ""): Group =>
  ({ id, name, description, parent_id });
const sweepRow = (name: string, group_id: number | null, description = ""): SweepRow => ({ name, group_id, description, takeaway: "" });

const runs = [
  row("grid/proj_a/1", "failed", { favorite: true, tags: ["tag_a"] }, "sweep_a"),
  row("grid/proj_a/2", "finished"),
  row("grid/proj_b/3", "failed", { tags: ["tag_b"] }, "sweep_b"),
  row("grid/proj_b/4", "running"),
];
const tree = buildSweepTree(
  [group(1, "group_a"), group(2, "group_b")],
  [sweepRow("sweep_a", 1), sweepRow("sweep_b", 2)],
);
const tags = [
  { name: "tag_a", count: 1 },
  { name: "tag_b", count: 1 },
];

interface Options {
  active?: RunFilter;
  counted?: Run[]; // the runs left after hiding and the search; all of them by default
  all?: Run[]; // every run; `runs` by default
  sweepTree?: SweepTree; // `tree` by default
  treeStatus?: "loading" | "failed" | "ready";
  follow?: boolean; // a selection becomes the active filter, as in the app
  draggedRuns?: Run[] | null; // runs being dragged from the table
}

function renderSidebar(project: string | null, options: Options = {}) {
  const { active = ALL_RUNS, all = runs, counted = all, sweepTree = tree, treeStatus, follow = false, draggedRuns = null } = options;
  const onSelect = vi.fn();
  const onSelectProject = vi.fn();
  const Following = () => {
    const [current, setCurrent] = useState(active);
    // The latest URL, as in the app: an updater sees the previous selection also when the
    // sidebar was not rendered again in between.
    const latest = useRef(active);
    return sidebarWith(current, (change) => {
      const filter = typeof change === "function" ? change(latest.current) : change;
      latest.current = filter;
      onSelect(filter);
      if (follow) setCurrent(filter);
    });
  };
  const sidebarWith = (activeNow: RunFilter, select: (change: FilterChange) => void) => (
    <Sidebar
      runs={counted}
      allRuns={all}
      tree={sweepTree}
      treeStatus={treeStatus}
      tags={tags}
      project={project}
      onSelectProject={onSelectProject}
      active={activeNow}
      onSelect={select}
      statuses={[]}
      onToggleStatus={() => {}}
      feedback={{ report: () => {}, clear: () => {} }}
      deletedCount={0}
      draggedRuns={draggedRuns}
    />
  );
  const result = renderAt("/", { "/": <Following /> });
  return { onSelect, onSelectProject, unmount: result.unmount };
}

/** The sidebar row labelled `label`, or null when it is not listed. */
const item = (label: string) => {
  const span = within(screen.getByRole("navigation")).queryByText(label, { selector: ".label" });
  return span?.closest<HTMLElement>(".sidebar-row") ?? null;
};
const count = (label: string) => item(label)?.querySelector(".count")?.textContent;
const clickRow = (label: string) => userEvent.click(item(label)?.querySelector(".sidebar-item") as HTMLElement);
/** The "+" at the Sweeps heading (the Projects heading has one too). */
const sweepsPlus = () =>
  within(screen.getByRole("heading", { name: "Sweeps" }).parentElement as HTMLElement).getByRole("button", { name: "+" });
/** The labels of the Sweeps section's rows, top to bottom. */
const treeLabels = () => [...document.querySelectorAll(".sweep-tree .sidebar-row .label")].map((l) => l.textContent);
/** Opens the "⋯" menu of a row; returns its panel. */
async function openMenu(label: string) {
  await userEvent.click(within(item(label) as HTMLElement).getByRole("button", { name: "⋯" }));
  return document.querySelector(".popover-panel") as HTMLElement;
}

beforeEach(() => localStorage.clear());

describe("Sidebar", () => {
  test("sections in order: Projects, Views, Status, Sweeps, Tags, Trash", () => {
    renderSidebar(null);
    const headings = screen.getAllByRole("heading").map((h) => h.textContent);
    expect(headings).toEqual(["Projects", "Views", "Status", "Sweeps", "Tags", "Trash"]);
  });

  test("sweeps: those of the project, newest run first, with counts; a click selects one", async () => {
    const swept = (id: string, sweep: string | null, started: string): Run => ({ ...row(id, "finished"), sweep, started });
    const all = [
      swept("grid/proj_a/1", "grid", "2026-11-17T10:00:00"),
      swept("grid/proj_a/2", "grid", "2026-11-18T10:00:00"),
      swept("grid/proj_a/3", "ablations", "2026-11-17T12:00:00"),
      swept("grid/proj_a/4", null, "2026-11-19T10:00:00"),
      swept("grid/proj_b/5", "other", "2026-11-20T10:00:00"),
    ];
    const { onSelect } = renderSidebar("proj_a", { all, sweepTree: buildSweepTree([], []) });
    expect(treeLabels()).toEqual(["grid", "ablations", "No sweep"]); // grid's newest run is newer; proj_b's sweep is not listed
    expect(count("grid")).toBe("2");
    await clickRow("grid");
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "sweep", name: "grid" });
  });

  test("a sweep row's tooltip is its name, then its newest job-script description, then its own", () => {
    const swept = (id: string, sweep: string, text: string | null, started: string): Run =>
      ({ ...row(id, "finished"), sweep, sweep_description: text, started });
    const all = [
      swept("grid/proj_a/1", "grid", "first idea", "2026-11-17T10:00:00"),
      swept("grid/proj_a/2", "grid", "more seeds", "2026-11-18T10:00:00"),
      swept("grid/proj_a/3", "ablations", null, "2026-11-17T12:00:00"),
      swept("grid/proj_a/4", "manual", null, "2026-11-17T12:00:00"),
    ];
    const sweepTree = buildSweepTree([], [sweepRow("grid", null, "the grid"), sweepRow("manual", null, "by hand")]);
    renderSidebar("proj_a", { all, sweepTree });
    const title = (name: string) => item(name)?.querySelector(".sidebar-item")?.getAttribute("title");
    expect(title("grid")).toBe("grid\nmore seeds\nthe grid");
    expect(title("manual")).toBe("manual\nby hand");
    expect(title("ablations")).toBe("ablations");
  });

  test("the active sweep stays listed without runs", () => {
    renderSidebar("proj_a", { active: { kind: "sweep", name: "gone" } });
    expect(count("gone")).toBe("0");
    expect(item("gone")?.classList.contains("active")).toBe(true);
  });

  test("no sweeps and no groups says none", () => {
    renderSidebar("proj_c");
    expect(document.querySelector(".sweep-tree")?.textContent).toBe("none");
  });

  test("all projects: everything counts all runs and every group and tag is listed", () => {
    renderSidebar(null);
    expect(count("All projects")).toBe("4");
    expect(count("proj_a")).toBe("2");
    expect(count("proj_b")).toBe("2");
    expect(count("All runs")).toBe("4");
    expect(count("failed")).toBe("2");
    expect(count("group_b")).toBe("1");
    expect(count("tag_b")).toBe("1");
    expect(item("All projects")?.classList.contains("active")).toBe(true);
  });

  test("the timed-out filter names the job system of its runs' source", async () => {
    fakeApi({ "/server/info": () => serverInfo() });
    renderSidebar(null, { all: [row("grid/proj_a/1", "timeout")] });
    const button = () => item("timed out")!.querySelector(".sidebar-item")!;
    await waitFor(() => expect(button().getAttribute("title")).toMatch(/^Slurm ended the job at its time limit/));
  });

  test("the timed-out filter of runs without a launcher names no job system", async () => {
    let answered = false;
    fakeApi({ "/server/info": () => ((answered = true), bareServerInfo()) });
    renderSidebar(null, { all: [row("local/proj_a/1", "timeout")] });
    await waitFor(() => expect(answered).toBe(true));
    const title = item("timed out")!.querySelector(".sidebar-item")!.getAttribute("title");
    expect(title).toMatch(/^The scheduler ended the job at its time limit/);
    expect(title).not.toContain("Slurm");
  });

  test("with a project selected, views, statuses, groups and tags count only its runs", () => {
    renderSidebar("proj_a");
    expect(count("All projects")).toBe("4");
    expect(count("proj_a")).toBe("2");
    expect(count("proj_b")).toBe("2");
    expect(count("All runs")).toBe("2");
    expect(count("★ Favorites")).toBe("1");
    expect(count("failed")).toBe("1");
    expect(count("finished")).toBe("1");
    expect(item("running")).toBeNull();
    expect(count("group_a")).toBe("1");
    expect(count("tag_a")).toBe("1");
    expect(item("proj_a")?.classList.contains("active")).toBe(true);
    expect(item("All projects")?.classList.contains("active")).toBe(false);
    expect(item("All runs")?.classList.contains("active")).toBe(true);
  });

  test("groups and tags without a run in the selected project are not listed, unless active", () => {
    renderSidebar("proj_a");
    expect(item("group_b")).toBeNull();
    expect(item("tag_b")).toBeNull();
  });

  test("a group or tag whose runs in the project the search leaves out stays listed, with 0", () => {
    renderSidebar("proj_a", { counted: [runs[1], runs[2], runs[3]] });
    expect(count("group_a")).toBe("0");
    expect(count("tag_a")).toBe("0");
    expect(item("group_b")).toBeNull();
  });

  test("a group whose only run in the project is hidden stays listed", () => {
    const hidden = row("grid/proj_b/5", "finished", { hidden: true }, "sweep_a");
    renderSidebar("proj_b", { all: [...runs, hidden], counted: runs });
    expect(count("group_a")).toBe("0");
    expect(count("group_b")).toBe("1");
  });

  test("the active tag or group stays listed with no run in the project", () => {
    renderSidebar("proj_a", { active: { kind: "tag", name: "tag_b" } });
    expect(count("tag_b")).toBe("0");
    expect(item("tag_b")?.classList.contains("active")).toBe(true);
    expect(item("All runs")?.classList.contains("active")).toBe(false);
  });

  test("the active project stays listed when it has no runs", () => {
    renderSidebar("gone");
    expect(count("gone")).toBe("0");
    expect(count("All runs")).toBe("0");
  });

  test("clicking a project selects it; All projects selects none", async () => {
    const { onSelect, onSelectProject } = renderSidebar("proj_a", { active: { kind: "tag", name: "tag_a" } });
    await clickRow("proj_b");
    expect(onSelectProject).toHaveBeenLastCalledWith("proj_b");
    await clickRow("All projects");
    expect(onSelectProject).toHaveBeenLastCalledWith(null);
    expect(onSelect).not.toHaveBeenCalled();
  });
});

describe("Sidebar sweep tree", () => {
  // push-bonus ⊃ classifier ⊃ clf-box; push-bonus ⊃ seeds; lambda (under push-bonus) holds a
  // sweep with runs only in proj_b; other is a second top-level group.
  const groups = [
    group(1, "push-bonus", null, "reward a push"),
    group(2, "classifier", 1),
    group(3, "lambda", 1),
    group(4, "other"),
  ];
  const sweeps = [sweepRow("clf-box", 2), sweepRow("seeds", 1), sweepRow("lam-a", 3), sweepRow("other-sweep", 4)];
  const swept = (id: string, sweep: string | null, change: Partial<Run> = {}): Run => ({ ...row(id, "finished"), sweep, ...change });
  const treeRuns = [
    swept("grid/proj_a/1", "clf-box", { started: "2026-11-18T10:00:00" }),
    swept("grid/proj_a/2", "clf-box", { started: "2026-11-18T10:00:00" }),
    swept("grid/proj_a/3", "clf-box", { started: "2026-11-18T10:00:00" }),
    swept("grid/proj_a/4", "seeds", { started: "2026-11-19T10:00:00", sweep_by_hand: true }),
    swept("grid/proj_a/5", "seeds", { started: "2026-11-19T10:00:00", sweep_by_hand: true }),
    swept("grid/proj_a/6", "loose", { started: "2026-11-17T10:00:00" }),
    swept("grid/proj_a/7", null),
    swept("grid/proj_b/8", "other-sweep"),
    swept("grid/proj_b/9", "lam-a"),
  ];
  const sweepTree = buildSweepTree(groups, sweeps);
  const renderTree = (project: string | null, options: Options = {}) =>
    renderSidebar(project, { all: treeRuns, sweepTree, ...options });

  test("groups nest and count the sweeps below them", () => {
    renderTree("proj_a");
    // lambda's and other's sweeps have no runs in proj_a: neither is listed
    expect(treeLabels()).toEqual(["push-bonus", "classifier", "clf-box", "seeds", "loose", "No sweep"]);
    expect(count("push-bonus")).toBe("5"); // clf-box 3 + seeds 2
    expect(count("classifier")).toBe("3");
    expect(count("clf-box")).toBe("3");
    expect(count("seeds")).toBe("2");
    expect(item("push-bonus")?.style.paddingLeft).toBe("0px");
    expect(item("classifier")?.style.paddingLeft).toBe("12px");
    expect(item("clf-box")?.style.paddingLeft).toBe("24px");
    expect(item("push-bonus")?.querySelector(".sidebar-item")?.getAttribute("title")).toBe("push-bonus\nreward a push");
    expect(item("classifier")?.querySelector(".sidebar-item")?.getAttribute("title")).toBe("classifier");
  });

  test("a click on a group selects it", async () => {
    const { onSelect } = renderTree("proj_a");
    await clickRow("classifier");
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "group", id: 2 });
  });

  test("group counts only the selected project's runs", () => {
    const multi = [
      swept("grid/proj_a/1", "multi"),
      swept("grid/proj_a/2", "multi"),
      swept("grid/proj_b/3", "multi"),
    ];
    const t = buildSweepTree([group(5, "g")], [sweepRow("multi", 5)]);
    const first = renderSidebar("proj_a", { all: multi, sweepTree: t });
    expect(count("g")).toBe("2");
    first.unmount();
    const second = renderSidebar("proj_b", { all: multi, sweepTree: t });
    expect(count("g")).toBe("1");
    second.unmount();
    renderSidebar("proj_c", { all: multi, sweepTree: t });
    expect(item("g")).toBeNull();
  });

  test("an empty group is listed", () => {
    const t = buildSweepTree([...groups, group(9, "fresh"), group(10, "fresh-child", 9)], sweeps);
    const first = renderSidebar("proj_a", { all: treeRuns, sweepTree: t });
    expect(count("fresh")).toBe("0");
    expect(count("fresh-child")).toBe("0");
    first.unmount();
    renderSidebar("proj_c", { all: treeRuns, sweepTree: t });
    expect(treeLabels()).toEqual(["fresh", "fresh-child"]);
  });

  test("an empty group under a group without runs in the project is listed, and so is its parent", () => {
    const t = buildSweepTree([...groups, group(9, "fresh", 3)], sweeps); // lambda's sweep has no runs in proj_a
    renderTree("proj_a", { sweepTree: t });
    expect(treeLabels().slice(0, 5)).toEqual(["push-bonus", "classifier", "clf-box", "lambda", "fresh"]);
  });

  test("a group whose parent is gone is listed at the top level", () => {
    const t = buildSweepTree([group(9, "lost", 99)], []);
    renderSidebar("proj_a", { all: treeRuns, sweepTree: t });
    expect(count("lost")).toBe("0");
    expect(item("lost")?.style.paddingLeft).toBe("0px");
  });

  test("a group whose sweeps have no runs at all is listed as empty", () => {
    // "Clear sweep" on every run of a filed hand-set sweep leaves its row, without runs
    const t = buildSweepTree([...groups, group(9, "cleared")], [...sweeps, sweepRow("dead", 9)]);
    renderTree("proj_a", { sweepTree: t });
    expect(count("cleared")).toBe("0");
    expect(item("dead")).toBeNull();
    expect(item("lambda")).toBeNull(); // its sweep has runs, in proj_b
  });

  test("labels line up with the other sections: the toggle sits in the indent, sweeps get none", () => {
    renderTree("proj_a");
    const toggle = (label: string) => item(label)?.querySelector<HTMLElement>(".tree-toggle");
    expect(toggle("push-bonus")?.style.left).toBe("-12px"); // left of the row, in the sidebar's padding
    expect(toggle("classifier")?.style.left).toBe("0px");
    for (const label of ["clf-box", "seeds", "loose", "No sweep"]) expect(toggle(label)).toBeNull();
    expect(item("seeds")?.style.paddingLeft).toBe("12px");
    expect(item("No sweep")?.style.paddingLeft).toBe("0px");
  });

  test("collapsing hides the children and is remembered", async () => {
    const { unmount } = renderTree("proj_a");
    const toggle = within(item("push-bonus") as HTMLElement).getByRole("button", { name: "Collapse push-bonus" });
    expect(toggle.textContent).toBe("▾");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    await userEvent.click(toggle);
    expect(item("classifier")).toBeNull();
    expect(item("clf-box")).toBeNull();
    expect(item("seeds")).toBeNull();
    expect(count("push-bonus")).toBe("5");
    expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[1]");
    unmount();
    renderTree("proj_a");
    expect(item("classifier")).toBeNull();
    const expand = within(item("push-bonus") as HTMLElement).getByRole("button", { name: "Expand push-bonus" });
    expect(expand.textContent).toBe("▸");
    expect(expand.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(expand);
    expect(count("clf-box")).toBe("3");
    expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[]");
  });

  test("clicking a group's name selects it and closes it; a second click opens it", async () => {
    const { onSelect } = renderTree("proj_a");
    await clickRow("classifier");
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "group", id: 2 });
    expect(item("clf-box")).toBeNull();
    expect(item("seeds")?.style.paddingLeft).toBe("12px"); // the sibling stays
    expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[2]");
    await clickRow("classifier");
    expect(count("clf-box")).toBe("3");
    expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[]");
  });

  test("clicking a closed group's name opens it", async () => {
    localStorage.setItem("tracker.collapsedGroups", "[2]");
    const { onSelect } = renderTree("proj_a");
    expect(item("clf-box")).toBeNull();
    await clickRow("classifier");
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "group", id: 2 });
    expect(count("clf-box")).toBe("3");
    expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[]");
  });

  test("clicking a group that holds the active sweep selects and closes it", async () => {
    renderTree("proj_a", { active: { kind: "sweep", name: "clf-box" }, follow: true });
    expect(item("clf-box")).not.toBeNull();
    await clickRow("classifier");
    expect(item("classifier")?.classList.contains("active")).toBe(true);
    expect(item("clf-box")).toBeNull();
  });

  test("the toggle still opens and closes without selecting", async () => {
    const { onSelect } = renderTree("proj_a");
    await userEvent.click(within(item("classifier") as HTMLElement).getByRole("button", { name: "Collapse classifier" }));
    expect(item("clf-box")).toBeNull();
    await userEvent.click(within(item("classifier") as HTMLElement).getByRole("button", { name: "Expand classifier" }));
    expect(item("clf-box")).not.toBeNull();
    expect(onSelect).not.toHaveBeenCalled();
  });

  test("two changes before a re-render both persist", () => {
    renderTree("proj_a");
    const toggle = (name: string) => within(item(name) as HTMLElement).getByRole("button", { name: `Collapse ${name}` });
    const [a, b] = [toggle("push-bonus"), toggle("classifier")];
    act(() => {
      fireEvent.click(b);
      fireEvent.click(a);
    });
    expect(JSON.parse(localStorage.getItem("tracker.collapsedGroups") ?? "[]").sort()).toEqual([1, 2]);
  });

  test("the active sweep's groups stay open", () => {
    localStorage.setItem("tracker.collapsedGroups", "[1,2]");
    renderTree("proj_a", { active: { kind: "sweep", name: "clf-box" } });
    expect(item("clf-box")?.classList.contains("active")).toBe(true);
    expect(count("seeds")).toBe("2");
  });

  test("the active group's parents stay open; the group itself can be collapsed", () => {
    localStorage.setItem("tracker.collapsedGroups", "[1,2]");
    renderTree("proj_a", { active: { kind: "group", id: 2 } });
    expect(item("classifier")?.classList.contains("active")).toBe(true);
    expect(item("clf-box")).toBeNull();
  });

  describe("selecting several", () => {
    // Shown top to bottom: push-bonus, classifier, clf-box, seeds, loose, No sweep
    const button = (label: string) => item(label)?.querySelector(".sidebar-item") as HTMLElement;
    const ctrl = (label: string) => fireEvent.click(button(label), { ctrlKey: true });
    const withKey = (key: "shiftKey" | "metaKey", label: string) => fireEvent.click(button(label), { [key]: true });
    const sw = (name: string) => ({ kind: "sweep", name }) as const;
    const grp = (id: number) => ({ kind: "group", id }) as const;

    test("ctrl-click adds a sweep to the selection and removes it again", async () => {
      const { onSelect } = renderTree("proj_a", { active: sw("clf-box"), follow: true });
      ctrl("seeds");
      expect(onSelect).toHaveBeenLastCalledWith({ kind: "tree", items: [sw("clf-box"), sw("seeds")] });
      ctrl("clf-box");
      expect(onSelect).toHaveBeenLastCalledWith(sw("seeds"));
    });

    test("meta-click works like ctrl-click", async () => {
      const { onSelect } = renderTree("proj_a", { active: sw("clf-box"), follow: true });
      withKey("metaKey", "seeds");
      expect(onSelect).toHaveBeenLastCalledWith({ kind: "tree", items: [sw("clf-box"), sw("seeds")] });
    });

    test("ctrl-click on the only selected row clears the selection", async () => {
      const { onSelect } = renderTree("proj_a", { active: sw("clf-box"), follow: true });
      ctrl("clf-box");
      expect(onSelect).toHaveBeenLastCalledWith({ kind: "all" });
    });

    test("shift-click selects the shown rows between the anchor and the clicked row", async () => {
      const { onSelect } = renderTree("proj_a", { follow: true });
      await clickRow("seeds");
      withKey("shiftKey", "No sweep");
      expect(onSelect).toHaveBeenLastCalledWith({ kind: "tree", items: [sw("seeds"), sw("loose"), { kind: "nosweep" }] });
    });

    test("shift-click skips the rows of a closed group", async () => {
      localStorage.setItem("tracker.collapsedGroups", "[2]");
      const { onSelect } = renderTree("proj_a", { follow: true });
      await clickRow("classifier"); // opens it
      await clickRow("classifier"); // closes it again; the anchor is classifier
      withKey("shiftKey", "seeds");
      expect(onSelect).toHaveBeenLastCalledWith({ kind: "tree", items: [grp(2), sw("seeds")] });
    });

    test("ctrl-shift-click adds the range", async () => {
      const { onSelect } = renderTree("proj_a", { follow: true });
      await clickRow("loose");
      ctrl("clf-box");
      fireEvent.click(button("seeds"), { ctrlKey: true, shiftKey: true });
      const last = onSelect.mock.calls.at(-1)![0];
      expect(last.kind).toBe("tree");
      expect(last.items).toEqual([sw("loose"), sw("clf-box"), sw("seeds")]);
    });

    test("ctrl-shift-click on a selected row keeps the range selected", async () => {
      const { onSelect } = renderTree("proj_a", { follow: true });
      await clickRow("clf-box");
      ctrl("seeds"); // anchor is seeds; selected: clf-box, seeds
      fireEvent.click(button("clf-box"), { ctrlKey: true, shiftKey: true });
      const last = onSelect.mock.calls.at(-1)![0];
      expect(last).toEqual({ kind: "tree", items: [sw("clf-box"), sw("seeds")] });
    });

    test("two ctrl-clicks before the sidebar renders again both count", () => {
      const { onSelect } = renderTree("proj_a"); // not following: no re-render between the clicks
      ctrl("clf-box");
      ctrl("seeds");
      expect(onSelect).toHaveBeenLastCalledWith({ kind: "tree", items: [sw("clf-box"), sw("seeds")] });
    });

    test("shift-click with the anchor in a closed group selects only that row and does not open or close", async () => {
      const { onSelect } = renderTree("proj_a", { follow: true });
      ctrl("clf-box"); // anchor is clf-box
      ctrl("clf-box"); // unselected again, so classifier can be closed
      await userEvent.click(screen.getByRole("button", { name: "Collapse classifier" }));
      expect(item("clf-box")).toBeNull();
      expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[2]");
      withKey("shiftKey", "seeds");
      expect(onSelect).toHaveBeenLastCalledWith(sw("seeds"));
      expect(item("clf-box")).toBeNull();
      expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[2]");
    });

    test("shift-click without an anchor selects only that row", async () => {
      const { onSelect } = renderTree("proj_a", { active: sw("clf-box"), follow: true });
      withKey("shiftKey", "seeds");
      expect(onSelect).toHaveBeenLastCalledWith(sw("seeds"));
    });

    test("shift-click on a group without an anchor selects only it and does not open or close it", () => {
      const { onSelect } = renderTree("proj_a", { follow: true });
      withKey("shiftKey", "classifier");
      expect(onSelect).toHaveBeenLastCalledWith(grp(2));
      expect(item("clf-box")).not.toBeNull();
      expect(localStorage.getItem("tracker.collapsedGroups")).toBeNull();
    });

    test("ctrl-click on a group does not open or close it", async () => {
      const { onSelect } = renderTree("proj_a", { follow: true });
      ctrl("classifier");
      expect(onSelect).toHaveBeenLastCalledWith(grp(2));
      expect(item("clf-box")).not.toBeNull();
      expect(localStorage.getItem("tracker.collapsedGroups")).toBeNull(); // nothing was opened or closed
    });

    test("a plain click on the only selected sweep keeps it selected", async () => {
      const { onSelect } = renderTree("proj_a", { active: sw("seeds"), follow: true });
      await clickRow("seeds");
      expect(onSelect).toHaveBeenLastCalledWith(sw("seeds"));
    });

    test("every selected row is highlighted and the groups around every selected item stay open", () => {
      localStorage.setItem("tracker.collapsedGroups", "[1,2]");
      renderTree("proj_a", { active: { kind: "tree", items: [sw("clf-box"), sw("loose"), { kind: "nosweep" }] } });
      for (const label of ["clf-box", "loose", "No sweep"]) expect(item(label)?.classList.contains("active")).toBe(true);
      expect(item("seeds")?.classList.contains("active")).toBe(false);
      expect(item("classifier")).not.toBeNull();
    });

    test("a selected sweep with no runs in the project and a selected empty group stay listed", () => {
      const t = buildSweepTree([...groups, group(9, "fresh")], [...sweeps, sweepRow("gone", 4)]);
      renderTree("proj_a", { sweepTree: t, active: { kind: "tree", items: [sw("gone"), grp(9)] } });
      expect(item("gone")?.classList.contains("active")).toBe(true);
      expect(item("fresh")?.classList.contains("active")).toBe(true);
    });

    test("ctrl-click on a tag acts as a plain click", async () => {
      const { onSelect } = renderSidebar("proj_a", { follow: true });
      ctrl("tag_a");
      expect(onSelect).toHaveBeenLastCalledWith({ kind: "tag", name: "tag_a" });
    });
  });

  test("No sweep counts runs without a sweep", async () => {
    const { onSelect, unmount } = renderTree("proj_a");
    expect(count("No sweep")).toBe("1");
    await clickRow("No sweep");
    expect(onSelect).toHaveBeenLastCalledWith({ kind: "nosweep" });
    unmount();
    const second = renderTree("proj_b"); // every run of proj_b has a sweep
    expect(item("No sweep")).toBeNull();
    second.unmount();
    renderTree("proj_b", { active: { kind: "nosweep" } });
    expect(count("No sweep")).toBe("0");
    expect(item("No sweep")?.classList.contains("active")).toBe(true);
  });

  test("Move to… leaves out the group and its descendants", async () => {
    renderTree(null);
    const panel = await openMenu("push-bonus");
    await userEvent.click(within(panel).getByRole("button", { name: "Move to…" }));
    const choices = within(panel).getAllByRole("button").map((b) => b.textContent);
    expect(choices).toEqual(["Top level", "other"]);
    expect(within(panel).getByRole("button", { name: "Top level" })).toHaveProperty("disabled", true);
    expect(within(panel).getByRole("button", { name: "other" })).toHaveProperty("disabled", false);
  });

  test("Move to… for a sweep lists every group indented; its own group is disabled; a pick files it", async () => {
    const api = fakeApi({ "PATCH /sweeps": () => sweepRow("clf-box", 4) });
    renderTree(null);
    const panel = await openMenu("clf-box");
    await userEvent.click(within(panel).getByRole("button", { name: "Move to…" }));
    const choices = within(panel).getAllByRole("button");
    expect(choices.map((b) => b.textContent)).toEqual(["Top level", "other", "push-bonus", "classifier", "lambda"]);
    expect(choices.map((b) => b.style.paddingLeft)).toEqual(["", "", "", "18px", "18px"]);
    expect(choices.map((b) => (b as HTMLButtonElement).disabled)).toEqual([false, false, false, true, false]);
    await userEvent.click(within(panel).getByRole("button", { name: "other" }));
    await waitFor(() => expect(api.requests.some((r) => r.method === "PATCH")).toBe(true));
    expect(api.requests.find((r) => r.method === "PATCH")).toMatchObject({ path: "/sweeps", body: { name: "clf-box", group_id: 4 } });
  });

  test("Rename is disabled for a sweep with job-script runs", async () => {
    renderTree(null);
    let panel = await openMenu("clf-box");
    const rename = within(panel).getByRole("button", { name: "Rename" });
    expect(rename).toHaveProperty("disabled", true);
    expect(rename.getAttribute("title")).toBe("Runs of this sweep have it from their job; that name cannot change.");
    await userEvent.keyboard("{Escape}");
    panel = await openMenu("seeds"); // set by hand only
    expect(within(panel).getByRole("button", { name: "Rename" })).toHaveProperty("disabled", false);
  });

  test("renaming the active sweep selects it under its new name", async () => {
    fakeApi({ "POST /sweeps/rename": () => [sweepRow("seeds-2", 1)] });
    const { onSelect } = renderTree("proj_a", { active: { kind: "sweep", name: "seeds" } });
    const panel = await openMenu("seeds");
    await userEvent.click(within(panel).getByRole("button", { name: "Rename" }));
    const name = within(panel).getByRole("textbox", { name: "Name" });
    await userEvent.clear(name);
    await userEvent.type(name, "seeds-2");
    await userEvent.click(within(panel).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSelect).toHaveBeenLastCalledWith({ kind: "sweep", name: "seeds-2" }));
  });

  test("deleting a group asks first, saying what moves", async () => {
    const api = fakeApi({ "DELETE /groups/2": () => undefined });
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    const { onSelect } = renderTree("proj_a", { active: { kind: "group", id: 2 } });
    const panel = await openMenu("classifier");
    await userEvent.click(within(panel).getByRole("button", { name: "Delete…" }));
    expect(confirm).toHaveBeenCalledWith(
      'Delete the group "classifier"?\n\nIts subgroups and sweeps move up one level; no runs are touched.',
    );
    await waitFor(() => expect(onSelect).toHaveBeenLastCalledWith(ALL_RUNS));
    expect(api.requests.map((r) => `${r.method} ${r.path}`)).toContain("DELETE /groups/2");
  });

  test("the + at the heading creates a top-level group", async () => {
    const api = fakeApi({ "POST /groups": () => group(11, "new-one") });
    renderTree("proj_a");
    await userEvent.click(sweepsPlus());
    const panel = document.querySelector(".popover-panel") as HTMLElement;
    await userEvent.type(within(panel).getByRole("textbox", { name: "Name" }), "new-one");
    await userEvent.click(within(panel).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(api.requests.some((r) => r.method === "POST")).toBe(true));
    expect(api.requests.find((r) => r.method === "POST")?.body).toEqual({ name: "new-one", description: "", parent_id: null });
  });

  test("New subgroup… creates a group inside", async () => {
    const api = fakeApi({ "POST /groups": () => group(11, "sub", 1) });
    renderTree("proj_a");
    const panel = await openMenu("push-bonus");
    await userEvent.click(within(panel).getByRole("button", { name: "New subgroup…" }));
    await userEvent.type(within(panel).getByRole("textbox", { name: "Name" }), "sub");
    await userEvent.click(within(panel).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(api.requests.some((r) => r.method === "POST")).toBe(true));
    expect(api.requests.find((r) => r.method === "POST")?.body).toEqual({ name: "sub", description: "", parent_id: 1 });
  });

  test("a new subgroup of a collapsed group opens the group", async () => {
    localStorage.setItem("tracker.collapsedGroups", "[1,4]");
    fakeApi({ "POST /groups": () => group(11, "sub", 1) });
    renderTree(null);
    expect(item("classifier")).toBeNull();
    const panel = await openMenu("push-bonus");
    await userEvent.click(within(panel).getByRole("button", { name: "New subgroup…" }));
    await userEvent.type(within(panel).getByRole("textbox", { name: "Name" }), "sub");
    await userEvent.click(within(panel).getByRole("button", { name: "Create" }));
    await waitFor(() => expect(count("classifier")).toBe("3"));
    expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[4]");
  });

  test("while the groups load or when they fail, the section says so instead of the tree", () => {
    const first = renderTree("proj_a", { treeStatus: "loading" });
    expect(document.querySelector(".sweep-tree")?.textContent).toBe("loading…");
    expect(screen.getByRole("heading", { name: "Sweeps" })).toBeTruthy();
    expect(sweepsPlus()).toBeTruthy();
    first.unmount();
    renderTree("proj_a", { treeStatus: "failed" });
    expect(screen.getByRole("alert").textContent).toBe("Could not load the groups and sweeps.");
    expect(item("clf-box")).toBeNull();
    expect(screen.getByRole("heading", { name: "Sweeps" })).toBeTruthy();
  });

  describe("drag and drop", () => {
    // With all projects every group is listed: other ⊃ other-sweep; push-bonus ⊃ classifier ⊃
    // clf-box, lambda ⊃ lam-a, seeds; then loose and No sweep at the top level.
    /** A stub `DataTransfer` of a drag the tree started: happy-dom's drag events carry none. */
    const ITEM_TYPE = "application/x-tracker-item";
    const dataTransfer = (types = [ITEM_TYPE]) => ({ setData() {}, types, effectAllowed: "", dropEffect: "" });
    const row = (label: string) => item(label) as HTMLElement;
    const dragFrom = (label: string) => fireEvent.dragStart(row(label), { dataTransfer: dataTransfer() });
    /** Drags over `el` (enter, then over); returns whether it takes the drop (dragover prevented). */
    const dragOver = (el: Element) => {
      fireEvent.dragEnter(el, { dataTransfer: dataTransfer() });
      return !fireEvent.dragOver(el, { dataTransfer: dataTransfer() });
    };
    const dropOn = (el: Element) => fireEvent.drop(el, { dataTransfer: dataTransfer() });
    /** dragleave from `el` into `to` (happy-dom's drag events drop `relatedTarget`). */
    const dragLeave = (el: Element, to: Element | null) => {
      const event = createEvent.dragLeave(el);
      Object.defineProperty(event, "relatedTarget", { value: to });
      fireEvent(el, event);
    };
    const heading = () => screen.getByRole("heading", { name: "Sweeps" });
    const isTarget = (el: Element | null) => el?.classList.contains("drop-target") ?? false;
    const END = "Drop here for the top level";
    const changes = (api: ReturnType<typeof fakeApi>) => api.requests.filter((r) => r.method !== "GET");

    test("dropping a sweep on a group files it", async () => {
      const api = fakeApi({ "POST /tree/move": () => undefined });
      renderTree(null);
      const data = { setData: vi.fn(), effectAllowed: "", dropEffect: "" };
      fireEvent.dragStart(row("loose"), { dataTransfer: data });
      expect(data.setData).toHaveBeenCalledWith(ITEM_TYPE, "loose");
      expect(dragOver(row("other"))).toBe(true);
      expect(isTarget(row("other"))).toBe(true);
      dropOn(row("other"));
      expect(isTarget(row("other"))).toBe(false);
      await waitFor(() => expect(changes(api)).toHaveLength(1));
      expect(changes(api)[0]).toMatchObject({ method: "POST", path: "/tree/move", body: { groups: [], sweeps: ["loose"], parent_id: 4 } });
    });

    test("a drop into a closed group opens it once the move is done", async () => {
      localStorage.setItem("tracker.collapsedGroups", "[4]");
      const api = fakeApi({ "POST /tree/move": () => undefined });
      renderTree(null);
      expect(item("other-sweep")).toBeNull();
      dragFrom("loose");
      dragOver(row("other"));
      dropOn(row("other"));
      await waitFor(() => expect(item("other-sweep")).not.toBeNull());
      expect(changes(api)).toHaveLength(1);
      expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[]");
    });

    test("a failed drop into a closed group leaves it closed", async () => {
      localStorage.setItem("tracker.collapsedGroups", "[4]");
      const api = fakeApi({ "POST /tree/move": () => { throw new HttpError(409, "refused"); } });
      renderTree(null);
      dragFrom("loose");
      dragOver(row("other"));
      dropOn(row("other"));
      await waitFor(() => expect(changes(api)).toHaveLength(1));
      await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
      expect(item("other-sweep")).toBeNull();
      expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[4]");
    });

    test("dropping a group on the Sweeps heading moves it to the top level", async () => {
      const api = fakeApi({ "POST /tree/move": () => undefined });
      renderTree(null);
      dragFrom("classifier");
      expect(dragOver(heading())).toBe(true); // over the heading's text counts as the heading
      expect(isTarget(heading().closest(".sidebar-heading"))).toBe(true);
      dropOn(heading());
      await waitFor(() => expect(changes(api)).toHaveLength(1));
      expect(changes(api)[0]).toMatchObject({ method: "POST", path: "/tree/move", body: { groups: [2], sweeps: [], parent_id: null } });
    });

    test("dropping a group on another group moves it there", async () => {
      const api = fakeApi({ "POST /tree/move": () => undefined });
      renderTree(null);
      dragFrom("lambda");
      expect(dragOver(row("other"))).toBe(true);
      dropOn(row("other"));
      await waitFor(() => expect(changes(api)).toHaveLength(1));
      expect(changes(api)[0]).toMatchObject({ method: "POST", path: "/tree/move", body: { groups: [3], sweeps: [], parent_id: 4 } });
    });

    test("the end strip shows only while dragging and moves to the top level", async () => {
      const api = fakeApi({ "POST /tree/move": () => undefined });
      renderTree(null);
      expect(screen.queryByText(END)).toBeNull();
      dragFrom("clf-box");
      const strip = screen.getByText(END);
      expect(dragOver(strip)).toBe(true);
      expect(isTarget(strip)).toBe(true);
      dropOn(strip);
      expect(screen.queryByText(END)).toBeNull();
      await waitFor(() => expect(changes(api)).toHaveLength(1));
      expect(changes(api)[0]).toMatchObject({ method: "POST", path: "/tree/move", body: { groups: [], sweeps: ["clf-box"], parent_id: null } });
    });

    test("a group cannot be dropped into itself or below itself", () => {
      const api = fakeApi({});
      renderTree(null);
      dragFrom("push-bonus");
      const refused = [row("push-bonus"), row("classifier"), row("lambda"), heading(), screen.getByText(END)];
      for (const el of refused) {
        expect(dragOver(el)).toBe(false); // push-bonus is at the top level already
        expect(isTarget(el) || isTarget(el.closest(".sidebar-heading"))).toBe(false);
      }
      for (const el of refused) dropOn(el);
      expect(changes(api)).toEqual([]);
    });

    test("a sweep is not dropped into its own group, nor on a sweep row", () => {
      const api = fakeApi({});
      renderTree(null);
      dragFrom("clf-box");
      for (const el of [row("classifier"), row("seeds"), row("No sweep")]) {
        expect(dragOver(el)).toBe(false);
        expect(isTarget(el)).toBe(false);
        dropOn(el);
      }
      expect(changes(api)).toEqual([]);
    });

    test("dragover on a group's toggle highlights the row", () => {
      renderTree(null);
      dragFrom("loose");
      const toggle = within(row("other")).getByRole("button", { name: "Collapse other" });
      expect(dragOver(toggle)).toBe(true);
      expect(isTarget(row("other"))).toBe(true);
      // From the toggle onto the row's name: still over the row.
      dragLeave(toggle, row("other").querySelector(".label"));
      expect(isTarget(row("other"))).toBe(true);
      // Off the row.
      dragLeave(row("other"), row("loose"));
      expect(isTarget(row("other"))).toBe(false);
    });

    test("dragend clears the drop state", () => {
      renderTree(null);
      dragFrom("loose");
      dragOver(row("other"));
      expect(isTarget(row("other"))).toBe(true);
      expect(screen.queryByText(END)).not.toBeNull();
      fireEvent.dragEnd(row("loose"), { dataTransfer: dataTransfer() });
      expect(isTarget(row("other"))).toBe(false);
      expect(screen.queryByText(END)).toBeNull();
      expect(dragOver(row("other"))).toBe(false); // no drag any more
    });

    test("holding over a closed group opens it after 500 ms", () => {
      localStorage.setItem("tracker.collapsedGroups", "[1]");
      vi.useFakeTimers();
      renderTree(null);
      expect(item("classifier")).toBeNull();
      dragFrom("loose");
      dragOver(row("push-bonus"));
      act(() => vi.advanceTimersByTime(300));
      dragOver(row("push-bonus")); // dragover repeats while the pointer is held there
      act(() => vi.advanceTimersByTime(199));
      expect(item("classifier")).toBeNull();
      act(() => vi.advanceTimersByTime(1));
      expect(item("classifier")).not.toBeNull();
      expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[]");
    });

    test("leaving before 500 ms does not open the group", () => {
      localStorage.setItem("tracker.collapsedGroups", "[1]");
      vi.useFakeTimers();
      renderTree(null);
      dragFrom("loose");
      dragOver(row("push-bonus"));
      act(() => vi.advanceTimersByTime(300));
      dragLeave(row("push-bonus"), row("loose"));
      act(() => vi.advanceTimersByTime(1000));
      expect(item("classifier")).toBeNull();
      // Nor when the drag ends there.
      dragOver(row("push-bonus"));
      fireEvent.dragEnd(row("loose"), { dataTransfer: dataTransfer() });
      act(() => vi.advanceTimersByTime(1000));
      expect(item("classifier")).toBeNull();
      expect(localStorage.getItem("tracker.collapsedGroups")).toBe("[1]");
    });

    test("a press in a row's menu does not drag the row, so its fields can select text", async () => {
      renderTree(null);
      const panel = await openMenu("seeds");
      await userEvent.click(within(panel).getByRole("button", { name: "Rename" }));
      fireEvent.mouseDown(within(panel).getByRole("textbox", { name: "Name" }));
      expect(row("seeds").getAttribute("draggable")).toBe("false");
      fireEvent.mouseDown(row("loose").querySelector(".label") as Element);
      expect(row("seeds").getAttribute("draggable")).toBe("true");
      expect(row("loose").getAttribute("draggable")).toBe("true");
    });

    test("a drag started inside a row (text in its menu's field) is not a drag of the row", async () => {
      renderTree(null);
      const panel = await openMenu("seeds");
      await userEvent.click(within(panel).getByRole("button", { name: "Rename" }));
      fireEvent.dragStart(within(panel).getByRole("textbox", { name: "Name" }), { dataTransfer: dataTransfer(["text/plain"]) });
      expect(screen.queryByText(END)).toBeNull();
      expect(dragOver(row("other"))).toBe(false);
    });

    test("only a drag of the tree's own items is taken, even while one is under way", () => {
      const api = fakeApi({});
      renderTree(null);
      dragFrom("loose");
      // Text or a file from elsewhere, over a group that would take "loose".
      const outside = () => ({ dataTransfer: dataTransfer(["text/plain", "Files"]) });
      fireEvent.dragEnter(row("other"), outside());
      expect(fireEvent.dragOver(row("other"), outside())).toBe(true);
      expect(isTarget(row("other"))).toBe(false);
      fireEvent.drop(row("other"), outside());
      expect(changes(api)).toEqual([]);
    });

    describe("moving the selection", () => {
      const sw = (name: string) => ({ kind: "sweep", name }) as const;
      const grp = (id: number) => ({ kind: "group", id }) as const;
      const selected = (...items: TreeItem[]) => ({ kind: "tree", items }) as RunFilter;
      const last = (api: ReturnType<typeof fakeApi>) => changes(api).at(-1);
      const move = () => fakeApi({ "POST /tree/move": () => undefined });

      test("dragging a selected row moves the whole selection", async () => {
        const api = move();
        renderTree(null, { active: selected(sw("loose"), grp(3), sw("seeds")) });
        dragFrom("loose");
        expect(dragOver(row("other"))).toBe(true);
        dropOn(row("other"));
        await waitFor(() => expect(changes(api)).toHaveLength(1));
        expect(last(api)).toMatchObject({ method: "POST", path: "/tree/move", body: { groups: [3], sweeps: ["loose", "seeds"], parent_id: 4 } });
      });

      test("a group of the selection that no longer exists is left out of a drag and of Move N items to…", async () => {
        const api = move();
        renderTree(null, { active: selected(sw("loose"), grp(99), sw("seeds")) });
        dragFrom("loose");
        expect(dragOver(row("other"))).toBe(true);
        dropOn(row("other"));
        await waitFor(() => expect(changes(api)).toHaveLength(1));
        expect(last(api)?.body).toEqual({ groups: [], sweeps: ["loose", "seeds"], parent_id: 4 });
        const panel = await openMenu("loose");
        await userEvent.click(within(panel).getByRole("button", { name: "Move 2 items to…" }));
        await userEvent.click(within(document.querySelector(".popover-panel") as HTMLElement).getByRole("button", { name: "push-bonus" }));
        await waitFor(() => expect(changes(api)).toHaveLength(2));
        expect(JSON.stringify(last(api)?.body)).not.toContain("99");
      });

      test("dragging an unselected row moves only it and leaves the selection", async () => {
        const api = move();
        const { onSelect } = renderTree(null, { active: selected(sw("loose"), sw("seeds")) });
        dragFrom("lam-a");
        dropOn(row("other"));
        await waitFor(() => expect(changes(api)).toHaveLength(1));
        expect(last(api)?.body).toEqual({ groups: [], sweeps: ["lam-a"], parent_id: 4 });
        expect(onSelect).not.toHaveBeenCalled();
      });

      test("dragging a group with a selected sweep inside sends only the group", async () => {
        const api = move();
        renderTree(null, { active: selected(grp(2), sw("clf-box")) });
        dragFrom("classifier");
        dropOn(row("other"));
        await waitFor(() => expect(changes(api)).toHaveLength(1));
        expect(last(api)?.body).toEqual({ groups: [2], sweeps: [], parent_id: 4 });
      });

      test('"No sweep" in the selection is not moved', async () => {
        const api = move();
        renderTree(null, { active: selected(sw("loose"), { kind: "nosweep" }) });
        dragFrom("loose");
        dropOn(row("other"));
        await waitFor(() => expect(changes(api)).toHaveLength(1));
        expect(last(api)?.body).toEqual({ groups: [], sweeps: ["loose"], parent_id: 4 });
      });

      test("a target inside a dragged group takes no drop", () => {
        const api = move();
        renderTree(null, { active: selected(grp(1), sw("loose")) });
        dragFrom("loose");
        expect(dragOver(row("other"))).toBe(true);
        dragFrom("push-bonus");
        expect(dragOver(row("classifier"))).toBe(false);
        dropOn(row("classifier"));
        expect(isTarget(row("classifier"))).toBe(false);
        expect(changes(api)).toHaveLength(0);
      });

      test("Move N items to… moves the selection", async () => {
        const api = move();
        renderTree(null, { active: selected(grp(2), sw("loose"), sw("clf-box")) });
        const panel = await openMenu("loose");
        expect(within(panel).queryByRole("button", { name: "Move to…" })).toBeNull();
        await userEvent.click(within(panel).getByRole("button", { name: "Move 2 items to…" }));
        const choices = within(document.querySelector(".popover-panel") as HTMLElement).getAllByRole("button").map((b) => b.textContent);
        expect(choices).toEqual(["Top level", "other", "push-bonus", "lambda"]); // not classifier (moved) or below it
        await userEvent.click(within(document.querySelector(".popover-panel") as HTMLElement).getByRole("button", { name: "other" }));
        await waitFor(() => expect(changes(api)).toHaveLength(1));
        expect(last(api)?.body).toEqual({ groups: [2], sweeps: ["loose"], parent_id: 4 });
      });

      test("Move 3 items to… reads the count, and Top level is disabled only if all are there", async () => {
        move();
        renderTree(null, { active: selected(sw("loose"), grp(1), grp(4)) });
        await userEvent.click(within(await openMenu("push-bonus")).getByRole("button", { name: "Move 3 items to…" }));
        const panel = document.querySelector(".popover-panel") as HTMLElement;
        expect(within(panel).getByRole("button", { name: "Top level" }).hasAttribute("disabled")).toBe(true);
      });

      test("Top level is offered when the moved items are in different places", async () => {
        move();
        renderTree(null, { active: selected(sw("loose"), sw("seeds")) });
        await userEvent.click(within(await openMenu("loose")).getByRole("button", { name: "Move 2 items to…" }));
        const panel = document.querySelector(".popover-panel") as HTMLElement;
        expect(within(panel).getByRole("button", { name: "Top level" }).hasAttribute("disabled")).toBe(false);
        expect(within(panel).getByRole("button", { name: "push-bonus" }).hasAttribute("disabled")).toBe(false);
      });

      test("with one movable item selected the menu reads Move to…", async () => {
        renderTree(null, { active: selected(sw("loose"), { kind: "nosweep" }) });
        expect(within(await openMenu("loose")).getByRole("button", { name: "Move to…" })).not.toBeNull();
      });

      test("a menu on an unselected row reads Move to…", async () => {
        renderTree(null, { active: selected(sw("loose"), sw("seeds")) });
        expect(within(await openMenu("lam-a")).getByRole("button", { name: "Move to…" })).not.toBeNull();
      });
    });

    test("No sweep is not draggable", () => {
      renderTree("proj_a");
      expect(item("No sweep")?.hasAttribute("draggable")).toBe(false);
      expect(item("clf-box")?.getAttribute("draggable")).toBe("true");
      expect(item("classifier")?.getAttribute("draggable")).toBe("true");
    });
  });

  describe("dropping runs from the table", () => {
    const RUNS_TYPE = "application/x-tracker-runs";
    const data = () => ({ setData() {}, types: [RUNS_TYPE], effectAllowed: "", dropEffect: "" });
    const row = (label: string) => item(label) as HTMLElement;
    const dragOver = (el: Element) => {
      fireEvent.dragEnter(el, { dataTransfer: data() });
      return !fireEvent.dragOver(el, { dataTransfer: data() });
    };
    const dropOn = (el: Element) => fireEvent.drop(el, { dataTransfer: data() });
    const byId = (id: string) => treeRuns.find((r) => r.run_id === id) as Run;
    const noSweep = byId("grid/proj_a/7");
    const handSet = byId("grid/proj_a/4"); // seeds, set by hand
    const jobSet = byId("grid/proj_a/6"); // loose, from its job script
    const changes = (api: ReturnType<typeof fakeApi>) => api.requests.filter((r) => r.method !== "GET");
    /** A stub `window.prompt` (happy-dom has none). */
    const stubPrompt = () => {
      const prompt = vi.fn<(message?: string) => string | null>();
      Object.defineProperty(window, "prompt", { value: prompt, configurable: true, writable: true });
      return prompt;
    };

    test("a drop on a sweep puts the runs in it", async () => {
      const api = fakeApi({ "POST /runs/sweep": () => undefined });
      renderTree(null, { draggedRuns: [noSweep, handSet] });
      expect(dragOver(row("clf-box"))).toBe(true);
      expect(row("clf-box").classList.contains("drop-target")).toBe(true);
      dropOn(row("clf-box"));
      await waitFor(() => expect(changes(api)).toHaveLength(1));
      expect(changes(api)[0]).toMatchObject({ path: "/runs/sweep", body: { ids: [noSweep.run_id, handSet.run_id], sweep: "clf-box" } });
    });

    test("the sweep all the runs are in already does not take them", () => {
      renderTree(null, { draggedRuns: [handSet] });
      expect(dragOver(row("seeds"))).toBe(false);
      expect(dragOver(row("clf-box"))).toBe(true);
    });

    test("a drop on No sweep clears the hand-set sweep; runs in no sweep are not taken", async () => {
      const api = fakeApi({ "POST /runs/sweep": () => undefined });
      const first = renderTree("proj_a", { draggedRuns: [noSweep] });
      expect(dragOver(row("No sweep"))).toBe(false);
      first.unmount();
      renderTree("proj_a", { draggedRuns: [handSet] });
      expect(dragOver(row("No sweep"))).toBe(true);
      dropOn(row("No sweep"));
      await waitFor(() => expect(changes(api)).toHaveLength(1));
      expect(changes(api)[0].body).toEqual({ ids: [handSet.run_id], sweep: null });
    });

    test("a drop on a group asks for a new sweep's name and files it there", async () => {
      const api = fakeApi({ "POST /runs/sweep": () => undefined, "PATCH /sweeps": () => sweepRow("fresh", 2) });
      const prompt = stubPrompt().mockReturnValue(" fresh ");
      renderTree(null, { draggedRuns: [noSweep] });
      expect(dragOver(row("classifier"))).toBe(true);
      dropOn(row("classifier"));
      await waitFor(() => expect(changes(api)).toHaveLength(2));
      expect(prompt).toHaveBeenCalledWith("Name of a new sweep in push-bonus / classifier for 1 run:");
      expect(changes(api).map((r) => [r.method, r.path, r.body])).toEqual([
        ["POST", "/runs/sweep", { ids: [noSweep.run_id], sweep: "fresh" }],
        ["PATCH", "/sweeps", { name: "fresh", group_id: 2 }],
      ]);
    });

    test("a new sweep at the top level (the heading) is not filed; a name in use or none does nothing", async () => {
      const api = fakeApi({ "POST /runs/sweep": () => undefined });
      const prompt = stubPrompt();
      renderTree(null, { draggedRuns: [noSweep, handSet] });
      const heading = screen.getByRole("heading", { name: "Sweeps" });
      for (const typed of [null, "  ", "clf-box"]) {
        prompt.mockReturnValueOnce(typed);
        dropOn(heading);
        await waitFor(() => expect(prompt).toHaveBeenCalledTimes([null, "  ", "clf-box"].indexOf(typed) + 1));
      }
      expect(changes(api)).toHaveLength(0);
      prompt.mockReturnValueOnce("top");
      dropOn(screen.getByText("Drop here for a new sweep at the top level"));
      await waitFor(() => expect(changes(api)).toHaveLength(1));
      expect(changes(api)[0].body).toEqual({ ids: [noSweep.run_id, handSet.run_id], sweep: "top" });
    });

    test("runs with a sweep from their job script go nowhere, and the end strip says why", () => {
      renderTree(null, { draggedRuns: [noSweep, jobSet] });
      for (const label of ["clf-box", "classifier", "No sweep"]) expect(dragOver(row(label))).toBe(false);
      expect(dragOver(screen.getByRole("heading", { name: "Sweeps" }))).toBe(false);
      expect(screen.getByText("1 run has a sweep from its job and cannot move")).not.toBeNull();
    });

    test("a drag of sweeps is not taken by a sweep row, nor No sweep", () => {
      renderTree("proj_a");
      fireEvent.dragStart(row("seeds"), { dataTransfer: { setData() {}, types: ["application/x-tracker-item"], effectAllowed: "" } });
      const itemData = { types: ["application/x-tracker-item"], dropEffect: "" };
      fireEvent.dragEnter(row("clf-box"), { dataTransfer: itemData });
      expect(fireEvent.dragOver(row("clf-box"), { dataTransfer: itemData })).toBe(true); // not prevented
      expect(fireEvent.dragOver(row("No sweep"), { dataTransfer: itemData })).toBe(true);
    });
  });
});
