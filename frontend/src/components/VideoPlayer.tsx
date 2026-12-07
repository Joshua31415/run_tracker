import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type Ref } from "react";
import { formatClock } from "../lib/format";
import type { Point } from "./ContextMenu";
import { VIDEO_KEYS_ATTR } from "../lib/videoKeys";
import { draggedWidth, type ResizeEdge } from "../lib/videoWidth";
import "./VideoPlayer.css";

/** The bar's icons, drawn in the text colour: font symbols for them are missing on some systems,
 * and some show "▶" as a colour emoji. */
const ICONS = {
  play: <path d="M3 1.5v9l7.5-4.5z" />,
  pause: <path d="M2.5 1.5h2.5v9h-2.5zM7 1.5h2.5v9h-2.5z" />,
  fullscreen: <path d="M1 1h4v1.5h-2.5v2.5h-1.5zM7 1h4v4h-1.5v-2.5h-2.5zM1 7h1.5v2.5h2.5v1.5h-4zM9.5 7h1.5v4h-4v-1.5h2.5z" />,
};

function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <svg viewBox="0 0 12 12" width="10" height="10" fill="currentColor" aria-hidden="true">
      {ICONS[name]}
    </svg>
  );
}

interface Props {
  src: string;
  caption?: string; // shown below the video, e.g. the file name
  speed?: number; // playback speed; 1 when left out
  ref?: Ref<HTMLVideoElement>;
  /** Called with the new width while the right edge, the bottom edge or the corner of the picture
   * is dragged, and with null on a double click there (back to the page's own layout); without
   * it the picture has no handles. */
  onResize?: (width: number | null) => void;
  /** A right-click on the video, with the mouse position; without it the browser's own menu shows. */
  onContextMenu?: (at: Point) => void;
}

const RESIZE_TITLE = "Drag to resize all videos; double-click to reset";

/** The handles on the right edge, the bottom edge and the bottom-right corner of the picture. A
 * drag reports the width the picture would have; the caller sets it on all videos. */
function ResizeHandles({ frame, onResize }: { frame: () => HTMLElement | null; onResize: (width: number | null) => void }) {
  const drag = useRef<{ edge: ResizeEdge; x: number; y: number; width: number } | null>(null);
  const start = (edge: ResizeEdge) => (e: ReactPointerEvent<HTMLElement>) => {
    const el = frame();
    if (!el || e.button !== 0) return;
    e.preventDefault(); // no text selection while dragging
    e.currentTarget.setPointerCapture?.(e.pointerId);
    drag.current = { edge, x: e.clientX, y: e.clientY, width: el.getBoundingClientRect().width };
  };
  const move = (e: ReactPointerEvent<HTMLElement>) => {
    const d = drag.current;
    if (d) onResize(draggedWidth(d.width, d.edge, e.clientX - d.x, e.clientY - d.y));
  };
  const end = () => {
    drag.current = null;
  };
  const handle = (edge: ResizeEdge) => (
    <div
      className={`video-resize video-resize-${edge}`}
      title={RESIZE_TITLE}
      aria-hidden="true"
      onPointerDown={start(edge)}
      onPointerMove={move}
      onPointerUp={end}
      onPointerCancel={end}
      onDoubleClick={() => onResize(null)}
    />
  );
  return (
    <>
      {handle("right")}
      {handle("bottom")}
      {handle("corner")}
    </>
  );
}

/** A video in a 16:9 box, letterboxed in black, with its controls in a bar below it so that
 * nothing covers the picture: play/pause, a seek bar, the time and fullscreen. A click on the
 * picture plays or pauses too. It starts again when it reaches its end and plays at `speed`. A
 * file the browser cannot play says so below the box instead of leaving it black. On the seek
 * bar, ← and → step frames like everywhere else (see `useVideoGroup`). With `onResize`, the
 * edges and the corner of the picture can be dragged to resize it (see `ResizeHandles`). With
 * `onContextMenu`, a right-click anywhere on it calls that instead of the browser's menu. */
