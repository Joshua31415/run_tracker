/** Pure helpers for the runs table's sorting and cell alignment. */

export interface ColumnSort {
  id: string;
  desc: boolean;
}

/** `sorting` if every column it sorts by is among `columnIds`, else `fallback` (a removed user
 * column must not keep the table sorted by nothing). */
export function knownSorting<S extends ColumnSort[]>(sorting: S, columnIds: readonly string[], fallback: S): S {
  return sorting.every((s) => columnIds.includes(s.id)) ? sorting : fallback;
}

const isMissing = (v: unknown) => v === null || v === undefined;

/** True when a column holds numbers only (missing values aside) and at least one number. */
export function isNumericColumn(values: readonly unknown[]): boolean {
  const present = values.filter((v) => !isMissing(v));
  return present.length > 0 && present.every((v) => typeof v === "number");
}

/** Numbers are right-aligned; a missing value (shown as a dash) follows its column. */
export function alignRight(value: unknown, numericColumn: boolean): boolean {
  return typeof value === "number" || (isMissing(value) && numericColumn);
}
