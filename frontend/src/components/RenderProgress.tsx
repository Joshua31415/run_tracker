import { errorText } from "../api/client";
import { useRenderStatus } from "../api/hooks";
import { useCapabilities } from "../api/useCapabilities";
import { renderBar, renderSummary } from "../lib/renderProgress";
import "./RenderProgress.css";

/** In the header while rendering is on: while a render runs, how many checkpoints of the running
 * step (rendering, then evaluating) are done, as a bar; otherwise "No render running" with an empty
 * bar. Hovering or focusing it opens a panel with the counts of both steps and the runs being
 * rendered or evaluated now, or with what the last render did. "Render status unavailable" when
 * the status could not be fetched (hover for the error; it is tried again with the polling).
 * Nothing until the server has answered, and nothing when the install renders no visualizations (see
 * `useCapabilities`). */
export function RenderProgress() {
  const caps = useCapabilities();
  const status = useRenderStatus(caps.features.render); // polled only while rendering is on
  if (!caps.features.render) return null;
  if (status.isError) {
    return (
      <span className="render-progress error" title={errorText(status.error)}>
        Render status unavailable
      </span>
    );
  }
  if (!status.data) return null;
  const bar = renderBar(status.data);
  const label = bar?.label ?? (status.data.enabled ? "No render running" : "Rendering off");
  return (
    <span className={bar ? "render-progress" : "render-progress idle"} tabIndex={0}>
      <span>{label}</span>
      <progress className="render-progress-bar" value={bar?.fraction ?? 0} max={1} aria-label={label} />
      <span className="render-progress-panel" role="tooltip">
        <span>{bar?.detail ?? renderSummary(status.data)}</span>
        {bar && bar.runs.length > 0 && (
          <>
            <span className="render-progress-activity">{bar.activity}</span>
            <ul className="render-progress-runs">
              {bar.runs.map((run) => (
                <li key={run}>{run}</li>
              ))}
            </ul>
          </>
        )}
      </span>
    </span>
  );
}