export function VideoPlayer({ src, caption, speed = 1, ref, onResize, onContextMenu }: Props) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(NaN);
  // The <video> is found through the box around it, which leaves `ref` to the caller.
  const box = useRef<HTMLElement>(null);
  const video = () => box.current?.querySelector("video") ?? null;

  // The speed is set on the element: React has no attribute for it. Loading another file resets
  // the element to its default speed, so that is set too.
  useEffect(() => {
    const v = video();
    if (!v) return;
    v.defaultPlaybackRate = speed;
    v.playbackRate = speed;
  }, [speed, src]);

  // The bar follows the element: its events while paused, every painted frame while it plays
  // (`timeupdate` alone comes only a few times a second, too few for a 1.5 s video).
  useEffect(() => {
    const v = video();
    if (!v) return;
    let frame = 0;
    const tick = () => {
      setTime(v.currentTime);
      frame = requestAnimationFrame(tick);
    };
    const sync = () => {
      setPlaying(!v.paused);
      setTime(v.currentTime);
      setDuration(v.duration);
      cancelAnimationFrame(frame);
      if (!v.paused) frame = requestAnimationFrame(tick);
    };
    const events = ["play", "pause", "seeked", "timeupdate", "loadedmetadata", "durationchange", "emptied"];
    for (const type of events) v.addEventListener(type, sync);
    sync();
    return () => {
      cancelAnimationFrame(frame);
      for (const type of events) v.removeEventListener(type, sync);
    };
  }, [src]);

  const toggle = () => {
    const v = video();
    if (!v) return;
    if (v.paused) v.play().catch(() => {}); // a file that cannot play says so below the box
    else v.pause();
  };
  const seek = (t: number) => {
    const v = video();
    if (!v) return;
    v.currentTime = t;
    setTime(t);
  };
  const fullscreen = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void box.current?.requestFullscreen?.();
  };

  const failed = failedSrc === src; // another file chosen: tried afresh
  const known = Number.isFinite(duration) && duration > 0;
  return (
    <figure
      className="video-player"
      ref={box}
      onContextMenu={
        onContextMenu &&
        ((e) => {
          e.preventDefault();
          onContextMenu({ x: e.clientX, y: e.clientY });
        })
      }
    >
      <div className="video-frame">
        <video ref={ref} loop preload="metadata" src={src} onClick={toggle} onError={() => setFailedSrc(src)} />
        {onResize && <ResizeHandles frame={() => box.current?.querySelector<HTMLElement>(".video-frame") ?? null} onResize={onResize} />}
      </div>
      <div className="video-bar" {...{ [VIDEO_KEYS_ATTR]: "" }}>
        <button
          className="video-bar-button"
          aria-label={playing ? "Pause" : "Play"}
          title={playing ? "Pause (space)" : "Play (space)"}
          disabled={failed}
          onClick={toggle}
        >
          <Icon name={playing ? "pause" : "play"} />
        </button>
        <input
          type="range"
          className="video-seek"
          aria-label="Position"
          title="Position (← → one frame)"
          min={0}
          max={known ? duration : 1}
          step="any"
          value={known ? Math.min(time, duration) : 0}
          disabled={failed || !known}
          onChange={(e) => seek(Number(e.target.value))}
        />
        <span className="video-time">
          {formatClock(time)} / {known ? formatClock(duration) : formatClock(NaN)}
        </span>
        <button className="video-bar-button" aria-label="Fullscreen" title="Fullscreen" disabled={failed} onClick={fullscreen}>
          <Icon name="fullscreen" />
        </button>
      </div>
      {(caption !== undefined || failed) && (
        <figcaption>
          {caption !== undefined && (
            <span className="video-player-name" title={caption}>
              {caption}
            </span>
          )}
          {failed && <span className="video-player-error">cannot play this file</span>}
        </figcaption>
      )}
    </figure>
  );
}
