import { describe, expect, test } from "vitest";
import type { ProjectGroup } from "../api/types";
import {
  buildProjectTree,
  canDropProject,
  createGroup,
  deleteGroup,
  fileProject,
  groupProjects,
  moveGroup,
  projectAncestors,
  projectGroupPath,
  projectScope,
  renameGroup,
} from "./projectTree";

const g = (id: number, name: string, parent: number | null, projects: string[] = []): ProjectGroup => ({ id, name, parent, projects });
// push ⊃ skills ⊃ {skills/a}; push ⊃ {disc}; other (empty)
const list = [g(1, "push", null, ["disc"]), g(2, "skills", 1, ["skills/a"]), g(3, "other", null)];

describe("projectTree", () => {
  test("buildProjectTree: children by name, each project's group, a lost parent reads as the top", () => {
    const tree = buildProjectTree([...list, g(4, "lost", 99), g(5, "a-first", 1)]);
    expect(tree.childGroups.get(null)?.map((x) => x.name)).toEqual(["lost", "other", "push"]);
    expect(tree.childGroups.get(1)?.map((x) => x.name)).toEqual(["a-first", "skills"]);
    expect(tree.groupOf.get("skills/a")).toBe(2);
    expect(projectAncestors(tree, 2)).toEqual([2, 1]);
    expect(projectGroupPath(tree, 2)).toBe("push / skills");
  });

  test("a group's projects are those in it and below it; the scope is a project, a group's projects or all", () => {
    const tree = buildProjectTree(list);
    expect(groupProjects(tree, 1)).toEqual(new Set(["disc", "skills/a"]));
    expect(groupProjects(tree, 3)).toEqual(new Set());
    expect(groupProjects(tree, 99)).toEqual(new Set());
    expect(projectScope(tree, "disc", 2)).toBe("disc");
    expect(projectScope(tree, null, 2)).toEqual(new Set(["skills/a"]));
    expect(projectScope(tree, null, null)).toBeNull();
  });

  test("canDropProject: not where it is, a group not into itself or below", () => {
    const tree = buildProjectTree(list);
    expect(canDropProject(tree, { kind: "project", name: "disc" }, 1)).toBe(false);
    expect(canDropProject(tree, { kind: "project", name: "disc" }, 3)).toBe(true);
    expect(canDropProject(tree, { kind: "project", name: "loose" }, null)).toBe(false);
    expect(canDropProject(tree, { kind: "project", name: "loose" }, 2)).toBe(true);
    expect(canDropProject(tree, { kind: "group", id: 1 }, 2)).toBe(false);
    expect(canDropProject(tree, { kind: "group", id: 1 }, 1)).toBe(false);
    expect(canDropProject(tree, { kind: "group", id: 2 }, 1)).toBe(false); // there already
    expect(canDropProject(tree, { kind: "group", id: 2 }, null)).toBe(true);
    expect(canDropProject(tree, { kind: "group", id: 2 }, 99)).toBe(false);
  });

  test("createGroup: the next ID, a trimmed name free in its place", () => {
    expect(createGroup(list, " new ", 1).at(-1)).toEqual(g(4, "new", 1));
    expect(createGroup([], "x", null)).toEqual([g(1, "x", null)]);
    expect(() => createGroup(list, "skills", 1)).toThrow("A group named skills is already there.");
    expect(() => createGroup(list, "  ", null)).toThrow("A group needs a name.");
    expect(() => createGroup(list, "x", 99)).toThrow("That group no longer exists.");
    expect(createGroup(list, "skills", null)).toHaveLength(4); // the same name elsewhere is fine
  });

  test("renameGroup checks the name among its siblings", () => {
    expect(renameGroup(list, 3, "other2").find((x) => x.id === 3)?.name).toBe("other2");
    expect(() => renameGroup(list, 3, "push")).toThrow("already there");
    expect(renameGroup(list, 3, "other")).toEqual(list);
  });

  test("deleteGroup moves its projects and subgroups up one level", () => {
    expect(deleteGroup(list, 2)).toEqual([g(1, "push", null, ["disc", "skills/a"]), g(3, "other", null)]);
    expect(deleteGroup(list, 1)).toEqual([g(2, "skills", null, ["skills/a"]), g(3, "other", null)]); // disc to the top
    expect(() => deleteGroup([...list, g(4, "skills", null)], 1)).toThrow("Its subgroup skills");
  });

  test("moveGroup: not into itself or below, not onto a taken name", () => {
    expect(moveGroup(list, 2, null).find((x) => x.id === 2)?.parent).toBeNull();
    expect(() => moveGroup(list, 1, 2)).toThrow("A group cannot go inside itself.");
    expect(() => moveGroup([...list, g(4, "skills", 3)], 4, 1)).toThrow("already there");
  });

  test("fileProject moves a project between groups, or out of every group", () => {
    expect(fileProject(list, "disc", 3)).toEqual([g(1, "push", null), list[1], g(3, "other", null, ["disc"])]);
    expect(fileProject(list, "disc", null)).toEqual([g(1, "push", null), list[1], list[2]]);
    expect(fileProject(list, "new", 2)[1].projects).toEqual(["skills/a", "new"]);
    expect(() => fileProject(list, "disc", 99)).toThrow("That group no longer exists.");
  });
});
