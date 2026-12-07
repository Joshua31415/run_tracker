import { useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { errorText } from "../api/client";
import { useRunDiff, useRuns, useSetBaseline, useSetDiffIgnoreKeys, useSettings } from "../api/hooks";
import type { DiffFold, DiffRow, DiffSection, RunDetail, RunDiff, RunRecord } from "../api/types";
import { DiffTreeBody, UsageBadge } from "../components/DiffTreeBody";
import { Panel } from "../components/Panel";
import { Popover } from "../components/Popover";
import { baselineChoices } from "../lib/baseline";
import { sectionList } from "../lib/diffTree";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import { formatDiffValues, formatStarted, runUrl } from "../lib/format";
import { runLabels } from "../lib/runLabels";
import { isOneSided } from "../lib/keyChanges";
import { setIncluded } from "../lib/selection";
import { AddedKeys, DiffRowActions, RenamedKeys } from "./KeyChangeMenus";
import "./ConfigDiffPanel.css";

const NO_COLUMNS: string[] = [];

interface Props {
  run: RunDetail;
  feedback: ActionFeedback; // where failed baseline and ignore-list changes are reported
}

/** "What this run tests": first Claude's line about the run (when there is one), then the config
 * keys where the run differs from its baseline, with the baseline's value and the run's. Without a baseline, the run is compared with the most common
 * value of each key in its experiment. The header picks the baseline and edits the keys left out
 * of every diff, renamed by the code, or added by it. A row whose key one side lacks can be marked
 * as renamed or added there too. */
export function ConfigDiffPanel({ run, feedback }: Props) {
  const diff = useRunDiff(run.run_id);
  const runs = useRuns(NO_COLUMNS);
  const allRuns = useMemo(() => runs.data ?? [], [runs.data]);
  const labels = useMemo(() => runLabels(allRuns), [allRuns]);
  const baseline = diff.data?.baseline ?? null;
  const own = run.annotations.baseline_run_id;

  const actions = (
    <>
      <BaselinePicker run={run} runs={allRuns} labels={labels} current={baseline} feedback={feedback} />
      <IgnoredKeys feedback={feedback} />
      <RenamedKeys feedback={feedback} />
      <AddedKeys feedback={feedback} />
    </>
  );
  // Which side has the new names when a row is marked as renamed: the later run's. The most common
  // values are mostly those of older runs.
  const baselineStarted = allRuns.find((r) => r.run_id === baseline)?.started;
  const runIsNewer = diff.data?.reference !== "run" || !baselineStarted || !run.started || run.started >= baselineStarted;
  const table = (data: RunDiff, referenceHeading: string) => (
    <DiffTable rows={data.rows} folds={data.folds} sections={data.sections} referenceHeading={referenceHeading} runIsNewer={runIsNewer} feedback={feedback} />
  );

  let body;
  if (diff.isError) body = <div className="message error">Could not load the differences: {errorText(diff.error)}</div>;
  else if (!diff.data) body = <div className="muted">Loading…</div>;
  else if (diff.data.reference === "common") {
    const runsText = `the ${diff.data.reference_runs} runs in this project`;
    body =
      diff.data.rows.length === 0 ? (
        <div className="muted">Same as the most common values of {runsText}.</div>
      ) : (
        <>
          <div className="muted diff-source">Differs from the most common values of {runsText}</div>
          {table(diff.data, "Most common")}
        </>
      );
  } else if (baseline !== null) {
    body = (
      <>
        <div className="muted diff-source">
          Differences from <Link to={runUrl(baseline)}>{labels.get(baseline) ?? baseline}</Link>
          {own === null && " (the project baseline)"}
        </div>
        {diff.data.rows.length === 0 ? (
          <div className="muted">No differences from the baseline.</div>
        ) : (
          table(diff.data, "Baseline")
        )}
      </>
    );
  } else {
    body = <div className="muted">This is the only run in its project. Pick a baseline to compare it with.</div>;
  }
  return (
    <Panel title="What this run tests" actions={actions} className="config-diff-panel">
      {run.description && (
        <p className="run-description">
          {run.description} <span className="muted">· by Claude</span>
        </p>
      )}
      {body}
    </Panel>
  );
}

interface TableProps {
  rows: DiffRow[];
  folds: DiffFold[];
  sections: DiffSection[];
  referenceHeading: string;
  runIsNewer: boolean; // see `DiffRowActions`
  feedback: ActionFeedback;
}

/** The keys that differ, as a tree (see `DiffTreeBody`): the reference's value
 * (`referenceHeading`), then the run's. Rows whose key one side lacks get "Renamed…" and
 * "Default…" in a last column. */
function DiffTable({ rows, folds, sections, referenceHeading, runIsNewer, feedback }: TableProps) {
  const withActions = rows.some(isOneSided);
  return (
    <table className="diff-table">
      <thead className="small-heading">
        <tr>
          <th>Key</th>
          <th>{referenceHeading}</th>
          <th>This run</th>
          {withActions && <th aria-label="Actions" />}
        </tr>
      </thead>
      <DiffTreeBody
        rows={rows}
        folds={folds}
        columns={withActions ? 3 : 2}
        rowCells={(row) => {
          const [reference, value] = formatDiffValues([row.baseline, row.value]);
          return (
            <>
              <td className="diff-old">{reference}</td>
              <td className="diff-new">{value}</td>
              {withActions && (
                <td className="diff-row-actions">
                  <DiffRowActions row={row} rows={rows} runIsNewer={runIsNewer} feedback={feedback} />
                </td>
              )}
            </>
          );
        }}
        sections={sections}
        sectionCells={(section) => (
          <>
            <td>
              <UsageBadge used={section.baseline} />
            </td>
            <td>
              <UsageBadge used={section.value} />
            </td>
            {withActions && <td />}
          </>
        )}
        foldCells={(fold) => (
          <>
            <td className="diff-old">{sectionList(fold.baseline)}</td>
            <td className="diff-new">{sectionList(fold.value)}</td>
            {withActions && <td />}
          </>
        )}
      />
    </table>
  );
}

interface PickerProps {
  run: RunDetail;
  runs: RunRecord[];
  labels: ReadonlyMap<string, string>; // run ID → a name that tells it apart (see `runLabels`)
  current: string | null; // the baseline the diff is against
  feedback: ActionFeedback;
}

/** "Baseline ▾": the run's own baseline, chosen from the runs of its experiment, then all others.
 * "Use project baseline" clears the run's own choice. */
function BaselinePicker(props: PickerProps) {
  return (
    <Popover label="Baseline ▾" align="right" title="Choose the run this run is compared against" className="baseline-picker">
      {(close) => <BaselinePickerPanel {...props} close={close} />}
    </Popover>
  );
}

function BaselinePickerPanel({ run, runs, labels, current, feedback, close }: PickerProps & { close: () => void }) {
  const [query, setQuery] = useState("");
  const setBaseline = useSetBaseline();
  const { sameExperiment, others } = baselineChoices(runs, run, query);
  const choose = (baselineId: string | null) =>
    withFeedback(setBaseline.mutateAsync({ id: run.run_id, baselineId }), feedback, close);

  const item = (r: RunRecord) => {
    const label = labels.get(r.run_id) ?? r.display_name;
    const started = formatStarted(r.started);
    return (
      <button
        key={r.run_id}
        className="menu-item"
        disabled={setBaseline.isPending || r.run_id === current}
        title={r.run_id}
        onClick={() => choose(r.run_id)}
      >
        {r.run_id === current ? "✓ " : ""}
        {label}
        {/* runs of the same name and source have the start time in their label already */}
        {!label.endsWith(`${started})`) && <span className="muted"> {started}</span>}
      </button>
    );
  };
  return (
    <>
      <input
        className="text-input"
        type="search"
        autoFocus
        placeholder="Search runs…"
        aria-label="Search runs"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      <button
        className="menu-item"
        disabled={setBaseline.isPending || run.annotations.baseline_run_id === null}
        title="Clear this run's own baseline; the project baseline applies"
        onClick={() => choose(null)}
      >
        Use project baseline
      </button>
      <div className="menu-list">
        {sameExperiment.length > 0 && <div className="menu-heading small-heading">This project</div>}
        {sameExperiment.map(item)}
        {others.length > 0 && <div className="menu-heading small-heading">Other projects</div>}
        {others.map(item)}
        {sameExperiment.length + others.length === 0 && <div className="muted">No runs match.</div>}
      </div>
    </>
  );
}

/** "Ignored keys ▾": the keys left out of every diff (`settings.diff_ignore_keys`). An entry
 * ending in `.*` leaves out every key under it. */
function IgnoredKeys({ feedback }: { feedback: ActionFeedback }) {
  const settings = useSettings();
  const keys = settings.data?.diff_ignore_keys;
  return (
    <Popover label="Ignored keys ▾" align="right" disabled={keys === undefined} title="Keys left out of every diff">
      {() => <IgnoredKeysPanel keys={keys ?? []} feedback={feedback} />}
    </Popover>
  );
}

function IgnoredKeysPanel({ keys, feedback }: { keys: string[]; feedback: ActionFeedback }) {
  const [text, setText] = useState("");
  const save = useSetDiffIgnoreKeys();
  const busy = save.isPending; // two changes at once could both be made to the same list
  const add = (e: FormEvent) => {
    e.preventDefault();
    const key = text.trim();
    if (key === "" || keys.includes(key)) return setText("");
    withFeedback(save.mutateAsync((current) => setIncluded(current, key, true)), feedback, () => setText(""));
  };
  return (
    <>
      <div className="muted">Left out of every diff. A key ending in .* leaves out all keys under it.</div>
      <ul className="ignored-keys">
        {keys.map((key) => (
          <li key={key}>
            <code>{key}</code>
            <button
              className="remove-button"
              aria-label={`Stop ignoring ${key}`}
              disabled={busy}
              onClick={() => withFeedback(save.mutateAsync((current) => setIncluded(current, key, false)), feedback)}
            >
              ×
            </button>
          </li>
        ))}
        {keys.length === 0 && <li className="muted">None</li>}
      </ul>
      <form className="ignored-keys-add" onSubmit={add}>
        <input
          className="text-input"
          autoFocus
          placeholder="e.g. env.log_dir"
          aria-label="Key to ignore"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" className="button" disabled={busy || text.trim() === ""}>
          Add
        </button>
      </form>
    </>
  );
}
