import type { RunStatus } from "../api/types";
import { formatUnixTime } from "../lib/format";
import { statusHint, statusLabel } from "../lib/runStatus";
import "./StatusBadge.css";

interface Props {
  status: RunStatus;
  asOf: number | null;
  launcherLabel: string | null; // the run's source's name for its job system (see `statusHint`)
}

/** The run's status with a colored dot; hovering explains it and shows the time it was derived for. */
export function StatusBadge({ status, asOf, launcherLabel }: Props) {
  return (
    <span className={`status status-${status}`} title={`${statusHint(status, launcherLabel)} As of ${formatUnixTime(asOf)}.`}>
      <span className="status-dot" />
      {statusLabel(status)}
    </span>
  );
}
