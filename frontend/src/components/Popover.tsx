import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";
import { placePopover, type Placement } from "../lib/popover";
import "./Popover.css";

interface Props {
  label: ReactNode; // the button's content
  title?: string;
  buttonClassName?: string;
  disabled?: boolean;
  align?: "left" | "right"; // which edge of the button the panel lines up with
  className?: string; // added to the panel
  /** The panel's content; `close` closes it. Rendered only while open. */
  children: (close: () => void) => ReactNode;
}

interface OpenState {
  button: DOMRect; // where the button was when the panel opened
  placement: Placement | null; // null until the panel has been measured
}

// Before it is measured the panel is drawn transparent at the window's corner, at its natural
// size. Not `visibility: hidden`: React focuses `autoFocus` fields before the panel is placed,
// and a hidden element cannot take focus. The placed style has neither property, so both reset.
const UNMEASURED: CSSProperties = { top: 0, left: 0, opacity: 0, pointerEvents: "none" };

function placementStyle({ maxHeight, ...edges }: Placement): CSSProperties {
  return { ...edges, ["--popover-max-height" as string]: `${maxHeight}px` };
}

/** A button that opens a panel below it, or above it when there is not enough room below (see
 * `placePopover`); a panel taller than the room scrolls. A click outside, Escape, or scrolling the
 * page closes the panel. The panel is placed with fixed coordinates, so a scrolling container
 * around the button (the sidebar) does not clip it. */
export function Popover({ label, title, buttonClassName = "button", disabled, align = "left", className, children }: Props) {
  const [state, setState] = useState<OpenState | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  if (disabled && state !== null) setState(null); // a disabled button closes its panel
  const open = state !== null;
  const close = () => setState(null);

  useEffect(() => {
    if (!open) return;
    const outside = (e: Event) => !root.current?.contains(e.target as Node);
    const onMouseDown = (e: MouseEvent) => outside(e) && setState(null);
    const onKeyDown = (e: KeyboardEvent) => e.key === "Escape" && setState(null);
    const onScroll = (e: Event) => outside(e) && setState(null);
    const onResize = () => setState(null);
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
    };
  }, [open]);

  // Measured before the browser paints, so the panel never shows in the wrong place.
  const button = state?.button;
  useLayoutEffect(() => {
    if (button === undefined || panel.current === null) return;
    const size = { width: panel.current.offsetWidth, height: panel.current.offsetHeight };
    const viewport = { width: window.innerWidth, height: window.innerHeight };
    setState({ button, placement: placePopover(button, size, viewport, align) });
  }, [button, align]);

  const toggle = (e: ReactMouseEvent<HTMLButtonElement>) => {
    if (open) return close();
    setState({ button: e.currentTarget.getBoundingClientRect(), placement: null });
  };

  return (
    <div className="popover" ref={root}>
      <button className={buttonClassName} title={title} disabled={disabled} aria-expanded={open} onClick={toggle}>
        {label}
      </button>
      {open && (
        <div
          ref={panel}
          className={className ? `popover-panel ${className}` : "popover-panel"}
          style={state.placement ? placementStyle(state.placement) : UNMEASURED}
        >
          {children(close)}
        </div>
      )}
    </div>
  );
}
