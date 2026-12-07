import { useEffect, useRef, useState, type RefCallback } from "react";
import { createVideoGroup } from "../lib/videoGroup";
import { createFrameEstimate, DEFAULT_FRAME_S, stepFrames, togglePlayback, videoKeyAction, type FrameEstimate } from "../lib/videoKeys";
import { useVideoSpeed } from "../lib/videoSpeed";
import { useVideoWidth } from "../lib/videoWidth";

/** The videos of a panel or page, played together (see `VideoControls`). */
export interface VideoGroupControls {
  /** The `ref` of the video shown under `key` (a file name, a run ID): it joins the group. */
  register: (key: string) => RefCallback<HTMLVideoElement>;
  playAll: () => void;
  pauseAll: () => void;
  toStart: () => void;
  speed: number; // of all videos, kept for the browser tab (see `useVideoSpeed`)
  setSpeed: (speed: number) => void;
  width: number | null; // of all videos, kept for the browser tab; null: the page's own layout (see `useVideoWidth`)
  setWidth: (width: number | null) => void;
  playError: string | null; // how many videos the last "Play all" could not play
}

/** Which videos the keys act on: all of the group, or the one shown under `key`. */
type KeyTarget = { all: true } | { all: false; key: string };

/** The group whose videos the keys act on: the one last used, should a page ever show two. */
let keyOwner: object | null = null;

/** The frame length learned for each video while it plays (see `createFrameEstimate`). */
const estimates = new WeakMap<HTMLVideoElement, FrameEstimate>();
const estimateOf = (el: HTMLVideoElement) => {
  let estimate = estimates.get(el);
  if (estimate === undefined) {
    estimate = createFrameEstimate();
    estimates.set(el, estimate);
  }
  return estimate;
};

/** Follows the frames `el` shows while it plays at normal speed or slower to learn its frame
 * length (see `createFrameEstimate`); returns the function that stops. */
function watchFrames(el: HTMLVideoElement): () => void {
  const estimate = estimateOf(el);
  const reset = () => estimate.reset();
  const interrupt = () => estimate.interrupt();
  el.addEventListener("emptied", reset); // another file is loaded
  el.addEventListener("seeking", interrupt);
  const stopListening = () => {
    el.removeEventListener("emptied", reset);
    el.removeEventListener("seeking", interrupt);
  };
  if (typeof el.requestVideoFrameCallback !== "function") return stopListening;
  let handle = 0;
  const onFrame = (_now: number, meta: VideoFrameCallbackMetadata) => {
    // A frame shown after a seek, or while paused, does not follow the one before.
    if (el.paused || el.seeking || el.playbackRate > 1) estimate.interrupt();
    else estimate.observe(meta.presentedFrames, meta.mediaTime);
    handle = el.requestVideoFrameCallback(onFrame);
  };
  handle = el.requestVideoFrameCallback(onFrame);
  return () => {
    el.cancelVideoFrameCallback(handle);
    stopListening();
  };
}

/** "Play all", "Pause all", "To start" and the playback speed of the registered videos, and their
 * keys: space plays or pauses, ← and → step one frame back or forward (see `videoKeys`). The keys
 * act on one video after a click on it, on all after one of the group's buttons; until then they
 * act on all videos with `keysOnAll` (the group takes the keys when it is shown) and do nothing
 * without. A play that waits for the videos to be back at the start is cancelled when the
 * component goes. */
export function useVideoGroup({ keysOnAll = false }: { keysOnAll?: boolean } = {}): VideoGroupControls {
  const [group] = useState(createVideoGroup);
  const elements = useRef(new Map<string, HTMLVideoElement>());
  const target = useRef<KeyTarget | null>(keysOnAll ? { all: true } : null);
  const [speed, setSpeed] = useVideoSpeed();
  const [width, setWidth] = useVideoWidth();
  const [playError, setPlayError] = useState<string | null>(null);
  useEffect(() => {
    if (keysOnAll) keyOwner = group;
    return () => {
      group.cancel();
      if (keyOwner === group) keyOwner = null;
    };
  }, [group, keysOnAll]);

  const shown = () => [...elements.current.values()];
  const aimAt = (next: KeyTarget) => {
    target.current = next;
    keyOwner = group;
  };

  useEffect(() => {
    // In the capture phase, before a focused <video> or button acts on the key itself.
    const onKeyDown = (e: KeyboardEvent) => {
      if (keyOwner !== group || target.current === null || e.defaultPrevented) return;
      const action = videoKeyAction(e);
      if (action === null) return;
      const aimed = target.current;
      const one = aimed.all ? undefined : elements.current.get(aimed.key);
      const videos = aimed.all ? [...elements.current.values()] : one ? [one] : [];
      if (videos.length === 0) return; // the chosen video is no longer shown
      e.preventDefault(); // no page scroll, no click on a focused button, no 5 s seek of a focused video
      if (action === "toggle") togglePlayback(videos, group);
      else {
        const frameOf = (v: HTMLVideoElement) => estimateOf(v).frame() ?? DEFAULT_FRAME_S;
        stepFrames(videos, action === "back" ? -1 : 1, frameOf, group);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [group]);

  const register = (key: string) => (el: HTMLVideoElement | null) => {
    if (el === null) return;
    elements.current.set(key, el);
    const choose = () => aimAt({ all: false, key });
    // A click on the video or on its bar below (see `VideoPlayer`) chooses it for the keys.
    const player = el.closest(".video-player") ?? el;
    player.addEventListener("pointerdown", choose);
    player.addEventListener("focusin", choose);
    const stopWatching = watchFrames(el);
    return () => {
      player.removeEventListener("pointerdown", choose);
      player.removeEventListener("focusin", choose);
      stopWatching();
      if (elements.current.get(key) === el) elements.current.delete(key);
    };
  };
  const playAll = () => {
    const videos = shown();
    aimAt({ all: true });
    setPlayError(null);
    void group.playAll(videos).then((failed) => {
      if (failed > 0) setPlayError(`${failed} of ${videos.length} videos could not be played.`);
    });
  };
  return {
    register,
    playAll,
    pauseAll: () => {
      aimAt({ all: true });
      group.pauseAll(shown());
    },
    toStart: () => {
      aimAt({ all: true });
      group.toStart(shown());
    },
    speed,
    setSpeed,
    width,
    setWidth,
    playError,
  };
}
