import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { errorText, visualizationUrl } from "../api/client";
import { useCompareDiff, useRunDetails, useScalars, useSettings } from "../api/hooks";
import type { RunDetail } from "../api/types";
import type { Point } from "../components/ContextMenu";
import { CurveToolbar, type CurveControls } from "../components/CurveToolbar";
import { DiffTreeBody, UsageBadge } from "../components/DiffTreeBody";
import { ErrorLine } from "../components/ErrorLine";
import { ImageView } from "../components/ImageView";
import { PageMessage } from "../components/PageMessage";
import { Panel } from "../components/Panel";
import { RefreshError } from "../components/RefreshError";
import { useVideoGroup } from "../components/useVideoGroup";
import { VideoControls } from "../components/VideoControls";
import { useVisualizationMenu } from "../components/VisualizationMenu";
import { VideoPlayer } from "../components/VideoPlayer";
import { dotStyle, styleFor, type RunStyle } from "../lib/colors";
import {
  addCompareTag,
  addableTags,
  compareIteration,
  compareTags,
  differsFromFirst,
  groupShownOnCompare,
  removeCompareId,
  removeCompareTag,
  removedPinnedTags,
  resolveCompareRuns,
  setCompareIteration,
  setCompareVisualization,
  sharedVisualizationNames,
  visualizationForRun,
} from "../lib/compare";
import { chartGroup, type ChartGroup } from "../lib/chartSync";
import { toCurveSeries } from "../lib/curveData";
import { useCurveView } from "../lib/curveView";
import { sectionList } from "../lib/diffTree";
import { useErrorLine, type ActionFeedback } from "../lib/feedback";
import { capitalized, formatDiffValues, runUrl } from "../lib/format";
import { parseHidden, solo, toggleHidden, withHidden } from "../lib/hiddenRuns";
import { usePageTitle } from "../lib/pageTitle";
import { runLabels } from "../lib/runLabels";
import { parseCompareUrl } from "../lib/selection";
import { groupTags } from "../lib/smoothing";
import { groupLabel, sharedIterations } from "../lib/checkpointGroups";
import { stepWord, useCapabilities } from "../api/useCapabilities";
import { videoGridStyle } from "../lib/videoWidth";
import { CompareSummary } from "../panels/CompareSummary";
import { CurvePanel, RemoveChartButton } from "../panels/CurvePanel";
import "./ComparePage.css";

/** A run on this page with its look: `styleFor` its position among the shown runs, in URL order;
 * and its label, which tells it apart from shown runs of the same name (see `runLabels`). */
interface Shown {
  run: RunDetail;
  style: RunStyle;
  label: string;
}

const notInIndex = (missing: string[]) =>
  missing.length === 0 ? "" : `Skipped, not in the index: ${missing.join(", ")}.`;

/** `/compare?ids=<run ID>&ids=…&tags=<scalar tag>&…&stat=<kind>&visualization=<name>&iter=<n>&hide=<run ID>&…`:
 * two or more runs side by side. `tags` are the curves added to the pinned ones, `stat` the value
 * the summary shows (see `lib/summary.ts`), `visualization` the video or image shown for all runs, `iter` the
 * iteration whose visualizations all runs show (left out: the latest of each), `hide` the runs not drawn
 * in the charts (see `lib/hiddenRuns.ts`). IDs that are not in the index are skipped. */
export function ComparePage() {
  const [params, setParams] = useSearchParams();
  const search = params.toString();
  const ids = useMemo(() => parseCompareUrl(search).ids, [search]);
  const lookups = useRunDetails(ids);
  const { runs, missing, failure, refreshError } = useMemo(() => resolveCompareRuns(ids, lookups), [ids, lookups]);
  const shown = useMemo(() => {
    const labels = runLabels(runs);
    return runs.map((run, i): Shown => ({ run, style: styleFor(i), label: labels.get(run.run_id) ?? run.display_name }));
  }, [runs]);
  usePageTitle(`Compare (${shown.length > 0 ? shown.length : ids.length})`);

  if (failure !== null) return <PageMessage error>Could not load the runs: {errorText(failure)}</PageMessage>;
  if (lookups.pending) return <main className="page message">Loading…</main>;
  if (shown.length < 2) {
    return <PageMessage>Select two or more runs in the table and press Compare. {notInIndex(missing)}</PageMessage>;
  }
  return (
    <CompareView
      shown={shown}
      missing={missing}
      refreshError={refreshError}
      onRetry={lookups.refetchFailed}
      params={params}
      onChangeParams={setParams}
      onReplaceParams={(next) => setParams(next, { replace: true })}
    />
  );
}

