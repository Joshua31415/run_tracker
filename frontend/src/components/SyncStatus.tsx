import { errorText } from "../api/client";
import { useStartSync, useSyncStatus } from "../api/hooks";
import type { SourceSyncState } from "../api/types";
import { formatUnixTime } from "../lib/format";
import "./SyncStatus.css";

function SourceLine({ state }: { state: SourceSyncState }) {
  return (
    <span className="sync-source" title={`last attempt ${formatUnixTime(state.last_attempt)}`}>
      <span className="name">{state.source}</span>
      {state.last_success === null ? "never synced" : `last synced ${formatUnixTime(state.last_success)}`}
      {/* The sync succeeded, but a side step failed: a mark, the text in its tooltip. */}
      {state.last_warning && (
        <span className="sync-warning" title={state.last_warning}>
          ⚠
        </span>
      )}
      {/* The error can be long ssh/rsync output: its start is shown, all of it in the tooltip. */}
      {state.last_error !== null && (
        <span className="error sync-error" title={state.last_error}>
          sync failed: {state.last_error}
        </span>
      )}
    </span>
  );
}

/** Per source the last successful sync, a warning or the error, and "Sync now". */
export function SyncStatus() {
  const status = useSyncStatus();
  const startSync = useStartSync();

  if (status.isError) {
    return (
      <div className="sync-status">
        <span className="error">Sync status unavailable</span>
        <button className="button" disabled={status.isFetching} onClick={() => void status.refetch()}>
          Retry
        </button>
      </div>
    );
  }
  if (!status.data) return null;
  const { running, next_run, sources } = status.data;
  const busy = running || startSync.isPending;
  return (
    <div className="sync-status">
      {sources.map((s) => (
        <SourceLine key={s.source} state={s} />
      ))}
      {startSync.isError && <span className="error">Sync failed to start: {errorText(startSync.error)}</span>}
      <button
        className="button"
        disabled={busy}
        title={`Next automatic sync: ${new Date(next_run).toLocaleString()}`}
        onClick={() => startSync.mutate()}
      >
        {/* `running` also covers the index build at server start */}
        {busy ? "Updating…" : "Sync now"}
      </button>
    </div>
  );
}
