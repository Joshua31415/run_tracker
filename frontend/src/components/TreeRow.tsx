import type { HTMLAttributes, MouseEventHandler, ReactNode } from "react";
import { INDENT, TOGGLE_WIDTH } from "./useTreeDnd";

interface RowProps {
  depth: number;
  label: string;
  count: number;
  title: string; // the label's tooltip
  active: boolean; // selected
  dropTarget: boolean; // highlighted as the place a drop would go
  onClick: MouseEventHandler<HTMLButtonElement>;
  onMouseDown?: MouseEventHandler<HTMLButtonElement>;
  toggle?: ReactNode; // a `TreeToggle`, for a group
  menu?: ReactNode; // the row's "⋯" menu
  drag?: HTMLAttributes<HTMLDivElement>; // drag source and drop target props (see `useTreeDnd`)
}

/** One row of a sidebar tree: an optional ▸/▾ toggle, the label with its count, and an optional
 * "⋯" menu. Its label is indented `depth` levels. */
export function TreeRow({ depth, label, count, title, active, dropTarget, onClick, onMouseDown, toggle, menu, drag }: RowProps) {
  return (
    <div
      className={`sidebar-row${active ? " active" : ""}${dropTarget ? " drop-target" : ""}`}
      style={{ paddingLeft: `${depth * INDENT}px` }}
      {...drag}
    >
      {toggle}
      <button className="sidebar-item" onClick={onClick} onMouseDown={onMouseDown} title={title}>
        <span className="label">{label}</span>
        <span className="count">{count}</span>
      </button>
      {menu}
    </div>
  );
}

interface ToggleProps {
  depth: number;
  name: string; // the group's name
  open: boolean;
  kept: boolean; // held open because the selection is inside; it cannot be closed
  keptTitle: string; // why, as the tooltip
  onToggle: () => void;
}

/** The ▸/▾ button of a group, in the indent left of its label. */
export function TreeToggle({ depth, name, open, kept, keptTitle, onToggle }: ToggleProps) {
  return (
    <button
      className="tree-toggle"
      style={{ left: `${depth * INDENT - TOGGLE_WIDTH}px` }}
      aria-expanded={open}
      aria-label={`${open ? "Collapse" : "Expand"} ${name}`}
      title={kept ? keptTitle : undefined}
      disabled={kept}
      onClick={onToggle}
    >
      {open ? "▾" : "▸"}
    </button>
  );
}
