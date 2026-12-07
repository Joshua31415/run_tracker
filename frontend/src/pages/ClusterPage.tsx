import { Link } from "react-router-dom";
import { errorText } from "../api/client";
import { useCluster, useClusterShare, useRefreshCluster, useRuns } from "../api/hooks";
import type { ClusterStatus, QueueAnswer, QueueJob, Run, ShareAnswer } from "../api/types";
import { clockTime, gpuLabel, runIdForJob } from "../lib/cluster";
import { formatStarted, runUrl } from "../lib/format";
import { usePageTitle } from "../lib/pageTitle";
import "./ClusterPage.css";

const DASH = "—";

function startText(job: QueueJob): string {
  if (job.start === null) return DASH;
  return job.state === "PENDING" ? `est. ${formatStarted(job.start)}` : formatStarted(job.start);
}

function JobsTable({ jobs, runs }: { jobs: QueueJob[]; runs: readonly Run[] }) {
  if (jobs.length === 0) return <p className="message">No jobs in the queue.</p>;
  return (
    <table className="cluster-table">
      <thead>
        <tr>
          <th>Job ID</th>
          <th>Name</th>
          <th>State</th>
          <th>Time / limit</th>
          <th>Partition</th>
          <th>CPUs</th>
          <th>Memory</th>
          <th>GPUs</th>
          <th>Reason</th>
          <th>Submitted</th>
          <th>Start</th>
        </tr>
      </thead>
      <tbody>
        {jobs.map((job) => {
          const runId = runIdForJob(job.job_id, runs);
          return (
            <tr key={job.job_id}>
              <td className="cluster-mono">{runId !== null ? <Link to={runUrl(runId)}>{job.job_id}</Link> : job.job_id}</td>
              <td>{job.name}</td>
              <td className={job.state === "PENDING" ? "muted" : undefined}>{job.state}</td>
              <td className="cluster-mono">
                {job.time_used} / {job.time_limit}
              </td>
              <td>{job.partition}</td>
              <td className="cluster-num">{job.cpus ?? DASH}</td>
              <td className="cluster-num">{job.memory ?? DASH}</td>
              <td>{job.gpus !== null ? gpuLabel(job.gpus) : DASH}</td>
              <td>{job.reason ?? DASH}</td>
              <td>{formatStarted(job.submitted)}</td>
              <td>{startText(job)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** What the share request gave for one source: not answered yet, failed as a request, or an answer. */
type ShareState = { pending: true } | { pending: false; error: Error } | { pending: false; error: null; answer: ShareAnswer | undefined };

/** The share's text, or why there is none. An answer with no text, no error and no time is the
 * server saying the source's launcher has no share command: nothing to show then. */
function ShareSection({ share }: { share: ShareState }) {
  let body;
  if (share.pending) {
    body = <p className="muted">Reading the share…</p>;
  } else if (share.error !== null) {
    body = <p className="muted">Could not read the share: {errorText(share.error)}</p>;
  } else if (share.answer === undefined || (share.answer.text === null && share.answer.error === null)) {
    return null;
  } else if (share.answer.text !== null) {
    body = <pre className="cluster-share">{share.answer.text}</pre>;
  } else {
    body = <p className="muted">Could not read the share: {share.answer.error}</p>;
  }
  return (
    <section>
      <h3 className="cluster-heading">Share</h3>
      {body}
    </section>
  );
}

function ClusterState({ status, share }: { status: ClusterStatus; share: ShareState }) {
  return (
    <div className="cluster-columns">
      <section>
        <h3 className="cluster-heading">Free GPUs</h3>
        <table className="cluster-table">
          <thead>
            <tr>
              <th>Model</th>
              <th className="cluster-num">Free</th>
              <th className="cluster-num">Total</th>
            </tr>
          </thead>
          <tbody>
            {status.gpus.map((gpu) => (
              <tr key={gpu.model} className={gpu.free === 0 ? "muted" : undefined}>
                <td>{gpuLabel(gpu.model)}</td>
                <td className="cluster-num">{gpu.free}</td>
                <td className="cluster-num">{gpu.total}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted cluster-note">Cluster-wide; some partitions are only open to their shareholders.</p>
      </section>
      <section>
        <h3 className="cluster-heading">Fairshare</h3>
        <table className="cluster-table">
          <tbody>
            {status.fairshare.map((row) => (
              <tr key={row.account}>
                <td>{row.account}</td>
                <td className="cluster-num">{row.fairshare.toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <ShareSection share={share} />
    </div>
  );
}

function SourceSection({
  answer,
  share,
  runs,
  refresh,
  refreshing,
}: {
  answer: QueueAnswer;
  share: ShareState;
  runs: readonly Run[];
  refresh: () => void;
  refreshing: boolean;
}) {
  const { source, status, error, fetched_at } = answer;
  return (
    <section className="cluster-source">
      <div className="toolbar">
        <h2 className="cluster-title">{source}</h2>
        {fetched_at !== null && <span className="muted">updated {clockTime(fetched_at)}</span>}
        <button onClick={refresh} disabled={refreshing}>
          {refreshing ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      {error !== null && (
        <div className="message error">
          Could not reach {source}: {error}
          {status !== null && fetched_at !== null && ` Showing the state from ${clockTime(fetched_at)}.`}
        </div>
      )}
      {status?.warnings.map((w) => (
        <p key={w} className="muted cluster-warning">
          {w}
        </p>
      ))}
      {status !== null && (
        <>
          <h3 className="cluster-heading">My jobs</h3>
          <JobsTable jobs={status.jobs} runs={runs} />
          <ClusterState status={status} share={share} />
        </>
      )}
    </section>
  );
}

/** `/cluster`: per cluster source, the user's jobs in the queue, the free GPUs per model, the
 * fairshare and the share, asked from the host live (refreshed every 30 s while shown). */
export function ClusterPage() {
  const cluster = useCluster();
  const shares = useClusterShare();
  const runs = useRuns([]);
  const refresh = useRefreshCluster();
  usePageTitle("Cluster");

  const shareState = (source: string): ShareState => {
    if (shares.isError) return { pending: false, error: shares.error };
    if (shares.data === undefined) return { pending: true };
    return { pending: false, error: null, answer: shares.data.find((s) => s.source === source) };
  };

  return (
    <main className="page cluster-page">
      {cluster.isPending && <div className="message">Asking the cluster…</div>}
      {cluster.isError && <div className="message error">Could not load the cluster: {errorText(cluster.error)}</div>}
      {refresh.isError && <div className="message error">Could not refresh: {errorText(refresh.error)}</div>}
      {cluster.data?.length === 0 && <div className="message">No source reports a cluster queue.</div>}
      {cluster.data?.map((answer) => (
        <SourceSection
          key={answer.source}
          answer={answer}
          share={shareState(answer.source)}
          runs={runs.data ?? []}
          refresh={() => refresh.mutate()}
          refreshing={refresh.isPending}
        />
      ))}
    </main>
  );
}
