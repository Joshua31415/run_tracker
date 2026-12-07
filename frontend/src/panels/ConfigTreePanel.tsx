import { useMemo, useState } from "react";
import { Panel } from "../components/Panel";
import { onlyDiffHint, onlyDiffLabel, type DiffKeys } from "../lib/baseline";
import { buildConfigTree, filterConfig, formatConfigValue, onlyKeys, type ConfigNode } from "../lib/configTree";
import type { Pins } from "../lib/pins";
import "./ConfigTreePanel.css";

interface Props {
  config: Record<string, unknown>;
  pins: Pins; // the pinned config keys; each leaf has a pin toggle
  /** The keys that differ from the baseline or the experiment's most common values, for the
   * "Only differences" toggle, which is off (with a tooltip saying why) until they are known. */
  diffKeys: DiffKeys;
}

/** The flattened config as a collapsible tree, with a search over keys and values. While a search
 * is active, or only the differences are shown, every branch is open. */
export function ConfigTreePanel({ config, pins, diffKeys }: Props) {
  const [query, setQuery] = useState("");
  const [onlyDiff, setOnlyDiff] = useState(false);
  const keys = diffKeys.status === "ready" ? diffKeys.keys : null;
  const diffOnly = onlyDiff && keys !== null;
  const shown = useMemo(
    () => filterConfig(diffOnly ? onlyKeys(config, keys) : config, query),
    [config, diffOnly, keys, query],
  );
  const tree = useMemo(() => buildConfigTree(shown), [shown]);
  const expand = query.trim() !== "" || diffOnly;
  const total = Object.keys(config).length;
  const count = Object.keys(shown).length;

  const actions = (
    <>
      <label className="toggle" title={onlyDiffHint(diffKeys)}>
        <input
          type="checkbox"
          checked={diffOnly}
          disabled={keys === null}
          onChange={(e) => setOnlyDiff(e.target.checked)}
        />
        {onlyDiffLabel(diffKeys)}
      </label>
      <input
        className="text-input config-search"
        type="search"
        placeholder="Search keys and values…"
        aria-label="Search keys and values"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
    </>
  );
  return (
    <Panel title="Config" actions={actions} className="config-panel">
      <div className="muted">{count === total ? `${total} keys` : `${count} of ${total} keys shown`}</div>
      {/* Remounted when branches should all open, or no longer, so they open or close to match. */}
      <ul className="config-tree" key={expand ? "expand" : "browse"}>
        {tree.map((node) => (
          <TreeNode key={node.name} node={node} depth={0} expand={expand} pins={pins} />
        ))}
      </ul>
    </Panel>
  );
}

function leafCount(node: ConfigNode): number {
  return (node.hasValue ? 1 : 0) + node.children.reduce((n, c) => n + leafCount(c), 0);
}

function Value({ node }: { node: ConfigNode }) {
  return (
    <span className="config-value" title={node.key}>
      {formatConfigValue(node.value)}
    </span>
  );
}

function PinToggle({ configKey, pins }: { configKey: string; pins: Pins }) {
  const pinned = pins.items.includes(configKey);
  return (
    <button
      className={pinned ? "config-pin pinned" : "config-pin"}
      aria-pressed={pinned}
      aria-label={pinned ? `Unpin ${configKey}` : `Pin ${configKey}`}
      title={pinned ? "Unpin: no longer show on every run's Overview" : "Pin: show on every run's Overview"}
      disabled={!pins.loaded || pins.saving}
      onClick={() => pins.toggle(configKey)}
    >
      {pinned ? "★" : "☆"}
    </button>
  );
}

/** Top-level branches start open; deeper ones only when `expand` is set. */
function TreeNode({ node, depth, expand, pins }: { node: ConfigNode; depth: number; expand: boolean; pins: Pins }) {
  const [open, setOpen] = useState(expand || depth === 0);
  if (node.children.length === 0) {
    return (
      <li className="config-leaf">
        <span className="config-name">{node.name}</span>
        <Value node={node} />
        <PinToggle configKey={node.key} pins={pins} />
      </li>
    );
  }
  return (
    <li>
      <button className="config-branch" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="config-caret">{open ? "▾" : "▸"}</span>
        <span className="config-name">{node.name}</span>
        <span className="muted">({leafCount(node)})</span>
        {node.hasValue && <Value node={node} />}
      </button>
      {open && (
        <ul>
          {node.children.map((child) => (
            <TreeNode key={child.name} node={child} depth={depth + 1} expand={expand} pins={pins} />
          ))}
        </ul>
      )}
    </li>
  );
}
