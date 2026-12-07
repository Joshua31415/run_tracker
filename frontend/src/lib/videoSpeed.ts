/** The playback speed of the videos: one value for all videos of a page, kept for the browser tab. */

import { useState } from "react";
import { sessionValue } from "./sessionValue";

export const MIN_SPEED = 0.1;
export const MAX_SPEED = 4;
export const SPEED_STEP = 0.05; // of the slider; typed values can be finer

/** `speed` inside the allowed range, rounded to two decimals. */
export function clampSpeed(speed: number): number {
  return Math.round(Math.min(MAX_SPEED, Math.max(MIN_SPEED, speed)) * 100) / 100;
}

/** The speed typed into the text field ("1.5", "1,5", "2x", "0.5 ×"), clamped to the allowed
 * range; null when the text is not a number above zero. */
export function parseSpeed(text: string): number | null {
  const cleaned = text.trim().replace(/[x×]$/i, "").trim().replace(",", ".");
  if (!/^\d*\.?\d+$|^\d+\.$/.test(cleaned)) return null;
  const value = Number(cleaned);
  return Number.isFinite(value) && value > 0 ? clampSpeed(value) : null;
}

/** "1", "1.5", "0.25": without trailing zeros. */
export const formatSpeed = (speed: number): string => String(clampSpeed(speed));

const isSpeed = (v: unknown): v is number => typeof v === "number" && v >= MIN_SPEED && v <= MAX_SPEED;
export const storedSpeed = sessionValue<number>("tracker.videoSpeed", 1, isSpeed);

/** The playback speed and its setter; the speed survives going to another page and a reload. */
export function useVideoSpeed(): [number, (speed: number) => void] {
  const [speed, setSpeedState] = useState(storedSpeed.get);
  const setSpeed = (value: number) => {
    const clamped = clampSpeed(value);
    storedSpeed.set(clamped);
    setSpeedState(clamped);
  };
  return [speed, setSpeed];
}
