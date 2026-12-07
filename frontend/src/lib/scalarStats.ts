/** The statistics a scalar column of the runs API can show. A column is `<prefix><tag>`, e.g.
 * `scalar_max:Train/mean_reward` (see `Run` in `api/types.ts`). `short` goes before the tag in a
 * column's label (see `columnLabel`), `label` names the statistic in a choice (the column picker,
 * the compare page's summary). */

export type ScalarStat = "last" | "max" | "min" | "mean";

export const SCALAR_STATS: readonly { kind: ScalarStat; prefix: string; short: string; label: string }[] = [
  { kind: "last", prefix: "scalar:", short: "", label: "Latest" },
  { kind: "max", prefix: "scalar_max:", short: "max", label: "Max" },
  { kind: "min", prefix: "scalar_min:", short: "min", label: "Min" },
  { kind: "mean", prefix: "scalar_mean:", short: "mean100", label: "Mean of last 100" },
];

/** The runs API's column of `stat` of `tag`. */
export function scalarColumn(stat: ScalarStat, tag: string): string {
  return SCALAR_STATS.find((s) => s.kind === stat)!.prefix + tag;
}
