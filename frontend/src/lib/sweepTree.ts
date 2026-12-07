/** The sidebar's tree: groups nest, and sweeps are its leaves. Built from the two lists the server
 * keeps (`GET /groups`, `GET /sweeps`); see `buildSweepTree`. */

import type { Group, Run, SweepRow } from "../api/types";
import { plural } from "./format";
import type { TreeItem } from "./runFilters";

export interface SweepTree {
  groups: Map<number, Group>;
  childGroups: Map<number | null, Group[]>; // by name; key null: the top level
  sweepGroup: Map<string, number>; // filed sweeps only; a row whose group is gone counts as top level
  sweepRows: Map<string, SweepRow>;
}

export const EMPTY_TREE: SweepTree = {
  groups: new Map(),
  childGroups: new Map(),
  sweepGroup: new Map(),
  sweepRows: new Map(),
};

/** A group whose parent is gone, or that sits in a cycle of parents, is put at the top level (its
 * `parent_id` is null in the tree), so that every group can be reached from the top. */
export function buildSweepTree(allGroups: Group[], sweeps: SweepRow[]): SweepTree {
  const groups = withReachableParents(allGroups);
  const byId = new Map(groups.map((g) => [g.id, g]));
  const childGroups = new Map<number | null, Group[]>();
  for (const g of groups) {
    const siblings = childGroups.get(g.parent_id);
    if (siblings) siblings.push(g);
    else childGroups.set(g.parent_id, [g]);
  }
  for (const siblings of childGroups.values()) siblings.sort((a, b) => a.name.localeCompare(b.name) || a.id - b.id);
  const sweepGroup = new Map<string, number>();
  for (const row of sweeps) {
    if (row.group_id !== null && byId.has(row.group_id)) sweepGroup.set(row.name, row.group_id);
  }
  return { groups: byId, childGroups, sweepGroup, sweepRows: new Map(sweeps.map((s) => [s.name, s])) };
}

/** `groups` with the parent of a group set to null where it is gone, and of one group per cycle of
 * parents (the one with the lowest ID). */
function withReachableParents(groups: Group[]): Group[] {
  const parent = new Map(groups.map((g) => [g.id, g.parent_id]));
  for (const [id, parentId] of parent) {
    if (parentId !== null && !parent.has(parentId)) parent.set(id, null);
  }
  for (const id of [...parent.keys()].sort((a, b) => a - b)) {
    // Up from `id`: back at `id` means it sits in a cycle; it then leaves the cycle for the top.
    const seen = new Set<number>();
    let up = parent.get(id) ?? null;
    while (up !== null && up !== id && !seen.has(up)) {
      seen.add(up);
      up = parent.get(up) ?? null;
    }
    if (up === id) parent.set(id, null);
  }
  return groups.map((g) => (parent.get(g.id) === g.parent_id ? g : { ...g, parent_id: parent.get(g.id) ?? null }));
}

/** The group `sweep` is in; null when it is at the top level (or unknown). */
export function groupOfSweep(tree: SweepTree, sweep: string): number | null {
  return tree.sweepGroup.get(sweep) ?? null;
}

/** The group itself first, then its parents up to the top; empty for the top level (null). */
export function ancestors(tree: SweepTree, groupId: number | null): number[] {
  const chain: number[] = [];
  let id = groupId;
  while (id !== null && !chain.includes(id)) {
    const group = tree.groups.get(id);
    if (!group) break;
    chain.push(id);
    id = group.parent_id;
  }
  return chain;
}

/** The group and all groups below it. */
export function subtree(tree: SweepTree, groupId: number): Set<number> {
  const found = new Set<number>();
  const stack = [groupId];
  while (stack.length > 0) {
    const id = stack.pop() as number;
    if (found.has(id)) continue;
    found.add(id);
    for (const child of tree.childGroups.get(id) ?? []) stack.push(child.id);
  }
  return found;
}

/** The sweeps and groups being dragged (or moved) in the sidebar. */
export type Dragged = { groups: number[]; sweeps: string[] };

