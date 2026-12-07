import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { errorText } from "../api/client";
import {
  useDeletedRuns,
  useExperimentBaselines,
  useGroups,
  useSweeps,
  useRuns,
  useSetTableColumns,
  useSettings,
  useTags,
} from "../api/hooks";
import type { Run, RunStatus, Settings } from "../api/types";
import { ColumnPicker } from "../components/ColumnPicker";
import { ContextMenu, type Point } from "../components/ContextMenu";
import { EmptyRuns } from "../components/EmptyRuns";
import { ErrorLine } from "../components/ErrorLine";
import { ExperimentSummary } from "../components/ExperimentSummary";
import { RefreshError } from "../components/RefreshError";
import { ActionButtons, ActionMenu } from "../components/RunActions";
import { RunsTable } from "../components/RunsTable";
import { Sidebar } from "../components/Sidebar";
import { SweepTakeaway } from "../components/SweepTakeaway";
import { useRunActions } from "../components/useRunActions";
import { useErrorLine } from "../lib/feedback";
import { plural } from "../lib/format";
import { rememberRunsView } from "../lib/lastRunsView";
import { setCheckedRuns } from "../lib/chatContext";
import { usePageTitle } from "../lib/pageTitle";
import { queryFailure } from "../lib/queryFailure";
import { selectionForContextMenu } from "../lib/runActions";
import {
  ALL_RUNS,
  filterForProject,
  filterToParams,
  matchesFilter,
  matchesProject,
  matchesStatus,
  missingFilterText,
  parseFilter,
  noProjectChosen,
  parseProject,
  parseProjectGroup,
  parseStatuses,
  sameFilter,
  itemKey,
  sweepDescription,
  type TreeItem,
  visibleRuns,
  withStatuses,
  type FilterChange,
} from "../lib/runFilters";
import { buildProjectTree, projectScope } from "../lib/projectTree";
import { runLabels } from "../lib/runLabels";
import type { ColumnSort } from "../lib/runsTable";
import {
  followUrlSearch,
  matchesViewed,
  parseTableView,
  withFilter,
  withProject,
  withTableView,
  type TableView,
  type ViewedFilter,
} from "../lib/runsView";
import { buildSweepTree, groupOfSweep, groupPath, type SweepTree } from "../lib/sweepTree";
import { setIncluded, storedSelection } from "../lib/selection";
import "./RunsPage.css";

/** Home: sidebar filters, toolbar and the runs table. Waits for the settings, which name the
 * table columns the runs are fetched with. The actions on the selected runs (see `useRunActions`)
 * are in the toolbar and in the menu a right-click on a row opens; a right-click on a run that is
 * not selected selects only that run first. Selected runs can be dragged onto the sidebar's sweeps
 * (see `SweepTreeView`). The table's URL is remembered for the links back to
 * it (see `runsHomeUrl`). */
export function RunsPage() {
  const settings = useSettings();
  const location = useLocation();
  usePageTitle("");
  useEffect(() => rememberRunsView(location.search), [location.search]);
  const failure = queryFailure(settings);
  if (failure.page) return <div className="message error">Could not load settings: {errorText(failure.page)}</div>;
  if (!settings.data) return <div className="message">Loading…</div>;
  return (
    <RunsView settings={settings.data} settingsError={failure.refresh} onRetrySettings={() => void settings.refetch()} />
  );
}

interface RunsViewProps {
  settings: Settings;
  settingsError: Error | null; // refetching the settings failed; `settings` is the data it had
  onRetrySettings: () => void;
}

