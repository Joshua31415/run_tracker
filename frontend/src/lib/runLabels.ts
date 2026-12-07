/** Names that tell runs apart. Runs of different sources or started at different times can have
 * the same name (`grid/…/gait-base-k1` and `local/…/gait-base-k1`); wherever runs are named
 * (tables, headers, legends, menus), use these labels. */

import { formatStarted } from "./format";

export interface Labelled {
  run_id: string; // "<source>/<experiment>/<dir_name>"
  display_name: string;
  source: string;
  started: string | null;
}

const folderName = (runId: string) => runId.slice(runId.lastIndexOf("/") + 1);

/** Run ID → label. A unique name stays as it is. Runs sharing a name get, in brackets, their
 * source (when the sources differ) and, where the name and source are shared too, their start
 * time, or their folder name when that is shared as well: `gait-base-k1 (grid)`,
 * `gait-k8 (Nov 18 05:44)`, `k8 (grid, Nov 18 05:44)`. Runs alike in all of these (same folder
 * name in two experiments) are labelled with their run ID. `now` decides whether start times
 * show their year (see `formatStarted`). */
export function runLabels(runs: readonly Labelled[], now: Date = new Date()): Map<string, string> {
  const byName = new Map<string, Labelled[]>();
  for (const r of runs) {
    const same = byName.get(r.display_name);
    if (same) same.push(r);
    else byName.set(r.display_name, [r]);
  }
  const labels = new Map<string, string>();
  for (const [name, same] of byName) {
    if (same.length === 1) {
      labels.set(same[0].run_id, name);
      continue;
    }
    const sourcesDiffer = new Set(same.map((r) => r.source)).size > 1;
    const time = (r: Labelled) => formatStarted(r.started, now);
    const named = same.map((r) => {
      const parts = sourcesDiffer ? [r.source] : [];
      const sameSource = same.filter((o) => o.source === r.source);
      if (sameSource.length > 1) {
        const sameTime = sameSource.filter((o) => time(o) === time(r));
        parts.push(sameTime.length > 1 ? folderName(r.run_id) : time(r));
      }
      return { run: r, label: `${name} (${parts.join(", ")})` };
    });
    for (const { run, label } of named) {
      const unique = named.filter((n) => n.label === label).length === 1;
      labels.set(run.run_id, unique ? label : run.run_id);
    }
  }
  return labels;
}
