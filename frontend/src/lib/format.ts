/** Display helpers shared by all pages. */

import { MISSING } from "../api/types";
import { SCALAR_STATS } from "./scalarStats";

/** The table column of Claude's line about each run (`Run.description`). */
export const DESCRIPTION_COLUMN = "description";
/** The table column of the sweep each run was submitted in (`Run.sweep`). */
export const SWEEP_COLUMN = "sweep";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DASH = "–";

/** A value for a table cell or a chart tooltip. Numbers get 4 significant digits (integers are
 * kept whole), arrays and objects are compact JSON, null and undefined are a dash. Config values
 * outside the diff tables are shown as written (`formatConfigValue` in lib/configTree.ts). */
export function formatValue(v: unknown): string {
  if (v === null || v === undefined) return DASH;
  if (typeof v === "number") {
    if (Number.isInteger(v)) return String(v);
    return String(Number(v.toPrecision(4)));
  }
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** A value from a config diff: as `formatValue`, but a key the run does not have is `(not set)`. */
export function formatDiffValue(v: unknown): string {
  return v === MISSING ? "(not set)" : formatValue(v);
}

const MIN_DIGITS = 4; // as formatValue
const MAX_DIGITS = 12; // beyond this, differences are floating-point noise

/** `v` with `digits` significant digits, without trailing zeros; integers are kept whole. */
const withDigits = (v: number, digits: number) => (Number.isInteger(v) ? String(v) : String(Number(v.toPrecision(digits))));

/** The values of one row of a diff table, as `formatDiffValue`, but the numbers get as many
 * significant digits as it takes to tell them apart (4 to 12): `0.99975` and `0.99979`, not
 * `0.9998` twice. Numbers equal to 12 digits are shown the same. */
export function formatDiffValues(values: readonly unknown[]): string[] {
  // Rounded to 12 digits first, so that numbers equal to 12 digits stay equal at fewer digits.
  const rounded = (v: number) => Number(withDigits(v, MAX_DIGITS));
  const numbers = [...new Set(values.filter((v) => typeof v === "number").map(rounded))];
  let digits = MIN_DIGITS;
  while (digits < MAX_DIGITS && new Set(numbers.map((v) => withDigits(v, digits))).size < numbers.length) digits++;
  return values.map((v) => (typeof v === "number" ? withDigits(rounded(v), digits) : formatDiffValue(v)));
}

interface DateParts {
  year: number;
  month: number; // 0-11
  day: number;
  hours: number;
  minutes: number;
}

/** `Nov 18 05:44`; a date not in the year of `now` has the year: `Nov 18 2025 05:44`. */
function dateText({ year, month, day, hours, minutes }: DateParts, now: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const yearText = year === now.getFullYear() ? "" : ` ${year}`;
  return `${MONTHS[month]} ${day}${yearText} ${pad(hours)}:${pad(minutes)}`;
}

/** A run's start time as the API gives it (ISO, no timezone), e.g. `Nov 18 05:44`, with the year
 * when it is not the year of `now`. The time is shown as written, not converted. */
export function formatStarted(iso: string | null, now: Date = new Date()): string {
  if (iso === null) return DASH;
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso);
  if (m === null) return iso;
  const [year, month, day, hours, minutes] = m.slice(1).map(Number);
  return dateText({ year, month: month - 1, day, hours, minutes }, now);
}

/** A unix time in seconds, in the browser's local time, e.g. `Nov 18 07:00`, with the year when it
 * is not the year of `now`. */
export function formatUnixTime(seconds: number | null, now: Date = new Date()): string {
  if (seconds === null) return DASH;
  const d = new Date(seconds * 1000);
  const parts = { year: d.getFullYear(), month: d.getMonth(), day: d.getDate(), hours: d.getHours(), minutes: d.getMinutes() };
  return dateText(parts, now);
}

/** `1 run`, `3 runs`: the count and the word, with an s unless the count is 1. */
export function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** `word` with its first letter in upper case, for a heading ("iteration": "Iteration"). */
export const capitalized = (word: string): string => word.charAt(0).toUpperCase() + word.slice(1);

/** The notes page of a project (an experiment in the API). */
export function projectNotesUrl(experiment: string): string {
  return `/notes?${new URLSearchParams({ experiment })}`;
}

export function runUrl(id: string): string {
  return `/run?id=${encodeURIComponent(id)}`;
}

/** A table column's label: `config:a.b` becomes `a.b`; a scalar column is its tag after the
 * statistic's short label (see `SCALAR_STATS`): `scalar:Train/x` (latest value) becomes `Train/x`,
 * `scalar_max:`, `scalar_min:` and `scalar_mean:` (mean of the last 100 points) become
 * `max Train/x`, `min Train/x` and `mean100 Train/x`; `description` (Claude's line about the run)
 * becomes `Description`, `sweep` becomes `Sweep`. */
export function columnLabel(c: string): string {
  if (c === DESCRIPTION_COLUMN) return "Description";
  if (c === SWEEP_COLUMN) return "Sweep";
  if (c.startsWith("config:")) return c.slice("config:".length);
  const stat = SCALAR_STATS.find((s) => c.startsWith(s.prefix));
  if (stat === undefined) return c;
  const tag = c.slice(stat.prefix.length);
  return stat.short === "" ? tag : `${stat.short} ${tag}`;
}

/** A time in a video as m:ss.cc, e.g. "0:01.52"; "–:––" while it is not known. */
export function formatClock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "–:––";
  const hundredths = Math.floor(seconds * 100 + 1e-6);
  const m = Math.floor(hundredths / 6000);
  const s = (hundredths % 6000) / 100;
  return `${m}:${s.toFixed(2).padStart(5, "0")}`;
}
