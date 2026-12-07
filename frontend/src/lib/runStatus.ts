/** How a run's status is shown. The rules that set it are in `src/tracker/status.py`. */

import type { RunStatus } from "../api/types";

// In the order the sidebar lists them.
const STATUS: Record<RunStatus, { label: string; hint: string }> = {
  running: { label: "running", hint: "The run wrote training data shortly before the last sync." },
  finished: { label: "finished", hint: "The run reached its last iteration, or its job ended without an error." },
  failed: { label: "failed", hint: "The run's job ended with an error." },
  timeout: { label: "timed out", hint: "The scheduler ended the job at its time limit, before the last iteration." },
  cancelled: { label: "cancelled", hint: "The run's job was cancelled." },
  stopped: { label: "stopped early", hint: "The run ended before its last iteration; the reason is not known." },
  unknown: { label: "unknown", hint: "Not enough is known about the run to tell." },
};

// A status this page does not know yet (a newer server) is shown as it is.
export const statusLabel = (status: RunStatus): string => STATUS[status]?.label ?? status;
/** The status explained. `launcherLabel` is the runs' name for their job system ("Slurm"), named
 * where the job system decided (a timeout); null: "The scheduler". */
export function statusHint(status: RunStatus, launcherLabel: string | null = null): string {
  const hint = STATUS[status]?.hint ?? "";
  return status === "timeout" && launcherLabel !== null ? hint.replace(/^The scheduler/, launcherLabel) : hint;
}

const ORDER = Object.keys(STATUS);

/** The distinct statuses of `statuses`, known ones in a fixed order (running, finished, failed,
 * ...), then any others by name. */
export function sortStatuses(statuses: Iterable<RunStatus>): RunStatus[] {
  const rank = (s: string) => (ORDER.includes(s) ? ORDER.indexOf(s) : ORDER.length);
  return [...new Set(statuses)].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
}
