/** The mutations over `client.ts`. Each names itself (the first argument of the helper that builds
 * it); `invalidation.ts` maps the name to the queries refetched after it. Unless said otherwise, a
 * mutation stays pending until that refetch is done, so a control disabled while pending shows
 * the new state when it is enabled again. */

import { useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";
import * as api from "./client";
import { invalidate, type ChangeName } from "./invalidation";
import { markSyncStarted } from "./polling";
import { queryKeys } from "./queries";
import type { Annotations, ApprovalDecision, DeletedRun, ExperimentNote, PlayStatus, RunDetail, Settings } from "./types";

/** A mutation whose queries are refetched when it settled (succeeded or failed). */
function useRefetchingMutation<V, R>(
  name: ChangeName,
  mutationFn: (variables: V) => Promise<R>,
  options: { scope?: string; onSuccess?: (queryClient: QueryClient, result: R, variables: V) => void } = {},
) {
  const queryClient = useQueryClient();
  const { scope, onSuccess } = options;
  return useMutation({
    mutationFn,
    onSuccess: (result, variables) => onSuccess?.(queryClient, result, variables),
    onSettled: () => invalidate(queryClient, name),
    scope: scope === undefined ? undefined : { id: scope },
  });
}

// --- cluster ---

/** The Cluster page's Refresh: asks the host for fresh data and shows it; also gets the share again
 * (the server answers from its cache unless reading it failed). */
export function useRefreshCluster() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => api.getCluster(true),
    onSuccess: (answers) => {
      queryClient.setQueryData(queryKeys.cluster, answers);
      void queryClient.invalidateQueries({ queryKey: queryKeys.clusterShare });
    },
  });
}

// --- sync, server ---

/** "Sync now". A 409 (a job is already running) is not an error: either way the status is
 * refetched (see `markSyncStarted`), which starts the fast polling. */
export function useStartSync() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: api.startSync,
    onSuccess: () => markSyncStarted(queryClient),
  });
}

export function useRestartServer() {
  return useRefetchingMutation("restartServer", api.restartServer);
}

// --- playing a run's checkpoint in the lab ("Run policy") ---

/** The status the server answers is shown at once; the status and the play checks are then
 * refetched. */
const showPlayStatus = (queryClient: QueryClient, status: PlayStatus) =>
  queryClient.setQueryData(queryKeys.playStatus, status);

/** `checkpoint` null: the run's newest. A 409 (another policy plays, the run cannot play) is the
 * error, with the server's reason. */
export function useStartPlayback() {
  return useRefetchingMutation(
    "startPlayback",
    (v: { runId: string; checkpoint: string | null }) => api.startPlayback(v.runId, v.checkpoint),
    { onSuccess: showPlayStatus },
  );
}

export function useStopPlayback() {
  return useRefetchingMutation("stopPlayback", () => api.stopPlayback(), { onSuccess: showPlayStatus });
}

// --- run descriptions written by Claude ---

/** Writes the experiment's run descriptions and summary again. The status is refetched, so it
 * shows them being written and polls until they are done (see `useDescribeStatus`). A 409 (they
 * are being written) is the error, with the server's reason. */
export function useRegenerateDescriptions() {
  return useRefetchingMutation("regenerateDescriptions", (experiment: string) => api.regenerateDescriptions(experiment));
}

// --- folders ---

/** "Open folder": changes nothing the dashboard shows, so nothing is refetched. A 404 (no such
 * folder) or 409 (no display) is the error, with the server's reason. */
export function useOpenFolder() {
  return useMutation({
    mutationFn: (v: { runId: string; what: "run" | "visualizations"; iteration?: number | null; file?: string }) =>
      api.openFolder(v.runId, v.what, v.iteration ?? null, v.file),
  });
}

// --- UI settings ---

/** A change to a settings list: gets the current list, returns the new one. */
export type SettingUpdate<T = string[]> = (current: T) => T;

/** Saves one UI setting. The update is applied to the list fetched from the server just before,
 * so a change made in another tab is kept, not overwritten from this tab's cached settings. Two
 * updates from this tab could still each be applied to the same list, so callers disable their
 * controls while `isPending`. */
function useSetSetting<K extends keyof Settings>(name: ChangeName, key: K) {
  return useRefetchingMutation(
    name,
    async (update: SettingUpdate<Settings[K]>) => {
      const current = await api.getSettings();
      return api.putSetting(key, update(current[key]));
    },
    { onSuccess: (queryClient, settings) => queryClient.setQueryData(queryKeys.settings, settings) },
  );
}

/** Saves the table columns; the runs query for the new columns then loads. */
export function useSetTableColumns() {
  return useSetSetting("setTableColumns", "table_columns");
}