interface ViewProps {
  shown: Shown[];
  missing: string[];
  refreshError: Error | null; // refetching a run failed; it shows the data it had
  onRetry: () => void;
  params: URLSearchParams;
  onChangeParams: (next: URLSearchParams) => void;
  onReplaceParams: (next: URLSearchParams) => void; // without a new history entry (the visualizations and hidden runs)
}

function CompareView({ shown, missing, refreshError, onRetry, params, onChangeParams, onReplaceParams }: ViewProps) {
  const feedback = useErrorLine(); // "Save as group…"
  const ids = useMemo(() => shown.map((s) => s.run.run_id), [shown]);
  const curves = useShownCurves(params);
  const search = params.toString();
  const hiddenList = useMemo(() => parseHidden(new URLSearchParams(search)), [search]);
  const hidden = useMemo(() => new Set(hiddenList), [hiddenList]);
  // A click on a legend dot or a summary row hides or shows the run in the charts; an Alt-click
  // shows only it (again: all).
  const clickDot = (id: string, alt: boolean) =>
    onReplaceParams(withHidden(params, alt ? solo(hiddenList, ids, id) : toggleHidden(hiddenList, id), ids));

  return (
    <main className="page compare-page">
      <div className="toolbar compare-legend">
        {shown.map(({ run, style, label }) => (
          <span key={run.run_id} className={hidden.has(run.run_id) ? "legend-entry hidden-in-charts" : "legend-entry"}>
            <button
              className="color-dot-button"
              aria-label={`Hide ${label} in the charts`}
              aria-pressed={hidden.has(run.run_id)}
              title={`${hidden.has(run.run_id) ? "Show" : "Hide"} in the charts (Alt-click: show only this run)`}
              onClick={(e) => clickDot(run.run_id, e.altKey)}
            >
              <span className="color-dot" style={dotStyle(style)} />
            </button>
            <Link to={runUrl(run.run_id)} title={run.run_id}>
              {label}
            </Link>
            <button
              className="remove-button"
              aria-label={`Remove ${label} from the comparison`}
              title="Remove from the comparison"
              onClick={() => onChangeParams(removeCompareId(params, run.run_id))}
            >
              ×
            </button>
          </span>
        ))}
      </div>
      <RefreshError error={refreshError} onRetry={onRetry} />
      <ErrorLine error={feedback.error} onDismiss={feedback.clear} />
      {missing.length > 0 && <div className="message">{notInIndex(missing)}</div>}
      <ConfigDifferences shown={shown} ids={ids} />
      {!curves.settings.isPending && (
        <CompareSummary
          runs={shown}
          tags={curves.tags}
          hidden={hidden}
          onToggleHidden={clickDot}
          onSetHidden={(next) => onReplaceParams(withHidden(params, next, ids))}
        />
      )}
      <CompareCurves shown={shown} curves={curves} hidden={hidden} params={params} onChangeParams={onChangeParams} />
      <CompareVisualizations shown={shown} params={params} onChangeParams={onReplaceParams} feedback={feedback} />
    </main>
  );
}

/** The config keys whose values are not the same in all runs, one column per run. A value that is
 * not the first run's is emphasized. */
