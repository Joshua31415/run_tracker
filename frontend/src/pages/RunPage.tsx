import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, errorText } from "../api/client";
import {
  useDeleteRuns,
  useExperimentBaselines,
  useGroups,
  useRun,
  useRunConfig,
  useRunDiff,
  useRuns,
  useScalars,
  useOpenFolder,
  useServerInfo,
  useSetExperimentBaseline,
  useSetPinnedConfigKeys,
  useSetPinnedCurves,
  useSettings,
  useSetViewed,
  useSweeps,
} from "../api/hooks";
import type { CheckpointGroup, RunDetail } from "../api/types";
import { useCapabilities } from "../api/useCapabilities";
import { CurveToolbar, type CurveControls } from "../components/CurveToolbar";
import { ErrorLine } from "../components/ErrorLine";
import { FavoriteButton } from "../components/FavoriteButton";
import { PageMessage } from "../components/PageMessage";
import { Popover } from "../components/Popover";
import { RefreshError } from "../components/RefreshError";
import { RunPolicyButton } from "../components/RunPolicyButton";
import { StatusBadge } from "../components/StatusBadge";
import { TagEditor } from "../components/TagEditor";
import { diffKeys, experimentBaselineOf } from "../lib/baseline";
import { chartGroup, type ChartGroup } from "../lib/chartSync";
import { styleFor } from "../lib/colors";
import { toCurveSeries, type CurveSeries } from "../lib/curveData";
import { defaultOpenSections, matchesCurveFilter, useCurveView, type CurveView } from "../lib/curveView";
import { useErrorLine, withFeedback, type ActionFeedback } from "../lib/feedback";
import { formatStarted, projectNotesUrl } from "../lib/format";
import { runsHomeUrl } from "../lib/lastRunsView";
import { usePageTitle } from "../lib/pageTitle";
import { deleteBlockedReason, deleteConfirmText, localDeleteWarning } from "../lib/runActions";
import { usePins, type Pins } from "../lib/pins";
import { queryFailure } from "../lib/queryFailure";
import { ALL_RUNS, filterToParams } from "../lib/runFilters";
import { runLabels } from "../lib/runLabels";
import { setIncluded, storedSelection } from "../lib/selection";
import { buildSweepTree, groupOfSweep, groupPath } from "../lib/sweepTree";
import { groupTags, splitTimeTags } from "../lib/smoothing";
import { defaultGroup, groupForIteration, parseIterationParam, setRunIteration } from "../lib/checkpointGroups";
import { CodePanel } from "../panels/CodePanel";
import { ConfigDiffPanel } from "../panels/ConfigDiffPanel";
import { ConfigTreePanel } from "../panels/ConfigTreePanel";
import { CurvePanel } from "../panels/CurvePanel";
import { NotePanel } from "../panels/NotePanel";
import { PinnedKeysPanel } from "../panels/PinnedKeysPanel";
import { RewardTermsPanel } from "../panels/RewardTermsPanel";
import { JobLogPanel } from "../panels/JobLogPanel";
import { VisualizationPanel } from "../panels/VisualizationPanel";
import "./RunPage.css";

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "curves", label: "Curves" },
  { id: "visualizations", label: "Visualizations" },
  { id: "config", label: "Config" },
  { id: "code", label: "Code" },
] as const;
type Tab = (typeof TABS)[number]["id"];

const parseTab = (value: string | null): Tab => TABS.find((t) => t.id === value)?.id ?? "overview";

const NO_COLUMNS: string[] = [];

/** `/run?id=<run ID>&tab=overview|curves|visualizations|config|code&iter=<n>|other`. `iter` is the checkpoint
 * group whose visualizations are shown (left out for the default group, see `lib/checkpointGroups.ts`). */
