/** A value kept for the browser tab: in memory, mirrored to `sessionStorage` so that a reload keeps
 * it. Storage can be missing, blocked or full; then the value lives in memory only. */

export type StorageLike = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function browserStorage(): StorageLike | undefined {
  try {
    return globalThis.sessionStorage; // reading it throws where storage is blocked
  } catch {
    return undefined;
  }
}

export interface SessionValue<T> {
  get: () => T;
  set: (value: T) => void;
}

/** The value under `key`, read from storage on first use; a stored value that `isValid` rejects
 * is ignored. */
export function sessionValue<T>(
  key: string,
  fallback: T,
  isValid: (value: unknown) => value is T,
  storage: () => StorageLike | undefined = browserStorage,
): SessionValue<T> {
  let current = fallback;
  let loaded = false;
  const load = () => {
    loaded = true;
    try {
      const raw = storage()?.getItem(key);
      if (raw === null || raw === undefined) return;
      const stored: unknown = JSON.parse(raw);
      if (isValid(stored)) current = stored;
    } catch {
      // not JSON, or storage blocked: keep the fallback
    }
  };
  return {
    get: () => {
      if (!loaded) load();
      return current;
    },
    set: (value) => {
      loaded = true;
      current = value;
      try {
        storage()?.setItem(key, JSON.stringify(value));
      } catch {
        // storage blocked or full: kept in memory only
      }
    },
  };
}

export const isStringArray = (v: unknown): v is string[] => Array.isArray(v) && v.every((x) => typeof x === "string");

export const isStringRecord = (v: unknown): v is Record<string, string> =>
  typeof v === "object" && v !== null && !Array.isArray(v) && Object.values(v).every((x) => typeof x === "string");
