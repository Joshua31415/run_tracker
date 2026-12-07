import { useEffect, useRef } from "react";
import { errorText } from "../api/client";
import { useServerStatus } from "../api/hooks";
import { renderSummary } from "../lib/renderProgress";
import { Popover } from "./Popover";
import { RestartButton } from "./RestartButton";
import "./ServerStatus.css";

/** The panel's content: fetched when the panel opens, scrolled to the last log line. "Restart
 * server…" is here rather than in the header, away from the everyday actions. */
function ServerStatusPanel() {
  const status = useServerStatus();
  const box = useRef<HTMLPreElement>(null);

  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [status.data]);

  return (
    <>
      <div className="server-status-head">
        <span className="muted">{status.data?.unit ? `systemctl --user status ${status.data.unit}` : "Server status"}</span>
        <span className="spacer" />
        <button className="button" disabled={status.isFetching} onClick={() => void status.refetch()}>
          {status.isFetching ? "Loading…" : "Refresh"}
        </button>
        <RestartButton />
      </div>
      {status.isError && <div className="error">Could not get the server status: {errorText(status.error)}</div>}
      {/* The render is its own process with its own log; the service's log lines do not show it. */}
      {status.data?.render && <div className="server-status-render">{renderSummary(status.data.render)}</div>}
      {status.data && (
        <pre className="server-status-text" ref={box}>
          {status.data.text}
        </pre>
      )}
    </>
  );
}

/** "Server status" in the header: the service's state and its latest log lines, and "Restart
 * server…". */
export function ServerStatusButton() {
  return (
    <Popover
      label="Server status"
      title="The dashboard service's state and latest log lines (systemctl --user status)"
      align="right"
      className="server-status-panel"
    >
      {() => <ServerStatusPanel />}
    </Popover>
  );
}
