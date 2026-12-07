import {
  createColumnHelper,
  createSortedRowModel,
  metaHelper,
  rowSortingFeature,
  tableFeatures,
  useTable,
  type SortFn,
  type SortingState,
  type Updater,
} from "@tanstack/react-table";
import { createContext, useContext, useMemo, useRef, type MouseEvent as ReactMouseEvent } from "react";
import { Link } from "react-router-dom";
import type { Run } from "../api/types";
import { capabilitiesOf, stepWord, useCapabilities, type Capabilities } from "../api/useCapabilities";
import { formatConfigValue } from "../lib/configTree";
import {
  capitalized,
  columnLabel,
  DESCRIPTION_COLUMN,
  formatStarted,
  formatValue,
  plural,
  runUrl,
  SWEEP_COLUMN,
} from "../lib/format";
import { alignRight, isNumericColumn, knownSorting } from "../lib/runsTable";
import { DEFAULT_SORT } from "../lib/runsView";
import { RUNS_DRAG_TYPE } from "../lib/sweepTree";
import type { ActionFeedback } from "../lib/feedback";
import {
  clickSelection,
  FAVORITE_CELL,
  isRowClick,
  SELECT_CELL,
  tickState,
  toggle,
  toggleAll,
  toggleRange,
} from "../lib/selection";
import type { Point } from "./ContextMenu";
import { FavoriteButton } from "./FavoriteButton";
import "./RunsTable.css";
import { StatusBadge } from "./StatusBadge";
import { ViewedButton } from "./ViewedButton";

interface ColumnMeta {
  numeric?: boolean;
  title?: string; // the header's tooltip
  userColumn?: boolean;
  cellClass?: string; // added to the column's cells
}

const features = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  columnMeta: metaHelper<ColumnMeta>(),
});
const helper = createColumnHelper<typeof features, Run>();

/** Numbers by value, everything else by its shown text. Missing values are placed last by
 * `sortUndefined`, so accessors return undefined for them. */
const byValue: SortFn<typeof features, Run> = (a, b, id) => {
  const x = a.getValue(id);
  const y = b.getValue(id);
  if (typeof x === "number" && typeof y === "number") return x - y;
  return formatValue(x).localeCompare(formatValue(y), undefined, { numeric: true });
};

const orUndefined = <T,>(v: T | null): T | undefined => (v === null ? undefined : v);

// The columns are built once, outside the component; their cells and headers get the page's error
// line, the experiment baselines and the install's capabilities here.
interface CellContextValue {
  feedback: ActionFeedback;
  experimentBaselines: ReadonlySet<string>;
  caps: Capabilities;
  step: string; // what one step of the shown runs is called (see `stepWord`)
}
const CellContext = createContext<CellContextValue>({
  feedback: { report: () => {}, clear: () => {} },
  experimentBaselines: new Set(),
  caps: capabilitiesOf(undefined),
  step: "iteration",
});

function StatusCell({ run }: { run: Run }) {
  const { caps } = useContext(CellContext);
  return <StatusBadge status={run.status} asOf={run.status_as_of} launcherLabel={caps.source(run.source).launcherLabel} />;
}

/** The step column's heading: the shown runs' step word ("Iteration"). */
function StepHeader() {
  return capitalized(useContext(CellContext).step);
}

function FavoriteCell({ run }: { run: Run }) {
  const { feedback } = useContext(CellContext);
  return <FavoriteButton runId={run.run_id} favorite={run.annotations.favorite} feedback={feedback} />;
}

function ViewedCell({ run }: { run: Run }) {
  const { feedback } = useContext(CellContext);
  return <ViewedButton runId={run.run_id} viewed={run.annotations.viewed} feedback={feedback} />;
}

function RunNameCell({ run }: { run: Run }) {
  const { experimentBaselines } = useContext(CellContext);
  return (
    <>
      <Link to={runUrl(run.run_id)} title={run.run_id}>
        {run.display_name}
      </Link>
      {experimentBaselines.has(run.run_id) && (
        <span className="baseline-mark" title="The project baseline">
          baseline
        </span>
      )}
      {run.error !== null && (
        <span className="run-error" title={run.error}>
          ⚠
        </span>
      )}
    </>
  );
}

