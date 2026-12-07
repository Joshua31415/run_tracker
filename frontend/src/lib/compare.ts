/** The compare view: its URL (`ids` are the runs, in order; `tags` the curves added to the pinned
 * ones; `removed` the pinned curves taken out of this view; `visualization` the video or image shown for all
 * runs; `iter` the iteration whose visualizations all runs show), which config values differ, and
 * which visualization each run shows. */

import { ApiError } from "../api/client";
import { MISSING, type CheckpointGroup, type RunRecord } from "../api/types";
import { queryFailure } from "./queryFailure";
import { splitTimeTags } from "./smoothing";
import { defaultGroup, parseIterationParam } from "./checkpointGroups";

/** The lookups of the URL's runs, one per ID in order (see `useRunDetails`). */
export interface RunLookups<R> {
  runs: (R | undefined)[];
  errors: (Error | null)[];
}

/** The runs that were found, in URL order; the IDs that are not in the index (404, also when a
 * refetch found the run gone); and of the other errors (the server could not be reached) the first
 * of a run without data (`failure`: the page cannot be shown) and the first of a run whose refetch
 * failed (`refreshError`: the run stays shown, see `lib/queryFailure.ts`). */
export function resolveCompareRuns<R>(ids: string[], lookups: RunLookups<R>): {
  runs: R[];
  missing: string[];
  failure: Error | null;
  refreshError: Error | null;
} {
  const notFound = (e: Error | null) => e instanceof ApiError && e.status === 404;
  const failures = lookups.errors.map((error, i) =>
    queryFailure({ error: notFound(error) ? null : error, data: lookups.runs[i] }),
  );
  return {
    runs: lookups.runs.flatMap((r, i) => (r === undefined || notFound(lookups.errors[i]) ? [] : [r])),
    missing: ids.filter((_, i) => notFound(lookups.errors[i])),
    failure: failures.find((f) => f.page !== null)?.page ?? null,
    refreshError: failures.find((f) => f.refresh !== null)?.refresh ?? null,
  };
}

/** The URL without the run `id`; the other runs keep their order. */
export function removeCompareId(params: URLSearchParams, id: string): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete("ids", id);
  return next;
}

/** The curves added in the URL, in order, without empty or repeated ones. */
export function compareTags(params: URLSearchParams): string[] {
  return [...new Set(params.getAll("tags").filter((t) => t !== ""))];
}

/** The pinned curves taken out of this view, without empty or repeated ones. */
export function removedPinnedTags(params: URLSearchParams): string[] {
  return [...new Set(params.getAll("removed").filter((t) => t !== ""))];
}

/** The URL with the curve `tag` added at the end (once); a pinned curve that was taken out is
 * back in. */
export function addCompareTag(params: URLSearchParams, tag: string): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete("removed", tag);
  if (!compareTags(params).includes(tag)) next.append("tags", tag);
  return next;
}

/** The URL without the curve `tag`; a `pinned` one is listed as taken out of this view (it stays
 * pinned). */
export function removeCompareTag(params: URLSearchParams, tag: string, pinned = false): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete("tags", tag);
  if (pinned && !removedPinnedTags(params).includes(tag)) next.append("removed", tag);
  return next;
}

/** The scalar tags of any of the runs that are not shown yet, sorted; `<tag>/time` series are
 * not curves and are left out. */
export function addableTags(runs: Pick<RunRecord, "scalar_tags">[], shown: string[]): string[] {
  const all = new Set(runs.flatMap((r) => splitTimeTags(r.scalar_tags)));
  for (const tag of shown) all.delete(tag);
  return [...all].sort();
}

/** For a row of the compare diff: per run in `ids`, whether its value is not the first run's.
 * Values are compared by content; a run the row does not list has no value (`MISSING`). */
export function differsFromFirst(values: Record<string, unknown>, ids: string[]): boolean[] {
  const shown = ids.map((id) => JSON.stringify(id in values ? values[id] : MISSING));
  return shown.map((v) => v !== shown[0]);
}

/** The URL with `name` as the visualization for all runs, or without one (null). */
export function setCompareVisualization(params: URLSearchParams, name: string | null): URLSearchParams {
  const next = new URLSearchParams(params);
  if (name === null) next.delete("visualization");
  else next.set("visualization", name);
  return next;
}

/** The visualization names that at least two runs have (one list of names per run), sorted. */
export function sharedVisualizationNames(namesByRun: readonly (readonly string[])[]): string[] {
  const runsWith = new Map<string, number>();
  for (const names of namesByRun) {
    for (const name of new Set(names)) runsWith.set(name, (runsWith.get(name) ?? 0) + 1);
  }
  return [...runsWith].filter(([, count]) => count >= 2).map(([name]) => name).sort();
}

/** The visualization shown for a run that has those of `names`: the one for all runs (`forAll`)
 * when the run has it, else the run's own choice (`own`) when it has that, else its first. */
export function visualizationForRun(forAll: string | null, own: string | undefined, names: readonly string[]): string | undefined {
  if (forAll !== null && names.includes(forAll)) return forAll;
  if (own !== undefined && names.includes(own)) return own;
  return names[0];
}

/** The iteration whose visualizations all runs show; null: each run its latest. */
export function compareIteration(params: URLSearchParams): number | null {
  const iteration = parseIterationParam(params.get("iter"));
  return typeof iteration === "number" ? iteration : null;
}

/** The URL with `iteration` as the iteration for all runs, or without one (null: latest of each). */
export function setCompareIteration(params: URLSearchParams, iteration: number | null): URLSearchParams {
  const next = new URLSearchParams(params);
  if (iteration === null) next.delete("iter");
  else next.set("iter", String(iteration));
  return next;
}

/** The checkpoint group a run shows: its group of `iteration` (none when it has none), or with
 * null its default group (the latest, else its first, which can be its own files). */
export function groupShownOnCompare(groups: readonly CheckpointGroup[], iteration: number | null): CheckpointGroup | undefined {
  return iteration === null ? defaultGroup(groups) : groups.find((g) => g.iteration === iteration);
}
