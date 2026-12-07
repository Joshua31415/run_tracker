import { useEffect, useState } from "react";
import { errorText, visualizationUrl } from "../api/client";
import { useOpenFolder } from "../api/hooks";
import type { CheckpointGroup } from "../api/types";
import { useCapabilities } from "../api/useCapabilities";
import { ImageView } from "../components/ImageView";
import type { Point } from "../components/ContextMenu";
import { Panel } from "../components/Panel";
import { useVideoGroup } from "../components/useVideoGroup";
import { VideoControls } from "../components/VideoControls";
import { useVisualizationMenu } from "../components/VisualizationMenu";
import { VideoPlayer } from "../components/VideoPlayer";
import { useErrorLine } from "../lib/feedback";
import { groupLabel } from "../lib/checkpointGroups";
import { videoGridStyle } from "../lib/videoWidth";
import "./VisualizationPanel.css";

const NOTE_SHOWN_MS = 2000;

interface Props {
  runId: string;
  step: string; // what one step of the run is called, e.g. "iteration"
  groups: CheckpointGroup[]; // the run's checkpoint groups, as `/api/run` lists them
  selected: CheckpointGroup | undefined; // the group shown, one of `groups`; undefined when there are none
  onSelect: (group: CheckpointGroup) => void;
  runDir: string; // the run's visualization folder: shown while it has none so that new ones are easy to drop in; own files go there
  columns?: number;
  keysOnAll?: boolean; // the keys act on all videos before a video or a button was clicked (see `useVideoGroup`)
}

/** The visualizations (videos and images) of one checkpoint group of a run in a grid with their
 * file names, and the group's folder with a copy button and "Open folder" (opens it in the file
 * manager on the desktop the server runs on, when it has one); a checkpoint's folder says, on
 * hover, where the run's own files go. With two or more groups, "Checkpoint" chooses the group
 * shown; a note on how its visualizations were made shows below the toolbar as a warning. A video
 * is a `VideoPlayer`, an image an `ImageView` (a click opens it at full size). "Play all" starts
 * every shown video together from the beginning (they loop), "Pause all" stops them, "To start"
 * sends them all back to the beginning, and the speed control sets the playback speed of all of
 * them. Dragging the edge or the corner of a video sets the width of all videos and images (see
 * `useVideoWidth`); until then, `columns` of them share the width. Right-clicking a video or an
 * image offers "Show in folder" (see `useVisualizationMenu`), when the server has a desktop. */
export function VisualizationPanel({ runId, step, groups, selected, onSelect, runDir, columns = 3, keysOnAll = false }: Props) {
  const { desktop } = useCapabilities().features;
  const [copyState, setCopyState] = useState<"" | "copied" | "failed">("");
  // "Copied" goes away after a moment; the timer is cleared when the panel goes first.
  useEffect(() => {
    if (copyState !== "copied") return;
    const timer = setTimeout(() => setCopyState(""), NOTE_SHOWN_MS);
    return () => clearTimeout(timer);
  }, [copyState]);
  const openFolder = useOpenFolder();
  const [opened, setOpened] = useState(false);
  useEffect(() => {
    if (!opened) return;
    const timer = setTimeout(() => setOpened(false), NOTE_SHOWN_MS);
    return () => clearTimeout(timer);
  }, [opened]);
  const resetOpen = openFolder.reset;
  const showFeedback = useErrorLine(); // "Show in folder" of one file
  const visualizationMenu = useVisualizationMenu(showFeedback, () => setOpened(true));
  const openMenu = visualizationMenu.open; // undefined without a desktop
  const playback = useVideoGroup({ keysOnAll });
  const visualizations = selected?.visualizations ?? [];
  const dir = selected?.dir ?? runDir;
  const clearShown = showFeedback.clear;
  // an error about another folder goes
  useEffect(() => {
    resetOpen();
    clearShown();
  }, [dir, resetOpen, clearShown]);
  const dirTitle =
    selected && selected.iteration !== null
      ? `${dir}\n\nRendered visualizations of this checkpoint. Your own files go in ${runDir}.`
      : dir;
  const copyPath = () => {
    // The clipboard API exists only on secure origins; 127.0.0.1 and localhost count as secure.
    if (!navigator.clipboard) return setCopyState("failed");
    setCopyState(""); // a second copy shows "Copied" for the full time again
    navigator.clipboard.writeText(dir).then(
      () => setCopyState("copied"),
      () => setCopyState("failed"),
    );
  };
  const openShown = () => {
    setOpened(false);
    showFeedback.clear();
    openFolder.mutate(
      { runId, what: "visualizations", iteration: selected?.iteration ?? null },
      { onSuccess: () => setOpened(true) },
    );
  };
  const keyOf = (group: CheckpointGroup) => String(group.iteration); // "null" for the own files

  return (
    <Panel title={`Visualizations (${visualizations.length})`} className="visualization-panel">
      <div className="visualization-folder">
        {groups.length > 1 && selected && (
          <select
            className="text-input"
            aria-label="Checkpoint"
            title="The checkpoint whose visualizations are shown"
            value={keyOf(selected)}
            onChange={(e) => onSelect(groups.find((g) => keyOf(g) === e.target.value)!)}
          >
            {groups.map((g) => (
              <option key={keyOf(g)} value={keyOf(g)}>
                {groupLabel(g, step)}
              </option>
            ))}
          </select>
        )}
        <code title={dirTitle}>{dir}</code>
        <button className="button" onClick={copyPath}>
          Copy path
        </button>
        {desktop && (
          <button
            className="button"
            disabled={openFolder.isPending}
            title="Open this folder in the file manager on the desktop the dashboard runs on (on its screen, also when this page is viewed from another computer)"
            onClick={openShown}
          >
            Open folder
          </button>
        )}
        {copyState === "copied" && <span className="muted">Copied</span>}
        {opened && <span className="muted">Opened on the desktop</span>}
        {openFolder.isError && <span className="message error">{errorText(openFolder.error)}</span>}
        {showFeedback.error !== null && <span className="message error">{showFeedback.error}</span>}
        {copyState === "failed" && <span className="message error">Could not copy; select the path instead</span>}
        <span className="spacer" />
        <VideoControls group={playback} count={visualizations.filter((v) => v.kind === "video").length} />
      </div>
      {selected?.note && <p className="visualization-note">{`⚠ ${selected.note}`}</p>}
      {visualizations.length === 0 ? (
        <p className="muted">
          No visualizations yet. Put videos (.mp4, .webm) or images (.png, .jpg, .webp) in this folder.
        </p>
      ) : (
        <div
          className="visualization-grid"
          style={videoGridStyle(playback.width) ?? { gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
        >
          {visualizations.map(({ name, kind }) => {
            const src = visualizationUrl(runId, name, selected?.iteration);
            const onContextMenu =
              openMenu &&
              ((at: Point) => {
                setOpened(false);
                resetOpen();
                openMenu({ runId, iteration: selected?.iteration ?? null, file: name }, at);
              });
            return kind === "image" ? (
              <ImageView key={name} src={src} caption={name} onContextMenu={onContextMenu} />
            ) : (
              <VideoPlayer
                key={name}
                src={src}
                caption={name}
                speed={playback.speed}
                ref={playback.register(name)}
                onResize={playback.setWidth}
                onContextMenu={onContextMenu}
              />
            );
          })}
        </div>
      )}
      {visualizationMenu.menu}
    </Panel>
  );
}
