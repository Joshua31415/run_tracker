import { QueryClient } from "@tanstack/react-query";
import { describe, expect, test } from "vitest";
import { ApiError } from "./client";
import { markSyncStarted, queryKeys, shouldRetry, storeSavedAnnotations } from "./hooks";
import type { Annotations, RunDetail, SyncStatus } from "./types";

const idle: SyncStatus = { running: false, next_run: "2026-11-19T07:00:00+01:00", sources: [] };

describe("markSyncStarted", () => {
  test("marks the cached status as running, then invalidates it", async () => {
    const client = new QueryClient();
    client.setQueryData(queryKeys.syncStatus, idle);
    await markSyncStarted(client);
    expect(client.getQueryData<SyncStatus>(queryKeys.syncStatus)?.running).toBe(true);
    expect(client.getQueryState(queryKeys.syncStatus)?.isInvalidated).toBe(true);
  });

  test("leaves an empty cache empty", async () => {
    const client = new QueryClient();
    await markSyncStarted(client);
    expect(client.getQueryData(queryKeys.syncStatus)).toBeUndefined();
  });
});

describe("shouldRetry", () => {
  test("a 4xx answer is not retried", () => {
    expect(shouldRetry(0, new ApiError(404, "no run"))).toBe(false);
    expect(shouldRetry(0, new ApiError(400, "bad"))).toBe(false);
  });

  test("a 5xx answer or a network error is retried once", () => {
    expect(shouldRetry(0, new ApiError(500, "boom"))).toBe(true);
    expect(shouldRetry(0, new TypeError("Failed to fetch"))).toBe(true);
    expect(shouldRetry(1, new ApiError(500, "boom"))).toBe(false);
  });
});

describe("storeSavedAnnotations", () => {
  const saved: Annotations = { favorite: true, hidden: false, note: "new", baseline_run_id: null, tags: ["t"], viewed: false };

  test("puts the annotations the server returned into the cached run", () => {
    const client = new QueryClient();
    const old = { run_id: "e/x/1", display_name: "r", annotations: { ...saved, note: "old" } } as RunDetail;
    client.setQueryData(queryKeys.run("e/x/1"), old);
    storeSavedAnnotations(client, "e/x/1", saved);
    const run = client.getQueryData<RunDetail>(queryKeys.run("e/x/1"));
    expect(run?.annotations).toEqual(saved);
    expect(run?.display_name).toBe("r");
  });

  test("leaves an uncached run uncached", () => {
    const client = new QueryClient();
    storeSavedAnnotations(client, "e/x/1", saved);
    expect(client.getQueryData(queryKeys.run("e/x/1"))).toBeUndefined();
  });
});
