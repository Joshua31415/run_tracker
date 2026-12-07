/** The queries over `client.ts`, and their keys. */

import { keepPreviousData, useQueries, useQuery, type UseQueryResult } from "@tanstack/react-query";
import * as api from "./client";
import type { RunDetail } from "./types";

/** The queries' `retry` option: a 4xx answer (no such run, bad request) is final, so it shows at
 * once; anything else is tried once more. */
export function shouldRetry(failureCount: number, error: Error): boolean {
  if (error instanceof api.ApiError && error.status >= 400 && error.status < 500) return false;
  return failureCount < 1;
}

/** The app's query defaults. Run data changes only when a sync, index build or render finishes
 * (see `hooks.ts`), so cached data stays fresh until then and is not refetched on window focus. */
export const QUERY_DEFAULTS = { staleTime: Infinity, refetchOnWindowFocus: false, retry: shouldRetry };

export const queryKeys = {
  runs: (columns: string[]) => ["runs", columns] as const,
  run: (id: string) => ["run", id] as const,
  runConfig: (id: string, changed = false) => ["run-config", id, changed] as const,
  jobLog: (id: string) => ["job-log", id] as const,
  runCode: (id: string) => ["run-code", id] as const,
  scalars: (ids: string[], tags: string[]) => ["scalars", ids, tags] as const,
  keys: ["keys"] as const,
  varyingKeys: (experiment?: string) => ["varying-keys", experiment ?? null] as const,
  settings: ["settings"] as const,
  labKeyChanges: ["lab-key-changes"] as const,
  tags: ["tags"] as const,
  groups: ["groups"] as const,
  sweeps: ["sweeps"] as const,
  syncStatus: ["sync-status"] as const,
  runDiff: (id: string, baseline?: string) => ["run-diff", id, baseline ?? null] as const,
  compareDiff: (ids: string[]) => ["compare-diff", ids] as const,
  experimentBaselines: ["experiment-baselines"] as const,
  deletedRuns: ["deleted-runs"] as const,
  serverInfo: ["server-info"] as const,
  cluster: ["cluster"] as const,
  clusterShare: ["cluster-share"] as const,
  renderStatus: ["render-status"] as const,
  renderFixes: ["render-fixes"] as const,
  serverStatus: ["server-status"] as const,
  playStatus: ["play-status"] as const,
  playCheck: (id: string, checkpoint?: string) => ["play-check", id, checkpoint ?? null] as const,
  describeStatus: ["describe-status"] as const,
  experimentDescription: (experiment: string) => ["experiment-description", experiment] as const,
  experimentNote: (experiment: string) => ["experiment-note", experiment] as const,
  experimentNotes: ["experiment-notes"] as const,
  chats: ["chats"] as const,
  chat: (id: string) => ["chat", id] as const,
};

/** While the runs for a changed column list load, the previous list stays shown. */
export function useRuns(columns: string[]) {
  return useQuery({
    queryKey: queryKeys.runs(columns),
    queryFn: () => api.getRuns(columns),
    placeholderData: keepPreviousData,
  });
}

/** Not fetched while `id` is empty. */
export function useRun(id: string) {
  return useQuery({ queryKey: queryKeys.run(id), queryFn: () => api.getRun(id), enabled: id !== "" });
}

/** Several runs' details, one entry per ID in order. */
export interface RunDetails {
  pending: boolean; // some are still loading
  runs: (RunDetail | undefined)[];
  errors: (Error | null)[];
  refetchFailed: () => void; // fetches the runs that failed again
}

// Outside the hook, so that the combined result keeps its identity while no query changes.
const combineRunDetails = (results: UseQueryResult<RunDetail, Error>[]): RunDetails => ({
  pending: results.some((r) => r.isPending),
  runs: results.map((r) => r.data),
  errors: results.map((r) => r.error),
  refetchFailed: () => {
    for (const r of results) if (r.isError) void r.refetch();
  },
});

/** The details of `ids`, each its own query (shared with `useRun`), so a run that is not in the
 * index fails alone with a 404. */
export function useRunDetails(ids: string[]): RunDetails {
  return useQueries({
    queries: ids.map((id) => ({ queryKey: queryKeys.run(id), queryFn: () => api.getRun(id) })),
    combine: combineRunDetails,
  });
}

/** Not fetched while `id` is empty. */
/** See `getRunConfig`. */
export function useRunConfig(id: string, changed = false) {
  return useQuery({ queryKey: queryKeys.runConfig(id, changed), queryFn: () => api.getRunConfig(id, changed), enabled: id !== "" });
}

/** Not fetched while `id` is empty. */
export function useJobLog(id: string) {
  return useQuery({ queryKey: queryKeys.jobLog(id), queryFn: () => api.getJobLog(id), enabled: id !== "" });
}

/** Not fetched while `id` is empty. */
export function useRunCode(id: string) {
  return useQuery({ queryKey: queryKeys.runCode(id), queryFn: () => api.getRunCode(id), enabled: id !== "" });
}

/** The series of `tags` for `ids`; not fetched while either list is empty. While the series for
 * changed lists load (a curve pinned or unpinned), the previous ones stay shown. */
export function useScalars(ids: string[], tags: string[]) {
  return useQuery({
    queryKey: queryKeys.scalars(ids, tags),
    queryFn: () => api.getScalars(ids, tags),
    enabled: ids.length > 0 && tags.length > 0,
    placeholderData: keepPreviousData,
  });
}

