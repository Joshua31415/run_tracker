// @vitest-environment happy-dom
import { renderHook, waitFor } from "@testing-library/react";
import { act } from "react";
import { describe, expect, test, vi } from "vitest";
import { usePins } from "../lib/pins";
import { fakeApi, type Request } from "../test/fakeApi";
import { settings } from "../test/fixtures";
import { testQueryClient, withClient } from "../test/render";
import { queryKeys, useSetPinnedCurves } from "./hooks";
import type { Settings } from "./types";

const feedback = { report: vi.fn(), clear: vi.fn() };

describe("settings", () => {
  test("settings updater reads fresh settings", async () => {
    let server: Settings = { ...settings, pinned_curves: ["a", "b"] }; // "b" was pinned in another tab
    const api = fakeApi({
      "/settings": () => server,
      "PUT /settings/pinned_curves": ({ body }: Request) => {
        server = { ...server, pinned_curves: (body as { value: string[] }).value };
        return server;
      },
    });
    const client = testQueryClient();
    client.setQueryData<Settings>(queryKeys.settings, { ...settings, pinned_curves: ["a"] });
    const { result } = renderHook(
      () => usePins(client.getQueryData<Settings>(queryKeys.settings)?.pinned_curves, false, useSetPinnedCurves(), feedback),
      { wrapper: withClient(client) },
    );

    act(() => result.current.toggle("c"));

    await waitFor(() => expect(api.requests.find((r) => r.method === "PUT")?.body).toEqual({ value: ["a", "b", "c"] }));
    await waitFor(() => expect(client.getQueryData<Settings>(queryKeys.settings)?.pinned_curves).toEqual(["a", "b", "c"]));
    expect(feedback.report).not.toHaveBeenCalled();
  });

  test("unpinning what another tab already unpinned does not pin it again", async () => {
    let server: Settings = { ...settings, pinned_curves: ["b"] }; // "a" was unpinned in another tab
    const api = fakeApi({
      "/settings": () => server,
      "PUT /settings/pinned_curves": ({ body }: Request) => {
        server = { ...server, pinned_curves: (body as { value: string[] }).value };
        return server;
      },
    });
    const client = testQueryClient();
    const { result } = renderHook(() => usePins(["a", "b"], false, useSetPinnedCurves(), feedback), {
      wrapper: withClient(client),
    });

    act(() => result.current.toggle("a"));

    await waitFor(() => expect(api.requests.find((r) => r.method === "PUT")?.body).toEqual({ value: ["b"] }));
  });
});
