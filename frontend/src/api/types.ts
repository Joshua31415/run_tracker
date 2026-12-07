/** The JSON the API returns, as written by `src/tracker/api/*.py`. Field names are kept in
 * snake_case. Floats that are nan or infinite on the server arrive as null. */

/** How the diff routes show a key a run does not have. */
export const MISSING = "__missing__";

/** See `src/tracker/status.py`. `timeout`: Slurm ended the job at its time limit. `stopped`: the
 * run ended before its last iteration and the reason is not known. */
export type RunStatus = "finished" | "failed" | "running" | "timeout" | "cancelled" | "stopped" | "unknown";

export interface Annotations {
  favorite: boolean;
  hidden: boolean;
  note: string;
  baseline_run_id: string | null;
  tags: string[]; // sorted by name
  viewed: boolean; // the run's page was opened, or the run was marked as viewed
}

/** One run as the index lists it, with its annotations. */
export interface RunRecord {
  run_id: string; // "<source>/<experiment>/<dir_name>"
  source: string;
  experiment: string; // shown as "Project" in the UI
  dir_name: string;
  run_name: string; // "" when the dir name has none
  display_name: string;
  started: string | null; // ISO, no timezone
  status: RunStatus;
  status_as_of: number | null; // unix seconds
  last_iteration: number | null;
  max_iterations: number | null;
  scalar_tags: string[];
  visualization_count: number;
  job_id: string | null; // the job that ran the run, as its job launcher found it
  sweep: string | null; // the sweep the run was submitted in (read from its job by the launcher), else the one set by hand; null when none
  sweep_by_hand: boolean; // `sweep` was set in the dashboard, not by a job
  sweep_description: string | null; // what the sweep tests (read from its job by the launcher); null when none
  error: string | null;
  annotations: Annotations;
  local: boolean; // trained on this computer (a local source): its folder is the only copy
  deletable: boolean; // false for a local run still training
  description: string | null; // Claude's line about the run; null when it has none
}

/** A run deleted in the dashboard. Its files stay on disk until `purge_after` (unix seconds);
 * once they are removed, `purged_at` is set and `purge_after` is null. */
export interface DeletedRun {
  run_id: string;
  deleted_at: number;
  purged_at: number | null;
  purge_after: number | null;
  local: boolean; // trained on this computer: its folder is in the trash, the only copy
}

export interface ServerInfo {
  started_at: number; // unix seconds; changes with every restart
  restartable: boolean; // false when the server was started by hand, not by systemd
  unit: string | null; // the systemd unit the server runs as; null when started by hand
  trash_keep_days: number; // days a deleted run's files stay on disk
  cluster_sources: string[]; // sources with a Cluster page (ssh sources whose launcher reports the queue)
  features: ServerFeatures;
  sources: SourceInfo[]; // in config order
  terms: ServerTerms;
}

/** What the install has switched on (read through `useCapabilities`). */
export interface ServerFeatures {
  render: boolean; // [render]: rendered visualizations
  play: boolean; // "Run policy"
  describe: boolean; // run descriptions written by Claude
  desktop: boolean; // a folder can be opened on the server's desktop ("Open folder", "Show in folder")
  chat: boolean; // [chat]: the Claude chat panel
  render_fix: boolean; // [render.fix]: Claude fixes failed renders (false from an older server)
}

/** A branch Claude committed a fix of failed renders to (see `tracker.render_fix`). */
export interface RenderFixBranch {
  repo: string; // the checkout the branch belongs to
  branch: string;
  base: string; // the commit of the checkout as the failed renders used it
  commit: string;
  apply: string; // the shell command that puts the fix into the checkout
  hook_failure?: string; // the checkout's commit hooks refused it; committed without them
}

/** One investigation of renders that failed `max_attempts` times with one error. */
export interface RenderFix {
  id: string;
  status: "running" | "fixed" | "not fixed" | "failed" | "interrupted";
  error: string; // the renders' error
  lab_commit: string | null;
  checkpoints: { run_id: string; checkpoint: string }[];
  model: string;
  started_at: string; // ISO, local time
  finished_at: string | null;
  summary: string | null;
  diagnosis: string | null; // Markdown
  cause: string | null;
  fixed: boolean | null;
  verified: boolean | null;
  verification: string | null;
  follow_up: string | null;
  branches: Record<string, RenderFixBranch>; // by checkout: "tracker", "lab"
  cost_usd: number | null;
  failure: string | null; // why the investigation itself failed
}

export interface RenderFixes {
  enabled: boolean;
  running: boolean;
  current: string | null; // the error being investigated now
  fixes: RenderFix[]; // newest first
}