/** Whether `dragged` can be dropped into the group `target` (null: the top level): not into a
 * group that is, or is below, one of the dragged groups, and not when every item is already
 * there (and so not when nothing is dragged). */
export function canDrop(tree: SweepTree, dragged: Dragged, target: number | null): boolean {
  if (target !== null && !tree.groups.has(target)) return false;
  let moves = false;
  for (const id of dragged.groups) {
    const group = tree.groups.get(id);
    if (group === undefined) return false;
    if (target !== null && subtree(tree, id).has(target)) return false;
    if (group.parent_id !== target) moves = true;
  }
  return moves || dragged.sweeps.some((name) => groupOfSweep(tree, name) !== target);
}

/** What moving the selected `items` moves: "No sweep" cannot be moved, a group that no longer
 * exists is skipped, and a group or sweep below a selected group goes along with it. */
export function movable(tree: SweepTree, items: TreeItem[]): Dragged {
  const selected = new Set<number>();
  for (const item of items) if (item.kind === "group" && tree.groups.has(item.id)) selected.add(item.id);
  // Whether a selected group is above `groupId` (a group itself does not count).
  const below = (groupId: number | null) => ancestors(tree, groupId).some((id) => selected.has(id));
  const groups: number[] = [];
  const sweeps: string[] = [];
  for (const item of items) {
    if (item.kind === "group") {
      const group = tree.groups.get(item.id);
      if (group !== undefined && !below(group.parent_id)) groups.push(item.id);
    }
    else if (item.kind === "sweep" && !below(groupOfSweep(tree, item.name))) sweeps.push(item.name);
  }
  return { groups, sweeps };
}

/** The names from the top down, e.g. "push-bonus / classifier"; "" for the top level. */
export function groupPath(tree: SweepTree, groupId: number | null): string {
  return ancestors(tree, groupId)
    .reverse()
    .map((id) => (tree.groups.get(id) as Group).name)
    .join(" / ");
}

/** Where runs dragged from the table can be dropped: into a sweep, out of their sweep ("No sweep"),
 * or into a new sweep made in a group (null: the top level). */
export type RunsDrop = { kind: "sweep"; name: string } | { kind: "nosweep" } | { kind: "new"; groupId: number | null };

/** Why the dragged `runs` cannot be dropped anywhere, or null when they can: a run whose sweep
 * comes from its job keeps it (as with "Set sweep…"). */
export function runsDragBlocked(runs: Run[]): string | null {
  const fixed = runs.filter((r) => r.sweep !== null && !r.sweep_by_hand).length;
  if (fixed === 0) return null;
  const one = fixed === 1;
  return `${plural(fixed, "run")} ${one ? "has" : "have"} a sweep from ${one ? "its" : "their"} job and cannot move`;
}

/** Whether `runs` dragged from the table can be dropped on `target`: none has a sweep from its job,
 * and the drop changes something (not all already in that sweep, or all in no sweep). */
export function canDropRuns(runs: Run[], target: RunsDrop): boolean {
  if (runs.length === 0 || runsDragBlocked(runs) !== null) return false;
  if (target.kind === "sweep") return runs.some((r) => r.sweep !== target.name);
  if (target.kind === "nosweep") return runs.some((r) => r.sweep !== null);
  return true;
}

/** The name typed for a new sweep, checked: null when there is none (cancelled or blank), else the
 * trimmed name or why it cannot be used (`taken`: an existing sweep, which a drop on its row joins). */
export function newSweepName(typed: string | null, existing: ReadonlySet<string>): { name: string } | { problem: string } | null {
  const name = typed?.trim() ?? "";
  if (name === "") return null;
  if (existing.has(name)) return { problem: `A sweep named ${name} exists already; drop the runs on its row to add them to it.` };
  return { name };
}

/** The drag data type of runs dragged from the runs table onto the sidebar's tree. */
export const RUNS_DRAG_TYPE = "application/x-tracker-runs";
