/** The compared runs hidden in the charts: `hide=<run ID>` in the compare URL, repeated. */

/** The hidden run IDs in the URL, in order, without empty or repeated ones. */
export function parseHidden(params: URLSearchParams): string[] {
  return [...new Set(params.getAll("hide").filter((id) => id !== ""))];
}

/** The URL with `hidden` as the hidden runs, in that order; IDs that are not among the compared
 * runs (`ids`) are dropped. */
export function withHidden(params: URLSearchParams, hidden: readonly string[], ids: readonly string[]): URLSearchParams {
  const next = new URLSearchParams(params);
  next.delete("hide");
  for (const id of hidden) if (ids.includes(id)) next.append("hide", id);
  return next;
}

/** Hides `id` (added at the end) or shows it again. */
export function toggleHidden(hidden: readonly string[], id: string): string[] {
  return hidden.includes(id) ? hidden.filter((x) => x !== id) : [...hidden, id];
}

/** Shows only `id` of the compared runs `ids`; when it already is the only one shown, shows all. */
export function solo(hidden: readonly string[], ids: readonly string[], id: string): string[] {
  const shown = ids.filter((x) => !hidden.includes(x));
  if (shown.length === 1 && shown[0] === id) return [];
  return ids.filter((x) => x !== id);
}
