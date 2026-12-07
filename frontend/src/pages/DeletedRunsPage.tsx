import { useState } from "react";
import { Link } from "react-router-dom";
import { errorText } from "../api/client";
import { useDeletedRuns, usePurgeRuns, useRestoreRuns, useServerInfo } from "../api/hooks";
import type { DeletedRun } from "../api/types";
import { useCapabilities } from "../api/useCapabilities";
import { ErrorLine } from "../components/ErrorLine";
import { useErrorLine, withFeedback } from "../lib/feedback";
import { formatUnixTime, plural } from "../lib/format";
import { runsHomeUrl } from "../lib/lastRunsView";
import { usePageTitle } from "../lib/pageTitle";
import { purgeConfirmText, purgeSelectedConfirmText, sourceOfRun, sourcesText } from "../lib/runActions";
import { tickState, toggleAll } from "../lib/selection";
import "./DeletedRunsPage.css";

/** The runs deleted in the dashboard, newest first: restore them, or remove their files at once,
 * one run or the selected runs. The selection is cleared after a restore or removal of the
 * selected runs; a selected run that leaves the list (a row's own Restore, another tab) leaves the
 * selection, the others stay selected. */
export function DeletedRunsPage() {
  const deleted = useDeletedRuns();
  const info = useServerInfo();
  const sshSources = useCapabilities().sources.filter((s) => s.kind === "ssh").map((s) => s.name);
  const restore = useRestoreRuns();
  const purge = usePurgeRuns();
  const feedback = useErrorLine();
  const busy = restore.isPending || purge.isPending;
  const days = info.data?.trash_keep_days;
  const [chosen, setSelected] = useState<string[]>([]); // may still hold runs no longer listed
  usePageTitle("Deleted runs");

  const runs = deleted.data ?? [];
  const listedIds = runs.map((r) => r.run_id);
  const selected = chosen.filter((id) => listedIds.includes(id));
  const selectedState = tickState(selected, listedIds);
  const toPurge = runs.filter((r) => selected.includes(r.run_id) && r.purged_at === null);
  // A local run whose files are gone has no other copy: it cannot come back.
  const restorable = (r: DeletedRun) => !(r.local && r.purged_at !== null);
  const toRestore = runs.filter((r) => selected.includes(r.run_id) && restorable(r)).map((r) => r.run_id);
  const progress = restore.isPending
    ? `Restoring ${plural(restore.variables.length, "run")}…`
    : purge.isPending
      ? `Removing the files of ${plural(purge.variables.length, "run")}…`
      : null;

  const toggle = (runId: string) =>
    setSelected(selected.includes(runId) ? selected.filter((id) => id !== runId) : [...selected, runId]);
  const restoreSelected = () => withFeedback(restore.mutateAsync(toRestore), feedback, () => setSelected([]));
  const purgeSelected = () => {
    const local = toPurge.filter((r) => r.local).length;
    const copiedFrom = toPurge.filter((r) => !r.local).map((r) => sourceOfRun(r.run_id));
    if (window.confirm(purgeSelectedConfirmText(toPurge.length, local, copiedFrom)))
      withFeedback(purge.mutateAsync(toPurge.map((r) => r.run_id)), feedback, () => setSelected([]));
  };
  const restoreTitle = (run: DeletedRun) =>
    run.local
      ? run.purged_at !== null
        ? "Its folder was removed; a run trained on this computer has no other copy"
        : "Move its folder back from the trash to the training logs and show the run again"
      : run.purged_at !== null
        ? `Its files are gone here: it is copied again from ${sourceOfRun(run.run_id)} at the next sync, if it still exists there`
        : "Show the run in the dashboard again and sync it again";

  const row = (run: DeletedRun) => (
    <tr key={run.run_id}>
      <td className="deleted-check">
        <input
          type="checkbox"
          checked={selected.includes(run.run_id)}
          disabled={busy}
          onChange={() => toggle(run.run_id)}
          aria-label={`Select ${run.run_id}`}
        />
      </td>
      <td className="deleted-run-id">{run.run_id}</td>
      <td>{formatUnixTime(run.deleted_at)}</td>
      <td>
        {run.purged_at !== null
          ? `removed ${formatUnixTime(run.purged_at)}`
          : `on this computer until ${formatUnixTime(run.purge_after)}`}
      </td>
      <td className="deleted-actions">
        <button
          className="button"
          disabled={busy || !restorable(run)}
          title={restoreTitle(run)}
          onClick={() => withFeedback(restore.mutateAsync([run.run_id]), feedback)}
        >
          Restore
        </button>
        {run.purged_at === null && (
          <button
            className="button danger-button"
            disabled={busy}
            title="Remove its files from this computer now instead of waiting"
            onClick={() => {
              if (window.confirm(purgeConfirmText(run.run_id, run.local))) withFeedback(purge.mutateAsync([run.run_id]), feedback);
            }}
          >
            Remove files now…
          </button>
        )}
      </td>
    </tr>
  );

  return (
    <main className="page deleted-page">
      <div className="toolbar">
        <Link to={runsHomeUrl()}>← Runs</Link>
        <h1 className="deleted-title">Deleted runs</h1>
      </div>
      <p className="muted">
        Deleted runs are not shown and not synced. Their files stay on this computer
        {days === undefined ? " for a while" : ` for ${plural(days, "day")}`} and are then removed by the
        daily sync; notes, tags and groups are kept.
        {sshSources.length > 0 && ` Nothing is ever deleted on ${sourcesText(sshSources)}.`} Runs trained on this
        computer have no other copy: their folders wait in &quot;.tracker-trash&quot; in the training logs, and once removed
        they cannot be restored.
      </p>
      <ErrorLine error={feedback.error} onDismiss={feedback.clear} />
      {deleted.isError && <div className="message error">Could not load the deleted runs: {errorText(deleted.error)}</div>}
      {deleted.isPending && <div className="message">Loading…</div>}
      {deleted.data && deleted.data.length === 0 && <div className="message">No deleted runs.</div>}
      {runs.length > 0 && (
        <div className="toolbar deleted-bulk">
          <button
            className="button"
            disabled={busy || toRestore.length === 0}
            title="Show the selected runs in the dashboard again and sync them again (runs trained on this computer whose files are gone are skipped)"
            onClick={restoreSelected}
          >
            Restore selected ({toRestore.length})
          </button>
          <button
            className="button danger-button"
            disabled={busy || toPurge.length === 0}
            title="Remove the files of the selected runs from this computer now instead of waiting (runs whose files are gone already are skipped)"
            onClick={purgeSelected}
          >
            Remove files of selected ({toPurge.length})…
          </button>
          {progress !== null && (
            <span className="muted" role="status">
              {progress}
            </span>
          )}
        </div>
      )}
      {runs.length > 0 && (
        <table className="deleted-table">
          <thead className="small-heading">
            <tr>
              <th className="deleted-check">
                <input
                  type="checkbox"
                  ref={(el) => {
                    if (el) el.indeterminate = selectedState === "some";
                  }}
                  checked={selectedState === "all"}
                  disabled={busy}
                  onChange={() => setSelected(toggleAll(selected, listedIds))}
                  aria-label={selectedState === "all" ? "Unselect all deleted runs" : "Select all deleted runs"}
                  title={selectedState === "all" ? "Unselect all deleted runs" : "Select all deleted runs"}
                />
              </th>
              <th>Run</th>
              <th>Deleted</th>
              <th>Files</th>
              <th />
            </tr>
          </thead>
          <tbody>{runs.map(row)}</tbody>
        </table>
      )}
    </main>
  );
}
