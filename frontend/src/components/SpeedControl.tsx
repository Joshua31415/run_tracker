import { useState } from "react";
import { formatSpeed, MAX_SPEED, MIN_SPEED, parseSpeed, SPEED_STEP } from "../lib/videoSpeed";
import "./SpeedControl.css";

interface Props {
  speed: number;
  onChange: (speed: number) => void;
}

/** The playback speed of all videos next to it: a slider, a text field for an exact value
 * (applied on Enter or when the field is left; text that is no speed is dropped) and "1×" to go
 * back to normal speed. */
export function SpeedControl({ speed, onChange }: Props) {
  const [text, setText] = useState<string | null>(null); // while the field is being edited
  const commit = () => {
    const typed = text === null ? null : parseSpeed(text);
    if (typed !== null) onChange(typed);
    setText(null);
  };
  return (
    <span className="speed-control" title={`Playback speed of all videos, ${MIN_SPEED}× to ${MAX_SPEED}×`}>
      <span className="muted">Speed</span>
      <input
        type="range"
        min={MIN_SPEED}
        max={MAX_SPEED}
        step={SPEED_STEP}
        value={speed}
        aria-label="Playback speed"
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <input
        className="text-input speed-text"
        type="text"
        inputMode="decimal"
        aria-label="Playback speed, typed"
        value={text ?? formatSpeed(speed)}
        onChange={(e) => setText(e.target.value)}
        onFocus={(e) => e.target.select()}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") commit();
          if (e.key === "Escape") setText(null);
        }}
      />
      <span className="muted">×</span>
      <button className="button" disabled={speed === 1} title="Back to normal speed" onClick={() => onChange(1)}>
        1×
      </button>
    </span>
  );
}
