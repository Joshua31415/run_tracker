import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { createVideoGroup, type PlayableVideo } from "./videoGroup";

interface StubOptions {
  play?: () => Promise<void>;
  seekMs?: number | null; // how long a seek takes; null: it never ends
  broken?: boolean; // the file cannot be played (`error` is set)
}

/** A `<video>` as far as the video group uses it, 12.5 s in. Calls are written to `log`. */
function stubVideo(name: string, log: string[], { play, seekMs = 0, broken = false }: StubOptions = {}) {
  const events = new EventTarget();
  let time = 12.5;
  const video = {
    readyState: 4,
    seeking: false,
    error: broken ? ({ code: 4 } as MediaError) : null,
    get currentTime() {
      return time;
    },
    set currentTime(t: number) {
      time = t;
      log.push(`seek ${name}`);
      video.seeking = true;
      if (seekMs === null) return;
      setTimeout(() => {
        video.seeking = false;
        events.dispatchEvent(new Event("seeked"));
      }, seekMs);
    },
    play: vi.fn(() => {
      log.push(`play ${name}`);
      return play ? play() : Promise.resolve();
    }),
    pause: vi.fn(() => void log.push(`pause ${name}`)),
    addEventListener: (type: string, listener: () => void) => events.addEventListener(type, listener),
    removeEventListener: (type: string, listener: () => void) => events.removeEventListener(type, listener),
  };
  return video satisfies PlayableVideo;
}

describe("createVideoGroup: playAll and pauseAll", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  test("pauses all, seeks all to the start, and plays all together once every seek is done", async () => {
    const log: string[] = [];
    const videos = [stubVideo("a", log, { seekMs: 10 }), stubVideo("b", log, { seekMs: 50 })];
    const done = createVideoGroup().playAll(videos);
    await vi.advanceTimersByTimeAsync(10);
    expect(log).toEqual(["pause a", "pause b", "seek a", "seek b"]); // a is ready, b is not: nothing plays
    await vi.advanceTimersByTimeAsync(40);
    expect(await done).toBe(0);
    expect(log.slice(4)).toEqual(["play a", "play b"]);
    for (const v of videos) expect(v.currentTime).toBe(0);
  });

  test("a video whose seek never ends holds the others back for 3 seconds at most", async () => {
    const log: string[] = [];
    const videos = [stubVideo("a", log), stubVideo("stuck", log, { seekMs: null })];
    const done = createVideoGroup().playAll(videos);
    await vi.advanceTimersByTimeAsync(2999);
    expect(log).not.toContain("play a");
    await vi.advanceTimersByTimeAsync(1);
    expect(await done).toBe(0);
    expect(log).toContain("play a");
    expect(log).toContain("play stuck");
  });

  test("a file that cannot be played is not waited for", async () => {
    const log: string[] = [];
    const videos = [stubVideo("broken", log, { seekMs: null, broken: true }), stubVideo("b", log)];
    const done = createVideoGroup().playAll(videos);
    await vi.advanceTimersByTimeAsync(0);
    expect(log).toContain("play b");
    await done;
  });

  test("a video that cannot play does not stop the others; failures are counted", async () => {
    const log: string[] = [];
    const videos = [stubVideo("a", log, { play: () => Promise.reject(new Error("NotSupportedError")) }), stubVideo("b", log)];
    const done = createVideoGroup().playAll(videos);
    await vi.advanceTimersByTimeAsync(0);
    expect(await done).toBe(1);
    expect(videos[1].play).toHaveBeenCalledOnce();
  });

  test("pauseAll during the wait for the seeks cancels the pending play", async () => {
    const log: string[] = [];
    const group = createVideoGroup();
    const videos = [stubVideo("a", log, { seekMs: 10 }), stubVideo("b", log, { seekMs: 50 })];
    const done = group.playAll(videos);
    await vi.advanceTimersByTimeAsync(20);
    group.pauseAll(videos);
    await vi.advanceTimersByTimeAsync(5000);
    expect(await done).toBe(0);
    for (const v of videos) expect(v.play).not.toHaveBeenCalled();
    expect(log.slice(4)).toEqual(["pause a", "pause b"]);
  });

  test("pauseAll ends the wait at once: no timer is left", async () => {
    const group = createVideoGroup();
    const videos = [stubVideo("stuck", [], { seekMs: null })];
    const done = group.playAll(videos);
    await vi.advanceTimersByTimeAsync(0);
    expect(vi.getTimerCount()).toBe(1); // the 3 s limit
    group.pauseAll(videos);
    expect(vi.getTimerCount()).toBe(0);
    expect(await done).toBe(0);
  });

  test("cancel stops a pending play without pausing", async () => {
    const log: string[] = [];
    const group = createVideoGroup();
    const videos = [stubVideo("a", log, { seekMs: 50 })];
    const done = group.playAll(videos);
    group.cancel();
    await vi.advanceTimersByTimeAsync(100);
    expect(await done).toBe(0);
    expect(log).toEqual(["pause a", "seek a"]);
  });

  test("playAll while one is waiting does not start a second wait", async () => {
    const log: string[] = [];
    const group = createVideoGroup();
    const videos = [stubVideo("a", log, { seekMs: 50 }), stubVideo("b", log, { seekMs: 50 })];
    const first = group.playAll(videos);
    await vi.advanceTimersByTimeAsync(20);
    const second = group.playAll(videos);
    await vi.advanceTimersByTimeAsync(100);
    expect(await first).toBe(0);
    expect(await second).toBe(0);
    expect(log).toEqual(["pause a", "pause b", "seek a", "seek b", "play a", "play b"]);
  });

  test("after a play was cancelled or has started, playAll starts again", async () => {
    const log: string[] = [];
    const group = createVideoGroup();
    const videos = [stubVideo("a", log, { seekMs: 10 })];
    const plays = () => log.filter((l) => l === "play a").length;
    const cancelled = group.playAll(videos);
    group.pauseAll(videos);
    await cancelled;
    for (const expected of [1, 2]) {
      const done = group.playAll(videos);
      await vi.advanceTimersByTimeAsync(10);
      await done;
      expect(plays()).toBe(expected);
    }
  });

  test("pauseAll pauses every video", () => {
    const videos = [stubVideo("a", []), stubVideo("b", [])];
    createVideoGroup().pauseAll(videos);
    for (const v of videos) expect(v.pause).toHaveBeenCalledOnce();
  });
});

describe("toStart", () => {
  test("sends every video back to its beginning", () => {
    const videos = [{ currentTime: 12.5 }, { currentTime: 0 }, { currentTime: 3 }];
    createVideoGroup().toStart(videos);
    expect(videos.map((v) => v.currentTime)).toEqual([0, 0, 0]);
  });
});
