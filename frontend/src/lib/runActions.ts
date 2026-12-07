/** Decisions of the actions on runs (toolbar, right-click menu, run page) that need no React. */

import { plural } from "./format";

/** The runs a right-click on `runId` acts on: the selected runs when it is one of them, else only
 * that run (which then becomes the selection). */
export function selectionForContextMenu(selected: string[], runId: string): string[] {
  return selected.includes(runId) ? selected : [runId];
}

/** Why these runs cannot be deleted, or null when they can. Only runs still training on this
 * computer (local sources) are blocked: their folder is the only copy and is still being written. */
export function deleteBlockedReason(runs: { deletable: boolean }[]): string | null {
  if (runs.length === 0) return null;
  const blocked = runs.filter((r) => !r.deletable).length;
  if (blocked === 0) return null;
  const which = blocked === runs.length ? (blocked === 1 ? "This run is" : "These runs are") : `${plural(blocked, "run")} of these are`;
  return `${which} still training on this computer. Stop the training before deleting.`;
}

/** Names listed in a question; more are counted. */
const NAMES_LISTED = 5;

/** The source of a run: the first part of its ID. */
export const sourceOfRun = (runId: string): string => runId.split("/")[0];

/** The distinct source `names`, joined in plain words: "a", "a and b", "a, b and c". */
export function sourcesText(names: string[]): string {
  const distinct = [...new Set(names)];
  return distinct.length === 1 ? distinct[0] : `${distinct.slice(0, -1).join(", ")} and ${distinct[distinct.length - 1]}`;
}

/** " Nothing is deleted on grid." for the ssh sources of the runs; "" for none. */
const untouchedSources = (sshSources: string[]) =>
  sshSources.length === 0 ? "" : ` Nothing is deleted on ${sourcesText(sshSources)}.`;

/** The extra warning asked after `deleteConfirmText` when local runs are among the `total` runs
 * deleted: their folder is the only copy. Null when `localNames` is empty. */
export function localDeleteWarning(localNames: string[], total: number, keepDays: number | undefined): string | null {
  const n = localNames.length;
  if (n === 0) return null;
  const listed = localNames.slice(0, NAMES_LISTED).map((name) => `"${name}"`).join(", ");
  const names = n > NAMES_LISTED ? `${listed} and ${n - NAMES_LISTED} more` : listed;
  const one = n === 1;
  const who = n === total ? (one ? `The run ${names} was` : `These ${n} runs were`) : `${plural(n, "run")} of these (${names}) were`;
  const it = one ? "it" : "them";
  const after = keepDays === undefined ? "After a while" : keepDays === 0 ? "At the next sync" : `After ${plural(keepDays, "day")}`;
  return (
    `⚠ ${who} trained on this computer. ${one ? "Its folder" : "Their folders"} in the training ` +
    `logs ${one ? "is" : "are"} the only copy.\n\n` +
    `Deleting moves ${it} to ".tracker-trash" in the logs folder, where the lab no longer finds ${it}. ` +
    `${after} ${one ? "it is" : "they are"} removed for good and cannot be brought back; until then "Restore" under ` +
    `"Deleted runs" moves ${it} back.\n\nDelete anyway?`
  );
}

/** The question asked before deleting. `keepDays` is undefined while the server has not said;
 * `sshSources` are the sources of the runs that were copied from an ssh source (nothing is deleted
 * there). */
export function deleteConfirmText(names: string[], keepDays: number | undefined, sshSources: string[]): string {
  const what = names.length === 1 ? `the run "${names[0]}"` : plural(names.length, "run");
  const they = names.length === 1 ? "It leaves" : "They leave";
  const kept = keepDays === undefined ? "for a while" : keepDays === 0 ? "until the next sync" : `for ${plural(keepDays, "day")}`;
  return (
    `Delete ${what}?\n\n${they} the dashboard and the daily sync. The files on this computer are kept ${kept} ` +
    `(restore under "Deleted runs"), then removed.${untouchedSources(sshSources)}`
  );
}

/** The question asked before removing a deleted run's files at once. `local`: the run was
 * trained on this computer, its folder in the trash is the only copy; else it was copied from its
 * ssh source. */
export function purgeConfirmText(runId: string, local = false): string {
  const from = sourceOfRun(runId);
  const after = local
    ? `This cannot be undone: the run was trained on this computer and this is its only copy. It cannot be restored afterwards.`
    : `This cannot be undone here. The run stays deleted; "Restore" would copy it again from ${from} at the next sync, if it still exists there.`;
  return `Remove the files of ${runId} from this computer now?\n\n${after}`;
}

/** The question asked before removing the files of the selected deleted runs at once; `local` of
 * them were trained on this computer, the others copied from `sshSources`. */
export function purgeSelectedConfirmText(count: number, local: number, sshSources: string[]): string {
  const onlyCopy =
    local === 0
      ? ""
      : ` ${local === count ? (count === 1 ? "It was" : "They were") : `${plural(local, "run")} of them ${local === 1 ? "was" : "were"}`} trained on this ` +
        `computer: ${local === 1 ? "its files are the only copy" : "their files are the only copy"} and cannot be restored afterwards.`;
  return (
    `Remove the files of ${plural(count, "deleted run")} from this computer now? This cannot be undone.${onlyCopy}` +
    untouchedSources(sshSources)
  );
}
