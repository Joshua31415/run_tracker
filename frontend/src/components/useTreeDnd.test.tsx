// @vitest-environment happy-dom
import { act, renderHook } from "@testing-library/react";
import type { DragEvent } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useHoldToOpen, useTreeDnd } from "./useTreeDnd";

const TYPE = "application/x-test-item";
const KEY = "test.collapsed";

/** A drag event with the given data types; `related` is where the pointer went (dragleave). */
function dragEvent(types: string[], related: Node | null = null, current: Element | null = null) {
  const preventDefault = vi.fn();
  const setData = vi.fn();
  const dataTransfer = { types, setData, effectAllowed: "", dropEffect: "" };
  const e = { dataTransfer, preventDefault, relatedTarget: related, currentTarget: current, target: current };
  return { e: e as unknown as DragEvent<HTMLElement>, preventDefault, setData, dataTransfer };
}

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
});
afterEach(() => vi.useRealTimers());

describe("useTreeDnd collapsed groups", () => {
  it("opens and closes a group and remembers it under the storage key", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE, storageKey: KEY }));
    act(() => result.current.setOpen(3, false));
    expect(result.current.collapsed.has(3)).toBe(true);
    expect(localStorage.getItem(KEY)).toBe("[3]");
    act(() => result.current.setOpen(3, true));
    expect(result.current.collapsed.has(3)).toBe(false);
    expect(localStorage.getItem(KEY)).toBe("[]");
  });

  it("starts from what is stored", () => {
    localStorage.setItem(KEY, "[1,2]");
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE, storageKey: KEY }));
    expect([...result.current.collapsed]).toEqual([1, 2]);
  });

  it("keeps the same set when nothing changes", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE, storageKey: KEY }));
    const before = result.current.collapsed;
    act(() => result.current.setOpen(5, true));
    expect(result.current.collapsed).toBe(before);
  });
});

describe("useTreeDnd drag source", () => {
  it("sets the drag data and keeps the dragged item until dragend", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE }));
    const row = document.createElement("div");
    const start = dragEvent([], null, row);
    act(() => result.current.dragSource("x", "label").onDragStart?.(start.e as unknown as DragEvent<HTMLDivElement>));
    expect(start.setData).toHaveBeenCalledWith(TYPE, "label");
    expect(start.dataTransfer.effectAllowed).toBe("move");
    expect(result.current.dragged).toBe("x");
    act(() => result.current.dragSource("x", "label").onDragEnd?.({} as DragEvent<HTMLDivElement>));
    expect(result.current.dragged).toBeNull();
  });

  it("ignores a drag that began inside the row", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE }));
    const start = dragEvent([], null, document.createElement("div"));
    (start.e as unknown as { target: Element }).target = document.createElement("input");
    act(() => result.current.dragSource("x", "label").onDragStart?.(start.e as unknown as DragEvent<HTMLDivElement>));
    expect(result.current.dragged).toBeNull();
    expect(start.setData).not.toHaveBeenCalled();
  });

  it("is not draggable after a press in a menu", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE }));
    expect(result.current.dragSource("x", "l").draggable).toBe(true);
    const popover = document.createElement("div");
    popover.className = "popover";
    const field = document.createElement("input");
    popover.append(field);
    act(() => result.current.dragSource("x", "l").onMouseDown?.({ target: field } as never));
    expect(result.current.dragSource("x", "l").draggable).toBe(false);
    act(() => result.current.dragSource("x", "l").onMouseDown?.({ target: document.body } as never));
    expect(result.current.dragSource("x", "l").draggable).toBe(true);
  });
});

