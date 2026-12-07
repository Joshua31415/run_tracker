import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { usePlayCheck, usePlayStatus, useRuns, useStopPlayback } from "../api/hooks";
import type { PlayStatus as Status } from "../api/types";
import { useCapabilities } from "../api/useCapabilities";
import { useErrorLine, withFeedback } from "../lib/feedback";
import { formatUnixTime, plural, runUrl } from "../lib/format";
import { runLabels } from "../lib/runLabels";
import { ErrorLine } from "./ErrorLine";
import "./PlayStatus.css";

const NO_COLUMNS: string[] = [];

// The failed playback dismissed last (`<run ID> <started_at>`), kept across reloads. Where storage
// is blocked, a dismissal lasts until the page is reloaded.
const DISMISSED_KEY = "tracker.dismissedPlayback";

function storedDismissed(): string | null {
  try {
    return globalThis.localStorage.getItem(DISMISSED_KEY);
  } catch {
    return null;
  }
}

function storeDismissed(playback: string) {
  try {
    globalThis.localStorage.setItem(DISMISSED_KEY, playback);
  } catch {
    // storage blocked or full: kept in memory only
  }
}

/** The run's label (see `runLabels`), or its ID when it is not in the runs list. */
function useRunLabel(runId: string): string {
  const runs = useRuns(NO_COLUMNS);
  return useMemo(() => runLabels(runs.data ?? []).get(runId) ?? runId, [runs.data, runId]);
}

/** A line under the header of every page while a policy plays in the lab ("Run policy"): which
 * run, in what (the install's `play_target`, e.g. Isaac Lab), since when, and "Stop". After a
 * playback that failed: when it ended and the last lines of its log, until dismissed (until the
 * next playback; also after a reload). Nothing otherwise, also when "Run policy" is switched off or
 * the status could not be loaded (the "Run policy" button says why). */
export function PlayStatus() {
  const status = usePlayStatus();
  const [dismissed, setDismissed] = useState(storedDismissed); // the failed playback dismissed
  const data = status.data;
  if (status.isError || !data?.enabled || data.run_id === null) return null; // after a failed refetch too
  if (data.running) return <Playing status={data} runId={data.run_id} />;
  const playback = `${data.run_id} ${data.started_at}`;
  if (data.error === null || dismissed === playback) return null;
  const dismiss = () => {
    setDismissed(playback);
    storeDismissed(playback);
  };
  return <Failed runId={data.run_id} endedAt={data.ended_at} error={data.error} onDismiss={dismiss} />;
}

function Playing({ status, runId }: { status: Status; runId: string }) {
  const label = useRunLabel(runId);
  const { playTarget } = useCapabilities(); // a generic word while it loads
  const check = usePlayCheck(runId, status.checkpoint ?? undefined); // for its warning
  const stop = useStopPlayback();
  const feedback = useErrorLine();
  const envs = status.num_envs === null ? null : plural(status.num_envs, "env");
  const details = [status.checkpoint, envs].filter((d) => d !== null);
  const warning = check.data?.warning;
  return (
    <div className="play-status" role="status" aria-label="Playback">
      <span>
        ▶ Playing <Link to={runUrl(runId)}>{label}</Link> in {playTarget} on the desktop's screen since{" "}
        {formatUnixTime(status.started_at)}
        {details.length > 0 && ` (${details.join(", ")})`}
      </span>
      {warning && <span className="play-status-warning">⚠ {warning}</span>}
      <span className="spacer" />
      <ErrorLine error={feedback.error} onDismiss={feedback.clear} />
      <button className="button" disabled={stop.isPending} onClick={() => withFeedback(stop.mutateAsync(), feedback)}>
        Stop
      </button>
    </div>
  );
}

interface FailedProps {
  runId: string;
  endedAt: number | null;
  error: string;
  onDismiss: () => void;
}

function Failed({ runId, endedAt, error, onDismiss }: FailedProps) {
  const label = useRunLabel(runId);
  return (
    <div className="play-status failed" role="status" aria-label="Playback">
      <div className="play-status-row">
        <span className="play-status-error">
          The playback of <Link to={runUrl(runId)}>{label}</Link> ended with an error
          {endedAt !== null && ` at ${formatUnixTime(endedAt)}`}.
        </span>
        <span className="spacer" />
        <button className="button" onClick={onDismiss}>
          Dismiss
        </button>
      </div>
      <pre className="play-status-log">{error}</pre>
    </div>
  );
}
