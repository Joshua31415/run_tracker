/** Baselines: the runs the baseline picker offers, the experiment baseline of a run, and the keys
 * that differ from the baseline (or from the experiment's most common values). */

import type { ExperimentBaseline, RunDiff, RunRecord } from "../api/types";

export type BaselineCandidate = Pick<RunRecord, "run_id" | "source" | "experiment" | "display_name" | "started">;

const newestFirst = (a: BaselineCandidate, b: BaselineCandidate) =>
  a.started === b.started ? 0 : a.started === null ? 1 : b.started === null ? -1 : a.started < b.started ? 1 : -1;

/** The runs `run` can use as its baseline: those of its own experiment (same source and
 * experiment folder), then all others, each newest first. The run itself is left out (it cannot
 * be its own baseline). `query` keeps the runs whose name or ID contains it, ignoring case. */
export function baselineChoices<R extends BaselineCandidate>(
  runs: R[],
  run: BaselineCandidate,
  query: string,
): { sameExperiment: R[]; others: R[] } {
  const q = query.trim().toLowerCase();
  const shown = runs
    .filter((r) => r.run_id !== run.run_id)
    .filter((r) => q === "" || r.display_name.toLowerCase().includes(q) || r.run_id.toLowerCase().includes(q))
    .sort(newestFirst);
  const same = (r: R) => r.source === run.source && r.experiment === run.experiment;
  return { sameExperiment: shown.filter(same), others: shown.filter((r) => !same(r)) };
}

/** The experiment baseline of the run's experiment, or null. */
export function experimentBaselineOf(
  baselines: ExperimentBaseline[],
  run: Pick<RunRecord, "source" | "experiment">,
): string | null {
  return baselines.find((b) => b.source === run.source && b.experiment === run.experiment)?.run_id ?? null;
}

/** The keys where a run differs from its reference (its baseline run, or the most common values
 * of its experiment, see `RunDiff`), or why they are not known (yet). */
export type DiffKeys =
  | { status: "loading" }
  | { status: "error" }
  | { status: "no-reference" }
  | { status: "ready"; reference: "run" | "common"; keys: string[] };

/** From the run's diff query; a failed refetch keeps the diff loaded before. */
export function diffKeys(diff: { data?: RunDiff; isError: boolean }): DiffKeys {
  if (!diff.data) return diff.isError ? { status: "error" } : { status: "loading" };
  const { reference, rows } = diff.data;
  if (reference === null) return { status: "no-reference" };
  return { status: "ready", reference, keys: rows.map((r) => r.key) };
}

/** The name of the "only differences" toggle. */
export function onlyDiffLabel(keys: DiffKeys): string {
  return keys.status === "ready" && keys.reference === "common"
    ? "Only differences from the most common values"
    : "Only differences from baseline";
}

/** Why the "only differences" toggle cannot be turned on; undefined when it can. */
export function onlyDiffHint(keys: DiffKeys): string | undefined {
  switch (keys.status) {
    case "loading":
      return "Loading the differences…";
    case "error":
      return "The differences could not be loaded";
    case "no-reference":
      return "This run has no baseline to compare with";
    case "ready":
      return undefined;
  }
}