describe("useTreeDnd drop target", () => {
  it("highlights and accepts what `takes` accepts, and refuses the rest", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE }));
    const onDrop = vi.fn();
    const props = result.current.dropTarget("a", (e) => (e.dataTransfer.types.includes(TYPE) ? "yes" : null), onDrop);
    const no = dragEvent(["other"]);
    act(() => props.onDragOver?.(no.e));
    expect(no.preventDefault).not.toHaveBeenCalled();
    expect(result.current.over).toBeNull();
    const yes = dragEvent([TYPE]);
    act(() => props.onDragOver?.(yes.e));
    expect(yes.preventDefault).toHaveBeenCalled();
    expect(yes.dataTransfer.dropEffect).toBe("move");
    expect(result.current.over).toBe("a");
  });

  it("clears the highlight on leaving, but not into a child", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE }));
    const props = result.current.dropTarget("a", () => "yes", vi.fn());
    act(() => props.onDragOver?.(dragEvent([TYPE]).e));
    const parent = document.createElement("div");
    const child = document.createElement("span");
    parent.append(child);
    act(() => props.onDragLeave?.(dragEvent([], child, parent).e));
    expect(result.current.over).toBe("a");
    act(() => props.onDragLeave?.(dragEvent([], document.body, parent).e));
    expect(result.current.over).toBeNull();
  });

  it("drops: calls `onDrop` with what was taken and ends the drag", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE }));
    const row = document.createElement("div");
    act(() => result.current.dragSource("x", "l").onDragStart?.(dragEvent([], null, row).e as never));
    const onDrop = vi.fn();
    const props = result.current.dropTarget("a", () => "items", onDrop);
    act(() => props.onDragOver?.(dragEvent([TYPE]).e));
    const drop = dragEvent([TYPE]);
    act(() => props.onDrop?.(drop.e));
    expect(drop.preventDefault).toHaveBeenCalled();
    expect(onDrop).toHaveBeenCalledWith("items", expect.any(Function));
    expect(result.current.dragged).toBeNull();
    expect(result.current.over).toBeNull();
  });

  it("does nothing on a drop it does not take", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE }));
    const onDrop = vi.fn();
    const props = result.current.dropTarget("a", () => null, onDrop);
    const drop = dragEvent([TYPE]);
    act(() => props.onDrop?.(drop.e));
    expect(onDrop).not.toHaveBeenCalled();
    expect(drop.preventDefault).not.toHaveBeenCalled();
  });

  it("opens the group dropped into through `opened`", () => {
    localStorage.setItem(KEY, "[7]");
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE, storageKey: KEY }));
    const props = result.current.dropTarget("g", () => "items", (_, opened) => opened(), { id: 7, closed: true });
    act(() => props.onDrop?.(dragEvent([TYPE]).e));
    expect(result.current.collapsed.has(7)).toBe(false);
  });

  it("opens a closed group held over it for 500 ms, not an open one", () => {
    localStorage.setItem(KEY, "[7]");
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE, storageKey: KEY }));
    const closed = result.current.dropTarget("g", () => "items", vi.fn(), { id: 7, closed: true });
    act(() => closed.onDragOver?.(dragEvent([TYPE]).e));
    act(() => vi.advanceTimersByTime(499));
    expect(result.current.collapsed.has(7)).toBe(true);
    act(() => vi.advanceTimersByTime(1));
    expect(result.current.collapsed.has(7)).toBe(false);
  });

  it("does not open the group when the drag leaves it first", () => {
    localStorage.setItem(KEY, "[7]");
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE, storageKey: KEY }));
    const closed = result.current.dropTarget("g", () => "items", vi.fn(), { id: 7, closed: true });
    act(() => closed.onDragOver?.(dragEvent([TYPE]).e));
    act(() => closed.onDragLeave?.(dragEvent([], document.body, document.createElement("div")).e));
    act(() => vi.advanceTimersByTime(1000));
    expect(result.current.collapsed.has(7)).toBe(true);
  });

  it("`carriesItem` checks the item type", () => {
    const { result } = renderHook(() => useTreeDnd<string>({ itemType: TYPE }));
    expect(result.current.carriesItem(dragEvent([TYPE]).e)).toBe(true);
    expect(result.current.carriesItem(dragEvent(["x"]).e)).toBe(false);
  });
});

describe("useTreeDnd external drag", () => {
  it("clears the highlight and the wait when an outside drag ends", () => {
    localStorage.setItem(KEY, "[7]");
    const { result, rerender } = renderHook(
      ({ external }) => useTreeDnd<string>({ itemType: TYPE, storageKey: KEY, externalDrag: external }),
      { initialProps: { external: true } },
    );
    const closed = result.current.dropTarget("g", () => "runs", vi.fn(), { id: 7, closed: true });
    act(() => closed.onDragOver?.(dragEvent(["x"]).e));
    expect(result.current.over).toBe("g");
    rerender({ external: false });
    expect(result.current.over).toBeNull();
    act(() => vi.advanceTimersByTime(1000));
    expect(result.current.collapsed.has(7)).toBe(true);
  });
});

describe("useHoldToOpen", () => {
  it("a repeated hold does not restart the wait", () => {
    const open = vi.fn();
    const { result } = renderHook(() => useHoldToOpen(open));
    act(() => result.current.hold(1));
    act(() => vi.advanceTimersByTime(300));
    act(() => result.current.hold(1));
    act(() => vi.advanceTimersByTime(200));
    expect(open).toHaveBeenCalledWith(1);
  });

  it("release of another group keeps the wait; release() ends it", () => {
    const open = vi.fn();
    const { result } = renderHook(() => useHoldToOpen(open));
    act(() => result.current.hold(1));
    act(() => result.current.release(2));
    act(() => vi.advanceTimersByTime(500));
    expect(open).toHaveBeenCalledTimes(1);
    act(() => result.current.hold(1));
    act(() => result.current.release());
    act(() => vi.advanceTimersByTime(500));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("holding another group moves the wait to it; unmounting ends it", () => {
    const open = vi.fn();
    const { result, unmount } = renderHook(() => useHoldToOpen(open));
    act(() => result.current.hold(1));
    act(() => result.current.hold(2));
    act(() => vi.advanceTimersByTime(500));
    expect(open.mock.calls).toEqual([[2]]);
    act(() => result.current.hold(3));
    unmount();
    act(() => vi.advanceTimersByTime(500));
    expect(open).toHaveBeenCalledTimes(1);
  });
});
