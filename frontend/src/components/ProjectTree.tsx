import { useState, type HTMLAttributes, type ReactNode } from "react";
import { useSetProjectGroups } from "../api/hooks";
import type { ProjectGroup, Run } from "../api/types";
import { PROJECT_GROUPS_KEY } from "../lib/collapsedGroups";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import {
  buildProjectTree,
  canDropProject,
  createGroup,
  deleteGroup,
  fileProject,
  moveGroup,
  projectAncestors,
  projectSubtree,
  renameGroup,
  type ProjectDragged,
  type ProjectTree,
} from "../lib/projectTree";
import { FieldsForm, MoveToPanel } from "./GroupMenu";
import { Popover } from "./Popover";
import { TreeRow, TreeToggle } from "./TreeRow";
import { useTreeDnd, type GroupTarget } from "./useTreeDnd";
import "./SweepTree.css";

// The drag data type of a project or project group dragged in the tree.
const PROJECT_TYPE = "application/x-tracker-project";

interface Props {
  groups: ProjectGroup[]; // the `project_groups` setting
  runs: Run[]; // the runs counted: hidden runs and the search are applied
  allRuns: Run[]; // every run: a group with no project that has runs is listed (a new group must show)
  project: string | null; // the selected project; null: all projects, a group, or none chosen yet
  projectGroup: number | null; // the selected project group; null: none
  noProject: boolean; // none chosen yet: no row is active
  onSelectProject: (project: string | null, group?: number | null) => void; // both null: all projects
  feedback: ActionFeedback;
}

/** The sidebar's Projects section: its heading with "+" (a new group), "All projects", then a tree
 * of groups (by name) holding projects, then the projects in no group; each with its number of
 * runs (a group: of the projects below it). Groups are made and filled by hand ("⋯" menus, or
 * dragging a project or group onto a group, the heading or the end strip). Clicking a group's name
 * selects it, the projects in it and below it, and opens or closes it, as in the Sweeps tree; ▸/▾
 * only opens or closes. ▸/▾ state is remembered (`PROJECT_GROUPS_KEY`); the groups around the
 * selected project or group stay open. Within
 * the search, groups without a project left are not listed, except groups with no project that
 * has runs. */
