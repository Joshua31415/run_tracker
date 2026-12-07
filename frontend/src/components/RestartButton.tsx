import { useState } from "react";
import { errorText, getServerInfo } from "../api/client";
import { useRestartServer, useServerInfo } from "../api/hooks";
import { waitForRestart } from "../lib/restart";
import "./RestartButton.css";

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** "Restart server…" in the "Server status" panel: asks first, then asks the server to restart (it
 * has systemd do it) and reloads the page when the new server answers. Disabled when the server
 * was started by hand, which cannot restart itself, and when the server info could not be loaded. */
export function RestartButton() {
  const info = useServerInfo();
  const restart = useRestartServer();
  const [state, setState] = useState<"idle" | "restarting" | "lost">("idle");
  if (info.isError) {
    return (
      <span className="restart">
        <button className="button" disabled title={`Could not load the server info: ${errorText(info.error)}`}>
          Restart server…
        </button>
      </span>
    );
  }
  if (!info.data) return null;
  const { restartable, started_at, unit } = info.data;
  // The unit as `systemctl` takes it; ".service" can be left out.
  const statusCommand = unit ? `systemctl --user status ${unit.replace(/\.service$/, "")}` : null;

  const onClick = () => {
    const text = "Restart the dashboard server?\n\nIt is away for a few seconds; this page reloads when it is back.";
    if (!window.confirm(text)) return;
    restart.mutateAsync().then(
      async () => {
        setState("restarting");
        const getStartedAt = async () => (await getServerInfo()).started_at;
        if (await waitForRestart({ startedAt: started_at, getStartedAt, sleep })) window.location.reload();
        else setState("lost");
      },
      () => {}, // shown from restart.error
    );
  };

  return (
    <span className="restart">
      {restart.isError && <span className="error">Restart failed: {errorText(restart.error)}</span>}
      {state === "lost" && (
        <span className="error" title={statusCommand ? `On the desktop: ${statusCommand}` : undefined}>
          The server did not come back within a minute
        </span>
      )}
      <button
        className="button"
        disabled={!restartable || restart.isPending || state === "restarting"}
        title={
          restartable
            ? "Restart the dashboard server, e.g. to load changed code or config.toml"
            : "Not available: the server was started by hand, not as the systemd service"
        }
        onClick={onClick}
      >
        {state === "restarting" ? "Restarting…" : "Restart server…"}
      </button>
    </span>
  );
}
