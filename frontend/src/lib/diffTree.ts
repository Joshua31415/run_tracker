/** Config diff rows as a tree of their dotted keys, so that a shared prefix such as
 * `agent.algorithm` is shown once and each row only its own last parts. */

export interface DiffNode<T> {
  label: string; // the key parts this node adds to its parent's path, joined with "."
  path: string; // the full dotted path
  items: T[]; // the rows at this path (usually none or one)
  children: DiffNode<T>[];
}

interface Raw<T> {
  part: string;
  path: string;
  items: T[];
  children: Map<string, Raw<T>>;
}

const byPart = <T>(a: Raw<T>, b: Raw<T>) => (a.part < b.part ? -1 : a.part > b.part ? 1 : 0);

/** A node without rows of its own and with one child is merged with that child, so a chain of
 * single parts reads as one label (`mode_reward_model.target_mode_distance`). */
function compress<T>(raw: Raw<T>, keep: ReadonlySet<string>): DiffNode<T> {
  let node = raw;
  let label = raw.part;
  while (node.items.length === 0 && node.children.size === 1 && !keep.has(node.path)) {
    node = node.children.values().next().value as Raw<T>;
    label += `.${node.part}`;
  }
  const children = [...node.children.values()].sort(byPart).map((child) => compress(child, keep));
  return { label, path: node.path, items: node.items, children };
}

/** The tree of `items` by `keyOf(item)`, children sorted by key part. Keys under `base` are taken
 * relative to it (the rows inside a folded section, under the section's parent). The key "" (the
 * top of the config) is a node of its own, labelled "(top level)". A path in `keep` is a node of
 * its own: a chain of single parts stops there. */
export function diffTree<T>(
  items: readonly T[],
  keyOf: (item: T) => string,
  base = "",
  keep: ReadonlySet<string> = new Set(),
): DiffNode<T>[] {
  const root: Raw<T> = { part: "", path: base, items: [], children: new Map() };
  const top: T[] = [];
  for (const item of items) {
    const key = keyOf(item);
    const relative = base !== "" && key.startsWith(`${base}.`) ? key.slice(base.length + 1) : key;
    if (relative === "") {
      top.push(item);
      continue;
    }
    let node = root;
    for (const part of relative.split(".")) {
      let next = node.children.get(part);
      if (next === undefined) {
        next = { part, path: node.path === "" ? part : `${node.path}.${part}`, items: [], children: new Map() };
        node.children.set(part, next);
      }
      node = next;
    }
    node.items.push(item);
  }
  const nodes = [...root.children.values()].sort(byPart).map((child) => compress(child, keep));
  return top.length > 0 ? [{ label: "(top level)", path: "", items: top, children: [] }, ...nodes] : nodes;
}

/** The parent path of a dotted key ("" at the top). */
export const parentPath = (key: string) => key.slice(0, Math.max(key.lastIndexOf("."), 0));

/** The names a side of a fold lists, or "(none)". */
export const sectionList = (names: readonly string[]) => (names.length > 0 ? names.join(", ") : "(none)");
