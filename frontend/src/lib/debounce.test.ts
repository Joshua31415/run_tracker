import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { debounced } from "./debounce";

describe("debounced", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  test("calls once with the last value, the delay after the last call", () => {
    const fn = vi.fn();
    const d = debounced(fn, 800);
    d.call("a");
    vi.advanceTimersByTime(500);
    d.call("ab");
    vi.advanceTimersByTime(799);
    expect(fn).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(fn).toHaveBeenCalledExactlyOnceWith("ab");
  });

  test("flush calls at once, and only when a call is waiting", () => {
    const fn = vi.fn();
    const d = debounced(fn, 800);
    d.flush();
    expect(fn).not.toHaveBeenCalled();
    d.call("a");
    d.flush();
    expect(fn).toHaveBeenCalledExactlyOnceWith("a");
    vi.advanceTimersByTime(1000);
    expect(fn).toHaveBeenCalledOnce();
  });

  test("cancel drops the waiting call", () => {
    const fn = vi.fn();
    const d = debounced(fn, 800);
    d.call("a");
    d.cancel();
    vi.advanceTimersByTime(1000);
    d.flush();
    expect(fn).not.toHaveBeenCalled();
  });
});
