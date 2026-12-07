/** How controls report the outcome of an action to their page's error line (`ErrorLine`). */

import { useCallback, useState } from "react";
import { errorText } from "../api/client";

/** Where a control reports the outcome of its action; see `withFeedback`. */
export interface ActionFeedback {
  report: (e: Error) => void;
  clear: () => void;
}

/** The last failed action of a page: `report` sets it (the server's message), `clear` removes it. */
export function useErrorLine(): ActionFeedback & { error: string | null } {
  const [error, setError] = useState<string | null>(null);
  const report = useCallback((e: Error) => setError(errorText(e)), []);
  const clear = useCallback(() => setError(null), []);
  return { error, report, clear };
}

/** Reports the outcome of `mutateAsync(...)`: a failure to the error line, a success clears it and
 * calls `onSuccess`. Unlike the callbacks of `mutate`, this also runs when the control that
 * started the action is gone after the refetch (a deleted group's menu, an unstarred run under
 * Favorites). */
export function withFeedback<T>(action: Promise<T>, feedback: ActionFeedback, onSuccess?: () => void): void {
  action.then(
    () => {
      feedback.clear();
      onSuccess?.();
    },
    (e: Error) => feedback.report(e),
  );
}
