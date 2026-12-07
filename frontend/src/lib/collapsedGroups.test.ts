// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { loadCollapsed, saveCollapsed } from "./collapsedGroups";

const KEY = "tracker.collapsedGroups";

describe("collapsed groups", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.unstubAllGlobals());

  test("saved as a JSON array and loaded back", () => {
    saveCollapsed(new Set([3, 1]));
    expect(localStorage.getItem(KEY)).toBe("[1,3]");
    expect(loadCollapsed()).toEqual(new Set([1, 3]));
  });

  test("nothing saved: none collapsed", () => {
    expect(loadCollapsed()).toEqual(new Set());
  });

  test("an unreadable value counts as none collapsed; entries that are not IDs are dropped", () => {
    localStorage.setItem(KEY, "not json");
    expect(loadCollapsed()).toEqual(new Set());
    localStorage.setItem(KEY, '{"1": true}');
    expect(loadCollapsed()).toEqual(new Set());
    localStorage.setItem(KEY, '[1, "2", 2.5, null, 4]');
    expect(loadCollapsed()).toEqual(new Set([1, 4]));
  });

  test("blocked storage: none collapsed, and saving does not throw", () => {
    vi.stubGlobal("localStorage", undefined);
    expect(loadCollapsed()).toEqual(new Set());
    expect(() => saveCollapsed(new Set([1]))).not.toThrow();
  });
});
