/** Note text typed in the editor that the server has not confirmed yet, per run. It outlives the
 * note panel (another tab or page, a failed save while the panel was gone) and a reload of the
 * page, so that typed text is not lost and an editor opened again starts from it. */

import { sessionValue, type SessionValue } from "./sessionValue";

/** `base` is the server's note the text was typed on top of. A save sends it along, so that the
 * server can refuse a draft whose note was changed elsewhere meanwhile. */
export interface NoteDraft {
  text: string;
  base: string;
}

export interface NoteDrafts {
  get: (runId: string) => NoteDraft | undefined;
  set: (runId: string, text: string, base: string) => void;
  /** After the server confirmed saving `text`: the draft goes, unless more was typed since; then
   * `text` becomes its base. */
  clearSaved: (runId: string, text: string) => void;
  /** Drop the draft (the user chose the server's note). */
  discard: (runId: string) => void;
}

export function createNoteDrafts(store: SessionValue<Record<string, NoteDraft>>): NoteDrafts {
  const without = (runId: string) => {
    const rest = { ...store.get() };
    delete rest[runId];
    return rest;
  };
  const get = (runId: string) => (Object.hasOwn(store.get(), runId) ? store.get()[runId] : undefined);
  return {
    get,
    set: (runId, text, base) => store.set({ ...store.get(), [runId]: { text, base } }),
    clearSaved: (runId, text) => {
      const draft = get(runId);
      if (draft === undefined) return;
      store.set(draft.text === text ? without(runId) : { ...store.get(), [runId]: { text: draft.text, base: text } });
    },
    discard: (runId) => {
      if (get(runId) !== undefined) store.set(without(runId));
    },
  };
}

export const isNoteDraftRecord = (v: unknown): v is Record<string, NoteDraft> =>
  typeof v === "object" &&
  v !== null &&
  !Array.isArray(v) &&
  Object.values(v).every(
    (d) => typeof d === "object" && d !== null && typeof d.text === "string" && typeof d.base === "string",
  );

// ".v2": drafts used to be plain strings, without the base.
export const noteDrafts = createNoteDrafts(
  sessionValue<Record<string, NoteDraft>>("tracker.noteDrafts.v2", {}, isNoteDraftRecord),
);
