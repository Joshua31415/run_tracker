/** What the header and the server status panel say about the render and the evaluations after it. */

import type { RenderProgress, RenderStatus } from "../api/types";
import { formatUnixTime, plural } from "./format";

/** The last part of a run ID: its folder name. */
const runName = (runId: string) => runId.split("/").pop() ?? runId;

export interface RenderBar {
  fraction: number; // 0..1 of the checkpoints of the running step (rendering, then evaluating) done
  label: string; // e.g. "Rendering 7 of 15 checkpoints" or "Evaluating 3 of 20 checkpoints"
  detail: string; // the counts of both steps, as sentences
  activity: string; // what is being done to `runs`: "Rendering now" or "Evaluating now"
  runs: string[]; // folder names of the runs being rendered or evaluated now
}

const failedText = (failed: number) => (failed > 0 ? `, ${failed} failed` : "");

/** What the renders of `p` gave, e.g. "14 of 15 checkpoints rendered, 1 failed, 110 visualizations". */
const rendered = (p: RenderProgress) =>
  `${p.done - p.failed} of ${plural(p.total, "checkpoint")} rendered${failedText(p.failed)}, ${plural(p.visualizations_done, "visualization")}`;

/** What the evaluations of `p` gave, e.g. "19 of 20 checkpoints evaluated, 1 failed". */
const evaluated = (p: RenderProgress) => {
  const failed = p.evaluations_failed ?? 0;
  return `${(p.evaluations_done ?? 0) - failed} of ${plural(p.evaluations_total ?? 0, "checkpoint")} evaluated${failedText(failed)}`;
};

/** The progress bar of the running render; null when none runs. While the render still works out
 * what to do, there is no progress yet: the bar is empty. Once the renders are done the bar starts
 * again for the evaluations. */
export function renderBar(status: RenderStatus | undefined): RenderBar | null {
  if (!status?.running) return null;
  const p = status.progress;
  if (p === null || p.finished_at !== null) {
    return { fraction: 0, label: "Rendering…", detail: "The render is starting.", activity: "", runs: [] };
  }
  const started = `Started ${formatUnixTime(p.started_at)}.`;
  const evaluations = p.evaluations_total ?? 0;
  if (evaluations > 0) {
    const done = p.evaluations_done ?? 0;
    return {
      fraction: done / evaluations,
      label: `Evaluating ${Math.min(done + 1, evaluations)} of ${plural(evaluations, "checkpoint")}`,
      detail: `${p.total > 0 ? `${rendered(p)}. ` : ""}${evaluated(p)} so far. ${started}`,
      activity: "Evaluating now",
      runs: (p.evaluating ?? []).map(runName),
    };
  }
  const failed = p.failed > 0 ? ` ${p.failed} failed.` : "";
  return {
    fraction: p.total > 0 ? p.done / p.total : 0,
    label: `Rendering ${Math.min(p.done + 1, p.total)} of ${plural(p.total, "checkpoint")}`,
    detail: `${p.done} of ${plural(p.total, "checkpoint")} done, ${p.visualizations_done} of ${plural(p.visualizations_total, "visualization")}.${failed} The evaluations follow. ${started}`,
    activity: "Rendering now",
    runs: p.current.map(runName),
  };
}

/** One line on the render for the server status panel. */
export function renderSummary(status: RenderStatus | undefined): string {
  if (status === undefined) return "";
  if (!status.enabled) return "Rendering is switched off (no [render] section in config.toml).";
  const bar = renderBar(status);
  if (bar !== null) {
    const now = bar.runs.length > 0 ? ` ${bar.activity}: ${bar.runs.join(", ")}.` : "";
    return `Render: running. ${bar.detail}${now}`;
  }
  const p = status.progress;
  if (p === null) return "Render: not running; none has run yet.";
  const evaluations = p.evaluations_total ?? 0;
  if (p.finished_at === null) {
    const after = evaluations > 0
      ? `evaluating ${p.evaluations_done ?? 0} of ${plural(evaluations, "checkpoint")}`
      : `${p.done} of ${plural(p.total, "checkpoint")}`;
    return `Render: not running. The last one (started ${formatUnixTime(p.started_at)}) was stopped after ${after}.`;
  }
  if (p.total === 0 && evaluations === 0) {
    return `Render: not running. The last one (${formatUnixTime(p.finished_at)}) found nothing to render.`;
  }
  const parts = [...(p.total > 0 ? [rendered(p)] : []), ...(evaluations > 0 ? [evaluated(p)] : [])];
  return `Render: not running. The last one finished ${formatUnixTime(p.finished_at)}: ${parts.join("; ")}.`;
}
