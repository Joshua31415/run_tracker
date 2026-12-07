import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { errorText } from "../api/client";
import { useRuns } from "../api/hooks";
import { Panel } from "../components/Panel";
import { dotStyle, type RunStyle } from "../lib/colors";
import { formatValue } from "../lib/format";
import { queryFailure } from "../lib/queryFailure";
import { SCALAR_STATS, type ScalarStat } from "../lib/scalarStats";
import { parseStat, sortRows, summaryColumns, withStat } from "../lib/summary";
import "./CompareSummary.css";

/** A compared run with its look on the page. */
export interface SummaryRun {
  run: { run_id: string };
  style: RunStyle;
  label: string;
}

interface Props {
  runs: readonly SummaryRun[]; // in the page's order
  tags: readonly string[]; // the curves shown on the page
  hidden?: ReadonlySet<string>; // run IDs whose rows are dimmed
  onToggleHidden?: (runId: string, alt: boolean) => void; // a click on a row (alt: Alt-click)
  onSetHidden?: (runIds: string[]) => void; // "Show all" (none) and "Hide all" (every run)
}

/** One row per run and one column per shown curve, with the run's value of that curve: the kind
 * chosen in "Value" (`stat=` in the URL, written without a new history entry). With
 * `onToggleHidden`, a click on a row hides or shows that run in the charts; with `onSetHidden`,
 * "Show all" and "Hide all" show or hide every run. */
export function CompareSummary({ runs, tags, hidden, onToggleHidden, onSetHidden }: Props) {
  const [params, setParams] = useSearchParams();
  const stat = parseStat(params);
  const selector = (
    <label className="compare-summary-stat">
      Value
      <select
        className="text-input"
        value={stat}
        onChange={(e) => setParams(withStat(params, e.target.value as ScalarStat), { replace: true })}
      >
        {SCALAR_STATS.map(({ kind, label }) => (
          <option key={kind} value={kind}>
            {label}
          </option>
        ))}
      </select>
    </label>
  );
  const hiddenCount = runs.filter((r) => hidden?.has(r.run.run_id)).length;
  const actions = (
    <span className="compare-summary-actions">
      {onSetHidden && (
        <>
          <button
            className="button"
            disabled={hiddenCount === 0}
            title="Show every run in the charts"
            onClick={() => onSetHidden([])}
          >
            Show all
          </button>
          <button
            className="button"
            disabled={hiddenCount === runs.length}
            title="Hide every run in the charts"
            onClick={() => onSetHidden(runs.map((r) => r.run.run_id))}
          >
            Hide all
          </button>
        </>
      )}
      {selector}
    </span>
  );
  return (
    <Panel title="Summary" actions={actions} className="compare-section compare-summary">
      {tags.length === 0 ? (
        <div className="muted">Add a curve to see its values here.</div>
      ) : (
        <SummaryTable runs={runs} tags={tags} stat={stat} hidden={hidden} onToggleHidden={onToggleHidden} />
      )}
    </Panel>
  );
}

/** The curves and value kind of a table, and the runs API's columns for them. */
interface View {
  tags: readonly string[];
  columns: string[];
}

interface TableProps {
  runs: readonly SummaryRun[];
  tags: readonly string[];
  stat: ScalarStat;
  hidden?: ReadonlySet<string>;
  onToggleHidden?: (runId: string, alt: boolean) => void;
}

/** The runs in the page's order until a column head is clicked: then by that curve's value,
 * highest first, lowest first on a second click. "Run" goes back to the page's order. While the
 * values for other curves or another kind load, the previous table stays. */
function SummaryTable({ runs, tags, stat, hidden, onToggleHidden }: TableProps) {
  const [sort, setSort] = useState<{ tag: string; desc: boolean } | null>(null);
  const requested = useMemo((): View => ({ tags, columns: summaryColumns(tags, stat) }), [tags, stat]);
  const query = useRuns(requested.columns);
  const [view, setView] = useState(requested);
  const loaded = query.data !== undefined && !query.isPlaceholderData;
  if (loaded && view.columns.join("\n") !== requested.columns.join("\n")) setView(requested);

  const rows = useMemo(() => {
    const values = new Map(query.data?.map((r) => [r.run_id, r.columns]));
    const inOrder = runs.map((shown) => ({ shown, columns: values.get(shown.run.run_id) ?? {} }));
    const at = sort === null ? -1 : view.tags.indexOf(sort.tag);
    return sort === null || at === -1 ? inOrder : sortRows(inOrder, view.columns[at], sort.desc);
  }, [query.data, runs, sort, view]);

  const failure = queryFailure(query);
  if (failure.page !== null) return <div className="message error">Could not load the values: {errorText(failure.page)}</div>;
  if (query.data === undefined) return <div className="muted">Loading…</div>;
  const sortBy = (tag: string) => setSort({ tag, desc: sort?.tag !== tag || !sort.desc });
  return (
    <div className="compare-summary-scroll">
      {failure.refresh !== null && (
        <div className="message error">Could not refresh the values: {errorText(failure.refresh)}</div>
      )}
      <table>
        <thead className="small-heading">
          <tr>
            <th>
              <button className="sort-button" title="Back to the page's order" onClick={() => setSort(null)}>
                Run
              </button>
            </th>
            {view.tags.map((tag) => {
              const sorted = sort?.tag === tag ? (sort.desc ? "descending" : "ascending") : undefined;
              return (
                <th key={tag} className="num" aria-sort={sorted} title={tag}>
                  <button className="sort-button" onClick={() => sortBy(tag)}>
                    {tag}
                    {sorted && (
                      <span className="sort-mark" aria-hidden>
                        {sorted === "descending" ? "▼" : "▲"}
                      </span>
                    )}
                  </button>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ shown: { run, style, label }, columns }) => {
            const isHidden = hidden?.has(run.run_id) ?? false;
            const name = (
              <>
                <span className="color-dot" style={dotStyle(style)} />
                {label}
              </>
            );
            const classes = [isHidden && "compare-summary-hidden", onToggleHidden && "compare-summary-toggles"];
            return (
              <tr
                key={run.run_id}
                className={classes.filter(Boolean).join(" ") || undefined}
                title={onToggleHidden && `${isHidden ? "Show" : "Hide"} in the charts (Alt-click: show only this run)`}
                onClick={onToggleHidden && ((e) => onToggleHidden(run.run_id, e.altKey))}
              >
                <td className="compare-summary-run" title={run.run_id}>
                  {onToggleHidden ? (
                    // the row takes the click; the button makes it reachable by keyboard
                    <button
                      type="button"
                      className="compare-summary-toggle"
                      aria-label={`Hide ${label} in the charts`}
                      aria-pressed={isHidden}
                    >
                      {name}
                    </button>
                  ) : (
                    name
                  )}
                </td>
                {view.columns.map((column) => (
                  <td key={column} className="num">
                    {formatValue(columns[column])}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
