import { errorText } from "../api/client";
import { usePlayCheck, usePlayStatus, useStartPlayback } from "../api/hooks";
import type { CheckpointGroup } from "../api/types";
import { useCapabilities } from "../api/useCapabilities";
import { useErrorLine, withFeedback } from "../lib/feedback";
import { ErrorLine } from "./ErrorLine";
import "./RunPolicyButton.css";

interface Props {
  runId: string;
  chosen?: CheckpointGroup; // the group the user chose; undefined, or "Other visualizations": the run's newest checkpoint
  step: string; // what one step of the run is called, e.g. "iteration"
}

/** "Run policy" on a run's page: plays a checkpoint of the run in the lab, on the desktop's
 * screen: the chosen group's, else the newest. Its title names the checkpoint the server's check
 * says would play and what it plays in (the install's `play_target`, e.g. Isaac Lab), and the label
 * the chosen step ("Run policy (iteration 7500)"). Disabled, with the reason as its title, while a
 * policy plays (one at a time) and when the run cannot play (the check says why); the title shows
 * the check's warning. A refused start shows the server's
 * reason in an error line. Not shown when "Run policy" is switched off, nor until the play status
 * and the install's capabilities have loaded. */
export function RunPolicyButton({ runId, chosen, step }: Props) {
  const caps = useCapabilities();
  const checkpoint = chosen?.checkpoint ?? undefined;
  const status = usePlayStatus();
  const check = usePlayCheck(runId, checkpoint);
  const start = useStartPlayback();
  const feedback = useErrorLine();
  if (status.data?.enabled === false) return null;
  if (!status.data && !status.isError) return null;
  if (caps.pending) return null;

  let title: string | null = null; // why it is disabled
  if (status.isError) title = `Could not load the playback status: ${errorText(status.error)}`;
  else if (status.data?.running) title = "A policy is already playing";
  else if (check.isError) title = `Could not check whether this run can play: ${errorText(check.error)}`;
  else if (!check.data) title = "Checking whether this run can play…";
  else if (!check.data.available) title = check.data.reason ?? "This run cannot play.";
  const warning = check.data?.warning;
  const enabledTitle = `Play ${check.data?.checkpoint ?? "this run's checkpoint"} in ${caps.playTarget} on the desktop's screen`;

  const onClick = () => withFeedback(start.mutateAsync({ runId, checkpoint: checkpoint ?? null }), feedback);
  return (
    <div className="run-policy">
      <ErrorLine error={feedback.error} onDismiss={feedback.clear} />
      <button
        className="button"
        disabled={title !== null || start.isPending}
        title={title ?? (warning ? `${enabledTitle}\n\n⚠ ${warning}` : enabledTitle)}
        onClick={onClick}
      >
        {chosen && chosen.iteration !== null ? `Run policy (${step} ${chosen.iteration})` : "Run policy"}
      </button>
    </div>
  );
}
