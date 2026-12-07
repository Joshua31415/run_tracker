/** Where a popover panel goes (see `components/Popover.tsx`): below its button, or above it when
 * it does not fit below and there is more room above, always inside the window. */

const GAP = 4; // px between the button and the panel
const MARGIN = 8; // px kept free at the window's edges

interface Rect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** Fixed-position coordinates in px. A panel above the button is placed by its `bottom`, so that
 * it grows upwards. `maxHeight` is the room on that side; a taller panel scrolls. */
export interface Placement {
  top?: number;
  bottom?: number;
  left?: number;
  right?: number;
  maxHeight: number;
}

export function placePopover(
  button: Rect,
  panel: { width: number; height: number },
  viewport: { width: number; height: number },
  align: "left" | "right",
): Placement {
  const below = viewport.height - button.bottom - GAP - MARGIN;
  const above = button.top - GAP - MARGIN;
  const vertical =
    panel.height <= below || below >= above
      ? { top: button.bottom + GAP, maxHeight: below }
      : { bottom: viewport.height - button.top + GAP, maxHeight: above };

  // Lined up with the button's chosen edge, moved in where that would cross the window's edge.
  if (align === "right" && button.right - panel.width >= MARGIN) {
    return { ...vertical, right: viewport.width - button.right };
  }
  const start = align === "right" ? button.right - panel.width : button.left;
  const left = Math.max(MARGIN, Math.min(start, viewport.width - MARGIN - panel.width));
  return { ...vertical, left };
}
