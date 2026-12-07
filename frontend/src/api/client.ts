/** One function per API route. This is the only module that talks to the server. Run IDs contain
 * `/`, so they always travel as the `id`/`ids` query parameter or in the body, never in the path. */

import type {
  Annotations,
  ApprovalDecision,
  ChatState,
  ChatSummary,
  CompareDiff,
  DeletedRun,
  DescribeStatus,
  ExperimentBaseline,
  ExperimentDescription,
  ExperimentNote,
  ExperimentNoteEntry,
  Group,
  JobLogTail,
  Keys,
  LabKeyChanges,
  PlayCheck,
  PlayStatus,
  QueueAnswer,
  RenderFixes,
  RenderStatus,
  Run,
  RunCode,
  RunDetail,
  RunDiff,
  ScalarData,
  ServerInfo,
  ServerStatus,
  Settings,
  ShareAnswer,
  SweepRow,
  SyncStatus,
  Tag,
} from "./types";

type QueryValue = string | string[] | number | undefined;

/** A query string without the leading `?`. Arrays repeat the parameter; undefined is left out. */
export function buildQuery(params: Record<string, QueryValue>): string {
  const parts: string[] = [];
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined) continue;
    for (const v of Array.isArray(value) ? value : [value]) {
      parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(v))}`);
    }
  }
  return parts.join("&");
}

/** A response with a non-2xx status. `detail` is FastAPI's error text when there is one. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(`HTTP ${status}: ${detail}`);
    this.status = status;
    this.detail = detail;
  }
}

/** The text for an error line: the server's message for an API error, else the error's message. */
export function errorText(error: Error): string {
  return error instanceof ApiError ? error.detail : error.message;
}

// --- access link ---
// With `[server] token`, the server answers 401 to an API request without the access token. The
// token comes as a cookie, set by opening the link `tracker url` prints; nothing here can fix a 401,
// so the app shows only how to get in (see components/AccessLinkNeeded.tsx).

let accessLinkNeeded = false;
const accessLinkListeners = new Set<() => void>();

/** True once the server answered 401: the dashboard was not opened with its access link. */
export const isAccessLinkNeeded = () => accessLinkNeeded;

/** Calls `listener` when `isAccessLinkNeeded` turns true; returns the function that stops it (for
 * `useSyncExternalStore`). */
export function subscribeAccessLinkNeeded(listener: () => void): () => void {
  accessLinkListeners.add(listener);
  return () => accessLinkListeners.delete(listener);
}

function markAccessLinkNeeded() {
  if (accessLinkNeeded) return;
  accessLinkNeeded = true;
  for (const listener of accessLinkListeners) listener();
}

function url(path: string, params: Record<string, QueryValue> = {}): string {
  const query = buildQuery(params);
  return query ? `/api${path}?${query}` : `/api${path}`;
}

/** `keepalive`: the browser finishes the request even when the page is closed meanwhile (for a
 * save on `pagehide`; the body must stay under 64 KiB). */
export interface RequestOptions {
  keepalive?: boolean;
}

async function request<T>(
  method: string,
  path: string,
  params?: Record<string, QueryValue>,
  body?: unknown,
  options: RequestOptions = {},
): Promise<T> {
  const init: RequestInit = { method };
  if (options.keepalive) init.keepalive = true;
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(body);
  }
  const response = await fetch(url(path, params), init);
  if (!response.ok) {
    if (response.status === 401) markAccessLinkNeeded();
    let detail = response.statusText;
    try {
      const json = await response.json();
      if (typeof json?.detail === "string") detail = json.detail;
    } catch {
      // not JSON; keep the status text
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const get = <T>(path: string, params?: Record<string, QueryValue>) => request<T>("GET", path, params);

// --- runs (read) ---

export async function getRuns(columns: string[]): Promise<Run[]> {
  return (await get<{ runs: Run[] }>("/runs", { columns })).runs;
}

export const getKeys = () => get<Keys>("/keys");

/** The config keys whose values are not the same in all runs of `experiment`, or of all runs
 * without it (the ignored diff keys left out), sorted. */
export async function getVaryingKeys(experiment?: string): Promise<string[]> {
  return (await get<{ config_keys: string[] }>("/keys/varying", { experiment })).config_keys;
}

export const getRun = (id: string) => get<RunDetail>("/run", { id });

/** The run's config as it was read; with `changed`, as it is compared: renamed keys under their
 * new names, added keys with their defaults (`Settings.config_key_renames`, `config_key_defaults`). */
export async function getRunConfig(id: string, changed = false): Promise<Record<string, unknown>> {
  return (await get<{ config: Record<string, unknown> }>("/run/config", changed ? { id, changed: "true" } : { id })).config;
}

export const getScalars = (ids: string[], tags: string[], maxPoints?: number) =>
  get<ScalarData>("/scalars", { ids, tags, max_points: maxPoints });

export const getJobLog = (id: string, lines?: number) => get<JobLogTail>("/run/job_log", { id, lines });

/** The code the run trained with; null when it recorded none. */
export async function getRunCode(id: string): Promise<RunCode | null> {
  return (await get<{ code: RunCode | null }>("/run/code", { id })).code;
}

/** For `<video src>` and `<img src>`; the server supports range requests, so seeking in a video
 * works. `iteration`: the file of that checkpoint's group; null or left out: one of the run's own
 * files. */
export const visualizationUrl = (id: string, name: string, iteration?: number | null): string =>
  url("/visualization", { id, name, iteration: iteration ?? undefined });

// --- run annotations ---

export const setFavorite = (id: string, value: boolean) =>
  request<Annotations>("PUT", "/run/favorite", undefined, { id, value });

/** `base` is the note the text was typed on top of. The server answers 409 and writes nothing
 * when its note is neither `base` nor `text`: the note was changed elsewhere meanwhile. */
export const setNote = (id: string, text: string, base: string, options?: RequestOptions) =>
  request<Annotations>("PUT", "/run/note", undefined, { id, text, base }, options);

/** The status of a note save that the server refused because the note was changed elsewhere. */
export const isNoteConflict = (error: unknown): boolean => error instanceof ApiError && error.status === 409;

// --- project notes ---

export const getExperimentNote = (experiment: string) => get<ExperimentNote>("/experiment/note", { experiment });

export const getExperimentNotes = () => get<ExperimentNoteEntry[]>("/experiment/notes");

/** Like `setNote`: 409 when the stored note is neither `base` nor `text`. An empty text removes
 * the note. */
export const setExperimentNote = (experiment: string, text: string, base: string, options?: RequestOptions) =>
  request<ExperimentNote>("PUT", "/experiment/note", undefined, { experiment, text, base }, options);

/** `baselineId` null clears the run's own baseline; the experiment baseline applies again. */
export const setRunBaseline = (id: string, baselineId: string | null) =>
  request<Annotations>("PUT", "/run/baseline", undefined, { id, baseline_id: baselineId });

export const setHidden = (ids: string[], value: boolean) =>
  request<Record<string, Annotations>>("PUT", "/runs/hidden", undefined, { ids, value });

export const setViewed = (ids: string[], value: boolean) =>
  request<Record<string, Annotations>>("PUT", "/runs/viewed", undefined, { ids, value });

export const getExperimentBaselines = () => get<ExperimentBaseline[]>("/experiment/baselines");

export const setExperimentBaseline = (source: string, experiment: string, runId: string | null) =>
  request<ExperimentBaseline[]>("PUT", "/experiment/baseline", undefined, { source, experiment, run_id: runId });

// --- deleting runs: each returns every deleted run ---

export const getDeletedRuns = () => get<DeletedRun[]>("/runs/deleted");

/** The runs leave the dashboard and the sync; their files stay on disk for a while. */
export const deleteRuns = (ids: string[]) => request<DeletedRun[]>("POST", "/runs/delete", undefined, { ids });

export const restoreRuns = (ids: string[]) => request<DeletedRun[]>("POST", "/runs/restore", undefined, { ids });

/** Removes the files of deleted runs for good, now. */
export const purgeRuns = (ids: string[]) => request<DeletedRun[]>("POST", "/runs/purge", undefined, { ids });

// --- server ---

export const getServerInfo = () => get<ServerInfo>("/server/info");
/** `fresh`: ask the host again unless the server's answer is only seconds old (the Refresh button). */
export const getCluster = (fresh = false) => get<QueueAnswer[]>("/cluster", { fresh: fresh ? "1" : undefined });
export const getClusterShare = () => get<ShareAnswer[]>("/cluster/share");

export const getServerStatus = () => get<ServerStatus>("/server/status");

export const restartServer = () => request<{ restarting: boolean }>("POST", "/server/restart", undefined, { confirm: true });

export const getRenderStatus = () => get<RenderStatus>("/render/status");

export const getRenderFixes = () => get<RenderFixes>("/render/fixes");

// --- playing a run's checkpoint in the lab ("Run policy") ---

export const getPlayStatus = () => get<PlayStatus>("/play/status");

/** Whether the run's `checkpoint` can be played; undefined: its newest. */
export const getPlayCheck = (id: string, checkpoint?: string) => get<PlayCheck>("/play/check", { id, checkpoint });

/** `checkpoint` null: the run's newest. 409 when it cannot start (the reason is the detail). */
export const startPlayback = (runId: string, checkpoint: string | null) =>
  request<PlayStatus>("POST", "/play/start", undefined, { run_id: runId, checkpoint });

/** Also answers when nothing plays. */
export const stopPlayback = () => request<PlayStatus>("POST", "/play/stop", undefined, {});

// --- run descriptions written by Claude ---

export const getDescribeStatus = () => get<DescribeStatus>("/describe/status");

/** The experiment's summary; null when it was never described or tried (HTTP 404). */
export async function getExperimentDescription(experiment: string): Promise<ExperimentDescription | null> {
  try {
    return await get<ExperimentDescription>("/experiment_description", { experiment });
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

/** Writes the experiment's run descriptions and summary again, in the background. 404 when
 * descriptions are off or no run has that experiment; 409 while descriptions are being written. */
export const regenerateDescriptions = (experiment: string) =>
  request<{ started: boolean }>("POST", "/experiment_description/regenerate", undefined, { experiment });

// --- folders ---

/** Opens the run's folder, or with "visualizations" its visualization folder of `iteration` (null:
 * its own files), in the file manager on the desktop the server runs on; with `file`
 * (visualizations only) that file is shown selected in its folder. Answers the path of the folder
 * or the file. */
export const openFolder = (
  runId: string,
  what: "run" | "visualizations",
  iteration: number | null = null,
  file?: string,
) =>
  request<{ path: string }>("POST", "/open-folder", undefined, {
    run_id: runId,
    what,
    iteration,
    ...(file === undefined ? {} : { file }),
  });

// --- tags ---

export const getTags = () => get<Tag[]>("/tags");

export const assignTag = (ids: string[], tag: string) => request<Tag[]>("POST", "/tags/assign", undefined, { ids, tag });

export const unassignTag = (ids: string[], tag: string) =>
  request<Tag[]>("POST", "/tags/unassign", undefined, { ids, tag });

export const renameTag = (oldName: string, newName: string) =>
  request<Tag[]>("PATCH", "/tags", undefined, { old: oldName, new: newName });

export const deleteTag = (name: string) => request<void>("DELETE", "/tags", { name });

// --- groups ---

export const getGroups = () => get<Group[]>("/groups");

export const createGroup = (name: string, description = "", parentId: number | null = null) =>
  request<Group>("POST", "/groups", undefined, { name, description, parent_id: parentId });

/** Fields left undefined stay as they are. */
export const updateGroup = (groupId: number, change: { name?: string; description?: string }) =>
  request<Group>("PATCH", `/groups/${groupId}`, undefined, change);

/** `parentId` null moves the group to the top. */
export const moveGroup = (groupId: number, parentId: number | null) =>
  request<Group>("PATCH", `/groups/${groupId}`, undefined, { parent_id: parentId });

/** Moves groups and sweeps into the group `parentId` (null: the top) in one go; all or none. */
export const moveItems = (groups: number[], sweeps: string[], parentId: number | null) =>
  request<void>("POST", "/tree/move", undefined, { groups, sweeps, parent_id: parentId });

export const deleteGroup = (groupId: number) => request<void>("DELETE", `/groups/${groupId}`);

// --- sweeps ---

export const getSweeps = () => get<SweepRow[]>("/sweeps");

/** Puts the sweep in a group; `groupId` null files it at the top. */
export const fileSweep = (name: string, groupId: number | null) =>
  request<SweepRow>("PATCH", "/sweeps", undefined, { name, group_id: groupId });

export const setSweepDescription = (name: string, description: string) =>
  request<SweepRow>("PATCH", "/sweeps", undefined, { name, description });

export const setSweepTakeaway = (name: string, takeaway: string) =>
  request<SweepRow>("PATCH", "/sweeps", undefined, { name, takeaway });

/** Returns all sweeps. */
export const renameSweep = (oldName: string, newName: string) =>
  request<SweepRow[]>("POST", "/sweeps/rename", undefined, { old: oldName, new: newName });

/** Sets the sweep of runs that no job put in one; `sweep` null clears it. */
export const setRunSweep = (ids: string[], sweep: string | null) =>
  request<void>("POST", "/runs/sweep", undefined, { ids, sweep });

// --- UI settings ---

export const getSettings = () => get<Settings>("/settings");

export const getLabKeyChanges = () => get<LabKeyChanges>("/key-changes/lab");

/** Returns all settings. */
export const putSetting = <K extends keyof Settings>(key: K, value: Settings[K]) =>
  request<Settings>("PUT", `/settings/${key}`, undefined, { value });

// --- config diffs ---

/** Against `baseline`, or else against the run's effective baseline. */
export const getRunDiff = (id: string, baseline?: string) => get<RunDiff>("/run/diff", { id, baseline });

export async function getCompareDiff(ids: string[]): Promise<CompareDiff> {
  return get<CompareDiff>("/compare/diff", { ids });
}

// --- sync ---

export const getSyncStatus = () => get<SyncStatus>("/sync/status");

/** Starts a sync. "busy" when a sync or index build is already running (HTTP 409); either way the
 * caller can poll the status until `running` is false. */
export async function startSync(): Promise<"started" | "busy"> {
  try {
    await request<{ started: boolean }>("POST", "/sync/run");
    return "started";
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) return "busy";
    throw e;
  }
}

// --- the Claude chat (404 when it is off) ---

export const getChats = () => get<{ chats: ChatSummary[] }>("/chat");
export const createChat = () => request<ChatState>("POST", "/chat");
export const getChat = (id: string) => get<ChatState>(`/chat/${id}`);
/** Closes the chat; answers the chats left. */
export const closeChat = (id: string) => request<{ chats: ChatSummary[] }>("DELETE", `/chat/${id}`);
/** 400 for an empty text, 409 while the chat is busy. */
export const sendChatMessage = (id: string, text: string, context: string) =>
  request<ChatState>("POST", `/chat/${id}/message`, undefined, { text, context });
export const stopChat = (id: string) => request<ChatState>("POST", `/chat/${id}/stop`);
/** 409 when no tool call is pending. */
export const answerApproval = (id: string, toolUseId: string, decision: ApprovalDecision, reason = "") =>
  request<ChatState>("POST", `/chat/${id}/approval`, undefined, { tool_use_id: toolUseId, decision, reason });
