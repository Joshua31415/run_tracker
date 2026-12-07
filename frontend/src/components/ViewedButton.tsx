import { useSetViewed } from "../api/hooks";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import "./ViewedButton.css";

interface Props {
  runId: string;
  viewed: boolean;
  feedback: ActionFeedback;
}

/** The run's viewed mark: a filled dot while its page was never opened, a hollow one after. A
 * click toggles it. Disabled until the change is saved and the runs are refetched. */
export function ViewedButton({ runId, viewed, feedback }: Props) {
  const setViewed = useSetViewed();
  return (
    <button
      className={viewed ? "viewed-button" : "viewed-button unviewed"}
      aria-pressed={viewed}
      aria-label={viewed ? "Viewed" : "Not viewed"}
      title={viewed ? "Viewed; click to mark as not viewed" : "Not viewed yet; click to mark as viewed"}
      disabled={setViewed.isPending}
      onClick={() => withFeedback(setViewed.mutateAsync({ ids: [runId], value: !viewed }), feedback)}
    >
      {viewed ? "○" : "●"}
    </button>
  );
}
