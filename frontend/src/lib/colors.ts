/** Colors for runs in curves and the compare view. Each has at least 3:1 contrast on the light
 * and the dark page background (see colors.test.ts). */
export const RUN_COLORS: string[] = [
  "#2f7fd8", // blue
  "#e8710a", // orange
  "#1e9e5a", // green
  "#e0443e", // red
  "#8e5ad8", // purple
  "#0e9aa7", // teal
  "#cc4fb0", // pink
  "#7a9a12", // olive
  "#a0761a", // brown
  "#808080", // gray
];

/** The color of the run at `index`; the colors repeat after 10 runs (see `styleFor`). */
export function colorFor(index: number): string {
  return RUN_COLORS[index % RUN_COLORS.length];
}

/** How the run at `index` is drawn: its color; from the 11th run on, the colors repeat with a
 * dashed line and a hollow dot, from the 21st with a second dash pattern. */
export interface RunStyle {
  color: string;
  dash?: number[]; // uPlot's series `dash`: dash and gap lengths in px
  hollow: boolean; // the dot in legends and column headers is a ring, not filled
}

const DASHES = [[6, 3], [1.5, 3]];

export function styleFor(index: number): RunStyle {
  const color = colorFor(index);
  const round = Math.floor(index / RUN_COLORS.length);
  if (round === 0) return { color, hollow: false };
  return { color, dash: DASHES[Math.min(round, DASHES.length) - 1], hollow: true };
}

/** The inline style of a run's dot (`.color-dot`): filled, or a ring for a hollow style. */
export function dotStyle(style: RunStyle): { background?: string; border?: string } {
  return style.hollow ? { border: `2px solid ${style.color}` } : { background: style.color };
}

/** A `#rrggbb` color made faint, for the raw line behind a smoothed curve. */
export function fadedColor(color: string): string {
  return `${color}40`;
}
