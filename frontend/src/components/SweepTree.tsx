import { useRef, type DragEvent, type HTMLAttributes, type MouseEvent, type ReactNode } from "react";
import { useFileSweep, useMoveItems, useSetRunSweep } from "../api/hooks";
import type { Group, Run } from "../api/types";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import { isSelected, itemKey, sweepDescription, treeFilter, treeItems, type FilterChange, type RunFilter, type TreeItem } from "../lib/runFilters";
import { plural } from "../lib/format";
import { clickSelection } from "../lib/selection";
import {
  ancestors,
  canDrop,
  canDropRuns,
  groupOfSweep,
  groupPath,
  movable,
  newSweepName,
  RUNS_DRAG_TYPE,
  runsDragBlocked,
  type Dragged,
  type RunsDrop,
  type SweepTree,
} from "../lib/sweepTree";
import { GroupMenu, NewGroupButton, SweepMenu } from "./GroupMenu";
import { TreeRow, TreeToggle } from "./TreeRow";
import { useTreeDnd, type GroupTarget } from "./useTreeDnd";
import "./SweepTree.css";

const RENAME_HINT = "Runs of this sweep have it from their job; that name cannot change.";
// The drag data type of a sweep or group dragged in the tree. Drop targets take only drags that
// carry it: `dragged` can outlive its drag when the source row is gone before dragend.
const ITEM_TYPE = "application/x-tracker-item";

/** Whether the groups and sweeps (`tree`) have loaded; until then the tree would be wrong. */
export type TreeStatus = "loading" | "failed" | "ready";

interface Props {
  tree: SweepTree;
  status: TreeStatus;
  counted: Run[]; // the project's runs that are counted: hidden runs and the search are applied
  projectRuns: Run[]; // every run of the project: which sweeps and groups are listed, and the tooltips
  allRuns: Run[]; // every run: which groups are empty, and a sweep that one of them has from its job cannot be renamed
  listEveryGroup: boolean; // all projects: every group is listed
  active: RunFilter;
  onSelect: (filter: FilterChange) => void; // a function gets the latest selection
  feedback: ActionFeedback;
  draggedRuns?: Run[] | null; // runs being dragged from the table (see `RUNS_DRAG_TYPE`); null: none
}

/** What a drop target takes: sweeps and groups moved into the group `to` (null: the top level;
 * absent: none), and runs dropped as `runs` (absent: none). */
interface DropPlace {
  to?: number | null;
  runs?: RunsDrop;
}

/** The sidebar's Sweeps section: its heading with "+" (a new group), then a tree of groups (by
 * name) whose leaves are sweeps (newest first), then "No sweep" at the end of the top level. A
 * group counts the runs of every sweep below it. Within a project, a sweep or group without runs
 * in it is not listed, except the selected rows, their groups, and groups with no sweep with runs
 * filed anywhere below them (a new group must show). ▸/▾ collapses a group (remembered, see
 * `collapsedGroups`); the groups around the selected rows stay open. The toggle sits in the indent
 * left of the row's label, so a top-level label lines up with the labels of the other sections.
 * Clicking a group's name selects only it and opens or closes it; the toggle does only the latter.
 *
 * Several rows can be selected as in a file manager (`clickSelection`): Ctrl/Cmd+click toggles a
 * row (and never opens or closes a group), Shift+click selects the shown rows from the anchor (the
 * row last clicked without Shift) to the clicked one, Ctrl+Shift+click adds that range (unlike in
 * the runs table, it never removes). Shift+click with no anchor among the shown rows selects only
 * that row (no open or close). A plain click never unselects.
 *
 * Sweeps and groups can be dragged by their row ("No sweep" cannot): onto a group to move into
 * it (one request, `useMoveItems`). A selected row drags the whole selection without "No sweep"
 * and without items below a selected group (`movable`); an unselected row drags only itself and
 * leaves the selection alone. The "⋯" menus of a selected row move the selection the same way
 * ("Move N items to…") when it holds 2+ movable items. Drop it onto a group, or onto the heading
 * or the strip shown at the end while dragging to move to the top level (as "Move to…" does). Only a place the item can go (`canDrop`) takes the drop and is
 * highlighted. Holding the item over a closed group opens it, and so does a drop into it.
 *
 * Runs dragged from the table (`draggedRuns`) drop onto a sweep (they join it, as "Set sweep…"),
 * onto "No sweep" (their hand-set sweep is cleared), or onto a group, the heading or the end strip
 * (a prompt asks for a new sweep's name, made in that group or at the top level). Runs with a
 * sweep from their job cannot move: no place takes them, and the end strip says why. */