export function ProjectTreeView({ groups, runs, allRuns, project, projectGroup, noProject, onSelectProject, feedback }: Props) {
  const tree = buildProjectTree(groups);
  const save = useSetProjectGroups();
  const change = (update: (list: ProjectGroup[]) => ProjectGroup[], onDone?: () => void) =>
    withFeedback(save.mutateAsync(update), feedback, onDone);
  const { collapsed, setOpen, dragged, over, dragSource, carriesItem, dropTarget } = useTreeDnd<ProjectDragged>({
    itemType: PROJECT_TYPE,
    storageKey: PROJECT_GROUPS_KEY,
  });
  /** Takes a drop into `to` (null: the top level); `group`: the group it is, opened when held over
   * while closed and after the drop. */
  const dropOn = (key: string, to: number | null, group: GroupTarget | null = null) =>
    dropTarget(
      key,
      (e) => (dragged !== null && carriesItem(e) && canDropProject(tree, dragged, to) ? "item" : null),
      (_, opened) => {
        if (dragged === null) return;
        const item = dragged;
        change((list) => (item.kind === "project" ? fileProject(list, item.name, to) : moveGroup(list, item.id, to)), opened);
      },
      group,
    );
  const targetClass = (key: string) => (dragged !== null && over === key ? " drop-target" : "");

  // Listed: the projects with counted runs, and the selected one; the groups above them, the
  // selected group, and the groups with no project that has runs.
  const counts = new Map<string, number>();
  for (const r of runs) counts.set(r.experiment, (counts.get(r.experiment) ?? 0) + 1);
  if (project !== null && !counts.has(project)) counts.set(project, 0);
  const projectsAt = new Map<number | null, string[]>();
  for (const name of [...counts.keys()].sort()) {
    const at = tree.groupOf.get(name) ?? null;
    const siblings = projectsAt.get(at);
    if (siblings) siblings.push(name);
    else projectsAt.set(at, [name]);
  }
  const groupCount = new Map<number, number>();
  const listed = new Set<number>();
  for (const [name, n] of counts) {
    for (const id of projectAncestors(tree, tree.groupOf.get(name) ?? null)) {
      groupCount.set(id, (groupCount.get(id) ?? 0) + n);
      listed.add(id);
    }
  }
  const withRuns = new Set(allRuns.map((r) => r.experiment));
  const filled = new Set<number>(); // groups with a project that has runs below them
  for (const g of groups) {
    if (g.projects.some((p) => withRuns.has(p))) for (const id of projectAncestors(tree, g.id)) filled.add(id);
  }
  for (const g of groups) if (!filled.has(g.id)) for (const id of projectAncestors(tree, g.id)) listed.add(id);
  if (!noProject && projectGroup !== null) for (const id of projectAncestors(tree, projectGroup)) listed.add(id); // the selected one
  const keptOpen = new Set(
    noProject
      ? []
      : project !== null
        ? projectAncestors(tree, tree.groupOf.get(project) ?? null)
        : projectGroup !== null
          ? projectAncestors(tree, tree.groups.get(projectGroup)?.parent ?? null)
          : [],
  );

  const row = (key: string, depth: number, label: string, count: number, active: boolean, onClick: () => void,
    extra: { toggle?: ReactNode; menu?: ReactNode; drag?: HTMLAttributes<HTMLDivElement> } = {}) => (
    <TreeRow
      key={key}
      depth={depth}
      label={label}
      count={count}
      title={label}
      active={active}
      dropTarget={dragged !== null && over === key}
      onClick={onClick}
      toggle={extra.toggle}
      menu={extra.menu}
      drag={extra.drag}
    />
  );
  const groupRow = (g: ProjectGroup, depth: number, open: boolean) => {
    const key = `pgroup:${g.id}`;
    const kept = keptOpen.has(g.id);
    const toggle = (
      <TreeToggle
        depth={depth}
        name={g.name}
        open={open}
        kept={kept}
        keptTitle="Kept open while the selected project is inside"
        onToggle={() => setOpen(g.id, !open)}
      />
    );
    // A deleted selected group leaves its projects selected in its parent (or all projects).
    const onDeleted = () => {
      if (projectGroup === g.id) onSelectProject(null, g.parent);
    };
    const menu = (
      <ProjectGroupMenu group={g} tree={tree} change={change} onCreated={() => setOpen(g.id, true)} onDeleted={onDeleted} />
    );
    const drag = { ...dragSource({ kind: "group", id: g.id }, g.name), ...dropOn(key, g.id, { id: g.id, closed: !open }) };
    const select = () => {
      onSelectProject(null, g.id);
      if (!kept) setOpen(g.id, !open);
    };
    return row(key, depth, g.name, groupCount.get(g.id) ?? 0, !noProject && projectGroup === g.id, select, { toggle, menu, drag });
  };
  const projectRow = (name: string, depth: number) => {
    const menu = <ProjectMenu name={name} tree={tree} change={change} />;
    const drag = dragSource({ kind: "project", name }, name);
    return row(`project:${name}`, depth, name, counts.get(name) ?? 0, !noProject && name === project, () => onSelectProject(name), { menu, drag });
  };
  const level = (parent: number | null, depth: number): ReactNode[] => {
    const rows: ReactNode[] = [];
    for (const g of tree.childGroups.get(parent) ?? []) {
      if (!listed.has(g.id)) continue;
      const open = !collapsed.has(g.id) || keptOpen.has(g.id);
      rows.push(groupRow(g, depth, open));
      if (open) rows.push(...level(g.id, depth + 1));
    }
    for (const name of projectsAt.get(parent) ?? []) rows.push(projectRow(name, depth));
    return rows;
  };

  return (
    <>
      <div className={`sidebar-heading${targetClass("heading")}`} {...dropOn("heading", null)}>
        <h4 className="small-heading">Projects</h4>
        <NewProjectGroupButton change={change} pending={save.isPending} />
      </div>
      {row("all-projects", 0, "All projects", runs.length, !noProject && project === null && projectGroup === null, () => onSelectProject(null))}
      {level(null, 0)}
      {dragged !== null && (
        <div className={`sweep-tree-end${targetClass("end")}`} {...dropOn("end", null)}>
          Drop here for the top level
        </div>
      )}
    </>
  );
}

