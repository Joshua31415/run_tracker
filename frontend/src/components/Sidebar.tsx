import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import type { ProjectGroup, Run, RunStatus, Tag } from "../api/types";
import { launcherLabelOf, useCapabilities } from "../api/useCapabilities";
import { ALL_RUNS, matchesFilter, matchesProject, sameFilter, type FilterChange, type RunFilter } from "../lib/runFilters";
import { buildProjectTree, projectScope } from "../lib/projectTree";
import type { SweepTree } from "../lib/sweepTree";
import { sortStatuses, statusHint, statusLabel } from "../lib/runStatus";
import type { ActionFeedback } from "../lib/feedback";
import { TagMenu } from "./GroupMenu";
import { ProjectTreeView } from "./ProjectTree";
import "./Sidebar.css";
import { SweepTreeView, type TreeStatus } from "./SweepTree";

interface Props {
  runs: Run[]; // the runs counted: hidden runs and the search are already applied
  allRuns: Run[]; // every run, before hiding and the search: which sweeps, groups and tags a project lists
  tree: SweepTree; // the group tree with the sweeps filed in it; a group filter matches the sweeps below it
  treeStatus?: TreeStatus; // whether the groups and sweeps of `tree` have loaded
  tags: Tag[];
  project: string | null; // the selected project; null: all projects, a project group, or none chosen yet
  projectGroup?: number | null; // the selected project group (see `parseProjectGroup`); null: none
  noProject?: boolean; // none chosen yet (see `noProjectChosen`): neither a project nor a view is active
  onSelectProject: (project: string | null, group?: number | null) => void; // both null: all projects
  active: RunFilter; // the view filter
  onSelect: (filter: FilterChange) => void;
  statuses: RunStatus[]; // the statuses the table is filtered by; none: every status
  onToggleStatus: (status: RunStatus) => void;
  feedback: ActionFeedback; // for the menus of groups, sweeps and tags
  deletedCount: number | undefined; // runs deleted in the dashboard; undefined while it loads
  draggedRuns?: Run[] | null; // runs being dragged from the table onto the sweep tree; null: none
  projectGroups?: ProjectGroup[]; // the `project_groups` setting; none by default
}

/** Projects (a tree of project groups, see `ProjectTreeView`), views, statuses, sweeps and tags,
 * each with its number of runs. The selected project (or project group, or all projects) is the
 * scope: the views, statuses, sweeps, groups and tags below it count only
 * its runs, and those without a run in it are not listed (the active one stays). One view, sweep,
 * group or tag is the active filter; any number of statuses can be on besides it (a click turns
 * one on or off). The Sweeps section, with its heading, is a tree of nested groups whose leaves
 * are the sweeps (see `SweepTreeView`); "+" at its heading makes a group, and sweeps and groups
 * can be dragged into groups, and runs from the table into sweeps. Groups, sweeps and tags have a "⋯" menu.
 * "Deleted runs" at the end is a link to its own page. */