/** One configured source, as the dashboard shows it. */
export interface SourceInfo {
  name: string;
  kind: "ssh" | "local";
  launcher: string | null; // its job launcher (`scheduler`); null without one
  job_log: boolean; // its runs have a job log (the run page's job log panel)
  cluster: boolean; // it has a Cluster page
  sweeps_from_jobs: boolean; // its runs' sweeps come from their jobs
  step: string; // what one step of its runs is called, e.g. "iteration"
}

/** The install's words. */
export interface ServerTerms {
  play_target: string; // what "Run policy" plays in, e.g. "Isaac Lab"
  launcher_label: Record<string, string>; // source → its name for its job system, e.g. "Slurm"; sources with a launcher
}

// --- the Claude chat ---

export type ChatStatus = "idle" | "running" | "done" | "error" | "stopped";
export interface ChatSummary {
  id: string;
  title: string;
  status: ChatStatus;
  waiting: boolean; // a tool call waits for the user's decision
}
export interface ChatLogLine {
  kind: "prompt" | "text" | "tool" | "approval" | "error";
  text: string;
  context: string; // what the user was looking at; for a prompt
}
export interface PendingApproval {
  tool_use_id: string;
  tool_name: string;
  input: Record<string, unknown>;
  asked_at: number; // unix seconds
  like: boolean;
  like_label: string; // what "Approve all like this" covers; "" when it is not offered
}
export interface ChatState extends ChatSummary {
  log: ChatLogLine[];
  pending: PendingApproval | null;
}
export type ApprovalDecision = "approve" | "approve_all" | "deny";

/** One of the user's jobs in a cluster's queue (`GET /api/cluster`). */
export interface QueueJob {
  job_id: string; // "22045218_[0-24]" for a pending job array
  name: string;
  state: string; // PENDING, RUNNING, ...
  time_used: string; // as Slurm prints it, e.g. "3:12:05"
  time_limit: string;
  partition: string;
  cpus: number | null;
  memory: string | null; // e.g. "32G"
  gpus: string | null; // "1× nvidia_geforce_rtx_4090"; null without GPUs
  reason: string | null; // why it waits
  start: string | null; // ISO, no timezone; estimated for a pending job
  submitted: string | null;
}

export interface GpuModel {
  model: string;
  free: number;
  total: number;
}

export interface Fairshare {
  account: string;
  fairshare: number;
}

export interface ClusterStatus {
  jobs: QueueJob[];
  gpus: GpuModel[];
  fairshare: Fairshare[];
  warnings: string[]; // "<part>: <error>" for each part the host could not report
}

/** `fetched_at` (unix seconds) is the time of `status`, the last good answer; `error` is set when
 * the last attempt failed. */
export interface QueueAnswer {
  source: string;
  fetched_at: number | null;
  error: string | null;
  status: ClusterStatus | null;
}

export interface ShareAnswer {
  source: string;
  fetched_at: number | null;
  error: string | null;
  text: string | null;
}

/** Progress of a render (`tracker render`): checkpoints are rendered one after another, each
 * giving one or more visualizations (videos, images); then checkpoints are evaluated, one after another. Times are unix
 * seconds. */
export interface RenderProgress {
  started_at: number;
  total: number; // checkpoints to render
  done: number; // checkpoints rendered or failed
  failed: number; // checkpoints
  visualizations_total: number;
  visualizations_done: number;
  current: string[]; // run IDs being rendered now
  finished_at: number | null; // after the evaluations
  // The evaluations that follow the renders; absent from a server older than this page. The total
  // is 0 until the renders are done.
  evaluations_total?: number; // checkpoints to evaluate
  evaluations_done?: number; // checkpoints evaluated or failed
  evaluations_failed?: number;
  evaluating?: string[]; // run IDs being evaluated now
}

/** `progress` is the running render's, or the last one's when none runs; null if there never was
 * one. `enabled` is false when rendering is switched off in config.toml. */
export interface RenderStatus {
  enabled: boolean;
  running: boolean;
  progress: RenderProgress | null;
}

/** `GET /api/play/status`: the playback of a run's checkpoint in Isaac Lab ("Run policy"). One at a
 * time; times are unix seconds. */
export interface PlayStatus {
  enabled: boolean; // false when "Run policy" is switched off; `reason` says why
  reason: string | null;
  running: boolean;
  run_id: string | null; // the playing run, else the last one played
  checkpoint: string | null; // file name, e.g. "model_9999.pt"
  num_envs: number | null;
  started_at: number | null;
  ended_at: number | null;
  error: string | null; // the last lines of the log when the last playback failed; null after the next start
}

