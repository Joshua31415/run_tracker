/** The runs page's view in the URL, next to the project and the view filter (see `runFilters`):
 * the search text (`q`), "Show hidden" (`hidden=1`), the viewed filter (`viewed=no|yes`) and the sort order (`sort=<column>:asc|desc`,
 * repeated when sorting by several columns). Defaults are left out of the URL. Keeping them in the
 * URL means the page looks the same after a round trip to a run or to Compare and back. */

import type { Run } from "../api/types";
import { filterToParams, parseProject, type RunFilter } from "./runFilters";
import type { ColumnSort } from "./runsTable";

/** The table's default sort: started, newest first. */
export const DEFAULT_SORT: ColumnSort[] = [{ id: "started", desc: true }];

/** Which runs the table shows by their viewed mark. */
export type ViewedFilter = "all" | "unviewed" | "viewed";

export interface TableView {
  search: string;
  showHidden: boolean;
  viewed: ViewedFilter;
  sorting: ColumnSort[];
}

const VIEWED_PARAM: Record<ViewedFilter, string | null> = { all: null, unviewed: "no", viewed: "yes" };

export function matchesViewed(run: Run, filter: ViewedFilter): boolean {
  return filter === "all" || run.annotations.viewed === (filter === "viewed");
}

// Kept when the view filter changes; `all` is "All projects", `pgroup` a project group and `status`
// the status filter (see `runFilters`).
const VIEW_KEYS = ["all", "pgroup", "q", "hidden", "viewed", "sort", "status"];

/** Column IDs can contain `:` (`config:<key>`), so the direction follows the last one. */
function parseSort(value: string): ColumnSort | null {
  const at = value.lastIndexOf(":");
  const id = value.slice(0, at);
  const dir = value.slice(at + 1);
  if (at <= 0 || (dir !== "asc" && dir !== "desc")) return null;
  return { id, desc: dir === "desc" };
}

const isDefaultSort = (sorting: ColumnSort[]) =>
  sorting.length === DEFAULT_SORT.length && sorting.every((s, i) => s.id === DEFAULT_SORT[i].id && s.desc === DEFAULT_SORT[i].desc);

export function parseTableView(params: URLSearchParams): TableView {
  const sorting = params.getAll("sort").flatMap((v) => parseSort(v) ?? []);
  return {
    search: params.get("q") ?? "",
    showHidden: params.get("hidden") === "1",
    viewed: params.get("viewed") === "no" ? "unviewed" : params.get("viewed") === "yes" ? "viewed" : "all",
    sorting: sorting.length > 0 ? sorting : DEFAULT_SORT,
  };
}

/** `params` with the given parts of the view written (defaults removed); the rest is kept. */
export function withTableView(params: URLSearchParams, change: Partial<TableView>): URLSearchParams {
  const next = new URLSearchParams(params);
  if (change.search !== undefined) {
    if (change.search === "") next.delete("q");
    else next.set("q", change.search);
  }
  if (change.showHidden !== undefined) {
    if (change.showHidden) next.set("hidden", "1");
    else next.delete("hidden");
  }
  if (change.viewed !== undefined) {
    const value = VIEWED_PARAM[change.viewed];
    if (value === null) next.delete("viewed");
    else next.set("viewed", value);
  }
  if (change.sorting !== undefined) {
    next.delete("sort");
    if (!isDefaultSort(change.sorting)) {
      for (const s of change.sorting) next.append("sort", `${s.id}:${s.desc ? "desc" : "asc"}`);
    }
  }
  return next;
}

/** The URL for another view filter: the project, the view (search, hidden, viewed, sort) and the status
 * filter are kept. */
export function withFilter(params: URLSearchParams, filter: RunFilter): URLSearchParams {
  const next = filterToParams(filter, parseProject(params));
  for (const key of VIEW_KEYS) for (const value of params.getAll(key)) next.append(key, value);
  return next;
}

/** The URL for another project, or for the project group `group` (`pgroup=<id>`) when `project`
 * is null and a group is given, or else all projects (`all=1`), first in it; the rest is kept. */
export function withProject(params: URLSearchParams, project: string | null, group: number | null = null): URLSearchParams {
  const next = new URLSearchParams();
  if (project !== null) next.set("experiment", project);
  else if (group !== null) next.set("pgroup", String(group));
  else next.set("all", "1");
  for (const [key, value] of params) if (!["experiment", "all", "pgroup"].includes(key)) next.append(key, value);
  return next;
}

/** The search box keeps its own text and writes it to the URL; the router applies those writes
 * later (in a transition), possibly skipping some. When the URL's `q` changes: a value the box
 * wrote (`pending`, oldest first) is the URL catching up, so it and the older writes are dropped
 * and nothing is adopted; any other value came from elsewhere (Back, Forward, a link) and the box
 * adopts it. */
export function followUrlSearch(pending: string[], urlSearch: string): { pending: string[]; adopt: boolean } {
  const at = pending.indexOf(urlSearch);
  return at === -1 ? { pending: [], adopt: true } : { pending: pending.slice(at + 1), adopt: false };
}
