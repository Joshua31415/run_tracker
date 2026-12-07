/** Renamed and added config keys (`Settings.config_key_renames`, `config_key_defaults`): the
 * choices a diff row offers, and editing the two lists. */

import { MISSING, type DiffRow, type KeyDefault, type KeyRename } from "../api/types";

/** Whether one side of the row does not have the key, so it may have been renamed or added. */
export function isOneSided(row: DiffRow): boolean {
  return (row.baseline === MISSING) !== (row.value === MISSING);
}

const parent = (key: string) => key.slice(0, Math.max(key.lastIndexOf("."), 0));
const leaf = (key: string) => key.slice(key.lastIndexOf(".") + 1);

function commonSuffix(a: string, b: string): number {
  let n = 0;
  while (n < a.length && n < b.length && a[a.length - 1 - n] === b[b.length - 1 - n]) n++;
  return n;
}

/** Keys sharing at least this many last characters with the row's key are likely its other name. */
const LIKELY_SUFFIX = 3;

/** The renames that would pair `row` with another row of `rows` whose key only the other side has:
 * the keys whose ending matches the row's key (`LIKELY_SUFFIX`), best match first, or every such key
 * when none matches. The run's names are taken as the new ones
 * when `runIsNewer`, else the reference's. A pair whose last key part is the same and whose
 * sections differ also offers renaming the whole section (`a.b.*` → `a.c.*`), once. */
export function renameChoices(row: DiffRow, rows: DiffRow[], runIsNewer: boolean): KeyRename[] {
  if (!isOneSided(row)) return [];
  const runHas = row.baseline === MISSING; // else the reference has the row's key
  const all = rows
    .filter((other) => isOneSided(other) && (other.baseline === MISSING) !== runHas)
    .map((other) => other.key)
    .sort((a, b) => commonSuffix(b, row.key) - commonSuffix(a, row.key) || a.localeCompare(b));
  const likely = all.filter((key) => commonSuffix(key, row.key) >= LIKELY_SUFFIX);
  const partners = likely.length > 0 ? likely : all;
  const choices: KeyRename[] = [];
  const seen = new Set<string>();
  const add = (rename: KeyRename) => {
    const id = `${rename.old}\n${rename.new}`;
    if (!seen.has(id)) choices.push(rename);
    seen.add(id);
  };
  for (const partner of partners) {
    const [runKey, referenceKey] = runHas ? [row.key, partner] : [partner, row.key];
    const [old, renamed] = runIsNewer ? [referenceKey, runKey] : [runKey, referenceKey];
    add({ old, new: renamed });
    if (
      leaf(old) === leaf(renamed) &&
      parent(old) !== "" &&
      parent(renamed) !== "" &&
      parent(old) !== parent(renamed)
    ) {
      add({ old: `${parent(old)}.*`, new: `${parent(renamed)}.*` });
    }
  }
  return choices;
}

/** `renames` with `rename` added at the end, replacing one of the same old key. */
export function withRename(renames: KeyRename[], rename: KeyRename): KeyRename[] {
  return [...renames.filter((r) => r.old !== rename.old), rename];
}

export function withoutRename(renames: KeyRename[], old: string): KeyRename[] {
  return renames.filter((r) => r.old !== old);
}

/** `renames` with the one of old key `old` turned around (new → old), in its place. Another rename
 * of that new key is dropped: a key is renamed once. */
export function swapRename(renames: KeyRename[], old: string): KeyRename[] {
  const rename = renames.find((r) => r.old === old);
  if (rename === undefined) return renames;
  return renames.filter((r) => r.old !== rename.new).map((r) => (r.old === old ? { old: r.new, new: r.old } : r));
}

/** `defaults` with `item` added at the end, replacing one of the same key. */
export function withDefault(defaults: KeyDefault[], item: KeyDefault): KeyDefault[] {
  return [...defaults.filter((d) => d.key !== item.key), item];
}

export function withoutDefault(defaults: KeyDefault[], key: string): KeyDefault[] {
  return defaults.filter((d) => d.key !== key);
}

/** A typed value: JSON (`0`, `true`, `[256, 256]`, `"text"`), else the text itself as a string. */
export function parseValue(text: string): unknown {
  const trimmed = text.trim();
  try {
    return JSON.parse(trimmed);
  } catch {
    return trimmed;
  }
}

/** The text `parseValue` reads back as `value`: a string as it is unless it would read as JSON. */
export function valueText(value: unknown): string {
  if (typeof value === "string" && parseValue(value) === value) return value;
  return JSON.stringify(value);
}
