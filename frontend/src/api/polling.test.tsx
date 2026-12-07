// @vitest-environment happy-dom
import { focusManager } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { act } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";
import { fakeApi } from "../test/fakeApi";
import { describeStatus, playCheck, playStatus } from "../test/fixtures";
import { testQueryClient, withClient } from "../test/render";
import {
  describeStatusInterval,
  playStatusInterval,
  queryKeys,
  renderStatusInterval,
  syncStatusInterval,
  usePlayCheck,
  usePlayStatus,
  useDescribeStatus,
  useDescriptionsWatch,
  useRenderStatus,
  useSyncStatus,
} from "./hooks";
import type { RenderStatus, SyncStatus } from "./types";

const renderStatus = (done: number): RenderStatus => ({
  enabled: true,
  running: true,
  progress: { started_at: 1, total: 5, done, failed: 0, visualizations_total: 10, visualizations_done: 2 * done, current: [], finished_at: null },
});
const syncStatus = { running: false, next_run: "2026-11-20T07:00:00+01:00", sources: [] };

afterEach(() => focusManager.setFocused(undefined));

describe("status polling", () => {
  test("render status polls while idle", () => {
    expect(renderStatusInterval({ running: false })).toBe(60000);
    expect(renderStatusInterval({ running: true })).toBe(3000);
    expect(renderStatusInterval(undefined)).toBe(60000); // not loaded, or failed
  });

  test("sync status polls while idle", () => {
    expect(syncStatusInterval({ running: false })).toBe(60000);
    expect(syncStatusInterval({ running: true })).toBe(2000);
    expect(syncStatusInterval(undefined)).toBe(60000);
  });

  test("play status polls while idle", () => {
    expect(playStatusInterval({ running: false })).toBe(60000);
    expect(playStatusInterval({ running: true })).toBe(3000);
    expect(playStatusInterval(undefined)).toBe(60000);
  });

  test("describe status polls while idle", () => {
    expect(describeStatusInterval({ running: false })).toBe(60000);
    expect(describeStatusInterval({ running: true })).toBe(3000);
    expect(describeStatusInterval(undefined)).toBe(60000);
  });

  test("runs and project summaries are refetched once when descriptions were written", async () => {
    vi.useFakeTimers();
    fakeApi({ "/describe/status": () => new Promise(() => {}) }); // never answers: the test sets the status
    const client = testQueryClient();
    client.setQueryData(queryKeys.describeStatus, describeStatus({ finished_at: 100 }));
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const refetches = (family: string) =>
      invalidate.mock.calls.filter(([filters]) => filters?.queryKey?.[0] === family).length;
    // The watcher once (the app), and readers of the status (the column picker, the summary).
    renderHook(
      () => {
        useDescriptionsWatch();
        useDescribeStatus();
        useDescribeStatus();
      },
      { wrapper: withClient(client) },
    );
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(refetches("runs")).toBe(0); // not on the first answer

    const answer = (change: Parameters<typeof describeStatus>[0]) =>
      act(async () => {
        client.setQueryData(queryKeys.describeStatus, describeStatus(change));
        await vi.advanceTimersByTimeAsync(0);
      });
    await answer({ running: true, experiment: "exp", finished_at: 100 });
    expect(refetches("runs")).toBe(0);
    await answer({ finished_at: 200 });
    expect([refetches("runs"), refetches("run"), refetches("experiment-description")]).toEqual([1, 1, 1]);
    await answer({ finished_at: 200 });
    expect(refetches("runs")).toBe(1);
  });

  test("the play status is refetched on window focus", async () => {
    const api = fakeApi({ "/play/status": () => playStatus() });
    const count = () => api.requests.filter((r) => r.path === "/play/status").length;
    renderHook(() => usePlayStatus(), { wrapper: withClient(testQueryClient()) });
    await waitFor(() => expect(count()).toBe(1));

    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });

    await waitFor(() => expect(count()).toBe(2));
  });

  test("the play check is refetched on window focus", async () => {
    const api = fakeApi({ "/play/check": () => playCheck({ available: false, reason: "The server has no display." }) });
    const count = () => api.requests.filter((r) => r.path === "/play/check").length;
    renderHook(() => usePlayCheck("e/x/1"), { wrapper: withClient(testQueryClient()) });
    await waitFor(() => expect(count()).toBe(1));

    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });

    await waitFor(() => expect(count()).toBe(2));
  });

  test("the play check is refetched when a playback starts or ends", async () => {
    vi.useFakeTimers();
    fakeApi({ "/play/status": () => new Promise(() => {}) }); // never answers: the test sets the status
    const client = testQueryClient();
    client.setQueryData(queryKeys.playStatus, playStatus());
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const checkRefetches = () =>
      invalidate.mock.calls.filter(([filters]) => filters?.queryKey?.[0] === "play-check").length;
    renderHook(() => usePlayStatus(), { wrapper: withClient(client) });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(checkRefetches()).toBe(0);

    const answer = (running: boolean) =>
      act(async () => {
        client.setQueryData(queryKeys.playStatus, playStatus({ running, run_id: "e/x/1" }));
        await vi.advanceTimersByTimeAsync(0);
      });
    await answer(true);
    expect(checkRefetches()).toBe(1);
    await answer(true);
    expect(checkRefetches()).toBe(1);
    await answer(false);
    expect(checkRefetches()).toBe(2);
  });

  test("both are refetched on window focus", async () => {
    const api = fakeApi({ "/render/status": () => ({ ...renderStatus(0), running: false }), "/sync/status": () => syncStatus });
    const count = (path: string) => api.requests.filter((r) => r.path === path).length;
    renderHook(
      () => {
        useRenderStatus();
        useSyncStatus();
      },
      { wrapper: withClient(testQueryClient()) },
    );
    await waitFor(() => expect([count("/render/status"), count("/sync/status")]).toEqual([1, 1]));

    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });

    await waitFor(() => expect([count("/render/status"), count("/sync/status")]).toEqual([2, 2]));
  });

  test("runs are refetched again after the render's index delay", async () => {
    vi.useFakeTimers();
    fakeApi({ "/render/status": () => new Promise(() => {}) }); // never answers: the test sets the status
    const client = testQueryClient();
    client.setQueryData(queryKeys.renderStatus, renderStatus(1));
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const runsRefetches = () => invalidate.mock.calls.filter(([filters]) => filters?.queryKey?.[0] === "runs").length;
    renderHook(() => useRenderStatus(), { wrapper: withClient(client) });
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(runsRefetches()).toBe(0);

    await act(async () => {
      client.setQueryData(queryKeys.renderStatus, renderStatus(2)); // a run is rendered
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(runsRefetches()).toBe(1); // at once

    await act(() => vi.advanceTimersByTimeAsync(5900));
    expect(runsRefetches()).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(200));
    expect(runsRefetches()).toBe(2); // once more, 6 s later
  });

  test("a render that starts with the done-count of the last one is noticed", async () => {
    vi.useFakeTimers();
    fakeApi({ "/render/status": () => new Promise(() => {}) }); // never answers: the test sets the status
    const client = testQueryClient();
    client.setQueryData(queryKeys.renderStatus, renderStatus(1));
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const runsRefetches = () => invalidate.mock.calls.filter(([filters]) => filters?.queryKey?.[0] === "runs").length;
    renderHook(() => useRenderStatus(), { wrapper: withClient(client) });
    await act(() => vi.advanceTimersByTimeAsync(0));

    await act(async () => {
      const next = renderStatus(1);
      client.setQueryData(queryKeys.renderStatus, { ...next, progress: { ...next.progress!, started_at: 2 } });
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(runsRefetches()).toBe(1);
  });
});

describe("sync status: refetching everything", () => {
  const status = (running: boolean, attempts: (number | null)[], nextRun = "2026-11-20T07:00:00+01:00"): SyncStatus => ({
    running,
    next_run: nextRun,
    sources: attempts.map((last_attempt, i) => ({
      source: `s${i}`,
      kind: "ssh",
      last_attempt,
      last_success: last_attempt,
      last_error: null,
      last_warning: null,
    })),
  });

  /** Renders `useSyncStatus` with `first` as the first answer; the test sets the next ones. */
  async function watch(first: SyncStatus) {
    vi.useFakeTimers(); // the query client notifies its observers after a timeout
    fakeApi({ "/sync/status": () => new Promise(() => {}) }); // never answers: the test sets the status
    const client = testQueryClient();
    client.setQueryData(queryKeys.syncStatus, first);
    const invalidate = vi.spyOn(client, "invalidateQueries");
    renderHook(() => useSyncStatus(), { wrapper: withClient(client) });
    await act(() => vi.advanceTimersByTimeAsync(0));
    return {
      answer: (next: SyncStatus) =>
        act(async () => {
          client.setQueryData(queryKeys.syncStatus, next);
          await vi.advanceTimersByTimeAsync(0);
        }),
      refetchesOfAll: () => invalidate.mock.calls.filter(([filters]) => filters === undefined).length,
    };
  }

  test("not on the first answer after page load", async () => {
    const { refetchesOfAll } = await watch(status(false, [100, 200]));
    expect(refetchesOfAll()).toBe(0);
  });

  test("when a sync is seen to end", async () => {
    const { answer, refetchesOfAll } = await watch(status(true, [100, 200]));
    await answer(status(false, [100, 200]));
    expect(refetchesOfAll()).toBe(1);
  });

  test("when a source's last attempt changed while no sync was seen running (a hidden tab, a short sync)", async () => {
    const { answer, refetchesOfAll } = await watch(status(false, [100, 200]));
    await answer(status(false, [100, 200], "2026-11-21T07:00:00+01:00")); // other fields only
    expect(refetchesOfAll()).toBe(0);
    await answer(status(false, [100, 300]));
    expect(refetchesOfAll()).toBe(1);
  });

  test("not while a sync runs; once when it ends", async () => {
    const { answer, refetchesOfAll } = await watch(status(false, [100, 200]));
    await answer(status(true, [300, 200]));
    expect(refetchesOfAll()).toBe(0);
    await answer(status(false, [300, 200]));
    expect(refetchesOfAll()).toBe(1);
  });
});
