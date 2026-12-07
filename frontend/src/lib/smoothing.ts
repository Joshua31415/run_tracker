/** Curve smoothing and scalar tag grouping. */

/** TensorBoard's smoothing: an exponential moving average, debiased so that the first points are
 * not pulled towards zero. `weight` 0 is no smoothing, values near 1 smooth strongly. Null values
 * stay null and are skipped: they do not move the average. */
export function ema(values: (number | null)[], weight: number): (number | null)[] {
  let last = 0;
  let count = 0;
  return values.map((v) => {
    if (v === null) return null;
    last = last * weight + (1 - weight) * v;
    count += 1;
    const debias = 1 - weight ** count;
    return debias === 0 ? v : last / debias;
  });
}

const OTHER = "other";

/** Tags grouped by the text before their first `/`, groups and tags sorted; tags without a `/`
 * go to the group "other", which comes last. */
export function groupTags(tags: string[]): { prefix: string; tags: string[] }[] {
  const groups = new Map<string, string[]>();
  for (const tag of [...tags].sort()) {
    const slash = tag.indexOf("/");
    const prefix = slash === -1 ? OTHER : tag.slice(0, slash);
    groups.set(prefix, [...(groups.get(prefix) ?? []), tag]);
  }
  const byPrefix = (a: string, b: string) => (a === OTHER ? 1 : b === OTHER ? -1 : a < b ? -1 : a > b ? 1 : 0);
  return [...groups.keys()].sort(byPrefix).map((prefix) => ({ prefix, tags: groups.get(prefix)! }));
}

/** The tags without the `<tag>/time` series, which hold wall-clock time, not a curve. */
export function splitTimeTags(tags: string[]): string[] {
  return tags.filter((t) => !t.endsWith("/time"));
}
