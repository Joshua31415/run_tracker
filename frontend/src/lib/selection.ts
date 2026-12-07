/** The selected runs of the table, in the order they were selected, and the compare view's URL. */

import { isStringArray, sessionValue } from "./sessionValue";

/** The selected run IDs, kept for the browser tab, so that they survive a visit to a run or to
 * Compare and back. */
export const storedSelection = sessionValue<string[]>("tracker.selectedRuns", [], isStringArray);

/** Selects `id` (added at the end) or unselects it. */
export function toggle(sel: string[], id: string): string[] {
  return sel.includes(id) ? sel.filter((x) => x !== id) : [...sel, id];
}

/** `list` with `item` added at the end (once), or without it. For a change to a settings list that
 * is applied to the server's current list: it does what the user saw, also when another tab
 * changed the list meanwhile (unlike `toggle`). */
export function setIncluded<T extends string>(list: T[], item: T, included: boolean): T[] {
  if (!included) return list.filter((x) => x !== item);
  return list.includes(item) ? list : [...list, item];
}

/** Shift-click on `id` after a click on `anchor`: the runs between the two in `orderedIds` (both
 * included) are selected, or unselected when `id` was selected. Without the anchor among
 * `orderedIds`, only `id` is toggled. */
export function toggleRange(sel: string[], orderedIds: string[], anchor: string, id: string): string[] {
  const from = orderedIds.indexOf(anchor);
  const to = orderedIds.indexOf(id);
  if (from === -1 || to === -1) return toggle(sel, id);
  const range = orderedIds.slice(Math.min(from, to), Math.max(from, to) + 1);
  if (sel.includes(id)) return sel.filter((x) => !range.includes(x));
  return [...sel, ...range.filter((x) => !sel.includes(x))];
}

/** How many of the shown runs are selected, for the header checkbox. */
export function tickState(sel: string[], shownIds: string[]): "none" | "some" | "all" {
  const count = shownIds.filter((id) => sel.includes(id)).length;
  if (count === 0) return "none";
  return count === shownIds.length ? "all" : "some";
}

/** The header checkbox: selects every shown run (added in table order), or unselects them all
 * when they all are selected. Selected runs that are not shown stay selected. */
export function toggleAll(sel: string[], shownIds: string[]): string[] {
  if (tickState(sel, shownIds) === "all") return sel.filter((id) => !shownIds.includes(id));
  return [...sel, ...shownIds.filter((id) => !sel.includes(id))];
}

/** `/compare?ids=a&ids=b`, IDs URL-encoded, in the given order, and `&visualization=<name>` when a visualization
 * for all runs is given. */
export function compareUrl(ids: string[], visualization?: string): string {
  const parts = ids.map((id) => `ids=${encodeURIComponent(id)}`);
  if (visualization !== undefined) parts.push(`visualization=${encodeURIComponent(visualization)}`);
  return `/compare?${parts.join("&")}`;
}

/** A compare URL's query string (with or without `?`): the run IDs in order, without empty or
 * repeated ones, and the visualization for all runs (null when there is none). */
export function parseCompareUrl(search: string): { ids: string[]; visualization: string | null } {
  const params = new URLSearchParams(search);
  const ids = params.getAll("ids").filter((id) => id !== "");
  return { ids: [...new Set(ids)], visualization: params.get("visualization") || null };
}

export interface ClickKeys {
  ctrl: boolean; // Ctrl, or Cmd on a Mac
  shift: boolean;
}

/** The selection after a click on the row of `id`, as in a file manager:
 * - plain click: only that run is selected (clicking the only selected run unselects it);
 * - Ctrl-click: that run is selected or unselected, the rest of the selection stays;
 * - Shift-click: the runs from `anchor` (the last row clicked) to `id` in `orderedIds` replace
 *   the selection; with Ctrl they are added to it (see `toggleRange`). */
export function clickSelection(
  sel: string[],
  orderedIds: string[],
  anchor: string | null,
  id: string,
  { ctrl, shift }: ClickKeys,
): string[] {
  if (shift && anchor !== null) {
    if (ctrl) return toggleRange(sel, orderedIds, anchor, id);
    const from = orderedIds.indexOf(anchor);
    const to = orderedIds.indexOf(id);
    if (from === -1 || to === -1) return [id];
    return orderedIds.slice(Math.min(from, to), Math.max(from, to) + 1);
  }
  if (ctrl) return toggle(sel, id);
  return sel.length === 1 && sel[0] === id ? [] : [id];
}

/** Class of the table cell that holds a row's checkbox; a click anywhere in it toggles the row. */
export const SELECT_CELL = "select-cell";
/** Class of the table cell that holds a row's favorite star. */
export const FAVORITE_CELL = "favorite-cell";

/** True when a click on a table row should select the row (see `clickSelection`): it did not land
 * on a control of its own (link, button, checkbox, ...) or in the checkbox or favorite cell, and
 * it did not end a text selection made by dragging. A Ctrl- or Shift-click (`modified`) counts
 * while text is selected: dragging with a key held is rare, so the selected text is left over. */
export function isRowClick(
  target: { closest: (selector: string) => unknown },
  selectedText: string,
  modified: boolean,
): boolean {
  const controls = ["a", "button", "input", "label", "select", "textarea", `.${SELECT_CELL}`, `.${FAVORITE_CELL}`];
  return (modified || selectedText === "") && target.closest(controls.join(", ")) === null;
}