/** Saves the pinned curves (scalar tags shown on every run's Overview). */
export function useSetPinnedCurves() {
  return useSetSetting("setPinnedCurves", "pinned_curves");
}

/** Saves the pinned config keys (shown on every run's Overview). */
export function useSetPinnedConfigKeys() {
  return useSetSetting("setPinnedConfigKeys", "pinned_config_keys");
}

/** Saves the config keys left out of every diff; the diffs are then refetched. */
export function useSetDiffIgnoreKeys() {
  return useSetSetting("setDiffIgnoreKeys", "diff_ignore_keys");
}

/** Saves the renamed config keys; everything that compares configs is then refetched. */
export function useSetKeyRenames() {
  return useSetSetting("setKeyRenames", "config_key_renames");
}

/** Saves the project groups of the sidebar (see `lib/projectTree.ts` for the changes). */
export function useSetProjectGroups() {
  return useSetSetting("setProjectGroups", "project_groups");
}

/** Saves the defaults of added config keys; everything that compares configs is then refetched. */
export function useSetKeyDefaults() {
  return useSetSetting("setKeyDefaults", "config_key_defaults");
}

// --- deleting runs ---

/** A mutation that deletes, restores or purges runs: its answer is the new list of deleted runs.
 * `onDone` is called with the IDs as soon as the server confirmed, before the refetch. */
function useTrashMutation(
  name: ChangeName,
  mutationFn: (ids: string[]) => Promise<DeletedRun[]>,
  onDone?: (queryClient: QueryClient, ids: string[]) => void,
) {
  return useRefetchingMutation(name, mutationFn, {
    onSuccess: (queryClient, deleted, ids) => {
      queryClient.setQueryData(queryKeys.deletedRuns, deleted);
      onDone?.(queryClient, ids);
    },
  });
}

/** `onDeleted` is called before the refetch (the run page leaves then). The deleted runs' details
 * are dropped from the cache instead of refetched: they are gone from the index, and a page still
 * showing one until it has left would get a 404. */
export const useDeleteRuns = (onDeleted?: (ids: string[]) => void) =>
  useTrashMutation("deleteRuns", api.deleteRuns, (queryClient, ids) => {
    onDeleted?.(ids);
    for (const id of ids) queryClient.removeQueries({ queryKey: queryKeys.run(id), exact: true });
  });
export const useRestoreRuns = () => useTrashMutation("restoreRuns", api.restoreRuns);
export const usePurgeRuns = () => useTrashMutation("purgeRuns", api.purgeRuns);

// --- annotations ---

/** The run's annotations as a save returned them, put into its cached details at once, so that a
 * panel mounted before the refetch lands never starts from older ones. */
export function storeSavedAnnotations(queryClient: QueryClient, id: string, annotations: Annotations) {
  queryClient.setQueryData<RunDetail>(queryKeys.run(id), (old) => old && { ...old, annotations });
}

export function useSetFavorite() {
  return useRefetchingMutation("setFavorite", (v: { id: string; value: boolean }) => api.setFavorite(v.id, v.value));
}

export function useSetHidden() {
  return useRefetchingMutation("setHidden", (v: { ids: string[]; value: boolean }) => api.setHidden(v.ids, v.value));
}

export function useSetViewed() {
  return useRefetchingMutation("setViewed", (v: { ids: string[]; value: boolean }) => api.setViewed(v.ids, v.value));
}

/** Note saves run one after another, so an older text never overwrites a newer one. `base` holds
 * the note the editor's text is based on (see `client.setNote`). It is read when the request is
 * sent and set to the saved text as soon as the server confirms, so that a save waiting behind
 * this one is based on it. `keepalive` for the save when the page is closed (see
 * `client.request`). */
export function useSetNote() {
  return useRefetchingMutation(
    "setNote",
    async (v: { id: string; text: string; base: { current: string }; keepalive?: boolean }) => {
      const annotations = await api.setNote(v.id, v.text, v.base.current, { keepalive: v.keepalive });
      v.base.current = v.text;
      return annotations;
    },
    { scope: "note", onSuccess: (queryClient, annotations, v) => storeSavedAnnotations(queryClient, v.id, annotations) },
  );
}

/** Like `useSetNote`, for a project's note: saves run one after another, `base` is set to the
 * saved text once the server confirms, and the answer is stored as the project's note. */
export function useSetExperimentNote() {
  return useRefetchingMutation(
    "setExperimentNote",
    async (v: { experiment: string; text: string; base: { current: string }; keepalive?: boolean }) => {
      const note = await api.setExperimentNote(v.experiment, v.text, v.base.current, { keepalive: v.keepalive });
      v.base.current = v.text;
      return note;
    },
    {
      scope: "experiment-note",
      onSuccess: (queryClient, note: ExperimentNote) => queryClient.setQueryData(queryKeys.experimentNote(note.experiment), note),
    },
  );
}

