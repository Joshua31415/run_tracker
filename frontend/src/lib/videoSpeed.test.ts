import { describe, expect, test } from "vitest";
import { clampSpeed, formatSpeed, parseSpeed } from "./videoSpeed";

describe("video speed", () => {
  test("typed speeds are read with or without ×, with a dot or a comma", () => {
    expect(parseSpeed("1.5")).toBe(1.5);
    expect(parseSpeed("1,5")).toBe(1.5);
    expect(parseSpeed(" 2x ")).toBe(2);
    expect(parseSpeed("0.25 ×")).toBe(0.25);
    expect(parseSpeed(".5")).toBe(0.5);
    expect(parseSpeed("2.")).toBe(2);
  });

  test("typed speeds outside the range are moved to its ends", () => {
    expect(parseSpeed("0.01")).toBe(0.1);
    expect(parseSpeed("16")).toBe(4);
  });

  test("text that is no speed", () => {
    for (const text of ["", "fast", "-1", "0", "1.2.3", "1e3"]) expect(parseSpeed(text)).toBeNull();
  });

  test("clamped and rounded to two decimals", () => {
    expect(clampSpeed(0.333333)).toBe(0.33);
    expect(clampSpeed(9)).toBe(4);
    expect(clampSpeed(0)).toBe(0.1);
    expect(formatSpeed(1)).toBe("1");
    expect(formatSpeed(1.5)).toBe("1.5");
    expect(formatSpeed(0.30000000000000004)).toBe("0.3");
  });
});