function RunsView({ settings, settingsError, onRetrySettings }: RunsViewProps) {
  const columns = settings.table_columns;
  const runs = useRuns(columns);
  const runsFailure = queryFailure(runs);
  const groups = useGroups();
  const sweeps = useSweeps();
  const tree = useMemo(() => buildSweepTree(groups.data ?? [], sweeps.data ?? []), [groups.data, sweeps.data]);
  // Until both lists have loaded, the sidebar shows no tree: an empty one would look final.
  const treeStatus = (queryFailure(groups).page ?? queryFailure(sweeps).page)
    ? "failed"
    : groups.data === undefined || sweeps.data === undefined ? "loading" : "ready";
  const tags = useTags();
  const baselines = useExperimentBaselines();
  const deletedRuns = useDeletedRuns();
  const [menuAt, setMenuAt] = useState<Point | null>(null); // the open right-click menu
  // The runs being dragged from the table onto the sidebar's sweeps; null: no drag.
  const [draggedRuns, setDraggedRuns] = useState<Run[] | null>(null);
  const setColumns = useSetTableColumns();
  const feedback = useErrorLine();
  // The project, filter, statuses, search, "Show hidden", the viewed filter and sort order live in the URL (see
  // lib/runsView.ts).
  const [searchParams, setSearchParams] = useSearchParams();
  const view = useMemo(() => parseTableView(searchParams), [searchParams]);
  const showHidden = view.showHidden;
  // The search box keeps its own text and copies it to the URL: the router updates the URL in a
  // transition, and an input driven by it would lag behind the typing.
  const [search, setSearch] = useState(view.search);
  // Its writes not yet seen in the URL; a `q` that is not one of them (Back, Forward, the title
  // link) replaces the box's text.
  const pendingSearch = useRef<string[]>([]);
  useEffect(() => {
    const { pending, adopt } = followUrlSearch(pendingSearch.current, view.search);
    pendingSearch.current = pending;
    if (adopt) setSearch(view.search);
  }, [view.search]);
  // Selected runs survive a visit to a run or to Compare (see `storedSelection`).
  const [selected, setSelectedState] = useState(storedSelection.get);
  const setSelected = (ids: string[]) => {
    storedSelection.set(ids);
    setSelectedState(ids);
  };

  const project = parseProject(searchParams);
  const projectGroup = parseProjectGroup(searchParams);
  const projectTree = useMemo(() => buildProjectTree(settings.project_groups), [settings.project_groups]);
  // The projects shown: the selected one, those of the selected group, or all (null).
  const scope = useMemo(() => projectScope(projectTree, project, projectGroup), [projectTree, project, projectGroup]);
  const noProject = noProjectChosen(searchParams); // the table shows no runs until a project is picked
  // Keyed on the filter's URL text, so `filter` keeps its identity while the filter does not change.
  const filterKey = filterToParams(parseFilter(searchParams)).toString();
  const filter = useMemo(() => parseFilter(new URLSearchParams(filterKey)), [filterKey]);
  const statusKey = withStatuses(new URLSearchParams(), parseStatuses(searchParams)).toString();
  const statuses = useMemo(() => parseStatuses(new URLSearchParams(statusKey)), [statusKey]);
  const counted = useMemo(() => visibleRuns(runs.data ?? [], { search, showHidden }), [runs.data, search, showHidden]);
  // The runs of the project, the sidebar filters and the search; the viewed filter picks from them.
  const inScope = useMemo(
    () =>
      noProject
        ? []
        : counted.filter((r) => matchesProject(r, scope) && matchesFilter(r, filter, tree) && matchesStatus(r, statuses)),
    [counted, noProject, scope, filter, tree, statuses],
  );
  const shown = useMemo(() => inScope.filter((r) => matchesViewed(r, view.viewed)), [inScope, view.viewed]);
  const unviewedCount = inScope.filter((r) => !r.annotations.viewed).length;
  // The Source and Project columns show only when the runs of the project and the view filter (and
  // "Show hidden") differ in them. Not those of the search or the status filter: the columns must
  // not come and go while typing.
  const { showSource, showExperiment } = useMemo(() => {
    const inFilter = visibleRuns(runs.data ?? [], { search: "", showHidden }).filter(
      (r) => matchesProject(r, scope) && matchesFilter(r, filter, tree),
    );
    const differ = (value: (r: Run) => string) => new Set(inFilter.map(value)).size > 1;
    return { showSource: differ((r) => r.source), showExperiment: differ((r) => r.experiment) };
  }, [runs.data, showHidden, scope, filter, tree]);
  const labels = useMemo(() => runLabels(runs.data ?? []), [runs.data]);
  // Selected runs the filters hide stay selected, but the actions apply to the shown ones only.
  const selectedRuns = useMemo(() => {
    const byId = new Map(shown.map((r) => [r.run_id, r]));
    return selected.flatMap((id) => byId.get(id) ?? []);
  }, [shown, selected]);
  useEffect(() => setCheckedRuns(selectedRuns.map((r) => r.run_id)), [selectedRuns]);
  useEffect(() => () => setCheckedRuns([]), []);
  const baselineIds = useMemo(() => new Set((baselines.data ?? []).map((b) => b.run_id)), [baselines.data]);
  const activeGroup = filter.kind === "group" ? groups.data?.find((g) => g.id === filter.id) : undefined;
  const sweepNames = useMemo(() => [...new Set((runs.data ?? []).flatMap((r) => r.sweep ?? []))].sort(), [runs.data]);
  // The selected sweep's place in the tree and its dashboard description.
  const sweepGroupId = filter.kind === "sweep" ? groupOfSweep(tree, filter.name) : null;
  const ownSweepDescription = filter.kind === "sweep" ? (tree.sweepRows.get(filter.name)?.description ?? "") : "";
  // What the selected sweep tests, from its runs in the project (hidden ones too).
  const sweepText = useMemo(
    () => filter.kind === "sweep"
      ? sweepDescription((runs.data ?? []).filter((r) => matchesProject(r, scope)), filter.name)
      : null,
    [runs.data, scope, filter],
  );

  // With no project chosen yet, picking a view or a status, searching or "Show hidden" shows the
  // runs of all projects.
  const fromStart = (params: URLSearchParams) => (noProjectChosen(params) ? withProject(params, null) : params);
  const changeView = (change: Partial<TableView>) =>
    setSearchParams((prev) => withTableView(fromStart(prev), change), { replace: true });
  // The filter that is on already (clicking an open group's name closes it) adds no history entry.
  // Starts from the latest URL, not the render's: router applies `setSearchParams` in a
  // transition, so a second click before the re-render must see the first.
  const latestParams = useRef(searchParams);
  useEffect(() => {
    latestParams.current = searchParams;
  }, [searchParams]);
  const selectFilter = (change: FilterChange) => {
    const prev = latestParams.current;
    const current = parseFilter(prev);
    const f = typeof change === "function" ? change(current) : change;
    const next = withTableView(withFilter(fromStart(prev), f), { search });
    latestParams.current = next;
    setSearchParams(next, { replace: sameFilter(f, current) && !noProjectChosen(prev) });
  };
  // A sweep selection with no runs in the new project moves to its newest sweep (see `filterForProject`).
  const selectProject = (p: string | null, group: number | null = null) =>
    setSearchParams((prev) => {
      const next = withTableView(withProject(prev, p, group), { search });
      const current = parseFilter(prev);
      const f = filterForProject(current, runs.data, projectScope(projectTree, p, group), tree);
      return sameFilter(f, current) ? next : withFilter(next, f);
    });
  // From `prev`, not `statuses`: a second click before the page re-renders must see the first.
  const toggleStatus = (status: RunStatus) =>
    setSearchParams((prev) => {
      const current = parseStatuses(prev);
      const next = setIncluded(current, status, !current.includes(status));
      return withTableView(withStatuses(fromStart(prev), next), { search });
    });
  const notShown = selected.length - selectedRuns.length; // selected, but filtered out
  const missingFilter = missingFilterText(filter, groups.data, tags.data, runs.data);
  // Neither the view filter nor the status filter; the project, search, hidden and sort are kept.
  const showAllRuns = withStatuses(withFilter(searchParams, ALL_RUNS), []);
  const actions = useRunActions({
    selectedRuns,
    labels,
    tags: tags.data ?? [],
    sweepNames,
    feedback,
    onDeleted: (ids) => setSelected(storedSelection.get().filter((id) => !ids.includes(id))),
  });
  const openMenu = (runId: string, at: Point) => {
    setSelected(selectionForContextMenu(selected, runId));
    setMenuAt(at);
  };

  return (
    <>
      <Sidebar
        runs={counted}
        allRuns={runs.data ?? []}
        tree={tree}
        treeStatus={treeStatus}
        tags={tags.data ?? []}
        project={project}
        projectGroup={projectGroup}
        noProject={noProject}
        onSelectProject={selectProject}
        active={filter}
        onSelect={selectFilter}
        statuses={statuses}
        onToggleStatus={toggleStatus}
        feedback={feedback}
        deletedCount={deletedRuns.data?.length}
        draggedRuns={draggedRuns}
        projectGroups={settings.project_groups}
      />
      <main className="page">
        <div className="toolbar">
          <input
            className="text-input search-input"
            type="search"
            placeholder="Search runs, tags, notes…"
            aria-label="Search runs"
            title="Matches the run's name, ID, source, project, status, tags, note, sweep, sweep description and description"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              pendingSearch.current.push(e.target.value);
              changeView({ search: e.target.value });
            }}
          />
          <ColumnPicker
            columns={columns}
            experiment={project ?? undefined}
            onToggle={(c) => {
              const show = !columns.includes(c);
              setColumns.mutate((current) => setIncluded(current, c, show));
            }}
            disabled={setColumns.isPending}
          />
          <label className="toggle">
            <input type="checkbox" checked={showHidden} onChange={(e) => changeView({ showHidden: e.target.checked })} />
            Show hidden
          </label>
          {setColumns.isError && <span className="message error">Could not save columns: {errorText(setColumns.error)}</span>}
          <span className="spacer" />
          {notShown > 0 && (
            <button
              className="button"
              title={`${plural(notShown, "selected run")} ${notShown === 1 ? "is" : "are"} not shown by the current filter or search`}
              onClick={() => setSelected([])}
            >
              Clear selection
            </button>
          )}
          <span className="muted">{selectedRuns.length === 0 ? "" : `${selectedRuns.length} selected`}</span>
          <ActionButtons actions={actions} />
        </div>
        <RefreshError error={settingsError} onRetry={onRetrySettings} />
        <RefreshError error={runsFailure.refresh} onRetry={() => void runs.refetch()} />
        <ErrorLine error={feedback.error} onDismiss={feedback.clear} />
        {activeGroup && (
          <div className="group-info">
            <strong>{groupPath(tree, activeGroup.id)}</strong>
            {activeGroup.description !== "" && <span className="group-description">{activeGroup.description}</span>}
          </div>
        )}
        {filter.kind === "sweep" && (
          <div className="group-info sweep-info">
            {sweepGroupId !== null && <span className="muted">{groupPath(tree, sweepGroupId)} / </span>}
            <strong>{filter.name}</strong>
            {sweepText !== null && <span className="group-description">{sweepText}</span>}
            {ownSweepDescription !== "" && <span className="group-description">{ownSweepDescription}</span>}
            {/* Keyed by the sweep: an open draft belongs to its sweep and is dropped when another one is selected. */}
            <SweepTakeaway key={filter.name} name={filter.name} takeaway={tree.sweepRows.get(filter.name)?.takeaway ?? ""} />
          </div>
        )}
        {filter.kind === "tree" && (
          <div className="group-info tree-info">
            <strong>{filter.items.length} selected</strong>
            {filter.items.map((item) => (
              <span key={itemKey(item)}>{treeItemText(item, tree, groups.data !== undefined)}</span>
            ))}
          </div>
        )}
        {project !== null && (
          <ExperimentSummary
            experiment={project}
            runCount={(runs.data ?? []).filter((r) => r.experiment === project).length}
            feedback={feedback}
          />
        )}
        {projectGroup !== null && !projectTree.groups.has(projectGroup) && (
          <div className="message">That project group no longer exists. Pick a project on the left.</div>
        )}
        {runsFailure.page && <div className="message error">Could not load runs: {errorText(runsFailure.page)}</div>}
        {runs.isPending && <div className="message">Loading runs…</div>}
        {runs.data && runs.data.length > 0 && noProject && (
          <div className="message">Pick a project on the left, or “All projects” to see every run.</div>
        )}
        {runs.data && !(runs.data.length > 0 && noProject) && (
          <>
            <ViewedFilterButtons
              value={view.viewed}
              counts={{ all: inScope.length, unviewed: unviewedCount, viewed: inScope.length - unviewedCount }}
              onChange={(viewed) => changeView({ viewed })}
            />
            <RunsTable
              runs={shown}
              columns={columns}
              labels={labels}
              selected={selected}
              onSelectedChange={setSelected}
              sorting={view.sorting}
              onSortingChange={(sorting: ColumnSort[]) => changeView({ sorting })}
              feedback={feedback}
              experimentBaselines={baselineIds}
              showSource={showSource}
              showExperiment={showExperiment}
              onRowContextMenu={openMenu}
              onDragRuns={(dragging) => setDraggedRuns(dragging ? selectedRuns : null)}
            />
            {runs.data.length === 0 ? (
              <EmptyRuns />
            ) : missingFilter !== null ? (
              <div className="message">
                {missingFilter} <Link to={{ pathname: "/", search: showAllRuns.toString() }}>Show all runs</Link>
              </div>
            ) : (
              shown.length === 0 && <div className="message">No runs match.</div>
            )}
          </>
        )}
      </main>
      {menuAt && selectedRuns.length > 0 && (
        <ContextMenu key={`${menuAt.x},${menuAt.y}`} at={menuAt} onClose={() => setMenuAt(null)}>
          <ActionMenu
            actions={actions}
            heading={
              selectedRuns.length === 1
                ? (labels.get(selectedRuns[0].run_id) ?? selectedRuns[0].display_name)
                : `${selectedRuns.length} runs`
            }
            close={() => setMenuAt(null)}
          />
        </ContextMenu>
      )}
    </>
  );
}

