/** The flattened config (`.`-joined keys) as a tree, and its search. YAML keys can contain dots
 * themselves (joint-name regexes such as `.*_hip_pitch_joint`), so a key cannot always be split
 * back exactly; the rules below keep such names whole and never give an empty name. */

export interface ConfigNode {
  name: string; // this part of the key
  key: string; // the config key up to and including this part
  hasValue: boolean; // the key itself is in the config (a node can also have children)
  value: unknown;
  children: ConfigNode[];
}

/** The parts of a flattened key. A `.` is a separator except right before `*` or `+` (a regex in
 * a YAML key). A dot that would leave an empty part (leading, trailing or doubled dots) belongs to
 * the neighbouring part instead: `a..b` is `a`, `.b`. */
export function splitConfigKey(key: string): string[] {
  const parts: string[] = [];
  let dots = "";
  for (const piece of key.split(/\.(?![*+])/)) {
    if (piece === "") dots += ".";
    else {
      parts.push(dots + piece);
      dots = "";
    }
  }
  if (parts.length === 0) return [key === "" ? '""' : key];
  if (dots !== "") parts[parts.length - 1] += dots;
  return parts;
}

/** The config as a tree; nodes keep the order in which their keys first appear. */
export function buildConfigTree(config: Record<string, unknown>): ConfigNode[] {
  const root: ConfigNode = { name: "", key: "", hasValue: false, value: undefined, children: [] };
  const index = new Map<ConfigNode, Map<string, ConfigNode>>();
  for (const [key, value] of Object.entries(config)) {
    const parts = splitConfigKey(key);
    let node = root;
    parts.forEach((name, i) => {
      let byName = index.get(node);
      if (byName === undefined) index.set(node, (byName = new Map()));
      let child = byName.get(name);
      if (child === undefined) {
        child = { name, key: parts.slice(0, i + 1).join("."), hasValue: false, value: undefined, children: [] };
        byName.set(name, child);
        node.children.push(child);
      }
      node = child;
    });
    node.key = key;
    node.hasValue = true;
    node.value = value;
  }
  return root.children;
}

/** A config value as written, not rounded: strings as they are, everything else as JSON. */
export function formatConfigValue(value: unknown): string {
  return typeof value === "string" ? value : String(JSON.stringify(value));
}

/** The entries whose key is in `keys` (for example the keys that differ from the baseline). */
export function onlyKeys(config: Record<string, unknown>, keys: string[]): Record<string, unknown> {
  const wanted = new Set(keys);
  return Object.fromEntries(Object.entries(config).filter(([key]) => wanted.has(key)));
}

/** The entries whose key or shown value contains `query`, ignoring case. */
export function filterConfig(config: Record<string, unknown>, query: string): Record<string, unknown> {
  const q = query.trim().toLowerCase();
  if (q === "") return config;
  return Object.fromEntries(
    Object.entries(config).filter(
      ([key, value]) => key.toLowerCase().includes(q) || formatConfigValue(value).toLowerCase().includes(q),
    ),
  );
}
