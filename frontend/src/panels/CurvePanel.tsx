import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import uPlot from "uplot";
import "uplot/dist/uPlot.min.css";
import { Panel } from "../components/Panel";
import { chartGroup, type ChartGroup, type ChartLink, type XRange } from "../lib/chartSync";
import { fadedColor } from "../lib/colors";
import { formatDuration, formatTick, plotData, type CurveSeries, type EmptyChart, type XAxis } from "../lib/curveData";
import { chartTooltipPlugin, type TooltipRun } from "./chartTooltipPlugin";
import "./CurvePanel.css";

const HEIGHT = 240; // px, the whole chart with its axes
const DARK = "(prefers-color-scheme: dark)";
const MIN_DRAG_PX = 4; // a shorter drag is a click and does not zoom

export interface CurvePanelProps {
  tag: string;
  /** One entry per run. Keep the array the same between renders (useMemo): a new array redraws
   * the chart from scratch (the group's zoom stays). */
  series: CurveSeries[];
  smoothing: number; // 0 to 0.99
  xAxis: XAxis;
  logY: boolean;
  pinned: boolean;
  onTogglePin?: () => void; // no pin button without it
  pinDisabled?: boolean; // while the pinned curves are saved or loaded
  /** The charts this one shares its cursor and zoom with; without it, the chart is on its own. */
  group?: ChartGroup;
  hidden?: ReadonlySet<string>; // run IDs whose lines are not drawn; they keep their color
  onRemove?: () => void; // no × button without it
}

const EMPTY_TEXT: Record<EmptyChart, string> = {
  "no data": "No data",
  "no positive values": "No positive values to show on a log axis.",
};

/** One scalar tag as a line chart, one line per run. With smoothing, the raw line is drawn
 * faintly behind the smoothed one. Hovering shows the step (or time) and the runs' values in a
 * tooltip; drag across the chart to zoom in on x (the drag may start or end over the axes, it
 * stops at the plot's edges), double-click or "Reset zoom" to reset. The cursor and the zoom are
 * shared with the other charts of the `group`. Panels go in a `.curve-grid`. */
export function CurvePanel(props: CurvePanelProps) {
  const { tag, series, smoothing, xAxis, logY, pinned, onTogglePin, pinDisabled = false, hidden, onRemove } = props;
  const [ownGroup] = useState(chartGroup);
  const group = props.group ?? ownGroup;
  const zoomed = useSyncExternalStore(group.subscribe, () => group.isZoomed(xAxis));
  // As a string, so that the chart is drawn again only when it changes.
  const hiddenLines = series.map((s) => (hidden?.has(s.runId) ? "1" : "0")).join("");
  const plot = useMemo(() => plotData(series, { smoothing, xAxis, logY }), [series, smoothing, xAxis, logY]);
  const pin = onTogglePin && (
    <button
      className={pinned ? "button pin-button pinned" : "button pin-button"}
      aria-pressed={pinned}
      disabled={pinDisabled}
      title={pinned ? "Unpin: no longer show on every run's Overview" : "Pin: show on every run's Overview"}
      onClick={onTogglePin}
    >
      {pinned ? "★ Pinned" : "☆ Pin"}
    </button>
  );
  const title = (
    <span title={`${tag}\nDrag across the chart to zoom in, also from or into the axes; double-click to reset the zoom.`}>
      {tag}
    </span>
  );
  const actions = (
    <>
      {zoomed && (
        <button className="button curve-reset-zoom" title="Show all of x on every chart" onClick={group.resetZoom}>
          Reset zoom
        </button>
      )}
      {pin}
      {onRemove && <RemoveChartButton tag={tag} onRemove={onRemove} />}
    </>
  );
  return (
    <Panel title={title} actions={actions} className="curve-panel">
      {plot.empty !== null ? (
        <div className="curve-empty muted">{EMPTY_TEXT[plot.empty]}</div>
      ) : (
        <Chart
          series={series}
          data={plot.data}
          showRaw={smoothing > 0}
          xAxis={xAxis}
          logY={logY}
          hiddenLines={hiddenLines}
          group={group}
        />
      )}
    </Panel>
  );
}

/** The × at the top right of a curve panel. */
export function RemoveChartButton({ tag, onRemove }: { tag: string; onRemove: () => void }) {
  return (
    <button className="remove-button curve-remove" aria-label={`Remove the chart ${tag}`} title="Remove this chart" onClick={onRemove}>
      ×
    </button>
  );
}

