/** The tooltip of a curve chart: which runs it lists, and where it goes. */

export interface TooltipEntry {
  label: string;
  color: string;
  dashed: boolean; // the run's line is dashed; its dot is a ring
  value: number | null | undefined; // at the cursor; null or undefined when the run has none there
}

/** One line per run with a value at the cursor, highest value first. */
export function tooltipLines(entries: TooltipEntry[]): (TooltipEntry & { value: number })[] {
  return entries
    .filter((e): e is TooltipEntry & { value: number } => typeof e.value === "number")
    .sort((a, b) => b.value - a.value);
}

/** The height of a tooltip line in px: the `line-height` of `.chart-tooltip` in CurvePanel.css. */
const LINE_PX = 14;
/** The tooltip's padding and border, top and bottom together, in px (CurvePanel.css). */
const FRAME_PX = 10;

/** How many lines fit below the x value in a tooltip as high as the chart (at least one). */
export function tooltipLineLimit(chartHeight: number): number {
  return Math.max(1, Math.floor((chartHeight - FRAME_PX) / LINE_PX) - 1);
}

/** At most `limit` lines: all of them when they fit; else the first `limit - 1` and the number of
 * the others (`more`), which the tooltip shows as a last line "+N more". */
export function capTooltipLines<T>(lines: T[], limit: number): { lines: T[]; more: number } {
  if (lines.length <= limit) return { lines, more: 0 };
  const shown = Math.max(0, limit - 1);
  return { lines: lines.slice(0, shown), more: lines.length - shown };
}

export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

const GAP = 12; // px between the cursor and the tooltip

/** The tooltip's top left corner: below and to the right of the cursor; to its left where it would
 * pass the right edge of `bounds`, and moved up where it would pass the bottom. It never passes
 * the left or top edge; a tooltip taller than `bounds` runs past the bottom. */
export function tooltipPosition(
  cursor: { left: number; top: number },
  size: { width: number; height: number },
  bounds: Box,
): { left: number; top: number } {
  let left = cursor.left + GAP;
  if (left + size.width > bounds.right) left = cursor.left - GAP - size.width;
  let top = cursor.top + GAP;
  if (top + size.height > bounds.bottom) top = bounds.bottom - size.height;
  return { left: Math.max(bounds.left, left), top: Math.max(bounds.top, top) };
}
