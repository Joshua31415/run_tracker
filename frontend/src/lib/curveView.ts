/** How the run page shows curves: the curve controls, the open sections and the name filter of the
 * Curves tab. One view for all runs, kept for the browser tab, so that it stays the same when
 * switching tabs or runs. The compare page uses the same curve controls (not the sections or the
 * filter). */

import { useCallback, useState } from "react";
import { DEFAULT_CURVE_CONTROLS, type PlotOptions } from "./curveData";
import { isStringArray, sessionValue } from "./sessionValue";

export interface CurveView extends PlotOptions {
  open: string[] | null; // the open sections (tag prefixes); null until chosen, see `defaultOpenSections`
  filter: string; // see `matchesCurveFilter`
}

export const DEFAULT_CURVE_VIEW: CurveView = { ...DEFAULT_CURVE_CONTROLS, open: null, filter: "" };

function isCurveView(v: unknown): v is CurveView {
  if (typeof v !== "object" || v === null) return false;
  const view = v as Record<string, unknown>;
  return (
    typeof view.smoothing === "number" &&
    view.smoothing >= 0 &&
    view.smoothing <= 0.99 &&
    (view.xAxis === "step" || view.xAxis === "time") &&
    typeof view.logY === "boolean" &&
    (view.open === null || isStringArray(view.open)) &&
    typeof view.filter === "string"
  );
}

export const storedCurveView = sessionValue<CurveView>("tracker.curveView", DEFAULT_CURVE_VIEW, isCurveView);

/** The curve view and a function that changes some of it. */
export function useCurveView(): [CurveView, (change: Partial<CurveView>) => void] {
  const [view, setView] = useState(storedCurveView.get);
  const change = useCallback((part: Partial<CurveView>) => {
    const next = { ...storedCurveView.get(), ...part };
    storedCurveView.set(next);
    setView(next);
  }, []);
  return [view, change];
}

/** Whether the curve `tag` matches `filter`: every word of the filter occurs in it, ignoring case. */
export function matchesCurveFilter(tag: string, filter: string): boolean {
  const name = tag.toLowerCase();
  return filter
    .toLowerCase()
    .split(/\s+/)
    .every((word) => name.includes(word));
}

/** The sections open before any is opened or closed: those with a pinned curve; without one,
 * "Train", else the first section. */
export function defaultOpenSections(sections: { prefix: string; tags: string[] }[], pinned: string[]): string[] {
  const withPin = sections.filter((s) => s.tags.some((t) => pinned.includes(t))).map((s) => s.prefix);
  if (withPin.length > 0) return withPin;
  const first = sections.find((s) => s.prefix === "Train") ?? sections[0];
  return first ? [first.prefix] : [];
}
