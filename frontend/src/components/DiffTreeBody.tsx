import { Fragment, useState, type ReactNode } from "react";
import { diffTree, parentPath, type DiffNode } from "../lib/diffTree";
import "./DiffTreeBody.css";

interface Row {
  key: string;
  subtree?: string;
  moved?: boolean;
}

type Line<R, F> = { kind: "row"; key: string; row: R } | { kind: "fold"; key: string; fold: F; rows: R[] };

interface Props<R extends Row, F extends { key: string }, S extends { key: string }> {
  rows: R[];
  folds: F[];
  sections: S[];
  columns: number; // cells after the key cell
  rowCells: (row: R) => ReactNode;
  foldCells: (fold: F) => ReactNode;
  sectionCells: (section: S) => ReactNode; // the cells of a section's heading row
}

const MOVED = "\u0000moved"; // the open state of the "Same file at another path" section

/** A dotted key that may wrap after each dot, not inside its parts. */
function breakable(label: string): ReactNode {
  const parts = label.split(".");
  return parts.map((part, i) => (
    <Fragment key={i}>
      {part}
      {i < parts.length - 1 && (
        <>
          .<wbr />
        </>
      )}
    </Fragment>
  ));
}

/** How many diff rows a node holds, its children's included. */
function rowCount<R, F>(node: DiffNode<Line<R, F>>): number {
  const own = node.items.reduce((n, line) => n + (line.kind === "row" ? 1 : line.rows.length), 0);
  return own + node.children.reduce((n, child) => n + rowCount(child), 0);
}

const countText = (n: number) => `${n} ${n === 1 ? "key" : "keys"}`;

/** The rows of a config diff table, by key as a tree (see `diffTree`): a shared prefix is a heading
 * row of its own, which ▾/▸ opens and closes, and each row shows only its last key parts (the
 * whole key is its tooltip).
 *
 * A section one side uses and the other does not (`sections`) is a heading row with
 * `sectionCells` ("Used" / "Not used"), closed at first. Sections only some configs have
 * (`folds`) are one row each, listing which sections each side has, also closed at first. Rows
 * whose values are one file in two places (`moved`) go into a closed "Same file at another path"
 * part at the end. */
export function DiffTreeBody<R extends Row, F extends { key: string }, S extends { key: string }>({
  rows,
  folds,
  sections,
  columns,
  rowCells,
  foldCells,
  sectionCells,
}: Props<R, F, S>) {
  // The ids whose open state is not their default.
  const [toggled, setToggled] = useState<ReadonlySet<string>>(() => new Set());
  const toggle = (id: string) =>
    setToggled((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const isOpen = (id: string, byDefault: boolean) => (toggled.has(id) ? !byDefault : byDefault);

  const shown: Line<R, F>[] = rows.filter((r) => r.subtree === undefined && !r.moved).map((row) => ({ kind: "row", key: row.key, row }));
  for (const fold of folds) {
    const inside = rows.filter((r) => r.subtree !== undefined && parentPath(r.subtree) === fold.key);
    shown.push({ kind: "fold", key: fold.key, fold, rows: inside });
  }
  const moved = rows.filter((r) => r.subtree === undefined && r.moved);
  const sectionAt = new Map(sections.map((s) => [s.key, s]));
  const keyOf = (line: Line<R, F>) => line.key;

  const out: ReactNode[] = [];
  const indent = (depth: number) => ({ paddingLeft: 22 + depth * 16 });
  const keyCell = (label: string, path: string, depth: number) => (
    <td className="diff-key diff-tree-key" style={indent(depth)} title={path}>
      {breakable(label)}
    </td>
  );
  /** A key cell that opens and closes what is under it; when closed, how many keys that is. */
  const toggleCell = (id: string, open: boolean, label: string, path: string, depth: number, count: number) => (
    <td className="diff-key diff-tree-key" style={indent(depth)} title={path}>
      <button className="diff-toggle" aria-expanded={open} aria-label={path} onClick={() => toggle(id)}>
        <span className="diff-chevron" aria-hidden>
          {open ? "▾" : "▸"}
        </span>
        {breakable(label)}
      </button>
      {!open && <span className="diff-count">{countText(count)}</span>}
    </td>
  );

  const render = (nodes: DiffNode<Line<R, F>>[], depth: number) => {
    for (const node of nodes) {
      if (node.items.length === 0) {
        const section = sectionAt.get(node.path);
        const id = `group:${node.path}`;
        const open = isOpen(id, section === undefined);
        out.push(
          <tr key={id} className={section === undefined ? "diff-group" : "diff-group diff-section"}>
            {toggleCell(id, open, node.label, node.path, depth, rowCount(node))}
            {section === undefined ? <td colSpan={columns} /> : sectionCells(section)}
          </tr>,
        );
        if (open) render(node.children, depth + 1);
        continue;
      }
      for (const line of node.items) {
        if (line.kind === "row") {
          out.push(
            <tr key={`row:${line.key}`}>
              {keyCell(node.label, line.key, depth)}
              {rowCells(line.row)}
            </tr>,
          );
          continue;
        }
        const id = `fold:${line.key}`;
        const open = isOpen(id, false);
        out.push(
          <tr key={id} className="diff-fold" title="Sections only one side has; each side lists the ones it has">
            {toggleCell(id, open, node.label, line.key, depth, line.rows.length)}
            {foldCells(line.fold)}
          </tr>,
        );
        if (open) {
          const inside: Line<R, F>[] = line.rows.map((row) => ({ kind: "row", key: row.key, row }));
          render(diffTree(inside, keyOf, line.key), depth + 1);
        }
      }
      render(node.children, depth + 1);
    }
  };
  render(diffTree(shown, keyOf, "", new Set(sectionAt.keys())), 0);

  if (moved.length > 0) {
    const open = isOpen(MOVED, false);
    out.push(
      <tr key={MOVED} className="diff-moved">
        <td colSpan={columns + 1} style={indent(0)}>
          <button className="diff-toggle" aria-expanded={open} onClick={() => toggle(MOVED)}>
            <span className="diff-chevron" aria-hidden>
              {open ? "▾" : "▸"}
            </span>
            Same file at another path ({moved.length})
          </button>
        </td>
      </tr>,
    );
    if (open) render(diffTree(moved.map((row): Line<R, F> => ({ kind: "row", key: row.key, row })), keyOf), 1);
  }
  return <tbody>{out}</tbody>;
}

/** "Used" or "Not used" for a side of a section (see `DiffTreeBody`). */
export function UsageBadge({ used }: { used: boolean }) {
  return <span className={used ? "usage-badge used" : "usage-badge"}>{used ? "Used" : "Not used"}</span>;
}