function ConfigDifferences({ shown, ids }: { shown: Shown[]; ids: string[] }) {
  const diff = useCompareDiff(ids);
  let body;
  if (diff.isError) body = <div className="message error">Could not load the differences: {errorText(diff.error)}</div>;
  else if (!diff.data) body = <div className="muted">Loading…</div>;
  else if (diff.data.rows.length === 0) body = <div className="muted">No config differences between these runs.</div>;
  else {
    body = (
      <div className="compare-diff-scroll">
        <table className="compare-diff">
          <thead className="small-heading">
            <tr>
              <th>Key</th>
              {shown.map(({ run, style, label }) => (
                <th key={run.run_id} title={run.run_id}>
                  <span className="color-dot" style={dotStyle(style)} />
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <DiffTreeBody
            rows={diff.data.rows}
            folds={diff.data.folds}
            columns={ids.length}
            rowCells={(row) => {
              const differs = differsFromFirst(row.values, ids);
              const values = formatDiffValues(ids.map((id) => row.values[id]));
              return ids.map((id, i) => (
                <td key={id} className={differs[i] ? "differs" : undefined}>
                  {values[i]}
                </td>
              ));
            }}
            sections={diff.data.sections}
            sectionCells={(section) =>
              ids.map((id) => (
                <td key={id}>
                  <UsageBadge used={section.values[id] ?? false} />
                </td>
              ))
            }
            foldCells={(fold) => {
              const lists = ids.map((id) => sectionList(fold.values[id] ?? []));
              return ids.map((id, i) => (
                <td key={id} className={lists[i] !== lists[0] ? "differs" : undefined}>
                  {lists[i]}
                </td>
              ));
            }}
          />
        </table>
      </div>
    );
  }
  return (
    <Panel
      title={
        <>
          Config differences <span className="muted">— only keys that differ between the runs</span>
        </>
      }
      className="compare-section"
    >
      {body}
    </Panel>
  );
}

/** The curves shown on the page: the pinned ones (from the settings) that were not taken out in
 * the URL, then the ones added in the URL that are not pinned. */
function useShownCurves(params: URLSearchParams) {
  const settings = useSettings();
  const search = params.toString();
  const added = useMemo(() => compareTags(new URLSearchParams(search)), [search]);
  const removed = useMemo(() => removedPinnedTags(new URLSearchParams(search)), [search]);
  const pinned = settings.data?.pinned_curves;
  const tags = useMemo(() => {
    const first = (pinned ?? []).filter((t) => !removed.includes(t));
    return [...first, ...added.filter((t) => !first.includes(t))];
  }, [pinned, added, removed]);
  return { settings, pinned, added, tags };
}

interface CurvesProps {
  shown: Shown[];
  curves: ReturnType<typeof useShownCurves>;
  hidden: ReadonlySet<string>; // run IDs not drawn
  params: URLSearchParams;
  onChangeParams: (next: URLSearchParams) => void;
}

/** The pinned curves and the ones added in the URL, each with one line per run that has it. The
 * charts share the cursor and the zoom; another set of runs starts unzoomed. The curve controls
 * are the run page's, kept for the browser tab (see `useCurveView`). */
function CompareCurves({ shown, curves, hidden, params, onChangeParams }: CurvesProps) {
  const { settings, pinned, added, tags } = curves;
  const runsKey = shown.map((s) => s.run.run_id).join("\n");
  const [grouped, setGrouped] = useState(() => ({ runsKey, group: chartGroup() }));
  if (grouped.runsKey !== runsKey) setGrouped({ runsKey, group: chartGroup() }); // another set of runs
  const { group } = grouped;
  const [controls, changeCurveView] = useCurveView();
  const setControls = ({ smoothing, xAxis, logY }: CurveControls) => changeCurveView({ smoothing, xAxis, logY });
  const addable = useMemo(() => groupTags(addableTags(shown.map((s) => s.run), tags)), [shown, tags]);

  return (
    <section className="compare-section">
      <h4 className="compare-heading small-heading">Curves</h4>
      <CurveToolbar controls={controls} onChange={setControls}>
        <select
          className="text-input"
          aria-label="Add curve"
          value=""
          disabled={addable.length === 0}
          onChange={(e) => e.target.value !== "" && onChangeParams(addCompareTag(params, e.target.value))}
        >
          <option value="">Add curve…</option>
          {addable.map((group) => (
            <optgroup key={group.prefix} label={group.prefix}>
              {group.tags.map((tag) => (
                <option key={tag} value={tag}>
                  {tag}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
        {added
          .filter((tag) => !pinned?.includes(tag))
          .map((tag) => (
            <span key={tag} className="tag-chip added-curve">
              {tag}
              <button
                className="remove-button"
                aria-label={`Remove the curve ${tag}`}
                onClick={() => onChangeParams(removeCompareTag(params, tag))}
              >
                ×
              </button>
            </span>
          ))}
      </CurveToolbar>
      {settings.isError && (
        <div className="message error">Could not load the pinned curves: {errorText(settings.error)}</div>
      )}
      {settings.isPending ? (
        <div className="muted">Loading…</div>
      ) : tags.length === 0 ? (
        <div className="muted">No curves shown. Add one with "Add curve".</div>
      ) : (
        <div className="curve-grid">
          {tags.map((tag) => (
            <CompareCurve
              key={tag}
              tag={tag}
              shown={shown}
              controls={controls}
              group={group}
              hidden={hidden}
              onRemove={() => onChangeParams(removeCompareTag(params, tag, pinned?.includes(tag)))}
            />
          ))}
        </div>
      )}
    </section>
  );
}

interface CurveProps {
  tag: string;
  shown: Shown[];
  controls: CurveControls;
  group: ChartGroup;
  hidden: ReadonlySet<string>;
  onRemove: () => void; // the panel's ×
}

/** One tag, one line per run that has it; runs without it are left out. */
function CompareCurve({ tag, shown, controls, group, hidden, onRemove }: CurveProps) {
  const withTag = useMemo(() => shown.filter((s) => s.run.scalar_tags.includes(tag)), [shown, tag]);
  const ids = useMemo(() => withTag.map((s) => s.run.run_id), [withTag]);
  const tags = useMemo(() => [tag], [tag]);
  const scalars = useScalars(ids, tags);
  const series = useMemo(
    () =>
      withTag.flatMap(({ run, style, label }) => {
        const s = scalars.data?.[run.run_id]?.[tag];
        return s ? [toCurveSeries(run.run_id, label, style, s)] : [];
      }),
    [withTag, scalars.data, tag],
  );

  let status = "";
  if (scalars.isError) status = `Could not load: ${errorText(scalars.error)}`;
  else if (ids.length > 0 && scalars.isPending) status = "Loading…";
  if (status !== "") {
    return (
      <Panel
        title={<span title={tag}>{tag}</span>}
        actions={<RemoveChartButton tag={tag} onRemove={onRemove} />}
        className="curve-panel"
      >
        <div className={scalars.isError ? "compare-curve-status message error" : "compare-curve-status muted"}>{status}</div>
      </Panel>
    );
  }
  return (
    <CurvePanel
      tag={tag}
      series={series}
      smoothing={controls.smoothing}
      xAxis={controls.xAxis}
      logY={controls.logY}
      pinned={false}
      group={group}
      hidden={hidden}
      onRemove={onRemove}
    />
  );
}

interface VisualizationsProps {
  shown: Shown[];
  params: URLSearchParams;
  onChangeParams: (next: URLSearchParams) => void;
  feedback: ActionFeedback; // the page's error line: "Show in folder" of a visualization
}

/** One column per run with a choice of its visualizations (videos and images). "Iteration for all
 * runs" (in the URL) lists the iterations that at least two runs have visualizations of; each run
 * shows its visualizations of the chosen iteration (a run without them says so), or by default
 * those of its latest checkpoint (a run with only files of its own: those). "Visualization for all
 * runs" (in the URL) lists the names that at least two runs have among the shown groups and shows
 * the chosen one in every run that has it; the other runs keep their own choice. A run that has it
 * and picks another one ends the choice for all runs; a run's own choice lasts until the choice
 * for all runs changes, and outlasts a change of iteration where the run has a visualization of
 * that name. Without either, a run shows its first one. Under each run's name, which of its groups
 * it shows ("Iteration 9999 (latest)", "Other visualizations"). A video is a `VideoPlayer`, an
 * image an `ImageView`. "Play all" starts the shown videos together from the beginning. Dragging
 * the edge or the corner of a video sets the width of all columns (see `useVideoWidth`).
 * Right-clicking a video or an image offers "Show in folder" (see `useVisualizationMenu`). */
function CompareVisualizations({ shown, params, onChangeParams, feedback }: VisualizationsProps) {
  const visualizationMenu = useVisualizationMenu(feedback);
  const openMenu = visualizationMenu.open; // undefined without a desktop
  const caps = useCapabilities();
  const step = stepWord(caps, new Set(shown.map((s) => s.run.source))); // what one step of the shown runs is called
  const [own, setOwn] = useState<Record<string, string>>({}); // run ID -> the visualization chosen for it
  const playback = useVideoGroup({ keysOnAll: true });
  const search = params.toString();
  const forAll = useMemo(() => parseCompareUrl(search).visualization, [search]);
  const iteration = useMemo(() => compareIteration(new URLSearchParams(search)), [search]);
  const iterations = useMemo(() => {
    const shared = sharedIterations(shown.map((s) => s.run.visualization_groups));
    // An iteration in the URL that fewer runs have stays listed, so the choice shows what is shown.
    return iteration === null || shared.includes(iteration) ? shared : [...shared, iteration].sort((a, b) => b - a);
  }, [shown, iteration]);
  const shownGroups = useMemo(
    () => new Map(shown.map(({ run }) => [run.run_id, groupShownOnCompare(run.visualization_groups, iteration)])),
    [shown, iteration],
  );
  const visualizationsOf = (run: RunDetail) => shownGroups.get(run.run_id)?.visualizations ?? [];
  const namesOf = (run: RunDetail) => visualizationsOf(run).map((v) => v.name);
  const shared = useMemo(
    () =>
      sharedVisualizationNames(
        shown.map(({ run }) => (shownGroups.get(run.run_id)?.visualizations ?? []).map((v) => v.name)),
      ),
    [shown, shownGroups],
  );
  /** The visualization the run shows (see `visualizationForRun`); undefined when it has none. */
  const shownOf = (run: RunDetail) => {
    const name = visualizationForRun(forAll, own[run.run_id], namesOf(run));
    return visualizationsOf(run).find((v) => v.name === name);
  };
  const videoCount = shown.filter((s) => shownOf(s.run)?.kind === "video").length;

  /** Every run's shown visualization becomes its own choice: they stay when the choice for all goes. */
  const keepShown = () => {
    const kept: Record<string, string> = {};
    for (const { run } of shown) {
      const name = shownOf(run)?.name;
      if (name !== undefined) kept[run.run_id] = name;
    }
    return kept;
  };
  const chooseForAll = (name: string) => {
    if (name === "") setOwn(keepShown());
    onChangeParams(setCompareVisualization(params, name === "" ? null : name));
  };
  const chooseOwn = (run: RunDetail, name: string) => {
    if (forAll !== null && !namesOf(run).includes(forAll)) {
      setOwn({ ...own, [run.run_id]: name }); // the run does not have the visualization for all runs
      return;
    }
    setOwn({ ...keepShown(), [run.run_id]: name });
    if (forAll !== null) onChangeParams(setCompareVisualization(params, null));
  };
  const chooseIteration = (value: string) => onChangeParams(setCompareIteration(params, value === "" ? null : Number(value)));

  return (
    <Panel title="Visualizations" actions={<VideoControls group={playback} count={videoCount} />} className="compare-section">
      <div className="compare-visualization-choices">
        <label className="compare-visualization-for-all">
          {capitalized(step)} for all runs
          <select
            className="text-input"
            value={iteration ?? ""}
            disabled={iterations.length === 0}
            onChange={(e) => chooseIteration(e.target.value)}
          >
            <option value="">Latest of each</option>
            {iterations.map((it) => (
              <option key={it} value={it}>
                {it}
              </option>
            ))}
          </select>
        </label>
        <label className="compare-visualization-for-all">
          Visualization for all runs
          <select
            className="text-input"
            value={forAll !== null && shared.includes(forAll) ? forAll : ""}
            disabled={shared.length === 0}
            onChange={(e) => chooseForAll(e.target.value)}
          >
            <option value="">— each its own —</option>
            {shared.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="compare-visualizations" style={videoGridStyle(playback.width)}>
        {shown.map(({ run, style, label }) => {
          const visualization = shownOf(run);
          const group = shownGroups.get(run.run_id);
          const none =
            iteration !== null && run.visualization_groups.length > 0
              ? `no visualizations of ${step} ${iteration}`
              : "no visualizations yet";
          const iterationShown = group?.iteration ?? null;
          const showMenu = (file: string) => openMenu && ((at: Point) => openMenu({ runId: run.run_id, iteration: iterationShown, file }, at));
          return (
            <figure key={run.run_id} style={{ borderTopColor: style.color, borderTopStyle: style.hollow ? "dashed" : "solid" }}>
              <figcaption title={run.run_id}>
                <span className="color-dot" style={dotStyle(style)} />
                <span className="compare-visualization-name">{label}</span>
              </figcaption>
              {/* always there, so that the boxes of runs without a shown group line up with the others */}
              <div className="compare-visualization-group muted">{group ? groupLabel(group, step) : "\u00a0"}</div>
              {visualization === undefined ? (
                <div className="no-visualizations muted">{none}</div>
              ) : (
                <>
                  <select
                    className="text-input"
                    aria-label={`Visualization of ${label}`}
                    value={visualization.name}
                    onChange={(e) => chooseOwn(run, e.target.value)}
                  >
                    {namesOf(run).map((name) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                  </select>
                  {visualization.kind === "image" ? (
                    <ImageView
                      src={visualizationUrl(run.run_id, visualization.name, iterationShown)}
                      onContextMenu={showMenu(visualization.name)}
                    />
                  ) : (
                    <VideoPlayer
                      speed={playback.speed}
                      ref={playback.register(run.run_id)}
                      onResize={playback.setWidth}
                      src={visualizationUrl(run.run_id, visualization.name, iterationShown)}
                      onContextMenu={showMenu(visualization.name)}
                    />
                  )}
                </>
              )}
            </figure>
          );
        })}
      </div>
      {visualizationMenu.menu}
    </Panel>
  );
}
