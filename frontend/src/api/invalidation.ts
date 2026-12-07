/** Which queries are refetched after a change. Nothing is updated optimistically: after a mutation
 * (or a render step, see `useRenderStatus`), every query that may show what changed is
 * invalidated, so the page shows what the server holds. */

import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { queryKeys } from "./queries";

/** The first element of a query key: invalidating it invalidates the key with any arguments. */
const family = (key: QueryKey): QueryKey => [key[0]];

const RUNS = family(queryKeys.runs([]));
const RUN = family(queryKeys.run(""));
const RUN_DIFF = family(queryKeys.runDiff(""));
const COMPARE_DIFF = family(queryKeys.compareDiff([]));
const VARYING_KEYS = family(queryKeys.varyingKeys());
const RUN_CONFIG = family(queryKeys.runConfig(""));
const { keys: KEYS } = queryKeys;
const { tags: TAGS, groups: GROUPS, sweeps: SWEEPS, settings: SETTINGS, deletedRuns: DELETED_RUNS } = queryKeys;
const { experimentBaselines: EXPERIMENT_BASELINES, syncStatus: SYNC_STATUS, playStatus: PLAY_STATUS } = queryKeys;
const PLAY_CHECK = family(queryKeys.playCheck(""));
const { describeStatus: DESCRIBE_STATUS } = queryKeys;
const EXPERIMENT_DESCRIPTION = family(queryKeys.experimentDescription(""));
const { experimentNotes: EXPERIMENT_NOTES } = queryKeys;
const { chats: CHATS } = queryKeys;
const CHAT = family(queryKeys.chat(""));

/** What lists or shows annotations: tags, favorites, hidden, notes, groups and sweeps. */
const ANNOTATIONS = [RUNS, RUN, TAGS, GROUPS, SWEEPS];
/** What shows a run's baseline or its differences from it. */
const BASELINES = [RUNS, RUN, RUN_DIFF, EXPERIMENT_BASELINES];
/** A run that leaves or comes back can be listed anywhere, can be a baseline, and can change which
 * config keys vary. A restore starts an index build, so the sync status is refetched too (it then
 * polls until the build ends). */
/** What compares configs or shows them as compared: renamed keys and key defaults change it. The
 * run's own config (Config tab) is refetched too: the pinned keys show it as compared. */
const COMPARED_CONFIGS = [SETTINGS, RUNS, RUN_DIFF, COMPARE_DIFF, VARYING_KEYS, KEYS, RUN_CONFIG];
const RUN_SET = [...ANNOTATIONS, DELETED_RUNS, RUN_DIFF, COMPARE_DIFF, EXPERIMENT_BASELINES, VARYING_KEYS, SYNC_STATUS];

/** Change name → the query-key families refetched after it. The names are the mutations in
 * `mutations.ts`, plus `renderProgress` (a render finished another run) and `playback` (a
 * playback started or ended), see `polling.ts`. */
export const INVALIDATIONS = {
  startSync: [SYNC_STATUS],
  setTableColumns: [SETTINGS],
  setPinnedCurves: [SETTINGS],
  setPinnedConfigKeys: [SETTINGS],
  setProjectGroups: [SETTINGS],
  setDiffIgnoreKeys: [SETTINGS, RUN_DIFF, COMPARE_DIFF, VARYING_KEYS],
  setKeyRenames: COMPARED_CONFIGS,
  setKeyDefaults: COMPARED_CONFIGS,
  deleteRuns: RUN_SET,
  restoreRuns: RUN_SET,
  purgeRuns: [DELETED_RUNS],
  restartServer: [],
  setFavorite: ANNOTATIONS,
  setHidden: ANNOTATIONS,
  setViewed: [RUNS, RUN],
  setNote: ANNOTATIONS,
  // The note itself is stored from the answer (see `useSetExperimentNote`).
  setExperimentNote: [EXPERIMENT_NOTES],
  assignTag: ANNOTATIONS,
  unassignTag: ANNOTATIONS,
  renameTag: ANNOTATIONS,
  deleteTag: ANNOTATIONS,
  createGroup: ANNOTATIONS,
  updateGroup: ANNOTATIONS,
  deleteGroup: ANNOTATIONS,
  moveGroup: ANNOTATIONS,
  moveItems: ANNOTATIONS,
  fileSweep: ANNOTATIONS,
  setSweepDescription: ANNOTATIONS,
  setSweepTakeaway: ANNOTATIONS,
  renameSweep: ANNOTATIONS,
  setRunSweep: ANNOTATIONS,
  setBaseline: BASELINES,
  setExperimentBaseline: BASELINES,
  startPlayback: [PLAY_STATUS, PLAY_CHECK],
  stopPlayback: [PLAY_STATUS, PLAY_CHECK],
  renderProgress: [RUNS, RUN],
  playback: [PLAY_CHECK],
  regenerateDescriptions: [DESCRIBE_STATUS],
  createChat: [CHATS],
  closeChat: [CHATS, CHAT],
  chatChanged: [CHATS, CHAT],
  describeDone: [RUNS, RUN, EXPERIMENT_DESCRIPTION],
} satisfies Record<string, readonly QueryKey[]>;

export type ChangeName = keyof typeof INVALIDATIONS;

export function invalidatedBy(name: ChangeName): readonly QueryKey[] {
  return INVALIDATIONS[name];
}

/** Invalidates (and so refetches, where shown) the queries `name` changes; resolves when the
 * refetches are done. */
export function invalidate(queryClient: QueryClient, name: ChangeName): Promise<unknown> {
  return Promise.all(invalidatedBy(name).map((queryKey) => queryClient.invalidateQueries({ queryKey })));
}
