import { describe, expect, test } from "vitest";
import { tagToSubmit } from "./tags";

const existing = ["Promising", "diverged"];

describe("tagToSubmit", () => {
  test("the highlighted suggestion wins", () => {
    expect(tagToSubmit("prom", existing, "Promising")).toBe("Promising");
  });

  test("typed text matching an existing tag but for case gives the existing spelling", () => {
    expect(tagToSubmit("  promising ", existing)).toBe("Promising");
    expect(tagToSubmit("DIVERGED", existing)).toBe("diverged");
  });

  test("a new name is submitted trimmed", () => {
    expect(tagToSubmit(" fast-gait ", existing)).toBe("fast-gait");
  });

  test("nothing for empty text", () => {
    expect(tagToSubmit("   ", existing)).toBeNull();
  });
});
