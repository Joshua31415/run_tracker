/** The runs table's last URL in this browser tab, so that links back to the table (the title,
 * "← Runs", "Back to runs") return to it with its filter, search and sort. */

import { sessionValue, type StorageLike } from "./sessionValue";

const isString = (v: unknown): v is string => typeof v === "string";

/** `remember` takes the table's query string (with or without `?`); `runsHomeUrl` gives the
 * table's URL with it, or `/` in a tab that has not shown the table. */
export function lastRunsView(storage?: () => StorageLike | undefined) {
  const search = sessionValue("tracker.runsView", "", isString, storage);
  return {
    remember: (query: string) => search.set(query.replace(/^\?/, "")),
    runsHomeUrl: () => (search.get() === "" ? "/" : `/?${search.get()}`),
  };
}

const tab = lastRunsView();
export const rememberRunsView = tab.remember;
export const runsHomeUrl = tab.runsHomeUrl;
