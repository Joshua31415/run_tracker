/** TanStack Query hooks over `client.ts`: queries (`queries.ts`), mutations (`mutations.ts`) and
 * the four polled status queries (`polling.ts`). Run data only changes when a sync, index build,
 * render or describing finishes, so it is never refetched on a timer or on window focus. Only the
 * sync, render, play and describe statuses are polled (slowly while idle, fast while a job runs);
 * when a sync or index build ends, every query is refetched, each checkpoint a render finishes
 * refetches the runs, and the end of describing refetches the runs and summaries. After a
 * mutation, the queries `invalidation.ts` names for it are refetched. */

export * from "./mutations";
export * from "./polling";
export * from "./queries";
