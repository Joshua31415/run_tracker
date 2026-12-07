import { useEffect, useRef } from "react";
import { errorText } from "../api/client";
import { useJobLog } from "../api/hooks";
import { Panel } from "../components/Panel";
import "./JobLogPanel.css";

interface Props {
  runId: string;
  jobId: string | null; // the run's job, when the index knows it
  label: string; // the source's name for its job system ("Slurm": "Slurm log")
}

/** The end of the run's job log, scrolled to the last line. */
export function JobLogPanel({ runId, jobId, label }: Props) {
  const log = useJobLog(runId);
  const box = useRef<HTMLPreElement>(null);

  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [log.data]);

  const found = log.data !== undefined && log.data.job_id !== null; // the server sends no job when it has no log
  const job = log.data?.job_id ?? jobId;
  return (
    <Panel title={job === null ? `${label} log` : `${label} log · job ${job}`} className="job-log-panel">
      {log.isPending && <div className="muted">Loading…</div>}
      {log.isError && <div className="message error">Could not load the {label} log: {errorText(log.error)}</div>}
      {log.data && !found && (
        <div className="muted">{job === null ? `No ${label} log matched this run` : `The log of job ${job} is not in the mirror.`}</div>
      )}
      {log.data && found && (
        <pre className="job-log" ref={box}>
          {log.data.text}
        </pre>
      )}
    </Panel>
  );
}