const VIEWED_LABELS: Record<ViewedFilter, string> = { all: "All", unviewed: "● Not viewed", viewed: "○ Viewed" };

/** All | ● Not viewed | ○ Viewed above the table, each with its number of runs; the symbols are the
 * legend of the table's viewed column, and the line beside says what the dot means. */
function ViewedFilterButtons(props: {
  value: ViewedFilter;
  counts: Record<ViewedFilter, number>;
  onChange: (value: ViewedFilter) => void;
}) {
  return (
    <div className="viewed-filter">
      <span className="button-group" role="group" aria-label="Viewed filter">
        {(["all", "unviewed", "viewed"] as const).map((v) => (
          <button key={v} className="button" aria-pressed={props.value === v} onClick={() => props.onChange(v)}>
            {VIEWED_LABELS[v]} <span className="muted">{props.counts[v]}</span>
          </button>
        ))}
      </span>
      <span className="muted viewed-legend">
        The dot after a run's name: <span className="viewed-dot">●</span> you have not opened its page yet, ○ you have. Click a dot to
        change it.
      </span>
    </div>
  );
}

/** How the info box lists a selected tree item: a sweep's name, a group's path, "No sweep". */
function treeItemText(item: TreeItem, tree: SweepTree, groupsLoaded: boolean): string {
  if (item.kind === "sweep") return item.name;
  if (item.kind === "nosweep") return "No sweep";
  if (tree.groups.has(item.id)) return groupPath(tree, item.id);
  return groupsLoaded ? "(no longer exists)" : "…"; // not known until the groups have loaded
}
