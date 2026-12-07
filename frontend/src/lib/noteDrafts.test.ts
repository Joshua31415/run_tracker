import { describe, expect, test } from "vitest";
import { createNoteDrafts, isNoteDraftRecord, type NoteDraft } from "./noteDrafts";
import { sessionValue } from "./sessionValue";

const memoryDrafts = () =>
  createNoteDrafts(sessionValue<Record<string, NoteDraft>>("drafts", {}, isNoteDraftRecord, () => undefined));

describe("note drafts", () => {
  test("keeps the typed text and the note it was typed on, per run", () => {
    const drafts = memoryDrafts();
    drafts.set("e/x/1", "typed", "before");
    expect(drafts.get("e/x/1")).toEqual({ text: "typed", base: "before" });
    expect(drafts.get("e/x/2")).toBeUndefined();
  });

  test("a confirmed save of the same text clears the draft", () => {
    const drafts = memoryDrafts();
    drafts.set("e/x/1", "typed", "");
    drafts.clearSaved("e/x/1", "typed");
    expect(drafts.get("e/x/1")).toBeUndefined();
  });

  test("a confirmed save of an older text keeps the newer draft, now based on the saved text", () => {
    const drafts = memoryDrafts();
    drafts.set("e/x/1", "typed more", "");
    drafts.clearSaved("e/x/1", "typed");
    expect(drafts.get("e/x/1")).toEqual({ text: "typed more", base: "typed" });
  });

  test("discard drops the draft", () => {
    const drafts = memoryDrafts();
    drafts.set("e/x/1", "typed", "");
    drafts.discard("e/x/1");
    drafts.discard("e/x/2");
    expect(drafts.get("e/x/1")).toBeUndefined();
  });

  test("stored values of another shape are rejected", () => {
    expect(isNoteDraftRecord({ a: { text: "t", base: "" } })).toBe(true);
    expect(isNoteDraftRecord({ a: "plain text" })).toBe(false);
    expect(isNoteDraftRecord({ a: { text: "t" } })).toBe(false);
    expect(isNoteDraftRecord(null)).toBe(false);
  });
});