export function SweepTreeView(props: Props) {
  const { tree, status, counted, projectRuns, allRuns, listEveryGroup, active, onSelect, feedback } = props;
  const draggedRuns = props.draggedRuns ?? null;
  // A drag of runs ends in the table (dragend), also when it is dropped nowhere.
  const runsDragged = draggedRuns !== null;
  const { collapsed, setOpen, dragged, over, dragSource, carriesItem, dropTarget } = useTreeDnd<Dragged>({
    itemType: ITEM_TYPE,
    externalDrag: runsDragged,
  });
  const moveItems = useMoveItems();
  const setRunSweep = useSetRunSweep();
  const fileSweep = useFileSweep();
  const anchor = useRef<string | null>(null); // the key of the row last clicked without Shift

  /** Drops `runs` on `target`; `opened` opens the group dropped into. */
  const dropRuns = (runs: Run[], target: RunsDrop, opened: () => void) => {
    const ids = runs.map((r) => r.run_id);
    if (target.kind !== "new") {
      withFeedback(setRunSweep.mutateAsync({ ids, sweep: target.kind === "sweep" ? target.name : null }), feedback, opened);
      return;
    }
    // Asked once the drop is over: a dialog during it would hold the drag.
    window.setTimeout(() => {
      const where = target.groupId === null ? "at the top level" : `in ${groupPath(tree, target.groupId)}`;
      const existing = new Set(allRuns.flatMap((r) => (r.sweep === null ? [] : [r.sweep])));
      const checked = newSweepName(window.prompt(`Name of a new sweep ${where} for ${plural(ids.length, "run")}:`), existing);
      if (checked === null) return;
      if ("problem" in checked) {
        feedback.report(new Error(checked.problem));
        return;
      }
      const { name } = checked;
      const groupId = target.groupId;
      const make = setRunSweep
        .mutateAsync({ ids, sweep: name })
        .then(() => (groupId === null ? undefined : fileSweep.mutateAsync({ name, groupId })));
      withFeedback(make, feedback, opened);
    }, 0);
  };
  /** What a drop on `place` takes from the drag over it: moved items, dropped runs, or neither. */
  const takes = (place: DropPlace) => (e: DragEvent): "items" | "runs" | null => {
    if (dragged !== null && place.to !== undefined && carriesItem(e) && canDrop(tree, dragged, place.to)) return "items";
    const runsCarried = [...e.dataTransfer.types].includes(RUNS_DRAG_TYPE);
    if (draggedRuns !== null && place.runs !== undefined && runsCarried && canDropRuns(draggedRuns, place.runs)) return "runs";
    return null;
  };
  /** What makes an element take a drop (`place`); `group`: the group the element is, which opens
   * after a drop into it, and when held over while closed. */
  const dropOn = (key: string, place: DropPlace, group: GroupTarget | null = null) =>
    dropTarget(key, takes(place), (what, opened) => {
      if (what === "items" && dragged !== null) {
        withFeedback(moveItems.mutateAsync({ groups: dragged.groups, sweeps: dragged.sweeps, parentId: place.to ?? null }), feedback, opened);
      } else if (what === "runs" && draggedRuns !== null && place.runs !== undefined) {
        dropRuns(draggedRuns, place.runs, opened);
      }
    }, group);
  const dragging = dragged !== null || draggedRuns !== null;
  const targetClass = (key: string) => (dragging && over === key ? " drop-target" : "");
  const heading = (
    <div className={`sidebar-heading${targetClass("heading")}`} {...dropOn("heading", { to: null, runs: { kind: "new", groupId: null } })}>
      <h4 className="small-heading">Sweeps</h4>
      <NewGroupButton feedback={feedback} />
    </div>
  );

  if (status === "loading") {
    return (
      <>
        {heading}
        <div className="sweep-tree sidebar-empty">loading…</div>
      </>
    );
  }
  if (status === "failed") {
    return (
      <>
        {heading}
        <div className="sweep-tree sidebar-empty sweep-tree-error" role="alert">
          Could not load the groups and sweeps.
        </div>
      </>
    );
  }

  const { sweepsAt, listed, sweepCount, groupCount } = layOut(tree, counted, projectRuns, allRuns, active, listEveryGroup);
  const selectedItems = treeItems(active);
  const keptOpen = new Set(
    selectedItems.flatMap((item) => {
      if (item.kind === "sweep") return ancestors(tree, groupOfSweep(tree, item.name));
      if (item.kind === "group") return ancestors(tree, tree.groups.get(item.id)?.parent_id ?? null);
      return [];
    }),
  );
  /** The movable selection when `item` is selected and it holds 2+ items; else null. */
  const selectionOf = (item: TreeItem): Dragged | null => {
    const m = draggedSelection(item);
    return m !== null && m.groups.length + m.sweeps.length >= 2 ? m : null;
  };
  /** What a drag of `item` carries when it is selected (else null): the movable selection. */
  const draggedSelection = (item: TreeItem): Dragged | null =>
    isSelected(active, item) ? movable(tree, selectedItems) : null;
  const jobSweeps = new Set(allRuns.flatMap((r) => (r.sweep !== null && !r.sweep_by_hand ? [r.sweep] : [])));

  // A new subgroup shows at once: its parent opens.
  const expand = (id: number) => setOpen(id, true);
  // The items of the rows shown, top to bottom, filled while the rows are built.
  const shown: TreeItem[] = [];
  /** A click on `item`'s row; `plain` is what a plain click does besides selecting only the row. */
  const click = (item: TreeItem, e: MouseEvent, plain: () => void) => {
    const key = itemKey(item);
    const keys = { ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey };
    const shownKeys = shown.map(itemKey);
    const ranged = keys.shift && anchor.current !== null && shownKeys.includes(anchor.current);
    if (!keys.ctrl && !keys.shift) {
      anchor.current = key;
      onSelect(treeFilter([item]));
      plain();
      return;
    }
    if (!ranged && !keys.ctrl) { // Shift with no usable anchor: only this row, and no open or close
      anchor.current = key;
      onSelect(treeFilter([item]));
      return;
    }
    if (!ranged) anchor.current = key;
    // From the latest selection, not this render's: a second click may come before a re-render.
    onSelect((current) => {
      const selected = treeItems(current);
      const selectedKeys = selected.map(itemKey);
      let next: string[];
      if (ranged && keys.ctrl) { // adds the range, also when the clicked row is selected already
        const range = clickSelection(selectedKeys, shownKeys, anchor.current, key, { ctrl: false, shift: true });
        next = [...selectedKeys, ...range.filter((k) => !selectedKeys.includes(k))];
      } else {
        next = clickSelection(selectedKeys, shownKeys, anchor.current, key, ranged ? keys : { ctrl: true, shift: false });
      }
      const known = new Map([...selected, ...shown].map((i) => [itemKey(i), i]));
      return treeFilter(next.flatMap((k) => known.get(k) ?? []));
    });
  };
  const row = (
    item: TreeItem, depth: number, label: string, count: number, title: string,
    toggle?: ReactNode, menu?: ReactNode, plain: () => void = () => {},
    drag: HTMLAttributes<HTMLDivElement> = {},
  ) => {
    const key = itemKey(item);
    shown.push(item);
    return (
      <TreeRow
        key={key}
        depth={depth}
        label={label}
        count={count}
        title={title}
        active={isSelected(active, item)}
        dropTarget={dragging && over === key}
        onClick={(e) => click(item, e, plain)}
        onMouseDown={(e) => e.shiftKey && e.preventDefault()} // no text selection on Shift-click
        toggle={toggle}
        menu={menu}
        drag={drag}
      />
    );
  };

  const groupRow = (g: Group, depth: number, open: boolean) => {
    const item: TreeItem = { kind: "group", id: g.id };
    const kept = keptOpen.has(g.id);
    const button = (
      <TreeToggle
        depth={depth}
        name={g.name}
        open={open}
        kept={kept}
        keptTitle="Kept open while the selected row is inside"
        onToggle={() => setOpen(g.id, !open)}
      />
    );
    // A deleted selected group leaves the selection.
    const onDeleted = () => {
      if (isSelected(active, item)) onSelect((current) => treeFilter(treeItems(current).filter((i) => itemKey(i) !== itemKey(item))));
    };
    const menu = <GroupMenu group={g} tree={tree} feedback={feedback} selection={selectionOf(item)} onCreated={expand} onDeleted={onDeleted} />;
    const title = g.description ? `${g.name}\n${g.description}` : g.name;
    const plain = () => setOpen(g.id, !open);
    const drag = {
      ...dragSource(draggedSelection(item) ?? { groups: [g.id], sweeps: [] }, g.name),
      ...dropOn(itemKey(item), { to: g.id, runs: { kind: "new", groupId: g.id } }, { id: g.id, closed: !open }),
    };
    return row(item, depth, g.name, groupCount.get(g.id) ?? 0, title, button, menu, plain, drag);
  };
  const sweepRow = (name: string, depth: number) => {
    const item: TreeItem = { kind: "sweep", name };
    // Its full name (the label may be cut off), then what it tests: the newest run's job-script text
    // (given when the sweep was submitted), then the dashboard's own.
    const texts = [sweepDescription(projectRuns, name) ?? "", tree.sweepRows.get(name)?.description ?? ""];
    const title = [name, ...texts.filter((t) => t.trim() !== "")].join("\n");
    // A renamed selected sweep stays selected under its new name.
    const onRenamed = (newName: string) => {
      const renamed: TreeItem = { kind: "sweep", name: newName };
      if (anchor.current === itemKey(item)) anchor.current = itemKey(renamed); // the Shift anchor follows
      if (isSelected(active, item)) {
        onSelect((current) => treeFilter(treeItems(current).map((i) => (itemKey(i) === itemKey(item) ? renamed : i))));
      }
    };
    const canRename = !jobSweeps.has(name);
    const menu = (
      <SweepMenu
        name={name}
        tree={tree}
        canRename={canRename}
        renameHint={RENAME_HINT}
        feedback={feedback}
        selection={selectionOf(item)}
        onRenamed={onRenamed}
      />
    );
    const drag = {
      ...dragSource(draggedSelection(item) ?? { groups: [], sweeps: [name] }, name),
      ...dropOn(itemKey(item), { runs: { kind: "sweep", name } }),
    };
    return row(item, depth, name, sweepCount.get(name) ?? 0, title, undefined, menu, undefined, drag);
  };
  const level = (parent: number | null, depth: number): ReactNode[] => {
    const rows: ReactNode[] = [];
    for (const g of tree.childGroups.get(parent) ?? []) {
      if (!listed.has(g.id)) continue;
      const open = !collapsed.has(g.id) || keptOpen.has(g.id);
      rows.push(groupRow(g, depth, open));
      if (open) rows.push(...level(g.id, depth + 1));
    }
    for (const name of sweepsAt.get(parent) ?? []) rows.push(sweepRow(name, depth));
    return rows;
  };

  const rows = level(null, 0);
  const noSweep: TreeItem = { kind: "nosweep" };
  if (projectRuns.some((r) => r.sweep === null) || isSelected(active, noSweep)) {
    const count = counted.filter((r) => r.sweep === null).length;
    const drop = dropOn(itemKey(noSweep), { runs: { kind: "nosweep" } });
    rows.push(row(noSweep, 0, "No sweep", count, "Runs in no sweep", undefined, undefined, undefined, drop));
  }
  return (
    <>
      {heading}
      <div className="sweep-tree">
        {rows.length > 0 ? rows : <div className="sidebar-empty">none</div>}
        {dragging && (
          <div className={`sweep-tree-end${targetClass("end")}`} {...dropOn("end", { to: null, runs: { kind: "new", groupId: null } })}>
            {draggedRuns === null
              ? "Drop here for the top level"
              : (runsDragBlocked(draggedRuns) ?? "Drop here for a new sweep at the top level")}
          </div>
        )}
      </div>
    </>
  );
}

