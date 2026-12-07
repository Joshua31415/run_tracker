import { describe, expect, test } from "vitest";
import { isStringArray, isStringRecord, sessionValue, type StorageLike } from "./sessionValue";

/** An in-memory `sessionStorage`. */
function fakeStorage(initial: Record<string, string> = {}): StorageLike & { data: Map<string, string> } {
  const data = new Map(Object.entries(initial));
  return {
    data,
    getItem: (k) => data.get(k) ?? null,
    setItem: (k, v) => void data.set(k, v),
    removeItem: (k) => void data.delete(k),
  };
}

const throwing: StorageLike = {
  getItem: () => {
    throw new Error("SecurityError");
  },
  setItem: () => {
    throw new Error("QuotaExceededError");
  },
  removeItem: () => {
    throw new Error("SecurityError");
  },
};

describe("sessionValue", () => {
  test("starts from the stored value and writes changes back", () => {
    const storage = fakeStorage({ k: '["a"]' });
    const value = sessionValue("k", [], isStringArray, () => storage);
    expect(value.get()).toEqual(["a"]);
    value.set(["a", "b"]);
    expect(value.get()).toEqual(["a", "b"]);
    expect(storage.data.get("k")).toBe('["a","b"]');
  });

  test("a stored value that is not JSON or has the wrong shape is ignored", () => {
    expect(sessionValue("k", [], isStringArray, () => fakeStorage({ k: "{oops" })).get()).toEqual([]);
    expect(sessionValue("k", [], isStringArray, () => fakeStorage({ k: "[1]" })).get()).toEqual([]);
  });

  test("without storage, or when it throws, the value is kept in memory", () => {
    for (const storage of [() => undefined, () => throwing]) {
      const value = sessionValue<string[]>("k", [], isStringArray, storage);
      expect(value.get()).toEqual([]);
      value.set(["x"]);
      expect(value.get()).toEqual(["x"]);
    }
  });
});

describe("isStringArray and isStringRecord", () => {
  test("accept only the right shape", () => {
    expect(isStringArray(["a"])).toBe(true);
    expect(isStringArray(["a", 1])).toBe(false);
    expect(isStringArray({})).toBe(false);
    expect(isStringRecord({ a: "x" })).toBe(true);
    expect(isStringRecord({ a: 1 })).toBe(false);
    expect(isStringRecord(["x"])).toBe(false);
    expect(isStringRecord(null)).toBe(false);
  });
});
