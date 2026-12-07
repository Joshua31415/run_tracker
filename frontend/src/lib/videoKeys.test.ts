// @vitest-environment happy-dom
import { describe, expect, test, vi } from "vitest";
import {
  createFrameEstimate,
  frameStepTime,
  stepFrames,
  togglePlayback,
  videoKeyAction,
  type KeyVideo,
  type VideoKeyEvent,
} from "./videoKeys";

const key = (k: string, more: Partial<VideoKeyEvent> = {}): VideoKeyEvent => ({
  key: k,
  repeat: false,
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  shiftKey: false,
  target: document.body,
  ...more,
});

describe("videoKeyAction", () => {
  test("space toggles, the arrows step", () => {
    expect(videoKeyAction(key(" "))).toBe("toggle");
    expect(videoKeyAction(key("ArrowLeft"))).toBe("back");
    expect(videoKeyAction(key("ArrowRight"))).toBe("forward");
    expect(videoKeyAction(key("ArrowUp"))).toBeNull();
    expect(videoKeyAction(key("k"))).toBeNull();
  });

  test("held space toggles once; a held arrow keeps stepping", () => {
    expect(videoKeyAction(key(" ", { repeat: true }))).toBeNull();
    expect(videoKeyAction(key("ArrowRight", { repeat: true }))).toBe("forward");
  });

  test("keys with a modifier are left to the browser", () => {
    for (const mod of ["ctrlKey", "metaKey", "altKey", "shiftKey"] as const)
      expect(videoKeyAction(key("ArrowLeft", { [mod]: true }))).toBeNull();
  });

  test("keys typed into fields, sliders and choice lists keep their meaning; buttons do not", () => {
    const make = (html: string) => {
      const box = document.createElement("div");
      box.innerHTML = html;
      document.body.append(box);
      return box.firstElementChild!;
    };
    for (const html of ['<input type="text">', '<input type="range">', "<textarea></textarea>", "<select></select>"])
      expect(videoKeyAction(key(" ", { target: make(html) }))).toBeNull();
    const editable = make('<div contenteditable="true"><span>x</span></div>');
    expect(videoKeyAction(key(" ", { target: editable.firstElementChild }))).toBeNull();
    expect(videoKeyAction(key(" ", { target: make("<button>Play all</button>") }))).toBe("toggle");
    expect(videoKeyAction(key("ArrowLeft", { target: make("<video></video>") }))).toBe("back");
    const seekBar = make('<div data-video-keys><input type="range"></div>').firstElementChild;
    expect(videoKeyAction(key("ArrowRight", { target: seekBar }))).toBe("forward"); // a video's seek bar
  });
});

describe("frameStepTime", () => {
  const f = 0.02;
  test("goes to the middle of the next or previous frame", () => {
    expect(frameStepTime(0, 10, f, 1)).toBeCloseTo(0.03);
    expect(frameStepTime(1.013, 10, f, 1)).toBeCloseTo(1.03);
    expect(frameStepTime(1.013, 10, f, -1)).toBeCloseTo(0.99);
  });

  test("a time on a frame's start counts as that frame despite rounding", () => {
    expect(frameStepTime(0.06 - 1e-9, 10, f, 1)).toBeCloseTo(0.09); // frame 3 -> the middle of frame 4
  });

  test("stays within the video", () => {
    expect(frameStepTime(0, 10, f, -1)).toBeCloseTo(0.01);
    expect(frameStepTime(9.995, 10, f, 1)).toBeCloseTo(9.99);
    expect(frameStepTime(3, NaN, f, 1)).toBeCloseTo(3.03); // duration not known yet
  });
});