interface Layout {
  sweepsAt: Map<number | null, string[]>; // the listed sweeps by group (null: the top level), newest first
  listed: Set<number>; // the listed groups
  sweepCount: Map<string, number>; // counted runs by sweep
  groupCount: Map<number, number>; // counted runs of the sweeps below a group
}

function layOut(
  tree: SweepTree, counted: Run[], projectRuns: Run[], allRuns: Run[], active: RunFilter, listEveryGroup: boolean,
): Layout {
  const sweepsAt = new Map<number | null, string[]>();
  const sweeps = sweepsNewestFirst(projectRuns, active);
  for (const name of sweeps) {
    const at = groupOfSweep(tree, name);
    const siblings = sweepsAt.get(at);
    if (siblings) siblings.push(name);
    else sweepsAt.set(at, [name]);
  }
  const sweepCount = new Map<string, number>();
  for (const r of counted) if (r.sweep !== null) sweepCount.set(r.sweep, (sweepCount.get(r.sweep) ?? 0) + 1);
  const groupCount = new Map<number, number>();
  for (const [name, n] of sweepCount) {
    for (const id of ancestors(tree, groupOfSweep(tree, name))) groupCount.set(id, (groupCount.get(id) ?? 0) + n);
  }

  // A listed group's parents are listed too, so that it can be reached.
  const listed = new Set<number>();
  const list = (id: number | null) => {
    for (const a of ancestors(tree, id)) listed.add(a);
  };
  if (listEveryGroup) {
    for (const id of tree.groups.keys()) listed.add(id);
  } else {
    // Groups with a sweep filed in them or below that has runs. A sweep row whose runs are all
    // gone (cleared by hand, say) does not count: such a group is empty and listed.
    const withRuns = new Set(allRuns.flatMap((r) => (r.sweep === null ? [] : [r.sweep])));
    const filled = new Set<number>();
    for (const [name, id] of tree.sweepGroup) {
      if (withRuns.has(name)) for (const a of ancestors(tree, id)) filled.add(a);
    }
    for (const id of tree.groups.keys()) if (!filled.has(id)) list(id);
    for (const name of sweeps) list(groupOfSweep(tree, name)); // runs in the project, or a selected sweep
    for (const item of treeItems(active)) if (item.kind === "group") list(item.id);
  }
  return { sweepsAt, listed, sweepCount, groupCount };
}

/** The sweeps of `runs`, the one with the newest run first, and the selected sweeps (kept listed
 * when they have no runs). */
function sweepsNewestFirst(runs: Run[], active: RunFilter): string[] {
  const newest = new Map<string, string>(); // sweep → its newest start (ISO), "" when none is known
  for (const r of runs) {
    if (r.sweep === null) continue;
    const started = r.started ?? "";
    const known = newest.get(r.sweep);
    if (known === undefined || started > known) newest.set(r.sweep, started);
  }
  for (const item of treeItems(active)) {
    if (item.kind === "sweep" && !newest.has(item.name)) newest.set(item.name, "");
  }
  return [...newest].sort(([a, x], [b, y]) => y.localeCompare(x) || a.localeCompare(b)).map(([name]) => name);
}