export function RunPage() {
  const [params, setParams] = useSearchParams();
  const id = params.get("id") ?? "";
  const run = useRun(id);
  const failure = queryFailure(run, { goneOn404: true }); // a 404: the run is gone

  if (id === "") return <PageMessage>No run given.</PageMessage>;
  if (failure.page) {
    if (failure.page instanceof ApiError && failure.page.status === 404) return <PageMessage>There is no run {id}.</PageMessage>;
    return <PageMessage error>Could not load the run: {errorText(failure.page)}</PageMessage>;
  }
  if (!run.data) return <main className="page message">Loading…</main>;

  const selectTab = (tab: Tab) =>
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      next.set("tab", tab);
      return next;
    });
  const checkpointGroups = run.data.visualization_groups;
  const selectCheckpointGroup = (group: CheckpointGroup) =>
    setParams((prev) => setRunIteration(prev, checkpointGroups, group), { replace: true });
  // Keyed by run, so that tab-local state (a note being typed, a zoom) starts fresh per run. The
  // curve view (controls, open sections, filter) is kept for the browser tab, see `useCurveView`.
  return (
    <RunView
      key={run.data.run_id}
      run={run.data}
      refreshError={failure.refresh}
      onRetry={() => void run.refetch()}
      tab={parseTab(params.get("tab"))}
      onSelectTab={selectTab}
      checkpointGroup={groupForIteration(checkpointGroups, parseIterationParam(params.get("iter")))}
      onSelectCheckpointGroup={selectCheckpointGroup}
    />
  );
}

/** Marks the run as viewed once when its page opens (the runs table shows unviewed runs in bold).
 * A failure is not reported: the run just stays unviewed. */
function useMarkViewed(run: RunDetail) {
  const { mutate } = useSetViewed();
  const marked = useRef(false); // RunView is keyed by run, so once per run
  const viewed = run.annotations.viewed;
  useEffect(() => {
    if (viewed || marked.current) return;
    marked.current = true;
    mutate({ ids: [run.run_id], value: true });
  }, [viewed, run.run_id, mutate]);
}

interface RunViewProps {
  run: RunDetail;
  refreshError: Error | null; // refetching the run failed; `run` is the data it had
  onRetry: () => void;
  tab: Tab;
  onSelectTab: (tab: Tab) => void;
  checkpointGroup: CheckpointGroup | undefined; // the checkpoint group whose visualizations are shown
  onSelectCheckpointGroup: (group: CheckpointGroup) => void;
}