/** `GET /api/describe/status`: Claude writing run descriptions and project summaries. */
export interface DescribeStatus {
  enabled: boolean; // false when config.toml has no [describe] section
  running: boolean;
  experiment: string | null; // the one being described now; null between them and when idle
  finished_at: number | null; // unix seconds; when the last pass that tried a project, or regenerate, ended
}

/** `GET /api/experiment_description`: Claude's summary of an experiment. Times are unix seconds. */
export interface ExperimentDescription {
  experiment: string; // shown as "Project" in the UI
  summary: string; // "" until a summary was written
  model: string | null;
  generated_at: number | null; // the last successful write
  attempted_at: number | null; // the last try, successful or not
  error: string | null; // why the last try failed; null after a success
}

/** `GET /api/experiment/note`: a project's note, Markdown. */
export interface ExperimentNote {
  experiment: string; // shown as "Project" in the UI
  text: string; // "" when there is none
  updated_at: number | null; // the last save (Unix seconds); null when there is no note
}

/** An entry of `GET /api/experiment/notes`: a project that has a note. */
export interface ExperimentNoteEntry {
  experiment: string;
  updated_at: number;
}

/** `GET /api/play/check`: whether a run's checkpoint can be played. */
export interface PlayCheck {
  available: boolean;
  reason: string | null; // why not, when not available
  checkpoint: string | null; // the checkpoint that would play
  num_envs: number | null;
  warning: string | null; // the difference the last render of the checkpoint recorded, one sentence
}

/** `GET /api/server/status`: `systemctl --user status` of the service, with the latest log lines. */
export interface ServerStatus {
  unit: string | null; // null when the server was started by hand; then `text` says so
  text: string;
  render?: RenderStatus; // absent from a server older than this page
}

/** A row of `GET /api/runs`: `columns` maps each requested column to its value, null where the
 * run has none. Columns: `config:<key>`, and per scalar tag `scalar:<tag>` (latest value),
 * `scalar_max:<tag>`, `scalar_min:<tag>`, `scalar_mean:<tag>` (mean of the last 100 points). */
export interface Run extends RunRecord {
  columns: Record<string, unknown>;
}

export interface RewardTerm {
  name: string;
  weight: number | null;
  func: string | null;
  params: Record<string, unknown>;
}

/** A video or an image of a run: one file of a checkpoint group. */
export interface Visualization {
  name: string; // the file's name
  kind: "video" | "image";
}

/** The visualizations of one checkpoint of a run, rendered into a folder of their own, or (`iteration`
 * null) the files put directly in the run's visualization folder: "Other visualizations". See
 * `lib/checkpointGroups.ts`; not to be confused with the playback controls of `useVideoGroup`. */
export interface CheckpointGroup {
  iteration: number | null;
  checkpoint: string | null; // the checkpoint's file name; null for the own files
  latest: boolean; // only the group of the run's newest checkpoint; no group while that checkpoint has no visualizations yet
  dir: string; // the group's folder
  visualizations: Visualization[]; // a checkpoint's overviews first, then by name
  note: string | null; // how the termination terms differed when the visualizations were made
}

/** `GET /api/run`. */
export interface RunDetail extends RunRecord {
  reward_terms: RewardTerm[];
  visualization_groups: CheckpointGroup[]; // newest iteration first, the own files last (only when there are any)
  visualization_dir: string; // the run's visualization folder
  effective_baseline: string | null;
}

export interface Keys {
  config_keys: string[];
  scalar_tags: string[];
}

export interface Group {
  id: number;
  name: string;
  description: string;
  parent_id: number | null; // null: at the top
}

/** A sweep's place in the group tree and its description; `group_id` null: at the top. */
export interface SweepRow {
  name: string;
  group_id: number | null;
  description: string;
  takeaway: string; // what the sweep found, Markdown
}

export interface Tag {
  name: string;
  count: number;
}

export interface Settings {
  table_columns: string[];
  pinned_curves: string[];
  pinned_config_keys: string[];
  diff_ignore_keys: string[];
  config_key_renames: KeyRename[];
  config_key_defaults: KeyDefault[];
  project_groups: ProjectGroup[];
}

/** A group of projects in the sidebar, made by hand; groups nest (`parent`, null: the top level).
 * A project is in at most one group (see `src/tracker/project_groups.py`, `lib/projectTree.ts`). */
export interface ProjectGroup {
  id: number;
  name: string;
  parent: number | null;
  projects: string[];
}

/** A config key the training code renamed: runs with `old` are compared as if it were `new`. Both
 * are exact keys, or both end in `.*` for every key under a prefix (see `src/tracker/key_changes.py`). */
