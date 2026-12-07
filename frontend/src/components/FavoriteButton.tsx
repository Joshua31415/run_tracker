import { useSetFavorite } from "../api/hooks";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import "./FavoriteButton.css";

interface Props {
  runId: string;
  favorite: boolean;
  feedback: ActionFeedback;
  className?: string;
}

/** The run's star; a click toggles the favorite. Disabled until the change is saved and the runs
 * are refetched. */
export function FavoriteButton({ runId, favorite, feedback, className }: Props) {
  const setFavorite = useSetFavorite();
  const classes = ["favorite-button", "star", favorite ? "" : "off", className ?? ""];
  return (
    <button
      className={classes.join(" ")}
      aria-pressed={favorite}
      title={favorite ? "Remove from favorites" : "Add to favorites"}
      disabled={setFavorite.isPending}
      onClick={() => withFeedback(setFavorite.mutateAsync({ id: runId, value: !favorite }), feedback)}
    >
      {favorite ? "★" : "☆"}
    </button>
  );
}
