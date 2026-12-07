/** How a page shows a failed query. TanStack keeps a query's data when a refetch fails, so the
 * error replaces the page only when there is no data to show; otherwise the data stays on screen
 * with a "Could not refresh" line (`RefreshError`). With `goneOn404`, a 404 answer replaces the
 * page too: for a query of one thing (the run of the run page), a 404 means it is gone, so its
 * old data is wrong. */

import { ApiError } from "../api/client";

export interface QueryFailure {
  page: Error | null; // the first load failed (or a 404 with `goneOn404`): the page shows the error instead
  refresh: Error | null; // a refetch failed: the page shows its data and this error
}

export function queryFailure(
  query: { error: Error | null; data: unknown },
  { goneOn404 = false }: { goneOn404?: boolean } = {},
): QueryFailure {
  const { error, data } = query;
  if (error === null) return { page: null, refresh: null };
  const gone = goneOn404 && error instanceof ApiError && error.status === 404;
  return data === undefined || gone ? { page: error, refresh: null } : { page: null, refresh: error };
}