export interface KeyRename {
  old: string;
  new: string;
}

/** The renamed and added config keys the lab code records (`[lab] key_changes` in config.toml);
 * the settings' lists add to them and win. `file` is null when config.toml names no record. */
export interface LabKeyChanges {
  file: string | null;
  renames: KeyRename[];
  defaults: KeyDefault[];
  files: string[]; // the files read: the record in the lab checkout and in its other worktrees
  problems: string[]; // files or entries left out, and why
}

/** A config key the training code added: runs without it count as having `value`, in projects
 * where some run has the key. */
export interface KeyDefault {
  key: string;
  value: unknown;
}

export interface ExperimentBaseline {
  source: string;
  experiment: string; // shown as "Project" in the UI
  run_id: string;
}

export interface SourceSyncState {
  source: string;
  kind: string; // "ssh" | "local"
  last_attempt: number | null; // unix seconds
  last_success: number | null;
  last_error: string | null;
  last_warning: string | null; // the sync succeeded, but a side step failed
}

export interface SyncStatus {
  running: boolean;
  next_run: string; // ISO with UTC offset
  sources: SourceSyncState[];
}

export interface ScalarSeries {
  steps: number[];
  wall_times: (number | null)[]; // unix seconds
  values: (number | null)[];
}

/** `GET /api/scalars`: {run_id: {tag: series}}. Tags a run lacks are left out. */
export type ScalarData = Record<string, Record<string, ScalarSeries>>;

export interface JobLogTail {
  job_id: string | null;
  text: string;
}

export interface FileDiff {
  path: string;
  diff: string; // the file's part of the patch, from its `diff --git` line
}

export interface RepoCode {
  path: string; // relative to the root repo ("." for it); a logged diff gives the repo's folder name
  remote: string | null;
  branch: string | null; // null on a detached HEAD or when unknown
  base: string; // the commit the diffs apply to
  base_ref: string | null; // e.g. "origin/main"
  head: string;
  files: FileDiff[];
}

/** `GET /api/run/code`. "snapshot": every repo's whole working tree (`code-snapshot`).
 * "logged_diff": the tracked changes of the repos the training library logged; untracked files
 * and other repos are missing. */
export interface RunCode {
  kind: "snapshot" | "logged_diff";
  id: string | null;
  created: string | null; // ISO time
  dir: string; // the folder the code was read from
  repos: RepoCode[];
}

/** A config key where a run differs from its reference (see `RunDiff`); either side can be
 * `MISSING`. */
export interface DiffRow {
  key: string;
  baseline: unknown; // the baseline run's value, or the most common value
  value: unknown;
  subtree?: string; // the section only one side has that the row is folded into (see `DiffFold`)
  moved?: boolean; // the values are one file in two places (same last path parts)
}

/** Sections under `key` that only some of the compared configs have (an observation term switched
 * on in one, off or left out in the other): the rows inside them have `subtree` set and are shown
 * as this one line. Each side lists the last key part of the sections it has. */
export interface DiffFold {
  key: string; // the sections' parent; "" at the top
  baseline: string[];
  value: string[];
}

/** `GET /api/run/diff`. `reference`: "run" compares with the baseline run `baseline`; "common"
 * (no baseline) with the most common value of each key among the `reference_runs` runs of the
 * run's experiment; null when there is no baseline and the run is alone in its experiment (no
 * rows). */
export interface RunDiff {
  baseline: string | null;
  reference: "run" | "common" | null;
  reference_runs: number;
  rows: DiffRow[];
  folds: DiffFold[];
  sections: DiffSection[];
}

/** A section (a key prefix of rows shown) one side uses and the other does not: not used means
 * every key under it is None or missing, such as a feature switched off. */
export interface DiffSection {
  key: string;
  baseline: boolean; // whether the reference uses it
  value: boolean; // whether the run uses it
}

/** A config key whose values are not the same across the compared runs. */
export interface CompareDiffRow {
  key: string;
  values: Record<string, unknown>; // run_id -> value or MISSING
  subtree?: string; // as in `DiffRow`
  moved?: boolean;
}

/** As `DiffFold`, with the sections each run has, by run ID. */
export interface CompareDiffFold {
  key: string;
  values: Record<string, string[]>;
}

/** `GET /api/compare/diff`. */
export interface CompareDiff {
  rows: CompareDiffRow[];
  folds: CompareDiffFold[];
  sections: CompareDiffSection[];
}

/** As `DiffSection`, with whether each run uses it, by run ID. */
export interface CompareDiffSection {
  key: string;
  values: Record<string, boolean>;
}
