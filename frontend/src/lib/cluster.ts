/** Helpers of the Cluster page. */

import type { Run } from "../api/types";

/** A GPU model or `<n>× <model>` without the vendor and brand prefixes Slurm names carry:
 * `1× nvidia_geforce_rtx_4090` → `1× rtx_4090`. */
export function gpuLabel(gpus: string): string {
  return gpus.replace(/nvidia_/g, "").replace(/geforce_/g, "");
}

/** The run trained by Slurm job `jobId` (as the sync matched it); null when none is known. */
export function runIdForJob(jobId: string, runs: readonly Run[]): string | null {
  return runs.find((r) => r.job_id === jobId)?.run_id ?? null;
}

/** A unix time as the local clock time, e.g. `14:02:31`. */
export function clockTime(seconds: number): string {
  return new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}
