import { SpeedControl } from "./SpeedControl";
import type { VideoGroupControls } from "./useVideoGroup";
import "./VideoControls.css";

interface Props {
  group: VideoGroupControls;
  count: number; // the videos shown
}

/** The controls of a group of videos (see `useVideoGroup`): why the last "Play all" failed, the
 * playback speed (with one video or more), and with two or more "Play all" (all together from the
 * beginning), "Pause all" and "To start". Its parts sit in the toolbar around it. */
export function VideoControls({ group, count }: Props) {
  return (
    <span className="video-controls">
      {group.playError !== null && <span className="message error">{group.playError}</span>}
      {count > 0 && <SpeedControl speed={group.speed} onChange={group.setSpeed} />}
      {count > 1 && (
        <>
          <button className="button" title="Start all videos together from the beginning" onClick={group.playAll}>
            ▶ Play all
          </button>
          <button className="button" onClick={group.pauseAll}>
            Pause all
          </button>
          <button
            className="button"
            title="Send all videos back to their beginning; playing ones keep playing"
            onClick={group.toStart}
          >
            ⏮ To start
          </button>
        </>
      )}
    </span>
  );
}