function RunView({ run, refreshError, onRetry, tab, onSelectTab, checkpointGroup, onSelectCheckpointGroup }: RunViewProps) {
  const runs = useRuns(NO_COLUMNS); // to tell the run apart from others of its name in the title
  useMarkViewed(run);
  const label = useMemo(() => runLabels(runs.data ?? [run]).get(run.run_id) ?? run.display_name, [runs.data, run]);
  usePageTitle(label);
  const settings = useSettings();
  const [curveView, changeCurveView] = useCurveView();
  const settingsFailure = queryFailure(settings);
  const feedback = useErrorLine(); // failed annotation, baseline, pin and settings changes
  // Pinned curves (Overview, Curves tab) and pinned config keys (Overview, Config tab).
  const settingsMissing = settingsFailure.page !== null;
  const curvePins = usePins(settings.data?.pinned_curves, settingsMissing, useSetPinnedCurves(), feedback);
  const keyPins = usePins(settings.data?.pinned_config_keys, settingsMissing, useSetPinnedConfigKeys(), feedback);
  // "Run policy" plays the shown group's checkpoint when the user chose it, else the newest.
  const chosen = checkpointGroup === defaultGroup(run.visualization_groups) ? undefined : checkpointGroup;
  const { step, launcherLabel } = useCapabilities().source(run.source);
  const visualizationPanel = (columns: number, keysOnAll = false) => (
    <VisualizationPanel
      runId={run.run_id}
      step={step}
      groups={run.visualization_groups}
      selected={checkpointGroup}
      onSelect={onSelectCheckpointGroup}
      runDir={run.visualization_dir}
      columns={columns}
      keysOnAll={keysOnAll}
    />
  );

  return (
    <main className="page run-page">
      <RunHeader
        run={run}
        label={label}
        step={step}
        launcherLabel={launcherLabel}
        chosen={chosen}
        feedback={feedback}
      />
      <RefreshError error={refreshError} onRetry={onRetry} />
      <RefreshError error={settingsFailure.refresh} onRetry={() => void settings.refetch()} />
      <ErrorLine error={feedback.error} onDismiss={feedback.clear} />
      {run.error !== null && <div className="run-warning">⚠ {run.error}</div>}
      {settingsFailure.page && <div className="message error">Could not load the settings: {errorText(settingsFailure.page)}</div>}
      <nav className="run-tabs" role="tablist">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={t.id === tab}
            className={t.id === tab ? "run-tab active" : "run-tab"}
            onClick={() => onSelectTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </nav>
      {tab === "overview" && (
        <OverviewTab
          run={run}
          controls={curveView}
          curvePins={curvePins}
          keyPins={keyPins}
          feedback={feedback}
          visualizationPanel={visualizationPanel(2)}
        />
      )}
      {tab === "curves" && <CurvesTab run={run} view={curveView} onChangeView={changeCurveView} pins={curvePins} />}
      {tab === "visualizations" && visualizationPanel(3, true)}
      {tab === "config" && <ConfigTab runId={run.run_id} source={run.source} jobId={run.job_id} pins={keyPins} />}
      {tab === "code" && <CodePanel runId={run.run_id} />}
    </main>
  );
}

interface RunHeaderProps {
  run: RunDetail;
  label: string; // tells the run apart from others of its name (see `runLabels`)
  step: string; // what one step of the run is called, e.g. "iteration"
  launcherLabel: string | null; // its source's name for its job system
  chosen: CheckpointGroup | undefined; // the group whose checkpoint "Run policy" plays; undefined: the newest
  feedback: ActionFeedback;
}

function RunHeader({ run, label, step, launcherLabel, chosen, feedback }: RunHeaderProps) {
  const { annotations } = run;
  const baselines = useExperimentBaselines();
  const experimentBaseline = baselines.data ? experimentBaselineOf(baselines.data, run) : undefined;
  let iteration = "";
  if (run.last_iteration !== null) {
    iteration = `, ${step} ${run.last_iteration}` + (run.max_iterations !== null ? ` / ${run.max_iterations}` : "");
  }
  const groups = useGroups();
  const sweeps = useSweeps();
  const tree = useMemo(() => buildSweepTree(groups.data ?? [], sweeps.data ?? []), [groups.data, sweeps.data]);
  const facts = [run.source, formatStarted(run.started)];
  if (run.sweep !== null) {
    const filed = groupOfSweep(tree, run.sweep);
    facts.push(
      `sweep: ${run.sweep}` + (filed !== null ? ` (in ${groupPath(tree, filed)})` : "") + (run.sweep_by_hand ? " (set by hand)" : ""),
    );
  }
  const experimentUrl = `/?${filterToParams(ALL_RUNS, run.experiment)}`;

  return (
    <div className="run-header">
      <FavoriteButton runId={run.run_id} favorite={annotations.favorite} feedback={feedback} className="run-star" />
      <h1 className="run-name" title={run.run_id}>
        {run.display_name}
        {experimentBaseline === run.run_id && (
          <span className="baseline-mark" title="The project baseline">
            baseline
          </span>
        )}
      </h1>
      <span>
        <StatusBadge status={run.status} asOf={run.status_as_of} launcherLabel={launcherLabel} />
        {iteration}
      </span>
      <TagEditor runId={run.run_id} tags={annotations.tags} feedback={feedback} />
      <span className="spacer" />
      <span className="muted">
        <Link to={experimentUrl} title="The runs of this project">
          {run.experiment}
        </Link>
        {" ("}
        <Link to={projectNotesUrl(run.experiment)} title="The notes of this project">
          notes
        </Link>
        {")"}
        {` · ${facts.join(" · ")}`}
      </span>
      <RunPolicyButton runId={run.run_id} chosen={chosen} step={step} />
      <RunMenu
        run={run}
        label={label}
        experimentBaseline={experimentBaseline}
        baselinesError={baselines.error}
        feedback={feedback}
      />
    </div>
  );
}

interface RunMenuProps {
  run: RunDetail;
  label: string; // the run's name in the delete question
  experimentBaseline: string | null | undefined; // undefined while it loads or when it failed to
  baselinesError: Error | null; // the experiment baselines could not be loaded
  feedback: ActionFeedback;
}

/** "⋯" in the header: make the run the experiment baseline, or stop it being one, open its folder
 * on the server's desktop (when it has one), and delete the run. Once the server confirmed the
 * delete, the run leaves the stored selection and the runs table opens; the queries are refetched
 * after that.
 * Disabled until the experiment baselines are loaded; the tooltip says when they failed to. */
function RunMenu({ run, label, experimentBaseline, baselinesError, feedback }: RunMenuProps) {
  const setDefault = useSetExperimentBaseline();
  const navigate = useNavigate();
  const deleteRuns = useDeleteRuns((ids) => {
    storedSelection.set(storedSelection.get().filter((id) => !ids.includes(id)));
    navigate(runsHomeUrl());
  });
  const serverInfo = useServerInfo();
  const { desktop } = useCapabilities().features;
  const openFolder = useOpenFolder();
  const deleteBlocked = deleteBlockedReason([run]);
  const confirmDelete = (close: () => void) => {
    close();
    const keepDays = serverInfo.data?.trash_keep_days;
    if (!window.confirm(deleteConfirmText([label], keepDays, run.local ? [] : [run.source]))) return;
    const warning = localDeleteWarning(run.local ? [label] : [], 1, keepDays);
    if (warning !== null && !window.confirm(warning)) return;
    withFeedback(deleteRuns.mutateAsync([run.run_id]), feedback);
  };
  const isDefault = experimentBaseline === run.run_id;
  const save = (runId: string | null, close: () => void) =>
    withFeedback(setDefault.mutateAsync({ source: run.source, experiment: run.experiment, runId }), feedback, close);
  return (
    <Popover
      label="⋯"
      align="right"
      title={
        experimentBaseline === undefined && baselinesError !== null
          ? `Not available: could not load the project baselines: ${errorText(baselinesError)}`
          : "More actions"
      }
      disabled={experimentBaseline === undefined}
    >
      {(close) => (
        <div className="menu-list">
          {isDefault ? (
            <button className="menu-item" disabled={setDefault.isPending} onClick={() => save(null, close)}>
              Remove as project baseline
            </button>
          ) : (
            <button
              className="menu-item"
              disabled={setDefault.isPending}
              title={
                experimentBaseline
                  ? "Replaces the current project baseline. Runs with their own baseline keep it."
                  : "Runs of this project without their own baseline are compared against this run."
              }
              onClick={() => save(run.run_id, close)}
            >
              Set as project baseline
            </button>
          )}
          {desktop && (
            <button
              className="menu-item"
              disabled={openFolder.isPending}
              title={`Open ${run.local ? "its folder in the training logs" : `its copy from ${run.source}`} in the file manager on the desktop the dashboard runs on (on its screen, also when this page is viewed from another computer)`}
              onClick={() => withFeedback(openFolder.mutateAsync({ runId: run.run_id, what: "run" }), feedback, close)}
            >
              Open run folder
            </button>
          )}
          <button
            className="menu-item danger"
            disabled={deleteBlocked !== null || deleteRuns.isPending}
            title={
              deleteBlocked ??
              (run.local
                ? "Take this run out of the dashboard; its folder moves to the trash and is removed later"
                : "Take this run out of the dashboard and the sync; its files here are removed later")
            }
            onClick={() => confirmDelete(close)}
          >
            Delete run…
          </button>
        </div>
      )}
    </Popover>
  );
}

interface OverviewProps {
  run: RunDetail;
  controls: CurveControls;
  curvePins: Pins;
  keyPins: Pins;
  feedback: ActionFeedback;
  visualizationPanel: ReactNode;
}

function OverviewTab({ run, controls, curvePins, keyPins, feedback, visualizationPanel }: OverviewProps) {
  const [group] = useState(chartGroup); // the pinned curves share the cursor and the zoom
  const pinnedHere = useMemo(
    () => curvePins.items.filter((t) => run.scalar_tags.includes(t)),
    [curvePins.items, run.scalar_tags],
  );
  return (
    <div className="overview">
      <div className="overview-column">
        <ConfigDiffPanel run={run} feedback={feedback} />
        <NotePanel runId={run.run_id} note={run.annotations.note} />
        <h4 className="section-title small-heading">Pinned curves</h4>
        {curvePins.failed ? (
          <div className="muted">Not available: the settings could not be loaded.</div>
        ) : !curvePins.loaded ? (
          <div className="muted">Loading…</div>
        ) : curvePins.items.length === 0 ? (
          <div className="muted">No pinned curves. Pin curves on the Curves tab.</div>
        ) : pinnedHere.length === 0 ? (
          <div className="muted">This run has none of the pinned curves.</div>
        ) : (
          <RunCurves run={run} tags={pinnedHere} controls={controls} pins={curvePins} group={group} />
        )}
        <RewardTermsPanel terms={run.reward_terms} />
        <PinnedKeysPanel runId={run.run_id} pins={keyPins} />
      </div>
      <div className="overview-column">{visualizationPanel}</div>
    </div>
  );
}

interface CurvesTabProps {
  run: RunDetail;
  view: CurveView;
  onChangeView: (change: Partial<CurveView>) => void;
  pins: Pins;
}

/** The run's curves in sections by tag prefix, with "Expand all", "Collapse all" and a filter by
 * name. While the filter is set, the sections with a match are open (they can still be closed)
 * and the others are hidden. All charts of the tab share the cursor and the zoom. */
function CurvesTab({ run, view, onChangeView, pins }: CurvesTabProps) {
  const [group] = useState(chartGroup);
  const sections = useMemo(() => groupTags(splitTimeTags(run.scalar_tags)), [run.scalar_tags]);
  // Only open sections fetch their scalars. The stored open sections can include sections of
  // other runs; they stay open for those.
  const open = view.open ?? defaultOpenSections(sections, pins.items);
  const filtering = view.filter.trim() !== "";
  const [closedWhileFiltering, setClosedWhileFiltering] = useState<string[]>([]);
  const shown = sections
    .map((s) => ({ ...s, matches: s.tags.filter((t) => matchesCurveFilter(t, view.filter)) }))
    .filter((s) => s.matches.length > 0);
  const isOpen = (prefix: string) => (filtering ? !closedWhileFiltering.includes(prefix) : open.includes(prefix));
  const toggle = (prefix: string) => {
    if (filtering) setClosedWhileFiltering(setIncluded(closedWhileFiltering, prefix, isOpen(prefix)));
    else onChangeView({ open: setIncluded(open, prefix, !isOpen(prefix)) });
  };
  const setAll = (expand: boolean) => {
    if (filtering) setClosedWhileFiltering(expand ? [] : shown.map((s) => s.prefix));
    else onChangeView({ open: expand ? sections.reduce((list, s) => setIncluded(list, s.prefix, true), open) : [] });
  };
  const setFilter = (filter: string) => {
    setClosedWhileFiltering([]); // a new filter shows all its matches
    onChangeView({ filter });
  };

  if (sections.length === 0) return <div className="muted">This run has no scalars.</div>;
  return (
    <>
      <CurveToolbar controls={view} onChange={onChangeView}>
        <span className="spacer" />
        <input
          className="text-input curve-filter"
          type="search"
          placeholder="Filter curves…"
          aria-label="Filter curves"
          value={view.filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <button className="button" onClick={() => setAll(true)}>
          Expand all
        </button>
        <button className="button" onClick={() => setAll(false)}>
          Collapse all
        </button>
      </CurveToolbar>
      {shown.length === 0 && <div className="muted">No curves match the filter.</div>}
      {shown.map((s) => (
        <section key={s.prefix} className="curve-section">
          <button className="curve-section-header" onClick={() => toggle(s.prefix)} aria-expanded={isOpen(s.prefix)}>
            {isOpen(s.prefix) ? "▾" : "▸"} {s.prefix}{" "}
            <span className="muted">({filtering ? `${s.matches.length} of ${s.tags.length}` : s.tags.length})</span>
          </button>
          {isOpen(s.prefix) && <RunCurves run={run} tags={s.tags} shownTags={s.matches} controls={view} pins={pins} group={group} />}
        </section>
      ))}
    </>
  );
}

interface RunCurvesProps {
  run: RunDetail;
  tags: string[]; // fetched together
  shownTags?: string[]; // the tags drawn, some of `tags`; all of them when left out
  controls: CurveControls;
  pins: Pins;
  group: ChartGroup; // shares the cursor and the zoom
}

/** A grid of curve panels for tags of one run. */
function RunCurves({ run, tags, shownTags = tags, controls, pins, group }: RunCurvesProps) {
  const ids = useMemo(() => [run.run_id], [run.run_id]);
  const scalars = useScalars(ids, tags);
  const seriesByTag = useMemo(() => {
    const data = scalars.data?.[run.run_id] ?? {};
    const out = new Map<string, CurveSeries[]>();
    for (const tag of tags) {
      const s = data[tag];
      out.set(tag, s ? [toCurveSeries(run.run_id, run.display_name, styleFor(0), s)] : []);
    }
    return out;
  }, [scalars.data, run.run_id, run.display_name, tags]);

  if (scalars.isError) return <div className="message error">Could not load the curves: {errorText(scalars.error)}</div>;
  if (scalars.isPending) return <div className="muted">Loading curves…</div>;
  return (
    <div className="curve-grid">
      {shownTags.map((tag) => (
        <CurvePanel
          key={tag}
          tag={tag}
          series={seriesByTag.get(tag)!}
          smoothing={controls.smoothing}
          xAxis={controls.xAxis}
          logY={controls.logY}
          pinned={pins.items.includes(tag)}
          onTogglePin={() => pins.toggle(tag)}
          pinDisabled={!pins.loaded || pins.saving}
          group={group}
        />
      ))}
    </div>
  );
}

interface ConfigTabProps {
  runId: string;
  source: string; // the run's source: whether it has a job log and what it calls it
  jobId: string | null;
  pins: Pins;
}

/** The run's config, its differences, and its job log when its source's launcher shows one. */
function ConfigTab({ runId, source, jobId, pins }: ConfigTabProps) {
  const jobs = useCapabilities().source(source);
  const config = useRunConfig(runId);
  const diff = useRunDiff(runId);
  const keys = useMemo(() => diffKeys({ data: diff.data, isError: diff.isError }), [diff.data, diff.isError]);
  return (
    <div className="config-tab">
      {config.isPending && <div className="muted">Loading config…</div>}
      {config.isError && <div className="message error">Could not load the config: {errorText(config.error)}</div>}
      {diff.isError && <div className="message error">Could not load the differences: {errorText(diff.error)}</div>}
      {config.data && <ConfigTreePanel config={config.data} pins={pins} diffKeys={keys} />}
      {jobs.jobLog && <JobLogPanel runId={runId} jobId={jobId} label={jobs.launcherLabel ?? "Job"} />}
    </div>
  );
}