const FIXED_COLUMNS = helper.columns([
  helper.accessor((r) => (r.annotations.favorite ? 1 : 0), {
    id: "favorite",
    header: "★",
    sortDescFirst: true,
    // A click beside the star does not select the row (see `isRowClick`).
    meta: { cellClass: FAVORITE_CELL, title: "Favorites" },
    cell: (info) => <FavoriteCell run={info.row.original} />,
  }),
  helper.accessor((r) => r.display_name, {
    id: "run",
    header: "Run",
    cell: (info) => <RunNameCell run={info.row.original} />,
  }),
  helper.accessor((r) => (r.annotations.viewed ? 1 : 0), {
    id: "viewed",
    header: "●",
    meta: { title: "Viewed: ● you have not opened the run's page yet, ○ you have. Opening a run marks it; click a dot to change it." },
    cell: (info) => <ViewedCell run={info.row.original} />,
  }),
  helper.accessor((r) => r.source, { id: "source", header: "Source" }),
  helper.accessor((r) => r.experiment, { id: "experiment", header: "Project" }),
  helper.accessor((r) => r.status, {
    id: "status",
    header: "Status",
    cell: (info) => <StatusCell run={info.row.original} />,
  }),
  helper.accessor((r) => r.annotations.tags.join(", ") || undefined, {
    id: "tags",
    header: "Tags",
    cell: (info) =>
      info.row.original.annotations.tags.map((t) => (
        <span key={t} className="tag-chip">
          {t}
        </span>
      )),
  }),
  helper.accessor((r) => orUndefined(r.last_iteration), {
    id: "iteration",
    header: () => <StepHeader />,
    meta: { numeric: true },
    cell: (info) => formatValue(info.getValue()),
  }),
  helper.accessor((r) => r.visualization_count, {
    id: "visualizations",
    header: "Visualizations",
    meta: { numeric: true },
    cell: (info) =>
      info.getValue() > 0 ? (
        <Link to={`${runUrl(info.row.original.run_id)}&tab=visualizations`} title="Open the run's visualizations (videos and images)">
          ▶ {info.getValue()}
        </Link>
      ) : (
        "–"
      ),
  }),
  helper.accessor((r) => orUndefined(r.started), {
    id: "started",
    header: "Started",
    cell: (info) => formatStarted(info.getValue() ?? null),
  }),
]);

/** A column the user picked (`config:<key>`, or a scalar's latest value or statistic, see
 * `columnLabel`). The header shows the last part of a config key; the full name is in the tooltip.
 * Config values are shown as written, scalars with 4 significant digits. */
function userColumn(column: string) {
  const label = columnLabel(column);
  const config = column.startsWith("config:");
  return helper.accessor((r) => (r.columns[column] ?? undefined) as unknown, {
    id: column,
    header: config ? label.split(".").pop() : label,
    // Aligned per value (numbers right), not per column; see `alignRight`.
    meta: { title: column, userColumn: true },
    sortFn: byValue,
    cell: (info) => {
      const value = info.getValue();
      return config && value !== undefined ? formatConfigValue(value) : formatValue(value);
    },
  });
}

/** Claude's line about the run (a column the user can pick); a long one is cut off, the full text
 * is in the tooltip. */
const DESCRIPTION = helper.accessor((r) => r.description ?? undefined, {
  id: DESCRIPTION_COLUMN,
  header: columnLabel(DESCRIPTION_COLUMN),
  meta: { title: "Written by Claude" },
  sortFn: byValue,
  cell: (info) => {
    const text = info.getValue();
    return text === undefined ? "–" : <span className="run-description-cell" title={text}>{text}</span>;
  },
});

/** The sweep the run was submitted in (a column the user can pick). */
const SWEEP = helper.accessor((r) => r.sweep ?? undefined, {
  id: SWEEP_COLUMN,
  header: columnLabel(SWEEP_COLUMN),
  meta: { title: "The sweep the run was submitted in, or the one set by hand" },
  sortFn: byValue,
  cell: (info) => info.getValue() ?? "–",
});

const OTHER_COLUMNS: Record<string, typeof SWEEP> = { [SWEEP_COLUMN]: SWEEP, [DESCRIPTION_COLUMN]: DESCRIPTION };

interface Props {
  runs: Run[];
  columns: string[]; // the user's columns, from settings.table_columns (`sweep`, `description`: see OTHER_COLUMNS)
  labels: ReadonlyMap<string, string>; // run ID → a name that tells it apart (see `runLabels`)
  selected: string[]; // selected run IDs, in the order they were selected
  onSelectedChange: (selected: string[]) => void;
  sorting: SortingState; // kept by the page (in the URL)
  onSortingChange: (sorting: SortingState) => void;
  feedback: ActionFeedback; // where the stars report a failed change
  experimentBaselines: ReadonlySet<string>; // run IDs that are the experiment baseline of their experiment
  showSource: boolean; // the Source column
  showExperiment: boolean; // the Experiment column
  onRowContextMenu?: (runId: string, at: Point) => void; // a right-click on a row
  /** A selected row was dragged (the selected runs go along; see `dragImage`), and the drag ended.
   * Without it rows cannot be dragged. */
  onDragRuns?: (dragging: boolean) => void;
}

