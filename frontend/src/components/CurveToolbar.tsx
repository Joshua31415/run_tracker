import type { ReactNode } from "react";
import type { PlotOptions, XAxis } from "../lib/curveData";
import "./CurveToolbar.css";

/** How curves are drawn; one setting for all curves of a page. Starts as `DEFAULT_CURVE_CONTROLS`
 * (lib/curveData.ts). */
export type CurveControls = PlotOptions;

interface Props {
  controls: CurveControls;
  onChange: (controls: CurveControls) => void;
  children?: ReactNode; // more controls after these
}

/** Smoothing, x axis and log y for the curves of a page. Stays at the top while the page scrolls. */
export function CurveToolbar({ controls, onChange, children }: Props) {
  return (
    <div className="toolbar curve-toolbar">
      <label className="toggle">
        Smoothing
        <input
          type="range"
          min={0}
          max={0.99}
          step={0.01}
          value={controls.smoothing}
          onChange={(e) => onChange({ ...controls, smoothing: Number(e.target.value) })}
        />
        <span className="smoothing-value">{controls.smoothing.toFixed(2)}</span>
      </label>
      <label className="toggle">
        X axis
        <select
          className="text-input"
          value={controls.xAxis}
          onChange={(e) => onChange({ ...controls, xAxis: e.target.value as XAxis })}
        >
          <option value="step">Iteration</option>
          <option value="time">Wall-clock time</option>
        </select>
      </label>
      <label className="toggle">
        <input type="checkbox" checked={controls.logY} onChange={(e) => onChange({ ...controls, logY: e.target.checked })} />
        Log y
      </label>
      {children}
    </div>
  );
}
