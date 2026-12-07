import { useCallback, useEffect, useRef, useState, type DragEvent, type HTMLAttributes } from "react";
import { loadCollapsed, saveCollapsed } from "../lib/collapsedGroups";

export const INDENT = 12; // px per level
export const TOGGLE_WIDTH = 12; // px; the ▸/▾ toggle fills the indent left of a group's label (see SweepTree.css)
const HOLD_OPEN_MS = 500; // a closed group held under a dragged item opens after this long

/** A group row that a drop target is: it opens after a drop into it, and when held over while closed. */
export interface GroupTarget {
  id: number;
  closed: boolean;
}

interface Options {
  /** The drag data type of the items dragged in this tree. Drop targets take only drags that carry
   * it: `dragged` can outlive its drag when the source row is gone before dragend. */
  itemType: string;
  /** The `localStorage` key of the collapsed groups (see `collapsedGroups`); absent: the sweep tree's. */
  storageKey?: string;
  /** A drag that began outside the tree is going on (runs dragged from the table). When it ends,
   * the highlight and the hold-to-open wait go. */
  externalDrag?: boolean;
}

/** The behavior of a sidebar tree of groups: which groups are collapsed (remembered), the item
 * being dragged, the drop target under it, holding a dragged item over a closed group to open it,
 * and the props that make a row a drag source or an element a drop target. The tree decides what
 * a drop takes and does; this is only the shared mechanics. `D` is what a drag carries. */
export function useTreeDnd<D>({ itemType, storageKey, externalDrag = false }: Options) {
  const [collapsed, setCollapsed] = useState(() => loadCollapsed(storageKey));
  // Kept from dragstart to dragend: browsers hide the drag data during dragover.
  const [dragged, setDragged] = useState<D | null>(null);
  const [over, setOver] = useState<string | null>(null); // the key of the highlighted drop target
  // The last press in a row was in its "⋯" menu: no row can be dragged, so that a mouse drag in
  // the menu's fields selects text (Chrome drags a draggable row from anywhere inside it).
  const [pressInMenu, setPressInMenu] = useState(false);

  // Reads the latest set, not the render's: a timer's callback may hold an older `setOpen`.
  const setOpen = useCallback(
    (id: number, open: boolean) =>
      setCollapsed((current) => {
        if (current.has(id) === !open) return current;
        const next = new Set(current);
        if (open) next.delete(id);
        else next.add(id);
        saveCollapsed(next, storageKey);
        return next;
      }),
    [storageKey],
  );
  const { hold, release } = useHoldToOpen((id) => setOpen(id, true));

  const endDrag = () => {
    release();
    setDragged(null);
    setOver(null);
  };

  // The end of a drag from outside ends in its own page part, also when it is dropped nowhere.
  const [wasExternal, setWasExternal] = useState(false);
  if (wasExternal !== externalDrag) {
    setWasExternal(externalDrag);
    if (!externalDrag) setOver(null);
  }
  useEffect(() => {
    if (!externalDrag) release();
  }, [externalDrag, release]);

  /** Props that make a row a drag source carrying `item`; `label` is the drag data's text. */
  const dragSource = (item: D, label: string): HTMLAttributes<HTMLDivElement> => ({
    draggable: !pressInMenu,
    onMouseDown: (e) => setPressInMenu(e.target instanceof Element && e.target.closest(".popover") !== null),
    onDragStart: (e) => {
      // Not a drag that began inside the row, such as text dragged in its menu's field.
      if (e.target !== e.currentTarget) return;
      e.dataTransfer.setData(itemType, label); // without data Firefox starts no drag
      e.dataTransfer.effectAllowed = "move";
      setDragged(item);
    },
    onDragEnd: endDrag,
  });

  /** Whether the drag carries one of this tree's items (see `itemType`). */
  const carriesItem = (e: DragEvent) => [...e.dataTransfer.types].includes(itemType);

  /** Props that make an element take a drop. `takes` says what the drag over it is (null: it is
   * not taken, so no highlight and no drop); `onDrop` does it, and `opened` opens `group` once the
   * item is in it, so that it shows where it went. dragenter and dragleave fire for the element's
   * children too: leaving into a child is not leaving. */
  const dropTarget = <T,>(
    key: string,
    takes: (e: DragEvent) => T | null,
    onDrop: (what: T, opened: () => void) => void,
    group: GroupTarget | null = null,
  ): HTMLAttributes<HTMLElement> => {
    const accept = (e: DragEvent) => {
      if (takes(e) === null) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      setOver(key);
      if (group?.closed) hold(group.id);
    };
    return {
      onDragEnter: accept,
      onDragOver: accept,
      onDragLeave: (e) => {
        if (e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget)) return;
        setOver((current) => (current === key ? null : current));
        if (group !== null) release(group.id);
      },
      onDrop: (e) => {
        const what = takes(e);
        if (what === null) return;
        e.preventDefault();
        onDrop(what, () => {
          if (group !== null) setOpen(group.id, true);
        });
        endDrag();
      },
    };
  };

  return { collapsed, setOpen, dragged, over, dragSource, carriesItem, dropTarget };
}

/** Opens a closed group held under a dragged item for `HOLD_OPEN_MS`. `hold(id)` while over it
 * (dragover repeats it; that does not restart the wait); `release(id)` when leaving it, `release()`
 * for any group; unmounting releases too. */
export function useHoldToOpen(open: (id: number) => void) {
  const held = useRef<{ id: number; timer: number } | null>(null);
  const openRef = useRef(open);
  useEffect(() => {
    openRef.current = open;
  });
  useEffect(() => () => window.clearTimeout(held.current?.timer), []);
  const release = useCallback((id?: number) => {
    if (id !== undefined && held.current?.id !== id) return;
    window.clearTimeout(held.current?.timer);
    held.current = null;
  }, []);
  const hold = useCallback(
    (id: number) => {
      if (held.current?.id === id) return;
      release();
      const timer = window.setTimeout(() => {
        held.current = null;
        openRef.current(id);
      }, HOLD_OPEN_MS);
      held.current = { id, timer };
    },
    [release],
  );
  return { hold, release };
}