/** The runs, one per row; click a header to sort, click a star to toggle the favorite. A click
 * anywhere on a row, except on its own controls (run link, star) and in the checkbox and star
 * cells, selects as in a file manager (see `clickSelection`): plain click selects only that run,
 * Ctrl-click (Cmd on a Mac) adds or removes it, Shift-click selects the range from the last row
 * clicked. A click anywhere in a checkbox's cell always adds or removes (Shift-click: the range),
 * and the header checkbox selects or unselects every row. The checkbox column is outside the
 * table model so that selecting a row does not rebuild the columns. A right-click on a row is
 * reported to the page (which opens its menu), except on the run link and the checkbox, where the
 * browser's own menu stays (e.g. to open the run in a new tab). A selected row can be dragged
 * (`onDragRuns`), which drags all selected runs, e.g. onto a sweep in the sidebar; rows that are
 * not selected cannot, so that text in them can still be selected with the mouse. */
export function RunsTable(props: Props) {
  const { runs, columns, labels, selected, onSelectedChange, onSortingChange, feedback, experimentBaselines } = props;
  const { showSource, showExperiment, onRowContextMenu, onDragRuns } = props;
  const selectedSet = useMemo(() => new Set(selected), [selected]);
  const anchor = useRef<string | null>(null); // the last row clicked
  const columnDefs = useMemo(() => {
    const fixed = FIXED_COLUMNS.filter(
      (c) => (c.id !== "source" || showSource) && (c.id !== "experiment" || showExperiment),
    );
    return helper.columns([...fixed, ...columns.map((c) => OTHER_COLUMNS[c] ?? userColumn(c))]);
  }, [columns, showSource, showExperiment]);
  const columnIds = useMemo(() => columnDefs.flatMap((c) => (c.id === undefined ? [] : [c.id])), [columnDefs]);
  // Sorted by a column that was removed or is left out (or a URL naming no column): the default sort.
  const sorting = knownSorting(props.sorting, columnIds, DEFAULT_SORT);
  // User columns holding only numbers are right-aligned, with their header.
  const numericColumns = useMemo(
    () => new Set(columns.filter((c) => isNumericColumn(runs.map((r) => r.columns[c])))),
    [columns, runs],
  );
  const table = useTable({
    features,
    columns: columnDefs,
    data: runs,
    getRowId: (r) => r.run_id,
    state: { sorting },
    onSortingChange: (change: Updater<SortingState>) =>
      onSortingChange(typeof change === "function" ? change(sorting) : change),
    enableSortingRemoval: false,
    defaultColumn: { sortUndefined: "last" },
  });
  const rows = table.getRowModel().rows;
  const runIds = new Set(rows.map((r) => r.id));
  const allSelected = tickState(selected, rows.map((r) => r.id));
  const caps = useCapabilities();
  const step = useMemo(() => stepWord(caps, new Set(runs.map((r) => r.source))), [caps, runs]);
  const cellContext = useMemo(() => ({ feedback, experimentBaselines, caps, step }), [feedback, experimentBaselines, caps, step]);

  const tick = (runId: string, shift: boolean) => {
    const order = rows.map((r) => r.id);
    const from = anchor.current;
    onSelectedChange(shift && from !== null ? toggleRange(selected, order, from, runId) : toggle(selected, runId));
    anchor.current = runId;
  };
  const onRowClick = (runId: string, e: ReactMouseEvent<HTMLTableRowElement>) => {
    const keys = { ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey };
    const selectedText = window.getSelection()?.toString() ?? "";
    if (!isRowClick(e.target as Element, selectedText, keys.ctrl || keys.shift)) return;
    const order = rows.map((r) => r.id);
    onSelectedChange(clickSelection(selected, order, anchor.current, runId, keys));
    anchor.current = runId;
  };

  return (
    <CellContext value={cellContext}>
      <table className="runs-table">
        <thead className="small-heading">
          {table.getHeaderGroups().map((group) => (
            <tr key={group.id}>
              <th>
                <input
                  type="checkbox"
                  ref={(el) => {
                    if (el) el.indeterminate = allSelected === "some";
                  }}
                  checked={allSelected === "all"}
                  disabled={rows.length === 0}
                  onChange={() => onSelectedChange(toggleAll(selected, rows.map((r) => r.id)))}
                  aria-label={allSelected === "all" ? "Unselect all shown runs" : "Select all shown runs"}
                  title={allSelected === "all" ? "Unselect all shown runs" : "Select all shown runs"}
                />
              </th>
              {group.headers.map((header) => {
                const meta = header.column.columnDef.meta;
                const sorted = header.column.getIsSorted();
                const numeric = meta?.numeric || numericColumns.has(header.column.id);
                const classes = [numeric ? "num" : "", meta?.userColumn ? "user-column" : ""];
                const ariaSort = sorted === "desc" ? "descending" : sorted === "asc" ? "ascending" : undefined;
                return (
                  <th key={header.id} className={classes.join(" ")} aria-sort={ariaSort}>
                    <button className="sort-button" title={meta?.title} onClick={header.column.getToggleSortingHandler()}>
                      <table.FlexRender header={header} />
                      {sorted && (
                        <span className="sort-mark" aria-hidden>
                          {sorted === "desc" ? "▼" : "▲"}
                        </span>
                      )}
                    </button>
                  </th>
                );
              })}
            </tr>
          ))}
        </thead>
        <tbody>
          {rows.map((row) => {
            const run = row.original;
            const isSelected = selectedSet.has(run.run_id);
            const classes = [isSelected ? "selected" : "", run.annotations.hidden ? "hidden-run" : ""];
            return (
              <tr
                key={row.id}
                className={classes.join(" ")}
                // No text selection on Shift-click, and none on Ctrl-click (Firefox selects the table
                // cell), which would also count as "the user is selecting text" in `onRowClick`.
                onMouseDown={(e) => (e.shiftKey || e.ctrlKey || e.metaKey) && e.preventDefault()}
                onClick={(e) => onRowClick(run.run_id, e)}
                draggable={isSelected && onDragRuns !== undefined}
                onDragStart={(e) => {
                  if (!isSelected || onDragRuns === undefined) return; // e.g. the link of a row not selected
                  e.dataTransfer.setData(RUNS_DRAG_TYPE, selected.join("\n"));
                  e.dataTransfer.effectAllowed = "move";
                  setDragImage(e.dataTransfer, plural(selected.filter((id) => runIds.has(id)).length, "run"));
                  onDragRuns(true);
                }}
                onDragEnd={() => isSelected && onDragRuns?.(false)}
                onContextMenu={(e) => {
                  if (onRowContextMenu === undefined || (e.target as Element).closest("a, input") !== null) return;
                  e.preventDefault();
                  onRowContextMenu(run.run_id, { x: e.clientX, y: e.clientY });
                }}
              >
                <td
                  className={SELECT_CELL}
                  // A click beside the checkbox acts as one on it; one on it is handled by onChange.
                  onClick={(e) => e.target === e.currentTarget && tick(run.run_id, e.shiftKey)}
                >
                  <input
                    type="checkbox"
                    checked={isSelected}
                    // React's change event of a checkbox comes from the click, so it carries the shift key.
                    onChange={(e) => tick(run.run_id, (e.nativeEvent as MouseEvent).shiftKey === true)}
                    aria-label={`Select ${labels.get(run.run_id) ?? run.display_name}`}
                  />
                </td>
                {row.getAllCells().map((cell) => {
                  const meta = cell.column.columnDef.meta;
                  const right = meta?.userColumn
                    ? alignRight(cell.getValue(), numericColumns.has(cell.column.id))
                    : meta?.numeric;
                  const classes = [right ? "num" : "", meta?.cellClass ?? ""].join(" ").trim();
                  return (
                    <td key={cell.id} className={classes || undefined}>
                      <table.FlexRender cell={cell} />
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </CellContext>
  );
}

/** Shows `text` (e.g. "3 runs") under the pointer while dragging, instead of a picture of the row. */
function setDragImage(data: DataTransfer, text: string) {
  if (typeof data.setDragImage !== "function") return; // test environments
  const label = document.createElement("div");
  label.className = "runs-drag-image";
  label.textContent = text;
  document.body.append(label);
  data.setDragImage(label, -12, -12);
  window.setTimeout(() => label.remove(), 0); // the browser has taken its picture by then
}
