/** Charts that work together: the charts of a page section with the same x axis kind share the
 * cursor (by x value) and the x range (a zoom). The group keeps the zoom, so that a chart drawn
 * again (new smoothing, log y, a hidden run) or added later shows it too; a chart drawn for
 * another x axis kind forgets it. */

import type { XAxis } from "./curveData";

export interface XRange {
  min: number;
  max: number;
}

/** What the group does to a chart. */
export interface SyncedChart {
  /** Show the cursor at `x`, or hide it (null). */
  showCursorAt(x: number | null): void;
  showXRange(range: XRange): void;
  /** Show all of x (no zoom). */
  showAllX(): void;
}

/** A chart's place in its group: the chart reports its own cursor and zoom through it. */
export interface ChartLink {
  /** The pointer is at `x` on this chart, or left it (null). */
  cursorMoved(x: number | null): void;
  /** The chart was zoomed to `range` (a drag). */
  zoomed(range: XRange): void;
  /** The chart's zoom was reset (a double-click). */
  zoomReset(): void;
  /** The group's zoom, null when there is none. */
  range(): XRange | null;
  leave(): void;
}

export interface ChartGroup {
  /** Adds a chart; it is shown the group's zoom at once. A chart of another x axis kind than the
   * zoom's makes the group forget the zoom. */
  join(chart: SyncedChart, xAxis: XAxis): ChartLink;
  /** Whether the charts of `xAxis` are zoomed. */
  isZoomed(xAxis: XAxis): boolean;
  /** Shows all of x on every chart (a "Reset zoom" button). */
  resetZoom(): void;
  /** Calls `onChange` when the zoom is set or reset; returns the unsubscribe function (for
   * `useSyncExternalStore`). */
  subscribe(onChange: () => void): () => void;
}

export function chartGroup(): ChartGroup {
  const members = new Set<{ chart: SyncedChart; xAxis: XAxis }>();
  let zoom: { xAxis: XAxis; range: XRange } | null = null;
  const listeners = new Set<() => void>();
  const setZoom = (next: typeof zoom) => {
    const changed = (zoom === null) !== (next === null) || zoom?.xAxis !== next?.xAxis;
    zoom = next;
    if (changed) for (const l of listeners) l();
  };
  // While the group changes charts, the events those changes cause are not passed on again.
  let busy = false;
  const tellOthers = (self: { chart: SyncedChart; xAxis: XAxis }, change: (chart: SyncedChart) => void) => {
    busy = true;
    try {
      for (const m of members) if (m !== self && m.xAxis === self.xAxis) change(m.chart);
    } finally {
      busy = false;
    }
  };

  return {
    join(chart, xAxis) {
      const self = { chart, xAxis };
      members.add(self);
      if (zoom?.xAxis === xAxis) chart.showXRange(zoom.range);
      else setZoom(null);
      return {
        cursorMoved(x) {
          if (!busy) tellOthers(self, (c) => c.showCursorAt(x));
        },
        zoomed(range) {
          if (busy) return;
          setZoom({ xAxis, range });
          tellOthers(self, (c) => c.showXRange(range));
        },
        zoomReset() {
          if (busy) return;
          setZoom(null);
          tellOthers(self, (c) => c.showAllX());
        },
        range: () => (zoom?.xAxis === xAxis ? zoom.range : null),
        leave: () => void members.delete(self),
      };
    },
    isZoomed: (xAxis) => zoom?.xAxis === xAxis,
    resetZoom() {
      if (busy) return;
      setZoom(null);
      busy = true;
      try {
        for (const m of members) m.chart.showAllX();
      } finally {
        busy = false;
      }
    },
    subscribe(onChange) {
      listeners.add(onChange);
      return () => void listeners.delete(onChange);
    },
  };
}
