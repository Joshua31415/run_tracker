import { errorText } from "../api/client";
import "./RefreshError.css";

/** A refetch failed while the page shows the data it had (see `lib/queryFailure.ts`): the error,
 * and "Retry". Nothing without an error. */
export function RefreshError({ error, onRetry }: { error: Error | null; onRetry: () => void }) {
  if (error === null) return null;
  return (
    <div className="refresh-error" role="alert">
      <span>Could not refresh: {errorText(error)}</span>
      <button className="button" onClick={onRetry}>
        Retry
      </button>
    </div>
  );
}
