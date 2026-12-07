/** A run's visualizations (videos and images) come in checkpoint groups (`visualization_groups` of
 * `GET /api/run`): one per rendered checkpoint, newest first, and "Other visualizations", the files
 * put directly in the run's folder. The
 * run page shows one group at a time; its `iter` URL value is the group's iteration, "other" for
 * the own files, left out for the default group. (Playing videos together is `useVideoGroup`.) */

import type { CheckpointGroup } from "../api/types";
import { capitalized } from "./format";

const OWN_FILES = "other"; // the `iter` URL value of "Other visualizations"

/** "Iteration 9999 (latest)", "Other visualizations"; `step` is what one step of the run is called. */
export function groupLabel(group: CheckpointGroup, step: string): string {
  if (group.iteration === null) return "Other visualizations";
  return `${capitalized(step)} ${group.iteration}` + (group.latest ? " (latest)" : "");
}

/** The group shown when none is chosen: the latest, else the first. */
export function defaultGroup(groups: readonly CheckpointGroup[]): CheckpointGroup | undefined {
  return groups.find((g) => g.latest) ?? groups[0];
}

/** The group of `iteration` (null: the own files); the default group when the run has no such
 * group or `iteration` is undefined. */
export function groupForIteration(
  groups: readonly CheckpointGroup[],
  iteration: number | null | undefined,
): CheckpointGroup | undefined {
  return (iteration !== undefined ? groups.find((g) => g.iteration === iteration) : undefined) ?? defaultGroup(groups);
}

/** The iterations at least two runs have (one list of groups per run), newest first. */
export function sharedIterations(groupsByRun: readonly (readonly CheckpointGroup[])[]): number[] {
  const runsWith = new Map<number, number>();
  for (const groups of groupsByRun) {
    const iterations = new Set(groups.flatMap((g) => (g.iteration === null ? [] : [g.iteration])));
    for (const it of iterations) runsWith.set(it, (runsWith.get(it) ?? 0) + 1);
  }
  return [...runsWith].filter(([, count]) => count >= 2).map(([it]) => it).sort((a, b) => b - a);
}

/** An `iter` URL value: an iteration, null for the own files, undefined when not given or not
 * readable. */
export function parseIterationParam(value: string | null): number | null | undefined {
  if (value === OWN_FILES) return null;
  return value !== null && /^\d+$/.test(value) ? Number(value) : undefined;
}

/** The run page's URL with `group` as the shown group of `groups`. */
export function setRunIteration(
  params: URLSearchParams,
  groups: readonly CheckpointGroup[],
  group: CheckpointGroup,
): URLSearchParams {
  const next = new URLSearchParams(params);
  if (group.iteration === defaultGroup(groups)?.iteration) next.delete("iter");
  else next.set("iter", group.iteration === null ? OWN_FILES : String(group.iteration));
  return next;
}
