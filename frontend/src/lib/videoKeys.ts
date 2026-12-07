/** Keyboard control of the videos: space plays or pauses, ← and → step one frame back or
 * forward. The keys act on the videos last chosen: one video after a click on it, all of them
 * after "Play all", "Pause all" or "To start" (see `useVideoGroup`). */

import type { VideoGroup } from "./videoGroup";

export type VideoKeyAction = "toggle" | "back" | "forward";

/** The part of a `keydown` event that decides whether it is a video key. */
export interface VideoKeyEvent {
  key: string;
  repeat: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  target: EventTarget | null;
}

/** Marks an element whose keys are the video keys, such as a video's seek bar: ← and → step a
 * frame there instead of moving the slider. */
export const VIDEO_KEYS_ATTR = "data-video-keys";

/** Whether `target` takes typed keys itself: a text field, a slider, a checkbox, a choice list or
 * editable text. There the keys keep their usual meaning, except inside `VIDEO_KEYS_ATTR`.
 * Buttons and links are not: space on a just-clicked "Play all" pauses the videos instead of
 * clicking it again. */
function takesKeys(target: EventTarget | null): boolean {
  if (typeof Element === "undefined" || !(target instanceof Element)) return false;
  if (target.closest(`[${VIDEO_KEYS_ATTR}]`) !== null) return false;
  if (target instanceof HTMLElement && target.isContentEditable) return true;
  return target.closest("input, textarea, select, [contenteditable='true'], [role='textbox']") !== null;
}

/** What the key of `e` does to the videos; null when it is no video key. Holding space does not
 * toggle again and again; holding an arrow keeps stepping. */
export function videoKeyAction(e: VideoKeyEvent): VideoKeyAction | null {
  if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey || takesKeys(e.target)) return null;
  if (e.key === " ") return e.repeat ? null : "toggle";
  if (e.key === "ArrowLeft") return "back";
  if (e.key === "ArrowRight") return "forward";
  return null;
}

/** The frame length used until one was seen while the video played: the rendered videos show
 * one frame per env step, 50 fps for the push task (docs/rendering.md). */
export const DEFAULT_FRAME_S = 1 / 50;

/** The time to seek to for one frame back (`dir` -1) or forward (+1) from `current`, frames being
 * `frame` seconds long and starting at 0: the middle of that frame, so that rounding cannot land
 * on its neighbour. Stays within the video. */
export function frameStepTime(current: number, duration: number, frame: number, dir: -1 | 1): number {
  const shown = Math.floor(current / frame + 1e-6); // the index of the frame shown at `current`
  const time = (shown + dir + 0.5) * frame;
  const last = Number.isFinite(duration) && duration > 0 ? Math.max(0, duration - frame / 2) : Infinity;
  return Math.min(Math.max(time, frame / 2), last);
}

/** The frame length of a video, learned from the frames the browser shows while it plays (see
 * `requestVideoFrameCallback`): the gaps between the times of two frames shown one after the
 * other are whole numbers of frames (the browser skips frames it has no time to show), so the
 * frame length is their greatest common divisor. Only feed it frames of normal playback: a seek
 * between two frames makes any gap (call `interrupt`), and at high speed every gap may be the
 * same number of frames. */
export interface FrameEstimate {
  /** A frame was shown: `presentedFrames` counts the frames shown so far, `mediaTime` is the
   * frame's time in the video. */
  observe: (presentedFrames: number, mediaTime: number) => void;
  /** The next frame does not follow the last one seen (a seek, a pause). */
  interrupt: () => void;
  /** The frame length in seconds; null until two frames were seen one after the other. */
  frame: () => number | null;
  /** Forgets what was seen: another file was loaded. */
  reset: () => void;
}

/** Gaps and remainders shorter than this are rounding, not a frame (that would be over 1000 fps). */
const MIN_FRAME_S = 0.001;

/** No video has frames shorter than this (240 fps); a shorter divisor comes from uneven times. */
const MIN_PLAUSIBLE_FRAME_S = 1 / 240;

/** The greatest common divisor of two gaps, allowing for rounding of the times. */
function gapDivisor(a: number, b: number): number {
  while (b > MIN_FRAME_S) {
    let rest = a % b;
    if (b - rest < MIN_FRAME_S) rest = 0; // a is a multiple of b, short by rounding
    [a, b] = [b, rest];
  }
  return a;
}

export function createFrameEstimate(): FrameEstimate {
  let best: number | null = null;
  let last: { presentedFrames: number; mediaTime: number } | null = null;
  return {
    observe(presentedFrames, mediaTime) {
      if (last !== null && presentedFrames === last.presentedFrames + 1) {
        const gap = mediaTime - last.mediaTime; // negative where the video loops
        if (gap > MIN_FRAME_S) {
          const divisor = best === null ? gap : gapDivisor(Math.max(best, gap), Math.min(best, gap));
          if (divisor >= MIN_PLAUSIBLE_FRAME_S) best = divisor; // else times too uneven to divide
        }
      }
      last = { presentedFrames, mediaTime };
    },
    interrupt() {
      last = null;
    },
    frame: () => best,
    reset() {
      best = null;
      last = null;
    },
  };
}

/** The part of `<video>` that the keys use. */
export interface KeyVideo {
  currentTime: number;
  readonly duration: number;
  readonly paused: boolean;
  play: () => Promise<void>;
  pause: () => void;
}

/** Space: with one video, plays or pauses it. With all of them, pauses all when any plays or a
 * "Play all" is starting, and otherwise plays all from where they are. */
export function togglePlayback(videos: KeyVideo[], group: Pick<VideoGroup, "pauseAll" | "starting">): void {
  if (group.starting() || videos.some((v) => !v.paused)) {
    group.pauseAll(videos);
    return;
  }
  for (const v of videos) v.play().catch(() => {}); // a file that cannot play shows so under its box
}

/** ← and →: pauses the videos and moves each one frame back or forward. */
export function stepFrames<V extends KeyVideo>(
  videos: V[],
  dir: -1 | 1,
  frameOf: (v: V) => number,
  group: Pick<VideoGroup, "pauseAll">,
): void {
  group.pauseAll(videos);
  for (const v of videos) v.currentTime = frameStepTime(v.currentTime, v.duration, frameOf(v), dir);
}