describe("createFrameEstimate", () => {
  test("nothing known until two frames were shown one after the other", () => {
    const e = createFrameEstimate();
    expect(e.frame()).toBeNull();
    e.observe(1, 0.5);
    expect(e.frame()).toBeNull();
    e.observe(3, 0.54); // a frame in between was not seen
    expect(e.frame()).toBeNull();
    e.observe(4, 0.56);
    expect(e.frame()).toBeCloseTo(0.02);
  });

  test("skipped frames do not hide the frame length: it divides every gap", () => {
    const e = createFrameEstimate();
    [0, 0.06, 0.14].forEach((t, i) => e.observe(i, t)); // gaps of 3 and 4 frames
    expect(e.frame()).toBeCloseTo(0.02);
    e.observe(3, 0.2);
    expect(e.frame()).toBeCloseTo(0.02);
  });

  test("times with rounding still give the frame length", () => {
    const e = createFrameEstimate();
    [0, 0.0333, 0.0667, 0.1333].forEach((t, i) => e.observe(i, t)); // 30 fps, gaps of 1, 1 and 2 frames
    expect(e.frame()).toBeCloseTo(1 / 30, 3);
  });

  test("gaps too uneven to divide leave the frame length as it was", () => {
    const e = createFrameEstimate();
    [0, 0.02, 0.0435].forEach((t, i) => e.observe(i, t)); // 0.02, then 0.0235: their divisor would be 3.5 ms
    expect(e.frame()).toBeCloseTo(0.02);
  });

  test("a frame after an interruption (a seek) is no gap", () => {
    const e = createFrameEstimate();
    e.observe(1, 0.76);
    e.interrupt();
    e.observe(2, 1.14);
    expect(e.frame()).toBeNull();
    e.observe(3, 1.16);
    expect(e.frame()).toBeCloseTo(0.02);
  });

  test("a loop back to the start and a repeated frame are no frame length; reset forgets", () => {
    const e = createFrameEstimate();
    e.observe(1, 9.98);
    e.observe(2, 0); // looped
    e.observe(3, 0); // the same frame again
    expect(e.frame()).toBeNull();
    e.observe(4, 0.04);
    expect(e.frame()).toBeCloseTo(0.04);
    e.reset();
    expect(e.frame()).toBeNull();
  });
});

function stubVideo(paused: boolean, time = 1.013): KeyVideo & { play: ReturnType<typeof vi.fn> } {
  const v = {
    currentTime: time,
    duration: 10,
    paused,
    play: vi.fn(() => {
      v.paused = false;
      return Promise.resolve();
    }),
    pause: vi.fn(() => {
      v.paused = true;
    }),
  };
  return v;
}

const stubGroup = (starting = false) => ({
  starting: () => starting,
  pauseAll: vi.fn((videos: { pause: () => void }[]) => videos.forEach((v) => v.pause())),
});

describe("togglePlayback", () => {
  test("plays paused videos from where they are", () => {
    const videos = [stubVideo(true), stubVideo(true)];
    togglePlayback(videos, stubGroup());
    for (const v of videos) {
      expect(v.play).toHaveBeenCalledOnce();
      expect(v.currentTime).toBe(1.013);
    }
  });

  test("pauses all when any plays", () => {
    const videos = [stubVideo(true), stubVideo(false)];
    const group = stubGroup();
    togglePlayback(videos, group);
    expect(group.pauseAll).toHaveBeenCalledWith(videos);
    for (const v of videos) expect(v.play).not.toHaveBeenCalled();
  });

  test("pauses when a Play all is starting, though none plays yet", () => {
    const videos = [stubVideo(true)];
    const group = stubGroup(true);
    togglePlayback(videos, group);
    expect(group.pauseAll).toHaveBeenCalledWith(videos);
    expect(videos[0].play).not.toHaveBeenCalled();
  });

  test("a video that cannot play does not throw", async () => {
    const v = stubVideo(true);
    v.play.mockReturnValue(Promise.reject(new Error("not supported")));
    togglePlayback([v], stubGroup());
    await Promise.resolve();
  });
});

describe("stepFrames", () => {
  test("pauses and moves each video by its own frame length", () => {
    const a = stubVideo(false, 1.013);
    const b = stubVideo(true, 2);
    const group = stubGroup();
    stepFrames([a, b], 1, (v) => (v === a ? 0.02 : 1 / 30), group);
    expect(group.pauseAll).toHaveBeenCalledWith([a, b]);
    expect(a.paused).toBe(true);
    expect(a.currentTime).toBeCloseTo(1.03);
    expect(b.currentTime).toBeCloseTo(2.05); // frame 60 -> the middle of frame 61
  });
});
