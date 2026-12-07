/** The compare page's summary table: one value per run and shown curve, read from the runs API's
 * scalar columns. Which value (`stat=` in the URL, one of `SCALAR_STATS`; the default, mean, is
 * left out) and how the rows sort. */

import { SCALAR_STATS, scalarColumn, type ScalarStat } from "./scalarStats";

const DEFAULT_STAT: ScalarStat = "mean";

/** The runs API's columns for `tags`, in order: `scalar_mean:Train/mean_reward`, ... */
export function summaryColumns(tags: readonly string[], stat: ScalarStat): string[] {
  return tags.map((tag) => scalarColumn(stat, tag));
}

/** The value kind in the URL; mean when there is none or it is not one of `SCALAR_STATS`. */
export function parseStat(params: URLSearchParams): ScalarStat {
  const stat = params.get("stat");
  return SCALAR_STATS.find((s) => s.kind === stat)?.kind ?? DEFAULT_STAT;
}

/** The URL with the value kind `stat`; without `stat=` for the default. */
export function withStat(params: URLSearchParams, stat: ScalarStat): URLSearchParams {
  const next = new URLSearchParams(params);
  if (stat === DEFAULT_STAT) next.delete("stat");
  else next.set("stat", stat);
  return next;
}

/** `rows` sorted by their value in `column`, highest first when `desc`. Rows without a number
 * there come last in both directions; equal values keep their order. */
export function sortRows<T extends { columns: Record<string, unknown> }>(rows: readonly T[], column: string, desc: boolean): T[] {
  const value = (row: T) => {
    const v = row.columns[column];
    return typeof v === "number" ? v : null;
  };
  return [...rows].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    if (x === null || y === null) return (x === null ? 1 : 0) - (y === null ? 1 : 0);
    return desc ? y - x : x - y;
  });
}
