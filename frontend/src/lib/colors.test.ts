import { describe, expect, test } from "vitest";
import { colorFor, dotStyle, fadedColor, RUN_COLORS, styleFor } from "./colors";

/** WCAG contrast ratio of two `#rrggbb` colors. */
function contrast(a: string, b: string): number {
  const luminance = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// --bg-primary in theme.css, light and dark; curve panels draw on it.
const BACKGROUNDS = ["#ffffff", "#17181a"];

describe("RUN_COLORS", () => {
  test("10 different colors", () => {
    expect(RUN_COLORS).toHaveLength(10);
    expect(new Set(RUN_COLORS).size).toBe(10);
  });

  test("each has at least 3:1 contrast on the light and the dark background", () => {
    for (const color of RUN_COLORS) {
      for (const bg of BACKGROUNDS) expect(contrast(color, bg), `${color} on ${bg}`).toBeGreaterThanOrEqual(3);
    }
  });
});

describe("colorFor", () => {
  test("cycles", () => {
    expect(colorFor(10)).toBe(colorFor(0));
    expect(colorFor(3)).toBe(RUN_COLORS[3]);
  });
});

describe("fadedColor", () => {
  test("adds an alpha channel", () => {
    expect(fadedColor("#2f7fd8")).toMatch(/^#2f7fd8[0-9a-f]{2}$/);
  });
});

describe("styleFor", () => {
  test("the first 10 runs: solid lines and filled dots, one color each", () => {
    expect(styleFor(0)).toEqual({ color: RUN_COLORS[0], hollow: false });
    expect(styleFor(9)).toEqual({ color: RUN_COLORS[9], hollow: false });
  });

  test("runs 10 to 19: the same colors, dashed and hollow", () => {
    expect(styleFor(10)).toEqual({ color: RUN_COLORS[0], dash: [6, 3], hollow: true });
    expect(styleFor(14)).toMatchObject({ color: RUN_COLORS[4], dash: [6, 3] });
  });

  test("from run 20: a second dash pattern", () => {
    const style = styleFor(20);
    expect(style.hollow).toBe(true);
    expect(style.dash).toBeDefined();
    expect(style.dash).not.toEqual([6, 3]);
    expect(styleFor(35).dash).toEqual(style.dash);
  });

  test("no two of the first 30 runs look the same", () => {
    const looks = Array.from({ length: 30 }, (_, i) => JSON.stringify(styleFor(i)));
    expect(new Set(looks).size).toBe(30);
  });
});

describe("dotStyle", () => {
  test("filled, or a ring in the run's color", () => {
    expect(dotStyle(styleFor(1))).toEqual({ background: RUN_COLORS[1] });
    expect(dotStyle(styleFor(11))).toEqual({ border: `2px solid ${RUN_COLORS[1]}` });
  });
});
