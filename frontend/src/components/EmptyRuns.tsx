import { errorText } from "../api/client";
import { useStartSync, useSyncStatus } from "../api/hooks";

/** The Runs page's message when the index has no runs, by what the sync status says: no sources
 * configured, a source whose last sync failed (its error, and "Sync now"), a sync or index build
 * running (the runs appear when it is done), or just not synced yet. */
export function EmptyRuns() {
  const status = useSyncStatus();
  const startSync = useStartSync();
  const sources = status.data?.sources;

  if (sources?.length === 0) {
    return (
      <div className="message">
        No sources are configured. Add a <code>[[sources]]</code> block to the config file, then restart the server.
      </div>
    );
  }
  const failed = (sources ?? []).filter((s) => s.last_error !== null);
  if (failed.length > 0) {
    const busy = status.data!.running || startSync.isPending;
    return (
      <div className="message">
        {failed.map((s) => (
          <p key={s.source} className="error">
            The last sync of {s.source} failed: {s.last_error}
          </p>
        ))}
        {startSync.isError && <p className="error">Sync failed to start: {errorText(startSync.error)}</p>}
        <button className="button" disabled={busy} onClick={() => startSync.mutate()}>
          {busy ? "Updating…" : "Sync now"}
        </button>
      </div>
    );
  }
  if (status.data?.running) {
    return <div className="message">The index is being built. The runs appear here when it is done.</div>;
  }
  return <div className="message">No runs are indexed yet. Press “Sync now” at the top right to fetch them.</div>;
}