// The system's color scheme as an external store; at module level, so that React does not
// resubscribe on every render.
function subscribeColorScheme(onChange: () => void) {
  const query = window.matchMedia(DARK);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

const colorScheme = (): "light" | "dark" => (window.matchMedia(DARK).matches ? "dark" : "light");

/** "light" or "dark", following the system setting, so the chart redraws with the theme's colors. */
function useColorScheme(): "light" | "dark" {
  return useSyncExternalStore(subscribeColorScheme, colorScheme);
}

interface ChartProps {
  series: CurveSeries[];
  data: uPlot.AlignedData; // from `plotData`
  showRaw: boolean; // `data` has a raw line before each smoothed one
  xAxis: XAxis;
  logY: boolean;
  hiddenLines: string; // per run "1" when its lines are not drawn, else "0"
  group: ChartGroup;
}

/** The uPlot instance. It is created again when the lines, the axes, the hidden runs or the theme
 * change; new data of the same lines (a new smoothing value) only replaces the data. Either way,
 * it shows the group's zoom. */
function Chart({ series, data, showRaw, xAxis, logY, hiddenLines, group }: ChartProps) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<{ u: uPlot; link: ChartLink } | null>(null);
  const scheme = useColorScheme();
  const latestData = useRef(data);

  // Declared before the effect that creates the chart: when both run in one commit, React has
  // already destroyed the old chart (cleanups run first), so only the new chart gets the data.
  useEffect(() => {
    latestData.current = data;
    if (chart.current === null || chart.current.u.series.length !== data.length) return;
    const { u, link } = chart.current;
    u.setData(data); // shows all of x
    const kept = link.range();
    if (kept) u.setScale("x", kept);
  }, [data]);

  useEffect(() => {
    const el = box.current!;
    const sync = groupSync(group, xAxis);
    const hidden = [...hiddenLines].map((h) => h === "1");
    const u = new uPlot(chartOptions(el, series, xAxis, logY, showRaw, hidden, sync.plugin), latestData.current, el);
    const link = sync.join(u);
    chart.current = { u, link };
    const stopDragZoom = dragZoom(u, link.zoomed);
    const resetZoom = () => group.resetZoom();
    u.root.addEventListener("dblclick", resetZoom);
    const resize = new ResizeObserver(() => u.setSize({ width: el.clientWidth, height: HEIGHT }));
    resize.observe(el);
    return () => {
      resize.disconnect();
      stopDragZoom();
      u.root.removeEventListener("dblclick", resetZoom);
      link.leave();
      u.destroy();
      chart.current = null;
    };
  }, [series, xAxis, logY, showRaw, hiddenLines, scheme, group]);

  return <div className="curve-chart" ref={box} />;
}

/** Drag-to-zoom on x, in place of uPlot's own (turned off in `chartOptions`): the drag may start
 * anywhere on the chart, axes included, and go past the plot; the selected range stops at the
 * plot's edges, so the ends of x are easy to reach. The chart is zoomed and `onZoom` gets the
 * range; Escape cancels the drag. Returns the function that removes the listeners. */
function dragZoom(u: uPlot, onZoom: (range: XRange) => void): () => void {
  let start: number | null = null; // px from the plot's left edge
  const plotX = (clientX: number) => {
    const rect = u.over.getBoundingClientRect();
    return Math.min(Math.max(clientX - rect.left, 0), rect.width);
  };
  const showSelect = (a: number, b: number) =>
    u.setSelect({ left: Math.min(a, b), width: Math.abs(b - a), top: 0, height: u.over.clientHeight }, false);
  const move = (e: PointerEvent) => start !== null && showSelect(start, plotX(e.clientX));
  const stop = () => {
    start = null;
    showSelect(0, 0);
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("keydown", key);
  };
  const up = (e: PointerEvent) => {
    if (start === null) return;
    const [a, b] = [start, plotX(e.clientX)].sort((p, q) => p - q);
    stop();
    if (b - a < MIN_DRAG_PX) return;
    const range = { min: u.posToVal(a, "x"), max: u.posToVal(b, "x") };
    u.setScale("x", range);
    onZoom(range);
  };
  const key = (e: KeyboardEvent) => e.key === "Escape" && stop();
  const down = (e: PointerEvent) => {
    if (e.button !== 0 || start !== null) return;
    start = plotX(e.clientX);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("keydown", key);
  };
  u.root.addEventListener("pointerdown", down);
  return () => {
    if (start !== null) stop();
    u.root.removeEventListener("pointerdown", down);
  };
}