export function Sidebar(props: Props) {
  const { runs, allRuns, tree, treeStatus = "ready", tags, project, noProject = false } = props;
  const { onSelectProject, active, onSelect, statuses, onToggleStatus, feedback, deletedCount, draggedRuns } = props;
  const { projectGroups = [], projectGroup = null } = props;
  const scope = projectScope(buildProjectTree(projectGroups), project, projectGroup);
  // The active statuses stay listed when the search or hiding leaves them no runs.
  const inProject = runs.filter((r) => matchesProject(r, scope));
  const listedStatuses = sortStatuses([...inProject.map((r) => r.status), ...statuses]);
  const caps = useCapabilities();
  // A status explained in the words of the sources of its runs (a timeout names their job system).
  const hintOf = (status: RunStatus) =>
    statusHint(status, launcherLabelOf(caps, inProject.filter((r) => r.status === status).map((r) => r.source)));

  const row = (
    key: string, label: string, count: number, isActive: boolean, onClick: () => void, menu?: ReactNode, title = label,
  ) => (
    <div key={key} className={`sidebar-row${isActive ? " active" : ""}`}>
      <button className="sidebar-item" onClick={onClick} title={title}>
        <span className="label">{label}</span>
        <span className="count">{count}</span>
      </button>
      {menu}
    </div>
  );
  const count = (filter: RunFilter) => inProject.filter((r) => matchesFilter(r, filter, tree)).length;
  const item = (filter: RunFilter, label: string, key: string, menu?: ReactNode, title?: string) =>
    row(key, label, count(filter), !noProject && sameFilter(filter, active), () => onSelect(filter), menu, title);
  // Within a project, only the tags with runs in it (hidden runs and runs the search leaves out
  // too, so they do not come and go while typing), and the active one.
  const listed = (filter: RunFilter) =>
    scope === null ||
    allRuns.some((r) => matchesProject(r, scope) && matchesFilter(r, filter, tree)) ||
    sameFilter(filter, active);
  const tagFilter = (t: Tag): RunFilter => ({ kind: "tag", name: t.name });
  const projectRuns = allRuns.filter((r) => matchesProject(r, scope));
  const listedTags = tags.filter((t) => listed(tagFilter(t)));
  const empty = (text: string) => <div className="sidebar-empty">{text}</div>;
  // After the active tag is deleted, the table shows all runs.
  const leaveIfActive = (filter: RunFilter) => () => {
    if (sameFilter(filter, active)) onSelect(ALL_RUNS);
  };

  return (
    <nav className="sidebar">
      <ProjectTreeView
        groups={projectGroups}
        runs={runs}
        allRuns={allRuns}
        project={project}
        projectGroup={projectGroup}
        noProject={noProject}
        onSelectProject={onSelectProject}
        feedback={feedback}
      />

      <h4 className="small-heading">Views</h4>
      {item(ALL_RUNS, "All runs", "all")}
      {item({ kind: "favorites" }, "★ Favorites", "favorites")}

      <h4 className="small-heading">Status</h4>
      {listedStatuses.map((status) => {
        const on = statuses.includes(status);
        return (
          <div key={status} className={`sidebar-row${on ? " active" : ""}`}>
            <button
              className="sidebar-item"
              aria-pressed={on}
              onClick={() => onToggleStatus(status)}
              title={`${hintOf(status)} ${on ? "Click to turn this filter off." : "Click to show only runs with this status; several can be on."}`}
            >
              <span className="label">{statusLabel(status)}</span>
              <span className="count">{inProject.filter((r) => r.status === status).length}</span>
            </button>
          </div>
        );
      })}
      {listedStatuses.length === 0 && empty("none")}

      <SweepTreeView
        tree={tree}
        status={treeStatus}
        counted={inProject}
        projectRuns={projectRuns}
        allRuns={allRuns}
        listEveryGroup={scope === null}
        active={active}
        onSelect={onSelect}
        feedback={feedback}
        draggedRuns={draggedRuns}
      />

      <h4 className="small-heading">Tags</h4>
      {listedTags.map((t) => {
        const filter = tagFilter(t);
        // A renamed active tag stays the filter under its new name.
        const onRenamed = (name: string) => {
          if (sameFilter(filter, active)) onSelect({ kind: "tag", name });
        };
        const menu = <TagMenu tag={t} feedback={feedback} onRenamed={onRenamed} onDeleted={leaveIfActive(filter)} />;
        return item(filter, t.name, t.name, menu);
      })}
      {listedTags.length === 0 && empty(tags.length === 0 ? "none yet" : "none")}

      <h4 className="small-heading">Trash</h4>
      <div className="sidebar-row">
        <Link className="sidebar-item" to="/deleted" title="Restore deleted runs, or remove their files">
          <span className="label">Deleted runs</span>
          <span className="count">{deletedCount ?? ""}</span>
        </Link>
      </div>
    </nav>
  );
}