type Change = (update: (list: ProjectGroup[]) => ProjectGroup[], onDone?: () => void) => void;

/** "+" at the Projects heading: a new group at the top level. */
function NewProjectGroupButton({ change, pending }: { change: Change; pending: boolean }) {
  return (
    <Popover label="+" buttonClassName="row-menu-button" title="New project group">
      {(close) => (
        <FieldsForm
          name=""
          submitLabel="Create"
          pending={pending}
          onCancel={close}
          onSubmit={(f) => change((list) => createGroup(list, f.name, null), close)}
        />
      )}
    </Popover>
  );
}

interface GroupMenuProps {
  group: ProjectGroup;
  tree: ProjectTree;
  change: Change;
  onCreated: () => void; // after "New subgroup…": the group opens
  onDeleted: () => void; // after "Delete…"
}

/** "⋯" on a project group: New subgroup…, Rename, Move to…, Delete… (its projects and subgroups
 * move up a level). */
function ProjectGroupMenu(props: GroupMenuProps) {
  return (
    <Popover label="⋯" buttonClassName="row-menu-button" title={`Edit the group ${props.group.name}`}>
      {(close) => <ProjectGroupPanel {...props} close={close} />}
    </Popover>
  );
}

function ProjectGroupPanel({ group, tree, change, onCreated, onDeleted, close }: GroupMenuProps & { close: () => void }) {
  const [mode, setMode] = useState<"menu" | "subgroup" | "rename" | "move">("menu");
  if (mode === "subgroup") {
    return (
      <FieldsForm
        name=""
        submitLabel="Create"
        pending={false}
        onCancel={close}
        onSubmit={(f) => change((list) => createGroup(list, f.name, group.id), () => { close(); onCreated(); })}
      />
    );
  }
  if (mode === "rename") {
    return (
      <FieldsForm
        name={group.name}
        submitLabel="Save"
        pending={false}
        onCancel={close}
        onSubmit={(f) => (f.name === group.name ? close() : change((list) => renameGroup(list, group.id, f.name), close))}
      />
    );
  }
  if (mode === "move") {
    return (
      <MoveToPanel
        tree={tree}
        current={group.parent}
        exclude={projectSubtree(tree, group.id)}
        onPick={(parent) => change((list) => moveGroup(list, group.id, parent), close)}
      />
    );
  }
  const confirmDelete = () => {
    if (!window.confirm(`Delete the project group "${group.name}"?\n\nIts projects and subgroups move up one level; no runs are touched.`)) return;
    change((list) => deleteGroup(list, group.id), () => { close(); onDeleted(); });
  };
  return (
    <div className="menu-list">
      <button className="menu-item" onClick={() => setMode("subgroup")}>New subgroup…</button>
      <button className="menu-item" onClick={() => setMode("rename")}>Rename</button>
      <button className="menu-item" onClick={() => setMode("move")}>Move to…</button>
      <button className="menu-item danger" onClick={confirmDelete}>Delete…</button>
    </div>
  );
}

/** "⋯" on a project: Move to… a group (or the top level). */
function ProjectMenu({ name, tree, change }: { name: string; tree: ProjectTree; change: Change }) {
  return (
    <Popover label="⋯" buttonClassName="row-menu-button" title={`Move the project ${name} to a group`}>
      {(close) => (
        <MoveToPanel
          tree={tree}
          current={tree.groupOf.get(name) ?? null}
          exclude={new Set()}
          onPick={(groupId) => change((list) => fileProject(list, name, groupId), close)}
        />
      )}
    </Popover>
  );
}
