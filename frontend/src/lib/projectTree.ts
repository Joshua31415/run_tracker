/** The sidebar's project groups: a tree of groups made by hand, whose leaves are projects. Kept as
 * the UI setting `project_groups` (a list of `ProjectGroup`); the changes below are applied to the
 * list the server has (`useSetProjectGroups`), and throw an Error the user is shown when they
 * cannot be made. */

import type { ProjectGroup } from "../api/types";
import type { ProjectScope } from "./runFilters";

export interface ProjectTree {
  groups: Map<number, ProjectGroup>;
  childGroups: Map<number | null, ProjectGroup[]>; // by name; key null: the top level
  groupOf: Map<string, number>; // project → its group; a project in none is at the top level
}

export function buildProjectTree(list: ProjectGroup[]): ProjectTree {
  const groups = new Map(list.map((g) => [g.id, g]));
  const childGroups = new Map<number | null, ProjectGroup[]>();
  const groupOf = new Map<string, number>();
  for (const g of list) {
    // The server checks the list; a parent that is gone is still read as the top level.
    const parent = g.parent !== null && groups.has(g.parent) ? g.parent : null;
    const siblings = childGroups.get(parent);
    if (siblings) siblings.push(g);
    else childGroups.set(parent, [g]);
    for (const p of g.projects) groupOf.set(p, g.id);
  }
  for (const siblings of childGroups.values()) siblings.sort((a, b) => a.name.localeCompare(b.name) || a.id - b.id);
  return { groups, childGroups, groupOf };
}

/** The group itself first, then its parents up to the top; empty for the top level (null). */
export function projectAncestors(tree: ProjectTree, groupId: number | null): number[] {
  const chain: number[] = [];
  let id = groupId;
  while (id !== null && !chain.includes(id)) {
    const group = tree.groups.get(id);
    if (!group) break;
    chain.push(id);
    id = group.parent;
  }
  return chain;
}

/** The group and every group below it. */
export function projectSubtree(tree: ProjectTree, groupId: number): Set<number> {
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

/** The projects in the group and in every group below it. */
export function groupProjects(tree: ProjectTree, groupId: number): Set<string> {
  const ids = projectSubtree(tree, groupId);
  return new Set([...ids].flatMap((id) => tree.groups.get(id)?.projects ?? []));
}

/** The projects whose runs are shown: the selected project, else the projects of the selected
 * group (`groupProjects`), else all (null). */
export function projectScope(tree: ProjectTree, project: string | null, group: number | null): ProjectScope {
  if (project !== null) return project;
  return group !== null ? groupProjects(tree, group) : null;
}

/** The names from the top down, e.g. "push / SKILLS"; "" for the top level. */
export function projectGroupPath(tree: ProjectTree, groupId: number | null): string {
  return projectAncestors(tree, groupId).reverse().map((id) => (tree.groups.get(id) as ProjectGroup).name).join(" / ");
}

/** What is dragged in the Projects tree: a group or a project. */
export type ProjectDragged = { kind: "group"; id: number } | { kind: "project"; name: string };

/** Whether `dragged` can be dropped into `target` (null: the top level): somewhere it is not yet,
 * and a group not into itself or a group below it. */
export function canDropProject(tree: ProjectTree, dragged: ProjectDragged, target: number | null): boolean {
  if (target !== null && !tree.groups.has(target)) return false;
  if (dragged.kind === "project") return (tree.groupOf.get(dragged.name) ?? null) !== target;
  const group = tree.groups.get(dragged.id);
  if (group === undefined) return false;
  if (target !== null && projectSubtree(tree, dragged.id).has(target)) return false;
  return group.parent !== target;
}

// --- changes: each takes the list the server has and returns the new one ---

function requireGroup(list: ProjectGroup[], id: number): ProjectGroup {
  const group = list.find((g) => g.id === id);
  if (group === undefined) throw new Error("That group no longer exists.");
  return group;
}

function requireFreeName(list: ProjectGroup[], name: string, parent: number | null, exclude?: number) {
  if (name === "") throw new Error("A group needs a name.");
  if (list.some((g) => g.parent === parent && g.name === name && g.id !== exclude)) {
    throw new Error(`A group named ${name} is already there.`);
  }
}

/** A new empty group `name` (trimmed) in `parent` (null: the top level). */
export function createGroup(list: ProjectGroup[], name: string, parent: number | null): ProjectGroup[] {
  const clean = name.trim();
  if (parent !== null) requireGroup(list, parent);
  requireFreeName(list, clean, parent);
  const id = Math.max(0, ...list.map((g) => g.id)) + 1;
  return [...list, { id, name: clean, parent, projects: [] }];
}

export function renameGroup(list: ProjectGroup[], id: number, name: string): ProjectGroup[] {
  const clean = name.trim();
  const group = requireGroup(list, id);
  requireFreeName(list, clean, group.parent, id);
  return list.map((g) => (g.id === id ? { ...g, name: clean } : g));
}

/** Removes the group; its projects and subgroups move up into its parent. A subgroup whose name is
 * taken there refuses the delete. */
export function deleteGroup(list: ProjectGroup[], id: number): ProjectGroup[] {
  const group = requireGroup(list, id);
  const rest = list.filter((g) => g.id !== id);
  for (const child of rest.filter((g) => g.parent === id)) {
    if (rest.some((g) => g.parent === group.parent && g.name === child.name)) {
      throw new Error(`Its subgroup ${child.name} has the name of a group it would move next to.`);
    }
  }
  return rest.map((g) => {
    if (g.id === group.parent) return { ...g, projects: [...g.projects, ...group.projects] };
    if (g.parent === id) return { ...g, parent: group.parent };
    return g;
  });
}

/** Moves the group into `parent` (null: the top level); not into itself or below itself. */
export function moveGroup(list: ProjectGroup[], id: number, parent: number | null): ProjectGroup[] {
  const group = requireGroup(list, id);
  if (parent !== null) {
    requireGroup(list, parent);
    if (projectSubtree(buildProjectTree(list), id).has(parent)) throw new Error("A group cannot go inside itself.");
  }
  requireFreeName(list, group.name, parent, id);
  return list.map((g) => (g.id === id ? { ...g, parent } : g));
}

/** Puts the project into the group `groupId` (null: out of every group, to the top level). */
export function fileProject(list: ProjectGroup[], project: string, groupId: number | null): ProjectGroup[] {
  if (groupId !== null) requireGroup(list, groupId);
  return list.map((g) => {
    const projects = g.projects.filter((p) => p !== project);
    if (g.id === groupId) projects.push(project);
    return projects.length === g.projects.length && g.id !== groupId ? g : { ...g, projects };
  });
}
