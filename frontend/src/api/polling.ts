/** The four status queries that are polled: the sync status, the render status, the play status
 * and the describe status. Each polls slowly while idle and fast while a sync, render, playback or
 * describing runs, and each is refetched when the window gets focus; a hidden tab does not poll. A
 * sync started elsewhere (the schedule, the CLI, another tab) is noticed when it is seen running
 * or, when it ran between two polls or while the tab was hidden, by a source's changed
 * `last_attempt`. A render is noticed by a change of its start time, its done-count or whether it
 * runs. A playback is noticed by whether it runs. Written descriptions are noticed by a change of
 * the time the describing last ended. */

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import * as api from "./client";
import { invalidate } from "./invalidation";
import { queryKeys } from "./queries";
import type { ChatState, ChatSummary, DescribeStatus, PlayStatus, RenderStatus, SyncStatus } from "./types";

const IDLE_POLL_MS = 60_000;
const SYNC_POLL_MS = 2000;
const RENDER_POLL_MS = 3000;
const PLAY_POLL_MS = 3000;
const DESCRIBE_POLL_MS = 3000;
/** The server indexes a rendered run's visualizations up to 5 s after the render counts it done. */
const RENDER_INDEX_DELAY_MS = 6000;

/** How often the sync status is fetched; also while it is not loaded or failed to load. */
export function syncStatusInterval(data: Pick<SyncStatus, "running"> | undefined): number {
  return data?.running ? SYNC_POLL_MS : IDLE_POLL_MS;
}

/** How often the render status is fetched; also while it is not loaded or failed to load. */
export function renderStatusInterval(data: Pick<RenderStatus, "running"> | undefined): number {
  return data?.running ? RENDER_POLL_MS : IDLE_POLL_MS;
}

/** How often the play status is fetched; also while it is not loaded or failed to load. */
export function playStatusInterval(data: Pick<PlayStatus, "running"> | undefined): number {
  return data?.running ? PLAY_POLL_MS : IDLE_POLL_MS;
}

/** How often the describe status is fetched; also while it is not loaded or failed to load. */
export function describeStatusInterval(data: Pick<DescribeStatus, "running"> | undefined): number {
  return data?.running ? DESCRIBE_POLL_MS : IDLE_POLL_MS;
}

const CHATS_RUNNING_POLL_MS = 2000;
const CHAT_RUNNING_POLL_MS = 1000;
const CHAT_IDLE_POLL_MS = 30_000;

/** How often the chat list is fetched: fast while any chat runs. */
export function chatsInterval(data: { chats: Pick<ChatSummary, "status">[] } | undefined): number {
  return data?.chats.some((c) => c.status === "running") ? CHATS_RUNNING_POLL_MS : CHAT_IDLE_POLL_MS;
}

/** How often a chat is fetched: fast while it runs. */
export function chatInterval(data: Pick<ChatState, "status"> | undefined): number {
  return data?.status === "running" ? CHAT_RUNNING_POLL_MS : CHAT_IDLE_POLL_MS;
}

// `staleTime: 0`, so that focusing the window refetches them (the app's default never does).
const STATUS_QUERY = { staleTime: 0, refetchOnWindowFocus: true, refetchIntervalInBackground: false } as const;

/** Each source's last attempt, to compare two answers of the sync status. */
const attempts = (status: SyncStatus) => JSON.stringify(status.sources.map((s) => [s.source, s.last_attempt]));

/** Whether a sync or index build ended between the answers `before` and `now`: one was seen
 * running, or, with none running now, a source's last attempt changed. */
function syncEnded(before: SyncStatus, now: SyncStatus): boolean {
  return !now.running && (before.running || attempts(before) !== attempts(now));
}

/** The sync status (see the polling above). When a sync or index build ends, all queries are
 * refetched; not on the first answer after the page loads. */
export function useSyncStatus() {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: queryKeys.syncStatus,
    queryFn: api.getSyncStatus,
    refetchInterval: (q) => syncStatusInterval(q.state.data),
    ...STATUS_QUERY,
  });
  const status = query.data;
  const previous = useRef<SyncStatus | null>(null);
  useEffect(() => {
    if (status === undefined) return;
    if (previous.current !== null && syncEnded(previous.current, status)) void queryClient.invalidateQueries();
    previous.current = status;
  }, [status, queryClient]);
  return query;
}

