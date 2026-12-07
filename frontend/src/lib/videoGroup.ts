/** Playing several videos together: "Play all", "Pause all" and "To start" of the run page's
 * videos and of the compare page. */

/** The part of `<video>` that the video group uses. */
export interface PlayableVideo {
  currentTime: number;
  readonly readyState: number;
  readonly seeking: boolean;
  readonly error: MediaError | null;
  play: () => Promise<void>;
  pause: () => void;
  addEventListener: (type: "seeked" | "canplay" | "error", listener: () => void) => void;
  removeEventListener: (type: "seeked" | "canplay" | "error", listener: () => void) => void;
}

/** How long "Play all" waits for a video to be back at the start before it plays the others. */
const START_TIMEOUT_MS = 3000;

/** Seeks `v` to the start; resolves once the seek is done (`seeked`, or `canplay` when not
 * seeking), at once for a file that cannot play or when `signal` aborts, and after `timeoutMs` in
 * any case. */
function seekToStart(v: PlayableVideo, timeoutMs: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const events = ["seeked", "canplay", "error"] as const;
    let timer: ReturnType<typeof setTimeout> | undefined = undefined;
    const done = () => {
      clearTimeout(timer);
      for (const type of events) v.removeEventListener(type, check);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const check = () => {
      if (v.error !== null || !v.seeking) done();
    };
    for (const type of events) v.addEventListener(type, check);
    signal.addEventListener("abort", done);
    timer = setTimeout(done, timeoutMs);
    v.currentTime = 0;
    if (v.error !== null || (!v.seeking && v.readyState >= 3)) done(); // HAVE_FUTURE_DATA
  });
}

export interface VideoGroup {
  /** Every video is paused and sent back to the start; once all of them are there (or after 3 s,
   * so that one broken video cannot block the rest), all start playing at once. A video that
   * cannot play (its file is gone, the format is not supported) does not stop the others.
   * Resolves to the number of videos that failed; 0 when the play was cancelled. While a play
   * waits for the seeks, another `playAll` waits for the same one. */
  playAll: (videos: PlayableVideo[]) => Promise<number>;
  /** Cancels a play that waits for the seeks and pauses every video. */
  pauseAll: (videos: Pick<PlayableVideo, "pause">[]) => void;
  /** Every video goes back to its beginning. Playing videos keep playing from there, paused ones
   * stay paused. */
  toStart: (videos: Pick<PlayableVideo, "currentTime">[]) => void;
  /** Cancels a play that waits for the seeks; the videos are left as they are. */
  cancel: () => void;
  /** Whether a play waits for the seeks: the videos are about to play. */
  starting: () => boolean;
}

export function createVideoGroup(timeoutMs = START_TIMEOUT_MS): VideoGroup {
  let pending: { controller: AbortController; done: Promise<number> } | null = null;

  const cancel = () => {
    pending?.controller.abort();
    pending = null;
  };
  const pauseAll = (videos: Pick<PlayableVideo, "pause">[]) => {
    cancel();
    for (const v of videos) v.pause();
  };
  const start = async (videos: PlayableVideo[], signal: AbortSignal): Promise<number> => {
    for (const v of videos) v.pause();
    await Promise.all(videos.map((v) => seekToStart(v, timeoutMs, signal)));
    if (signal.aborted) return 0;
    pending = null; // the videos are playing: a new "Play all" starts afresh
    const results = await Promise.allSettled(videos.map((v) => v.play()));
    return results.filter((r) => r.status === "rejected").length;
  };
  const playAll = (videos: PlayableVideo[]) => {
    if (pending !== null) return pending.done;
    const controller = new AbortController();
    const done = start(videos, controller.signal);
    pending = { controller, done };
    return done;
  };
  const toStart = (videos: Pick<PlayableVideo, "currentTime">[]) => {
    for (const v of videos) v.currentTime = 0;
  };
  return { playAll, pauseAll, toStart, cancel, starting: () => pending !== null };
}
