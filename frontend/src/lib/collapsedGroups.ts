/** The sidebar groups the viewer collapsed, by ID, kept in `localStorage` for every tab and visit.
 * All groups start expanded. Storage can be missing, blocked or full; then nothing is remembered. */

const KEY = "tracker.collapsedGroups"; // a JSON array of group IDs; the sweep tree's
/** The key of the Projects tree's collapsed groups (see `lib/projectTree.ts`). */
export const PROJECT_GROUPS_KEY = "tracker.collapsedProjectGroups";

/** The collapsed groups; none when the stored value is missing or unreadable. */
export function loadCollapsed(key: string = KEY): Set<number> {
  try {
    const raw = globalThis.localStorage.getItem(key);
    if (raw === null) return new Set();
    const ids: unknown = JSON.parse(raw);
    if (!Array.isArray(ids)) return new Set();
    return new Set(ids.filter((id): id is number => Number.isInteger(id)));
  } catch {
    return new Set(); // not JSON, or storage blocked
  }
}

export function saveCollapsed(ids: Set<number>, key: string = KEY): void {
  try {
    globalThis.localStorage.setItem(key, JSON.stringify([...ids].sort((a, b) => a - b)));
  } catch {
    // storage blocked or full: kept for this page only
  }
}
