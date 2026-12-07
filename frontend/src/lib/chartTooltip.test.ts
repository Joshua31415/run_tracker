import { describe, expect, test } from "vitest";
import { capTooltipLines, tooltipLineLimit, tooltipLines, tooltipPosition } from "./chartTooltip";

const entry = (label: string, value: number | null | undefined) => ({ label, color: "#000000", dashed: false, value });

describe("tooltipLines", () => {
  test("one line per run with a value, highest value first", () => {
    const lines = tooltipLines([entry("a", 1), entry("b", null), entry("c", 3), entry("d", undefined), entry("e", -2)]);
    expect(lines.map((l) => [l.label, l.value])).toEqual([
      ["c", 3],
      ["a", 1],
      ["e", -2],
    ]);
  });
});

describe("tooltipLineLimit and capTooltipLines", () => {
  test("a 240 px chart has room for 15 lines below the x value", () => {
    expect(tooltipLineLimit(240)).toBe(15);
    expect(tooltipLineLimit(20)).toBe(1); // never none
  });

  test("lines that fit are all kept", () => {
    expect(capTooltipLines(["a", "b", "c"], 3)).toEqual({ lines: ["a", "b", "c"], more: 0 });
  });

  test("with more lines than fit, the first ones and the count of the rest, which takes the last line", () => {
    const lines = Array.from({ length: 16 }, (_, i) => `run ${i}`);
    const capped = capTooltipLines(lines, 15);
    expect(capped.lines).toEqual(lines.slice(0, 14));
    expect(capped.more).toBe(2);
  });
});

describe("tooltipPosition", () => {
  const bounds = { left: -50, top: -10, right: 350, bottom: 230 };
  const size = { width: 100, height: 60 };

  test("below and to the right of the cursor", () => {
    expect(tooltipPosition({ left: 100, top: 50 }, size, bounds)).toEqual({ left: 112, top: 62 });
  });

  test("to the left of the cursor near the right edge", () => {
    expect(tooltipPosition({ left: 300, top: 50 }, size, bounds)).toEqual({ left: 188, top: 62 });
  });

  test("moved up near the bottom edge, and never past the top or left edge", () => {
    expect(tooltipPosition({ left: 100, top: 200 }, size, bounds)).toEqual({ left: 112, top: 170 });
    expect(tooltipPosition({ left: 100, top: 0 }, { width: 100, height: 400 }, bounds)).toEqual({ left: 112, top: -10 });
    expect(tooltipPosition({ left: 60, top: 0 }, { width: 380, height: 60 }, bounds)).toEqual({ left: -50, top: 12 });
  });
});
