/** The width of the videos: one value for all videos of all pages, set by dragging the edge or
 * corner of any video, kept for the browser tab. Null: the page's own layout. An image shown among
 * the videos is as wide as they are. */

import { useState, type CSSProperties } from "react";
import { sessionValue } from "./sessionValue";

export const MIN_VIDEO_WIDTH = 160; // px
export const MAX_VIDEO_WIDTH = 3840; // px; the grid caps a video at its own width anyway
const ASPECT = 16 / 9; // of the box a video is shown in (see VideoPlayer.css)

export type ResizeEdge = "right" | "bottom" | "corner";

/** `width` inside the allowed range, in whole pixels. */
export function clampVideoWidth(width: number): number {
  return Math.round(Math.min(MAX_VIDEO_WIDTH, Math.max(MIN_VIDEO_WIDTH, width)));
}

/** The width after the pointer moved by (`dx`, `dy`) from where a drag on `edge` started, the
 * video then being `start` wide. The right edge follows `dx`, the bottom edge `dy` (the height
 * sets the width through the 16:9 box), and the corner the pointer's movement along the box's
 * diagonal. */
export function draggedWidth(start: number, edge: ResizeEdge, dx: number, dy: number): number {
  const change =
    edge === "right" ? dx : edge === "bottom" ? dy * ASPECT : ((dx * ASPECT + dy) * ASPECT) / (ASPECT * ASPECT + 1);
  return clampVideoWidth(start + change);
}

/** The columns of a grid of videos `width` wide: as many as fit, each at most `width`, and one
 * narrower than that when even one does not fit. Undefined for the page's own layout. */
export function videoGridStyle(width: number | null): CSSProperties | undefined {
  if (width === null) return undefined;
  return { gridTemplateColumns: `repeat(auto-fill, minmax(0, ${width}px))`, justifyContent: "start" };
}

const isWidth = (v: unknown): v is number | null =>
  v === null || (typeof v === "number" && v >= MIN_VIDEO_WIDTH && v <= MAX_VIDEO_WIDTH);
export const storedVideoWidth = sessionValue<number | null>("tracker.videoWidth", null, isWidth);

/** The video width and its setter (null goes back to the page's own layout); the width survives
 * going to another page and a reload. */
export function useVideoWidth(): [number | null, (width: number | null) => void] {
  const [width, setWidthState] = useState(storedVideoWidth.get);
  const setWidth = (value: number | null) => {
    const next = value === null ? null : clampVideoWidth(value);
    storedVideoWidth.set(next);
    setWidthState(next);
  };
  return [width, setWidth];
}