/** Creates the tag when it does not exist yet. */
export function useAssignTag() {
  return useRefetchingMutation("assignTag", (v: { ids: string[]; tag: string }) => api.assignTag(v.ids, v.tag));
}

export function useUnassignTag() {
  return useRefetchingMutation("unassignTag", (v: { ids: string[]; tag: string }) => api.unassignTag(v.ids, v.tag));
}

export function useRenameTag() {
  return useRefetchingMutation("renameTag", (v: { oldName: string; newName: string }) =>
    api.renameTag(v.oldName, v.newName),
  );
}

export function useDeleteTag() {
  return useRefetchingMutation("deleteTag", (name: string) => api.deleteTag(name));
}

export function useCreateGroup() {
  return useRefetchingMutation("createGroup", (v: { name: string; description: string; parentId: number | null }) =>
    api.createGroup(v.name, v.description, v.parentId),
  );
}

/** Fields left undefined stay as they are. */
export function useUpdateGroup() {
  return useRefetchingMutation("updateGroup", (v: { id: number; name?: string; description?: string }) =>
    api.updateGroup(v.id, { name: v.name, description: v.description }),
  );
}

/** `parentId` null moves the group to the top. */
export function useMoveGroup() {
  return useRefetchingMutation("moveGroup", (v: { id: number; parentId: number | null }) => api.moveGroup(v.id, v.parentId));
}

/** Several groups and sweeps into one group (`parentId` null: the top), all or none. */
export function useMoveItems() {
  return useRefetchingMutation("moveItems", (v: { groups: number[]; sweeps: string[]; parentId: number | null }) =>
    api.moveItems(v.groups, v.sweeps, v.parentId),
  );
}

/** The group's sweeps and sub-groups move up a level; no run is touched. */
export function useDeleteGroup() {
  return useRefetchingMutation("deleteGroup", (id: number) => api.deleteGroup(id));
}

/** `groupId` null files the sweep at the top. */
export function useFileSweep() {
  return useRefetchingMutation("fileSweep", (v: { name: string; groupId: number | null }) => api.fileSweep(v.name, v.groupId));
}

export function useSetSweepTakeaway() {
  return useRefetchingMutation("setSweepTakeaway", (v: { name: string; takeaway: string }) =>
    api.setSweepTakeaway(v.name, v.takeaway),
  );
}

export function useSetSweepDescription() {
  return useRefetchingMutation("setSweepDescription", (v: { name: string; description: string }) =>
    api.setSweepDescription(v.name, v.description),
  );
}

export function useRenameSweep() {
  return useRefetchingMutation("renameSweep", (v: { oldName: string; newName: string }) => api.renameSweep(v.oldName, v.newName));
}

/** `sweep` null clears the sweep that was set by hand. */
export function useSetRunSweep() {
  return useRefetchingMutation("setRunSweep", (v: { ids: string[]; sweep: string | null }) => api.setRunSweep(v.ids, v.sweep));
}

// --- baselines ---

/** `baselineId` null clears the run's own baseline; the experiment baseline applies again. */
export function useSetBaseline() {
  return useRefetchingMutation("setBaseline", (v: { id: string; baselineId: string | null }) =>
    api.setRunBaseline(v.id, v.baselineId),
  );
}

/** `runId` null removes the experiment baseline. */
export function useSetExperimentBaseline() {
  return useRefetchingMutation("setExperimentBaseline", (v: { source: string; experiment: string; runId: string | null }) =>
    api.setExperimentBaseline(v.source, v.experiment, v.runId),
  );
}

// --- the Claude chat: each settles by refetching the chat list and the chats ---

export function useCreateChat() {
  return useRefetchingMutation("createChat", () => api.createChat());
}

export function useCloseChat() {
  return useRefetchingMutation("closeChat", (id: string) => api.closeChat(id));
}

export function useSendChatMessage() {
  return useRefetchingMutation("chatChanged", (v: { id: string; text: string; context: string }) =>
    api.sendChatMessage(v.id, v.text, v.context),
  );
}

export function useStopChat() {
  return useRefetchingMutation("chatChanged", (id: string) => api.stopChat(id));
}

export function useAnswerApproval() {
  return useRefetchingMutation(
    "chatChanged",
    (v: { id: string; toolUseId: string; decision: ApprovalDecision; reason?: string }) =>
      api.answerApproval(v.id, v.toolUseId, v.decision, v.reason),
  );
}
