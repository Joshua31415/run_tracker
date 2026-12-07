import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { placePopover, type Placement } from "../lib/popover";
import "./Popover.css";

export interface Point {
  x: number;
  y: number;
}

interface Props {
  at: Point; // where the right-click was, in window coordinates
  onClose: () => void;
  children: ReactNode;
}

// As in `Popover`: transparent until measured, so that `autoFocus` fields can take focus.
const UNMEASURED: CSSProperties = { top: 0, left: 0, opacity: 0, pointerEvents: "none" };

/** A panel at the mouse position (a right-click menu), kept inside the window like a popover's
 * panel. A click outside, Escape, scrolling the page or resizing the window closes it. Give it a
 * `key` made from the position, so that a right-click elsewhere opens a fresh menu. */
export function ContextMenu({ at, onClose, children }: Props) {
  const panel = useRef<HTMLDivElement>(null);
  const [placement, setPlacement] = useState<Placement | null>(null);
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  });

  useEffect(() => {
    const outside = (e: Event) => !panel.current?.contains(e.target as Node);
    const close = () => closeRef.current();
    const onMouseDown = (e: MouseEvent) => outside(e) && close();
    const onKeyDown = (e: KeyboardEvent) => e.key === "Escape" && close();
    const onScroll = (e: Event) => outside(e) && close();
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", close);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", close);
    };
  }, []);

  useLayoutEffect(() => {
    if (panel.current === null) return;
    const size = { width: panel.current.offsetWidth, height: panel.current.offsetHeight };
    const viewport = { width: window.innerWidth, height: window.innerHeight };
    const point = { left: at.x, right: at.x, top: at.y, bottom: at.y };
    setPlacement(placePopover(point, size, viewport, "left"));
  }, [at.x, at.y]);

  const style: CSSProperties =
    placement === null
      ? UNMEASURED
      : (() => {
          const { maxHeight, ...edges } = placement;
          return { ...edges, ["--popover-max-height" as string]: `${maxHeight}px` };
        })();
  return (
    <div ref={panel} className="popover-panel context-menu" style={style} onContextMenu={(e) => e.preventDefault()}>
      {children}
    </div>
  );
}
