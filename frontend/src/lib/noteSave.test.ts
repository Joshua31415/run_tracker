import { describe, expect, test } from "vitest";
import { noteStatus, startingNote, takesServerNote, textToSave } from "./noteSave";

describe("textToSave", () => {
  test("the text when it differs from the saved one and is not being saved", () => {
    expect(textToSave({ text: "b", saved: "a", inFlight: null })).toBe("b");
  });

  test("after a failed save the text is saved again", () => {
    // the failed save left `saved` at the old text and nothing in flight
    expect(textToSave({ text: "typed", saved: "", inFlight: null })).toBe("typed");
  });

  test("nothing when the text is saved", () => {
    expect(textToSave({ text: "a", saved: "a", inFlight: null })).toBeNull();
  });

  test("nothing when the same text is already being saved", () => {
    expect(textToSave({ text: "b", saved: "a", inFlight: "b" })).toBeNull();
  });

  test("the text when an older text is being saved", () => {
    expect(textToSave({ text: "bc", saved: "a", inFlight: "b" })).toBe("bc");
  });
});

describe("startingNote", () => {
  test("the server's note when there is no draft", () => {
    expect(startingNote("saved", undefined)).toEqual({ text: "saved", saved: "saved", unsaved: false, conflict: false });
  });

  test("an unsaved draft wins over the server's note", () => {
    expect(startingNote("saved", { text: "saved, then typed", base: "saved" })).toEqual({
      text: "saved, then typed",
      saved: "saved",
      unsaved: true,
      conflict: false,
    });
  });

  test("a draft equal to the server's note is not unsaved", () => {
    expect(startingNote("same", { text: "same", base: "old" })).toEqual({
      text: "same",
      saved: "same",
      unsaved: false,
      conflict: false,
    });
  });

  test("a draft typed on a note that was changed elsewhere since is a conflict", () => {
    expect(startingNote("changed in another tab", { text: "old, then typed", base: "old" })).toEqual({
      text: "old, then typed",
      saved: "old",
      unsaved: true,
      conflict: true,
    });
  });
});

describe("takesServerNote", () => {
  test("a clean editor takes a note changed elsewhere", () => {
    expect(takesServerNote({ text: "a", saved: "a", inFlight: null }, "b")).toBe(true);
  });

  test("typed or in-flight text is never replaced", () => {
    expect(takesServerNote({ text: "ab", saved: "a", inFlight: null }, "b")).toBe(false);
    expect(takesServerNote({ text: "a", saved: "a", inFlight: "a" }, "b")).toBe(false);
  });

  test("nothing to take when the note is the editor's text", () => {
    expect(takesServerNote({ text: "a", saved: "a", inFlight: null }, "a")).toBe(false);
  });
});

describe("noteStatus", () => {
  const base = { text: "a", saved: "a", pending: false, failed: false, restored: false };

  test("saved", () => {
    expect(noteStatus(base)).toBe("Saved");
  });

  test("typed and waiting for the save, or being saved", () => {
    expect(noteStatus({ ...base, text: "ab" })).toBe("Saving…");
    expect(noteStatus({ ...base, pending: true })).toBe("Saving…");
  });

  test("a failed save", () => {
    expect(noteStatus({ ...base, text: "ab", failed: true })).toBe("Not saved");
  });

  test("a restored draft that is not being saved", () => {
    expect(noteStatus({ ...base, text: "ab", restored: true })).toBe("Not saved");
    expect(noteStatus({ ...base, text: "ab", restored: true, pending: true })).toBe("Saving…");
  });
});
