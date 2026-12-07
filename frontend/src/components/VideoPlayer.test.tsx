// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, test, vi } from "vitest";
import { VideoPlayer } from "./VideoPlayer";

/** The player's <video> with play and pause that change `paused` and send the events, as a
 * browser does, and a known duration. */
function showPlayer() {
  render(<VideoPlayer src="/v.mp4" caption="mode_00.mp4" />);
  const video = document.querySelector("video")!;
  let paused = true;
  Object.defineProperty(video, "paused", { get: () => paused, configurable: true });
  Object.defineProperty(video, "duration", { get: () => 1.52, configurable: true });
  video.play = vi.fn(() => {
    paused = false;
    video.dispatchEvent(new Event("play"));
    return Promise.resolve();
  });
  video.pause = vi.fn(() => {
    paused = true;
    video.dispatchEvent(new Event("pause"));
  });
  fireEvent(video, new Event("loadedmetadata"));
  return video;
}

describe("VideoPlayer", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  test("no controls over the picture: they are in the bar below it", () => {
    const video = showPlayer();
    expect(video.controls).toBe(false);
    expect(screen.getByRole("button", { name: "Play" })).toBeTruthy();
    expect(screen.getByRole("slider", { name: "Position" })).toBeTruthy();
    expect(screen.getByText("0:00.00 / 0:01.52")).toBeTruthy();
    expect(screen.getByText("mode_00.mp4")).toBeTruthy();
  });

  test("the button and a click on the picture play and pause", async () => {
    const video = showPlayer();
    await userEvent.click(screen.getByRole("button", { name: "Play" }));
    expect(video.play).toHaveBeenCalledOnce();
    await userEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(video.pause).toHaveBeenCalledOnce();
    await userEvent.click(video);
    expect(video.play).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy();
  });

  test("the seek bar moves the video and the time follows it", () => {
    const video = showPlayer();
    fireEvent.change(screen.getByRole("slider", { name: "Position" }), { target: { value: "0.84" } });
    expect(video.currentTime).toBeCloseTo(0.84);
    expect(screen.getByText("0:00.84 / 0:01.52")).toBeTruthy();
  });

  test("a file that cannot play says so and its controls are off", () => {
    const video = showPlayer();
    fireEvent.error(video);
    expect(screen.getByText("cannot play this file")).toBeTruthy();
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Play" }).disabled).toBe(true);
  });

  test("without onResize the picture has no handles", () => {
    showPlayer();
    expect(document.querySelector(".video-resize")).toBeNull();
  });

  test("dragging the corner reports the new width; a double click resets it", () => {
    const onResize = vi.fn();
    render(<VideoPlayer src="/v.mp4" onResize={onResize} />);
    const frame = document.querySelector<HTMLElement>(".video-frame")!;
    vi.spyOn(frame, "getBoundingClientRect").mockReturnValue({ width: 400 } as DOMRect);
    const corner = document.querySelector(".video-resize-corner")!;
    fireEvent.pointerDown(corner, { button: 0, clientX: 100, clientY: 100, pointerId: 1 });
    fireEvent.pointerMove(corner, { clientX: 260, clientY: 190, pointerId: 1 });
    expect(onResize).toHaveBeenLastCalledWith(560);
    fireEvent.pointerUp(corner, { pointerId: 1 });
    fireEvent.pointerMove(corner, { clientX: 400, clientY: 400, pointerId: 1 });
    expect(onResize).toHaveBeenCalledOnce(); // the drag ended
    fireEvent.doubleClick(corner);
    expect(onResize).toHaveBeenLastCalledWith(null);
  });
});