/** The config keys where the run differs from `baseline`, or else from its effective baseline (its
 * own, else its experiment's). Not fetched while `id` is empty. */
export function useRunDiff(id: string, baseline?: string) {
  return useQuery({ queryKey: queryKeys.runDiff(id, baseline), queryFn: () => api.getRunDiff(id, baseline), enabled: id !== "" });
}

/** The config keys whose values differ across `ids`; not fetched for fewer than two runs. */
export function useCompareDiff(ids: string[]) {
  return useQuery({ queryKey: queryKeys.compareDiff(ids), queryFn: () => api.getCompareDiff(ids), enabled: ids.length >= 2 });
}

export function useExperimentBaselines() {
  return useQuery({ queryKey: queryKeys.experimentBaselines, queryFn: api.getExperimentBaselines });
}

/** See `getLabKeyChanges`. Refetched with everything else when a sync or index build ends. */
export function useLabKeyChanges() {
  return useQuery({ queryKey: queryKeys.labKeyChanges, queryFn: api.getLabKeyChanges });
}

export function useKeys() {
  return useQuery({ queryKey: queryKeys.keys, queryFn: api.getKeys });
}

/** See `getVaryingKeys`; `experiment` undefined: among all runs. */
export function useVaryingKeys(experiment?: string) {
  return useQuery({ queryKey: queryKeys.varyingKeys(experiment), queryFn: () => api.getVaryingKeys(experiment) });
}

export function useSettings() {
  return useQuery({ queryKey: queryKeys.settings, queryFn: api.getSettings });
}

export function useTags() {
  return useQuery({ queryKey: queryKeys.tags, queryFn: api.getTags });
}

export function useGroups() {
  return useQuery({ queryKey: queryKeys.groups, queryFn: api.getGroups });
}

/** Refetched when the window gets focus: a lab tool (e.g. a lab session's Claude) writes takeaways
 * without the dashboard knowing. */
export function useSweeps() {
  return useQuery({ queryKey: queryKeys.sweeps, queryFn: api.getSweeps, refetchOnWindowFocus: "always" });
}

export function useDeletedRuns() {
  return useQuery({ queryKey: queryKeys.deletedRuns, queryFn: api.getDeletedRuns });
}

const SERVER_INFO_POLL_MS = 60_000;

/** The server info, with what the install has (see `useCapabilities`). Fetched again whenever the
 * window gets focus and every 60 s while the page is visible: whether the server has a desktop
 * changes when someone logs in there (after a reboot the service starts first), and a failed
 * answer is tried again. */
export function useServerInfo() {
  return useQuery({
    queryKey: queryKeys.serverInfo,
    queryFn: api.getServerInfo,
    refetchOnWindowFocus: "always",
    refetchInterval: SERVER_INFO_POLL_MS,
    refetchIntervalInBackground: false,
  });
}

/** The cluster queue, asked from the host live: fetched each time the page is shown and every 30 s
 * while it is (the server caches it for as long). */
export function useCluster() {
  return useQuery({
    queryKey: queryKeys.cluster,
    queryFn: () => api.getCluster(),
    staleTime: 0,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
  });
}

/** The cluster share's description; slow to get (~10 s), cached by the server for a day. */
export function useClusterShare() {
  return useQuery({ queryKey: queryKeys.clusterShare, queryFn: api.getClusterShare });
}

/** Fetched again each time it is shown (each time the panel opens), never kept. */
export function useServerStatus() {
  return useQuery({ queryKey: queryKeys.serverStatus, queryFn: api.getServerStatus, staleTime: 0, gcTime: 0 });
}

/** Whether `id` can be played ("Run policy"); `checkpoint` undefined: its newest. Fetched again
 * each time it is shown and when the window gets focus: the checkpoints on disk and the desktop's
 * display change outside the dashboard (e.g. after logging in at the desktop). Not fetched while
 * `id` is empty. */
export function usePlayCheck(id: string, checkpoint?: string) {
  return useQuery({
    queryKey: queryKeys.playCheck(id, checkpoint),
    queryFn: () => api.getPlayCheck(id, checkpoint),
    enabled: id !== "",
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}

/** The experiment's summary, null when it has none yet; not fetched while `experiment` is
 * undefined. */
export function useExperimentDescription(experiment?: string) {
  return useQuery({
    queryKey: queryKeys.experimentDescription(experiment ?? ""),
    queryFn: () => api.getExperimentDescription(experiment ?? ""),
    enabled: experiment !== undefined,
  });
}

/** A project's note; not fetched while `experiment` is empty. */
export function useExperimentNote(experiment: string) {
  return useQuery({
    queryKey: queryKeys.experimentNote(experiment),
    queryFn: () => api.getExperimentNote(experiment),
    enabled: experiment !== "",
  });
}

/** The projects that have a note. */
export function useExperimentNotes() {
  return useQuery({ queryKey: queryKeys.experimentNotes, queryFn: api.getExperimentNotes });
}

/** Claude's fixes of failed renders (see `tracker.render_fix`): polled while the page that shows
 * them is open, every 30 s, every 5 s while Claude investigates. */
export function useRenderFixes() {
  return useQuery({
    queryKey: queryKeys.renderFixes,
    queryFn: api.getRenderFixes,
    staleTime: 0,
    refetchInterval: (query) => (query.state.data?.running ? 5_000 : 30_000),
  });
}
