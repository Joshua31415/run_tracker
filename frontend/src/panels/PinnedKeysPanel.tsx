import { errorText } from "../api/client";
import { useRunConfig } from "../api/hooks";
import { Panel } from "../components/Panel";
import { formatConfigValue } from "../lib/configTree";
import type { Pins } from "../lib/pins";
import "./PinnedKeysPanel.css";

/** The pinned config keys (`settings.pinned_config_keys`) with this run's values, as compared: a key
 * the code renamed shows the run's value under its old name, an added key its default. Keys are
 * pinned on the Config tab; the "×" unpins one here. */
export function PinnedKeysPanel({ runId, pins }: { runId: string; pins: Pins }) {
  const config = useRunConfig(runId, true);

  let body;
  if (pins.failed) body = <div className="muted">Not available: the settings could not be loaded.</div>;
  else if (!pins.loaded) body = <div className="muted">Loading…</div>;
  else if (pins.items.length === 0) body = <div className="muted">No pinned keys. Pin keys on the Config tab.</div>;
  else if (config.isError) body = <div className="message error">Could not load the config: {errorText(config.error)}</div>;
  else if (!config.data) body = <div className="muted">Loading…</div>;
  else {
    const values = config.data;
    body = (
      <table>
        <tbody>
          {pins.items.map((key) => (
            <tr key={key}>
              <td className="pinned-key">{key}</td>
              <td>{key in values ? formatConfigValue(values[key]) : "(not set)"}</td>
              <td className="pinned-unpin">
                <button
                  className="remove-button"
                  aria-label={`Unpin ${key}`}
                  title="Unpin"
                  disabled={pins.saving}
                  onClick={() => pins.toggle(key)}
                >
                  ×
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    );
  }
  return (
    <Panel title="Pinned config keys" className="pinned-keys-panel">
      {body}
    </Panel>
  );
}
