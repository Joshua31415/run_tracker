import { useState } from "react";
import { useOpenFolder } from "../api/hooks";
import { useCapabilities } from "../api/useCapabilities";
import { withFeedback, type ActionFeedback } from "../lib/feedback";
import { ContextMenu, type Point } from "./ContextMenu";

/** A video or image file of a run: in the checkpoint folder of `iteration`, or (null) among its own files. */
export interface VisualizationTarget {
  runId: string;
  iteration: number | null;
  file: string;
}

const SHOW_TITLE =
  "Open the file's folder with the file selected, in the file manager on the desktop the dashboard runs on (on its screen, also when this page is viewed from another computer)";

/** The right-click menu of a video or an image: "Show in folder". `open` shows it at the mouse for one file;
 * it is undefined when the server has no desktop to show the folder on (then the browser's own
 * menu stays). `menu` is the element to render (null while closed). A failure goes to `feedback`;
 * `onShown` runs when the file manager was opened. */
export function useVisualizationMenu(feedback: ActionFeedback, onShown?: () => void) {
  const { desktop } = useCapabilities().features;
  const [state, setState] = useState<{ at: Point; target: VisualizationTarget } | null>(null);
  const openFolder = useOpenFolder();
  const close = () => setState(null);
  const show = ({ runId, iteration, file }: VisualizationTarget) => {
    close();
    withFeedback(openFolder.mutateAsync({ runId, what: "visualizations", iteration, file }), feedback, onShown);
  };
  const menu =
    state === null ? null : (
      <ContextMenu key={`${state.at.x},${state.at.y}`} at={state.at} onClose={close}>
        <div className="menu-list">
          <div className="menu-heading small-heading">{state.target.file}</div>
          <button className="menu-item" disabled={openFolder.isPending} title={SHOW_TITLE} onClick={() => show(state.target)}>
            Show in folder
          </button>
        </div>
      </ContextMenu>
    );
  const open = desktop ? (target: VisualizationTarget, at: Point) => setState({ at, target }) : undefined;
  return { open, menu: desktop ? menu : null };
}
