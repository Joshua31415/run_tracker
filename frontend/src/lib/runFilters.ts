/** Which runs the table shows: the project (or all projects), one view filter and any number of
 * statuses (all kept in the URL), the search text and the "Show hidden" toggle. All client-side. */

import type { Group, Run, RunStatus, Tag } from "../api/types";
import { statusLabel } from "./runStatus";
import { ancestors, EMPTY_TREE, groupOfSweep, type SweepTree } from "./sweepTree";

/** A row of the sidebar's tree that can be selected. */
export type TreeItem = { kind: "sweep"; name: string } | { kind: "group"; id: number } | { kind: "nosweep" };

/** The sidebar's view filter; it applies within the selected project. `tree` is two or more
 * sweeps, groups and "No sweep" (see `treeFilter`); one of them is a filter of its own kind. */
export type RunFilter =
  | { kind: "all" }
  | { kind: "favorites" }
  | { kind: "group"; id: number }
  | { kind: "tag"; name: string }
  | { kind: "sweep"; name: string }
  | { kind: "nosweep" } // runs in no sweep
  | { kind: "tree"; items: TreeItem[] };

export const ALL_RUNS: RunFilter = { kind: "all" };

/** The selected project: `/?experiment=<name>`; null (also for an empty name) means all
 * projects, a project group (see `parseProjectGroup`), or none chosen yet (see
 * `noProjectChosen`). "All projects" is `/?all=1`. */
export function parseProject(params: URLSearchParams): string | null {
  return params.get("experiment") || null;
}

/** The selected project group (the `project_groups` setting): `/?pgroup=<id>`, the projects in it
 * and in the groups below it. Null when a project is selected, or for an invalid ID. */
export function parseProjectGroup(params: URLSearchParams): number | null {
  const value = params.get("pgroup");
  return parseProject(params) === null && value !== null && /^\d+$/.test(value) ? Number(value) : null;
}

/** Which projects' runs the page shows: one project, the projects of a project group, or all
 * (null). */
export type ProjectScope = string | ReadonlySet<string> | null;

/** Nothing chosen yet, as when the dashboard opens at `/`: no project, not "All projects", and no
 * view filter, status or search (any of these shows the runs of all projects). The table then
 * shows no runs until a project is picked. */
export function noProjectChosen(params: URLSearchParams): boolean {
  return (
    parseProject(params) === null &&
    parseProjectGroup(params) === null &&
    params.get("all") !== "1" &&
    parseFilter(params).kind === "all" &&
    parseStatuses(params).length === 0 &&
    (params.get("q") ?? "") === ""
  );
}

/** A new view filter, or a function of the current one (the latest, not the render's). */
export type FilterChange = RunFilter | ((current: RunFilter) => RunFilter);

/** The key of a tree row, as `SweepTree.tsx` uses it: `sweep:<name>`, `group:<id>`, `nosweep`. */
export function itemKey(item: TreeItem): string {
  switch (item.kind) {
    case "sweep":
      return `sweep:${item.name}`;
    case "group":
      return `group:${item.id}`;
    case "nosweep":
      return "nosweep";
  }
}

/** The tree items a filter selects: those of a sweep, group, nosweep or tree filter; else none. */
export function treeItems(filter: RunFilter): TreeItem[] {
  switch (filter.kind) {
    case "sweep":
    case "group":
    case "nosweep":
      return [filter];
    case "tree":
      return filter.items;
    default:
      return [];
  }
}

/** The filter for `items`, repeats dropped (the first kept): none is all runs, one is a filter of
 * its own kind, two or more are a `tree` filter. */
