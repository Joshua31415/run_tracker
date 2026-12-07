import { describe, expect, test } from "vitest";
import { clampVideoWidth, draggedWidth, MAX_VIDEO_WIDTH, MIN_VIDEO_WIDTH, videoGridStyle } from "./videoWidth";

describe("video width", () => {
  test("the right edge follows the pointer across", () => {
    expect(draggedWidth(400, "right", 50, 999)).toBe(450);
    expect(draggedWidth(400, "right", -50, 0)).toBe(350);
  });

  test("the bottom edge sets the width through the 16:9 box", () => {
    expect(draggedWidth(400, "bottom", 999, 90)).toBe(560);
  });

  test("the corner follows the pointer along the box's diagonal", () => {
    expect(draggedWidth(400, "corner", 160, 90)).toBe(560); // along it: the full move
    expect(draggedWidth(400, "corner", 90, -160)).toBe(400); // across it: no change
    expect(draggedWidth(400, "corner", -160, -90)).toBe(240);
  });

  test("kept inside the allowed range, in whole pixels", () => {
    expect(draggedWidth(200, "right", -500, 0)).toBe(MIN_VIDEO_WIDTH);
    expect(clampVideoWidth(1e6)).toBe(MAX_VIDEO_WIDTH);
    expect(clampVideoWidth(300.6)).toBe(301);
  });

  test("the grid: the page's own layout without a width, else columns at most that wide", () => {
    expect(videoGridStyle(null)).toBeUndefined();
    expect(videoGridStyle(320)).toEqual({
      gridTemplateColumns: "repeat(auto-fill, minmax(0, 320px))",
      justifyContent: "start",
    });
  });
});