/** Ties a uPlot chart to its group: `plugin` goes in the chart's options; `join` adds the chart
 * once it exists. The chart reports its cursor while the pointer is on it (uPlot also moves the
 * cursor when it draws again); it shows the cursor the group gives it only inside its x range.
 * Its zoom is reported by `dragZoom`. */
function groupSync(group: ChartGroup, xAxis: XAxis) {
  let link: ChartLink | null = null;
  let pointerOn = false;
  const plugin: uPlot.Plugin = {
    hooks: {
      setCursor: (u) => {
        const { left } = u.cursor;
        if (pointerOn) link?.cursorMoved(left === undefined || left < 0 ? null : u.posToVal(left, "x"));
      },
    },
  };
  const join = (u: uPlot): ChartLink => {
    link = group.join(
      {
        showCursorAt: (x) => {
          const { min, max } = u.scales.x;
          const inRange = x !== null && min !== undefined && max !== undefined && x >= min && x <= max;
          // above the plot, which hides the horizontal line: its height means nothing here
          u.setCursor({ left: inRange ? u.valToPos(x, "x") : -10, top: -10 });
        },
        showXRange: (range) => u.setScale("x", range),
        showAllX: () => u.setData(u.data),
      },
      xAxis,
    );
    // mousemove too: a chart drawn again under a still pointer gets no mouseenter
    for (const event of ["mouseenter", "mousemove"]) u.over.addEventListener(event, () => (pointerOn = true));
    // after uPlot's own handler, which hides the cursor and so reports it gone
    u.over.addEventListener("mouseleave", () => (pointerOn = false));
    return link;
  };
  return { plugin, join };
}

function chartOptions(
  el: HTMLElement,
  series: CurveSeries[],
  xAxis: XAxis,
  logY: boolean,
  showRaw: boolean,
  hidden: boolean[], // per run: its lines are not drawn (nor counted in the y range)
  syncPlugin: uPlot.Plugin,
): uPlot.Options {
  const css = getComputedStyle(el);
  const textColor = css.getPropertyValue("--text-secondary").trim();
  const lineColor = css.getPropertyValue("--border").trim();
  const axis: uPlot.Axis = {
    stroke: textColor,
    grid: { stroke: lineColor, width: 1 },
    ticks: { stroke: lineColor, width: 1 },
  };
  const xText = (v: number) => (xAxis === "time" ? formatDuration(v) : String(v));
  // uPlot leaves some ticks out (e.g. crowded ones on a log scale) by passing null for them.
  const ticks = (format: (v: number) => string) => (_: uPlot, splits: (number | null)[]) =>
    splits.map((v) => (v === null ? null : format(v)));

  const lines = series.flatMap((s, i): uPlot.Series[] => {
    const show = !hidden[i];
    const smoothed: uPlot.Series = { label: s.label, stroke: s.color, dash: s.dash, width: 1.5, show };
    if (!showRaw) return [smoothed];
    const raw: uPlot.Series = { label: `${s.label} (raw)`, stroke: fadedColor(s.color), dash: s.dash, width: 1, show };
    return [raw, smoothed];
  });
  const perRun = showRaw ? 2 : 1;
  const tooltipRuns = series.map(
    (s, i): TooltipRun => ({ seriesIdx: 1 + i * perRun + perRun - 1, label: s.label, color: s.color, dashed: s.dash !== undefined }),
  );

  return {
    width: el.clientWidth,
    height: HEIGHT,
    scales: { x: { time: false }, y: logY ? { distr: 3 } : {} },
    // uPlot's drag zoom and double-click are replaced by `dragZoom` and the group's reset
    cursor: { bind: { mousedown: () => null, mouseup: () => null, dblclick: () => null } },
    axes: [
      { ...axis, values: ticks(xText) },
      {
        ...axis,
        values: ticks(formatTick),
        // wide enough for the longest tick label
        size: (_, values) => (values ? Math.max(0, ...values.map((v) => (v ?? "").length)) * 7 + 18 : 50),
      },
    ],
    series: [{}, ...lines],
    legend: { show: false }, // the tooltip shows the values
    plugins: [chartTooltipPlugin(tooltipRuns, xAxis), syncPlugin],
  };
}