export function treeFilter(items: TreeItem[]): RunFilter {
  const seen = new Set<string>();
  const unique = items.filter((item) => {
    const key = itemKey(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  if (unique.length === 0) return ALL_RUNS;
  if (unique.length === 1) return unique[0];
  return { kind: "tree", items: unique };
}

/** Whether the filter selects `item`. */
export function isSelected(filter: RunFilter, item: TreeItem): boolean {
  const key = itemKey(item);
  return treeItems(filter).some((selected) => itemKey(selected) === key);
}

/** `/?favorites=1`; else `?sweep=`, `?group=<id>` and `?nosweep=1`, any number, in URL order
 * (an invalid group ID is skipped); else `/?tag=`; anything else is all runs (also an old link
 * with only `?experiment=`). */
export function parseFilter(params: URLSearchParams): RunFilter {
  if (params.get("favorites") === "1") return { kind: "favorites" };
  const items: TreeItem[] = [];
  for (const [key, value] of params.entries()) {
    if (key === "sweep") items.push({ kind: "sweep", name: value });
    else if (key === "group" && /^\d+$/.test(value)) items.push({ kind: "group", id: Number(value) });
    else if (key === "nosweep" && value === "1") items.push({ kind: "nosweep" });
  }
  if (items.length > 0) return treeFilter(items);
  const tag = params.get("tag");
  if (tag !== null) return { kind: "tag", name: tag };
  return ALL_RUNS;
}

/** The URL parameters of the view filter, after `experiment=` when a project is given. */
export function filterToParams(filter: RunFilter, project: string | null = null): URLSearchParams {
  const params = new URLSearchParams();
  if (project !== null) params.set("experiment", project);
  switch (filter.kind) {
    case "all":
      break;
    case "favorites":
      params.set("favorites", "1");
      break;
    case "group":
      params.set("group", String(filter.id));
      break;
    case "tag":
      params.set("tag", filter.name);
      break;
    case "sweep":
      params.set("sweep", filter.name);
      break;
    case "nosweep":
      params.set("nosweep", "1");
      break;
    case "tree":
      for (const item of filter.items) {
        if (item.kind === "sweep") params.append("sweep", item.name);
        else if (item.kind === "group") params.append("group", String(item.id));
        else params.append("nosweep", "1");
      }
      break;
  }
  return params;
}

/** Whether two view filters are the same (the project is not part of them); the order of the
 * items of a `tree` filter does not matter. */
export function sameFilter(a: RunFilter, b: RunFilter): boolean {
  if (a.kind === "tree" && b.kind === "tree") {
    const keys = (f: RunFilter) => treeItems(f).map(itemKey).sort().join("\n");
    return keys(a) === keys(b);
  }
  return filterToParams(a).toString() === filterToParams(b).toString();
}

export function matchesProject(run: Run, scope: ProjectScope): boolean {
  if (scope === null) return true;
  return typeof scope === "string" ? run.experiment === scope : scope.has(run.experiment);
}

/** A group filter matches the runs of every sweep in the group or below it (`tree`); a tree
 * filter, those of any of its items. */
export function matchesFilter(run: Run, filter: RunFilter, tree: SweepTree = EMPTY_TREE): boolean {
  switch (filter.kind) {
    case "all":
      return true;
    case "favorites":
      return run.annotations.favorite;
    case "group":
      return run.sweep !== null && ancestors(tree, groupOfSweep(tree, run.sweep)).includes(filter.id);
    case "tag":
      return run.annotations.tags.includes(filter.name);
    case "sweep":
      return run.sweep === filter.name;
    case "nosweep":
      return run.sweep === null;
    case "tree":
      return filter.items.some((item) => matchesFilter(run, item, tree));
  }
}

/** What the table says instead of "No runs match." when a tag, group or sweep filter (an old link,
 * a renamed tag, a deleted group, deleted runs) names one that does not exist; null otherwise (always for
 * a tree filter), and while the list loads. A sweep exists while a run has it (`runs`: every run). */
export function missingFilterText(
  filter: RunFilter,
  groups: Group[] | undefined,
  tags: Tag[] | undefined,
  runs?: Run[],
): string | null {
  if (filter.kind === "sweep" && runs !== undefined && !runs.some((r) => r.sweep === filter.name)) {
    return `The sweep "${filter.name}" has no runs.`;
  }
  if (filter.kind === "tag" && tags !== undefined && !tags.some((t) => t.name === filter.name)) {
    return `The tag "${filter.name}" no longer exists.`;
  }
  if (filter.kind === "group" && groups !== undefined && !groups.some((g) => g.id === filter.id)) {
    return "The group no longer exists.";
  }
  return null;
}

/** The status filter: `/?status=failed&status=timeout`. None means every status. */
export function parseStatuses(params: URLSearchParams): RunStatus[] {
  return [...new Set(params.getAll("status").filter((s) => s !== ""))] as RunStatus[];
}

/** `params` with the status filter replaced by `statuses`; the rest is kept. */
export function withStatuses(params: URLSearchParams, statuses: readonly RunStatus[]): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete("status");
  for (const s of statuses) next.append("status", s);
  return next;
}

export function matchesStatus(run: Run, statuses: readonly RunStatus[]): boolean {
  return statuses.length === 0 || statuses.includes(run.status);
}

/** The search matches the name, run ID, source, experiment, status (as shown, e.g. "timed out"),
 * tags, note, sweep, sweep description and description, ignoring case. */
function matchesSearch(run: Run, search: string): boolean {
  const q = search.trim().toLowerCase();
  if (!q) return true;
  const { tags, note } = run.annotations;
  const texts = [run.display_name, run.run_id, run.source, run.experiment, statusLabel(run.status), note, ...tags];
  if (run.sweep !== null) texts.push(run.sweep);
  if (run.sweep_description !== null) texts.push(run.sweep_description);
  if (run.description !== null) texts.push(run.description);
  return texts.some((text) => text.toLowerCase().includes(q));
}

/** What sweep `name` tests: the description (from its job) of its newest run
 * that has one, by start; runs with no known start count as newest. A sweep has one description:
 * when runs are added to it later, a lab's submit skill can have Claude write a text that replaces the old one,
 * so earlier runs' texts are out of date. Null when no run has one. */
export function sweepDescription(runs: Run[], name: string): string | null {
  const start = (r: Run) => r.started ?? "\uffff";
  let newest: Run | null = null;
  for (const r of runs) {
    if (r.sweep !== name || r.sweep_description === null) continue;
    if (newest === null || start(r) >= start(newest)) newest = r;
  }
  return newest?.sweep_description ?? null;
}

/** Runs not hidden (unless `showHidden`), and not filtered out by the search text. */
export function visibleRuns(runs: Run[], options: { search: string; showHidden: boolean }): Run[] {
  return runs.filter((r) => (options.showHidden || !r.annotations.hidden) && matchesSearch(r, options.search));
}

/** The sweep whose newest run started last (ties: by name), as the sidebar lists them; null when
 * no run has a sweep. */
export function newestSweep(runs: Run[]): string | null {
  let best: { name: string; started: string } | null = null;
  for (const r of runs) {
    if (r.sweep === null) continue;
    const started = r.started ?? "";
    if (best === null || started > best.started || (started === best.started && r.sweep < best.name)) {
      best = { name: r.sweep, started };
    }
  }
  return best?.name ?? null;
}

/** The view filter after switching to `project` (a project, the projects of a group, or null:
 * all projects): a selection in the Sweeps
 * tree with no run in it there (sweep names belong to one project) becomes the project's newest
 * sweep (`newestSweep`), or all runs when it has none. Other filters, and a tree selection with
 * runs there, stay. `runs`: every run, hidden ones too; undefined while they load (kept). */
export function filterForProject(filter: RunFilter, runs: Run[] | undefined, project: ProjectScope, tree: SweepTree): RunFilter {
  if (runs === undefined || !["sweep", "group", "nosweep", "tree"].includes(filter.kind)) return filter;
  const inProject = runs.filter((r) => matchesProject(r, project));
  if (inProject.some((r) => matchesFilter(r, filter, tree))) return filter;
  const newest = newestSweep(inProject);
  return newest === null ? ALL_RUNS : { kind: "sweep", name: newest };
}
