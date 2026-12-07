/** Server answers for component tests. */

import type {
  CheckpointGroup,
  DescribeStatus,
  ExperimentDescription,
  PlayCheck,
  PlayStatus,
  Run,
  RunDetail,
  RunRecord,
  ServerInfo,
  Settings,
} from "../api/types";
import type { Routes } from "./fakeApi";

function runRecord(id: string, displayName: string): RunRecord {
  const [source, experiment, dirName] = id.split("/");
  return {
    run_id: id,
    source,
    experiment,
    dir_name: dirName,
    run_name: displayName,
    display_name: displayName,
    started: "2026-11-18T10:00:00",
    status: "finished",
    status_as_of: null,
    last_iteration: 100,
    max_iterations: 100,
    scalar_tags: [],
    visualization_count: 0,
    job_id: null,
    sweep: null,
    sweep_by_hand: false,
    sweep_description: null,
    error: null,
    annotations: { favorite: false, hidden: false, note: "", baseline_run_id: null, tags: [], viewed: false },
    local: false, deletable: true,
    description: null,
  };
}

export function runDetail(id: string, displayName: string): RunDetail {
  return { ...runRecord(id, displayName), reward_terms: [], visualization_groups: [], visualization_dir: "/videos", effective_baseline: null };
}

/** The visualizations `names` of iteration `iteration` (null: the run's own files), not the latest,
 * unless `change` says otherwise. A `.png` name is an image, any other a video. */
export function checkpointGroup(
  iteration: number | null,
  names: string[],
  change: Partial<CheckpointGroup> = {},
): CheckpointGroup {
  return {
    iteration,
    checkpoint: iteration === null ? null : `model_${iteration}.pt`,
    latest: false,
    dir: iteration === null ? "/videos" : `/videos/iter_${String(iteration).padStart(6, "0")}`,
    visualizations: names.map((name) => ({ name, kind: name.endsWith(".png") ? "image" : "video" })),
    note: null,
    ...change,
  };
}

export function runRow(id: string, displayName: string): Run {
  return { ...runRecord(id, displayName), columns: {} };
}

export const settings: Settings = {
  table_columns: [],
  pinned_curves: [],
  pinned_config_keys: [],
  diff_ignore_keys: [],
  config_key_renames: [],
  config_key_defaults: [],
  project_groups: [],
};

/** The playback status: nothing plays and nothing failed, unless `change` says otherwise. */
export function playStatus(change: Partial<PlayStatus> = {}): PlayStatus {
  return {
    enabled: true,
    reason: null,
    running: false,
    run_id: null,
    checkpoint: null,
    num_envs: null,
    started_at: null,
    ended_at: null,
    error: null,
    ...change,
  };
}

/** The describer: on and idle, never ran, unless `change` says otherwise. */
export function describeStatus(change: Partial<DescribeStatus> = {}): DescribeStatus {
  return { enabled: true, running: false, experiment: null, finished_at: null, ...change };
}

/** A summary written without error, unless `change` says otherwise. */
export function experimentDescription(experiment: string, change: Partial<ExperimentDescription> = {}): ExperimentDescription {
  const at = 1_795_590_000;
  return { experiment, summary: "", model: "opus", generated_at: at, attempted_at: at, error: null, ...change };
}

/** A run that can be played, unless `change` says otherwise. */
export function playCheck(change: Partial<PlayCheck> = {}): PlayCheck {
  return { available: true, reason: null, checkpoint: "model_100.pt", num_envs: 8, warning: null, ...change };
}

/** The server info of the current install: the ssh source grid with the `jobs` launcher
 * ("Slurm"), which has a job log and a Cluster page, and the local source "local" without a
 * launcher; RSL-RL runs ("iteration"); rendering and "Run policy" on, run descriptions off; a
 * desktop with a display. Changed where `change` says. */
export function serverInfo(change: Partial<ServerInfo> = {}): ServerInfo {
  return {
    started_at: 1,
    restartable: true,
    unit: "experiment-tracker.service",
    trash_keep_days: 7,
    cluster_sources: ["grid"],
    features: { render: true, play: true, describe: false, desktop: true, chat: false, render_fix: false },
    sources: [
      { name: "grid", kind: "ssh", launcher: "jobs", job_log: true, cluster: true, sweeps_from_jobs: true, step: "iteration" },
      { name: "local", kind: "local", launcher: null, job_log: false, cluster: false, sweeps_from_jobs: false, step: "iteration" },
    ],
    terms: { play_target: "Isaac Lab", launcher_label: { grid: "Slurm" } },
    ...change,
  };
}

/** The server info of an install with nothing optional: one local source "local" without a
 * launcher, no rendering, "Run policy" or descriptions, no desktop, started by hand. Its runs'
 * step is called `step` ("iteration" for RSL-RL), and it plays in `playTarget`. */
export function bareServerInfo(step = "iteration", playTarget = "Isaac Lab"): ServerInfo {
  return {
    started_at: 1,
    restartable: false,
    unit: null,
    trash_keep_days: 7,
    cluster_sources: [],
    features: { render: false, play: false, describe: false, desktop: false, chat: false, render_fix: false },
    sources: [{ name: "local", kind: "local", launcher: null, job_log: false, cluster: false, sweeps_from_jobs: false, step }],
    terms: { play_target: playTarget, launcher_label: {} },
  };
}

/** Everything a page asks for besides its own data, answered with empty lists; the server info is
 * that of the current install (`serverInfo`). */
export function baseRoutes(): Routes {
  return {
    "/settings": () => settings,
    "/key-changes/lab": () => ({ file: null, renames: [], defaults: [], files: [], problems: [] }),
    "/runs": () => ({ runs: [] }),
    "/groups": () => [],
    "/sweeps": () => [],
    "/tags": () => [],
    "/keys": () => ({ config_keys: [], scalar_tags: [] }),
    "/experiment/baselines": () => [],
    "/runs/deleted": () => [],
    "/server/info": () => serverInfo(),
    "/run/diff": () => ({ baseline: null, reference: null, reference_runs: 0, folds: [], sections: [], rows: [] }),
    "/compare/diff": () => ({ folds: [], sections: [], rows: [] }),
    "/run/config": () => ({ config: {} }),
    "/run/job_log": () => ({ job_id: null, text: "" }),
    "/run/code": () => ({ code: null }),
    "/scalars": () => ({}),
    "/play/status": () => playStatus(),
    "/play/check": () => playCheck(),
    "/describe/status": () => describeStatus(),
  };
}
