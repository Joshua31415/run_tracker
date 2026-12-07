/** What this install has and how it names things (`features`, `sources` and `terms` of
 * `GET /api/server/info`), read from the server info query (`useServerInfo`: one request shared by
 * all, asked again on window focus and every 60 s). While it loads, and after it failed to, nothing
 * optional is shown and the words are generic ones: no job log panel, no "Open folder", no render
 * element in the header. */

import { useMemo } from "react";
import { useServerInfo } from "./queries";
import type { ServerFeatures, ServerInfo, SourceInfo } from "./types";

const DEFAULT_STEP = "iteration"; // a run format's step word when it names none (`RunFormatAdapter.step_name`)
const MIXED_STEP = "step"; // runs of sources with different step words, side by side
const DEFAULT_PLAY_TARGET = "the simulator";

/** What one source has and how it names things. */
export interface SourceCapabilities {
  jobLog: boolean; // its runs have a job log panel
  launcherLabel: string | null; // its name for its job system ("Slurm"); null without a launcher or while unknown
  step: string; // what one step of its runs is called, lower case
}

export interface Capabilities {
  pending: boolean; // the server info is still loading (not failed)
  features: ServerFeatures;
  playTarget: string; // what "Run policy" plays in
  sources: SourceInfo[];
  source: (name: string) => SourceCapabilities; // a source the server did not name gets the defaults
}

const NO_FEATURES: ServerFeatures = {
  render: false,
  play: false,
  describe: false,
  desktop: false,
  chat: false,
  render_fix: false,
};

/** The capabilities in `info`, an answer that may lack fields (an older server); undefined: none known. */
export function capabilitiesOf(info: Partial<ServerInfo> | undefined, pending = false): Capabilities {
  const sources = info?.sources ?? [];
  const labels = info?.terms?.launcher_label ?? {};
  const byName = new Map(sources.map((s) => [s.name, s]));
  return {
    pending,
    features: { ...NO_FEATURES, ...info?.features },
    playTarget: info?.terms?.play_target || DEFAULT_PLAY_TARGET,
    sources,
    source: (name) => {
      const found = byName.get(name);
      return {
        jobLog: found?.job_log ?? false,
        launcherLabel: labels[name] ?? null,
        step: found?.step || DEFAULT_STEP,
      };
    },
  };
}

/** The install's capabilities (see the top of this file). */
export function useCapabilities(): Capabilities {
  const info = useServerInfo();
  return useMemo(() => capabilitiesOf(info.data, info.isPending), [info.data, info.isPending]);
}

/** The step word of runs of `sources`: theirs when they all share one, "step" when they differ,
 * "iteration" for none. */
export function stepWord(caps: Capabilities, sources: Iterable<string>): string {
  const words = new Set([...sources].map((name) => caps.source(name).step));
  if (words.size === 0) return DEFAULT_STEP;
  return words.size === 1 ? [...words][0] : MIXED_STEP;
}

/** The name for the job system shared by all of `sources`; null when they name it differently, one
 * of them has no launcher, or there are none. */
export function launcherLabelOf(caps: Capabilities, sources: Iterable<string>): string | null {
  const labels = new Set([...sources].map((name) => caps.source(name).launcherLabel));
  const [only] = labels;
  return labels.size === 1 ? only : null;
}
