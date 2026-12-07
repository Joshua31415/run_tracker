/** The note editor's decisions: what to start from, what to save when the editor is left, and the
 * status it shows. */

import type { NoteDraft } from "./noteDrafts";

export interface NoteSaveState {
  text: string; // in the editor
  saved: string; // last confirmed by the server
  inFlight: string | null; // being saved right now, if anything
}

/** The editor's text if it is neither saved nor being saved, else null. After a failed save
 * `saved` still holds the older text, so the text is saved again. */
export function textToSave({ text, saved, inFlight }: NoteSaveState): string | null {
  return text !== saved && text !== inFlight ? text : null;
}

export interface StartingNote {
  text: string; // in the editor
  saved: string; // the server's note the text is based on
  unsaved: boolean; // the text is a draft that differs from the server's note
  conflict: boolean; // the note was changed elsewhere after the draft was typed
}

/** The editor starts from the unsaved draft when there is one (see `noteDrafts`), else from the
 * server's note. A draft typed on top of another note than the server's current one is a
 * conflict: the user decides which text stays. */
export function startingNote(note: string, draft: NoteDraft | undefined): StartingNote {
  if (draft === undefined || draft.text === note) return { text: note, saved: note, unsaved: false, conflict: false };
  return { text: draft.text, saved: draft.base, unsaved: true, conflict: draft.base !== note };
}

/** True when the editor should take over a note that arrived from the server: it differs from the
 * editor's text, and nothing typed here is unsaved or being saved. */
export function takesServerNote({ text, saved, inFlight }: NoteSaveState, note: string): boolean {
  return note !== text && text === saved && inFlight === null;
}

export interface NoteStatusState {
  text: string;
  saved: string;
  pending: boolean; // a save is running
  failed: boolean; // the last save failed
  restored: boolean; // the text is a draft from before the editor opened, not typed since
}

export function noteStatus({ text, saved, pending, failed, restored }: NoteStatusState): "Saved" | "Saving…" | "Not saved" {
  if (failed && !pending) return "Not saved";
  if (pending) return "Saving…";
  if (text === saved) return "Saved";
  return restored ? "Not saved" : "Saving…"; // typed text waits for the save delay
}