/** After a sync was started (or found running): the cached status is set to running before it is
 * refetched, so `useSyncStatus` always sees running → done and refetches everything, even when
 * the job ended before the refetch returned. */
export function markSyncStarted(queryClient: QueryClient) {
  queryClient.setQueryData<SyncStatus>(queryKeys.syncStatus, (old) => old && { ...old, running: true });
  return invalidate(queryClient, "startSync");
}

/** The render's state (see the polling above); not asked for while `enabled` is false (an install
 * that renders nothing). Each time a render starts or finished another checkpoint, and when it
 * ends, the runs are refetched at once and once more after the server has indexed the new visualizations. */
export function useRenderStatus(enabled = true) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: queryKeys.renderStatus,
    queryFn: api.getRenderStatus,
    enabled,
    refetchInterval: (q) => renderStatusInterval(q.state.data),
    ...STATUS_QUERY,
  });
  const running = query.data?.running;
  const startedAt = query.data?.progress?.started_at;
  const done = query.data?.progress?.done;
  const seen = useRef<string | null>(null);
  const timers = useRef(new Set<ReturnType<typeof setTimeout>>());
  useEffect(() => {
    if (running === undefined) return;
    const key = `${running}:${startedAt}:${done}`;
    if (seen.current !== null && seen.current !== key) {
      void invalidate(queryClient, "renderProgress");
      const timer = setTimeout(() => {
        timers.current.delete(timer);
        void invalidate(queryClient, "renderProgress");
      }, RENDER_INDEX_DELAY_MS);
      timers.current.add(timer);
    }
    seen.current = key;
  }, [running, startedAt, done, queryClient]);
  useEffect(() => {
    const pending = timers.current;
    return () => {
      for (const timer of pending) clearTimeout(timer);
      pending.clear();
    };
  }, []);
  return query;
}

/** Whether a policy plays in the lab ("Run policy", see the polling above). When a playback starts
 * or ends, the play checks are refetched; not on the first answer after the page loads. */
export function usePlayStatus() {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: queryKeys.playStatus,
    queryFn: api.getPlayStatus,
    refetchInterval: (q) => playStatusInterval(q.state.data),
    ...STATUS_QUERY,
  });
  const running = query.data?.running;
  const seen = useRef<boolean | undefined>(undefined);
  useEffect(() => {
    if (running === undefined) return;
    if (seen.current !== undefined && seen.current !== running) void invalidate(queryClient, "playback");
    seen.current = running;
  }, [running, queryClient]);
  return query;
}

/** Whether Claude writes run descriptions and project summaries now (see the polling above). Only
 * reads the status; `useDescriptionsWatch` refetches what changed. */
export function useDescribeStatus() {
  return useQuery({
    queryKey: queryKeys.describeStatus,
    queryFn: api.getDescribeStatus,
    refetchInterval: (q) => describeStatusInterval(q.state.data),
    ...STATUS_QUERY,
  });
}

/** Mounted once, for the whole app: when describing ended (`finished_at` changed), the runs, run
 * details and summaries are refetched; not on the first answer after the page loads. */
export function useDescriptionsWatch() {
  const queryClient = useQueryClient();
  const finishedAt = useDescribeStatus().data?.finished_at;
  const seen = useRef<number | null | undefined>(undefined);
  useEffect(() => {
    if (finishedAt === undefined) return;
    if (seen.current !== undefined && seen.current !== finishedAt) void invalidate(queryClient, "describeDone");
    seen.current = finishedAt;
  }, [finishedAt, queryClient]);
}

/** The chats (id, title, status), polled; not fetched while `enabled` is false (the chat is off). */
export function useChats(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.chats,
    queryFn: api.getChats,
    enabled,
    refetchInterval: (q) => chatsInterval(q.state.data),
    ...STATUS_QUERY,
  });
}

/** One chat with its log, polled; not fetched while `id` is null. */
export function useChat(id: string | null) {
  return useQuery({
    queryKey: queryKeys.chat(id ?? ""),
    queryFn: () => api.getChat(id ?? ""),
    enabled: id !== null,
    refetchInterval: (q) => chatInterval(q.state.data),
    ...STATUS_QUERY,
  });
}
