import { useState } from "react";
import { errorText } from "../api/client";
import { useDescribeStatus, useExperimentDescription, useRegenerateDescriptions } from "../api/hooks";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import { formatUnixTime } from "../lib/format";
import { ErrorLine } from "./ErrorLine";
import "./ExperimentSummary.css";

interface Props {
  experiment: string; // shown to the user as the project
  runCount: number; // the experiment's runs, for the question before Regenerate
  feedback: ActionFeedback; // where a failed Regenerate is reported
}

/** The summary Claude wrote of an experiment (a "project" in the UI), with who wrote it when, or
 * that it is being written now; the last attempt's error, if it failed. "Regenerate" (after a
 * question) has all its run descriptions and the summary written again. Nothing when descriptions
 * are off (or before the describe status has loaded). */
export function ExperimentSummary({ experiment, runCount, feedback }: Props) {
  const status = useDescribeStatus();
  const description = useExperimentDescription(experiment);
  const regenerate = useRegenerateDescriptions();
  // The attempt whose error the user dismissed; the error of a later attempt, or of another
  // experiment, shows again.
  const [dismissed, setDismissed] = useState<{ experiment: string; attemptedAt: number | null } | null>(null);
  if (!status.data?.enabled) return null;

  const row = description.data; // undefined while loading, null when there is none yet
  const writing = status.data.running && status.data.experiment === experiment;
  let meta: string | null = null;
  if (writing) meta = "Writing descriptions…";
  else if (row === null) meta = "No description yet.";
  else if (row !== undefined && row.generated_at !== null) {
    const model = row.model === null ? "" : ` (${row.model})`;
    meta = `Written by Claude${model}, ${formatUnixTime(row.generated_at)}`;
  }
  const isDismissed = dismissed?.experiment === experiment && dismissed.attemptedAt === row?.attempted_at;
  const error = row?.error && !isDismissed ? `Last attempt failed: ${row.error}` : null;

  const onRegenerate = () => {
    const text = `Rewrite the summary and all ${runCount} run descriptions of the project ${experiment}?`;
    if (!window.confirm(text)) return;
    withFeedback(regenerate.mutateAsync(experiment), feedback);
  };

  return (
    <section className="experiment-summary">
      <div className="experiment-summary-head">
        <h2 className="experiment-summary-name">{experiment}</h2>
        <span className="spacer" />
        <button
          className="button"
          title={
            status.data.running
              ? "Descriptions are being written; try again when done."
              : "Have Claude write the summary and the run descriptions of this project again"
          }
          disabled={regenerate.isPending || status.data.running}
          onClick={onRegenerate}
        >
          Regenerate
        </button>
      </div>
      {row?.summary && <p className="experiment-summary-text">{row.summary}</p>}
      {meta !== null && <div className="muted">{meta}</div>}
      {description.isError && (
        <div className="message error">Could not load the project summary: {errorText(description.error)}</div>
      )}
      <ErrorLine error={error} onDismiss={() => setDismissed({ experiment, attemptedAt: row?.attempted_at ?? null })} />
    </section>
  );
}
