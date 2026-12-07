import { describe, expect, test } from "vitest";
import { placePopover } from "./popover";

const viewport = { width: 1000, height: 800 };
const button = (left: number, top: number, width = 80, height = 24) => ({ left, top, right: left + width, bottom: top + height });

describe("placePopover", () => {
  test("below the button, lined up with its left edge, when it fits", () => {
    expect(placePopover(button(100, 100), { width: 220, height: 300 }, viewport, "left")).toEqual({
      top: 128,
      left: 100,
      maxHeight: 800 - 128 - 8,
    });
  });

  test("lined up with the button's right edge", () => {
    expect(placePopover(button(600, 100), { width: 220, height: 100 }, viewport, "right")).toMatchObject({
      top: 128,
      right: 1000 - 680,
    });
  });

  test("above the button when it does not fit below and there is more room above", () => {
    expect(placePopover(button(100, 700), { width: 220, height: 300 }, viewport, "left")).toEqual({
      bottom: 800 - 696,
      left: 100,
      maxHeight: 696 - 8,
    });
  });

  test("stays below, cut to the room there, when below has more room", () => {
    expect(placePopover(button(100, 300), { width: 220, height: 900 }, viewport, "left")).toEqual({
      top: 328,
      left: 100,
      maxHeight: 800 - 328 - 8,
    });
  });

  test("kept inside the right edge", () => {
    expect(placePopover(button(900, 100), { width: 220, height: 100 }, viewport, "left")).toMatchObject({ left: 1000 - 8 - 220 });
  });

  test("kept inside the left edge when lined up on the right", () => {
    const place = placePopover(button(10, 100), { width: 380, height: 100 }, viewport, "right");
    expect(place).toMatchObject({ left: 8 });
    expect(place.right).toBeUndefined();
  });

  test("a panel wider than the window starts at the left margin", () => {
    expect(placePopover(button(500, 100), { width: 2000, height: 100 }, viewport, "left")).toMatchObject({ left: 8 });
  });
});
