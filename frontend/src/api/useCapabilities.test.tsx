// @vitest-environment happy-dom
import { focusManager } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { act } from "react";
import { describe, expect, test, vi } from "vitest";
import { fakeApi, offline } from "../test/fakeApi";
import { bareServerInfo, serverInfo } from "../test/fixtures";
import { testQueryClient, withClient } from "../test/render";
import { capabilitiesOf, launcherLabelOf, stepWord, useCapabilities } from "./useCapabilities";

describe("capabilitiesOf", () => {
  test("the current install", () => {
    const caps = capabilitiesOf(serverInfo());
    expect(caps.features).toEqual({ render: true, play: true, describe: false, desktop: true, chat: false, render_fix: false });
    expect(caps.playTarget).toBe("Isaac Lab");
    expect(caps.source("grid")).toEqual({ jobLog: true, launcherLabel: "Slurm", step: "iteration" });
    expect(caps.source("local")).toEqual({ jobLog: false, launcherLabel: null, step: "iteration" });
  });

  test("an install with nothing optional", () => {
    const caps = capabilitiesOf(bareServerInfo("epoch", "Other Sim"));
    expect(caps.features).toEqual({ render: false, play: false, describe: false, desktop: false, chat: false, render_fix: false });
    expect(caps.playTarget).toBe("Other Sim");
    expect(caps.source("local")).toEqual({ jobLog: false, launcherLabel: null, step: "epoch" });
  });

  test("nothing known (loading, failed, an older server): nothing optional, generic words", () => {
    for (const info of [undefined, { started_at: 1, restartable: true, trash_keep_days: 7, cluster_sources: [] }]) {
      const caps = capabilitiesOf(info);
      expect(caps.features).toEqual({ render: false, play: false, describe: false, desktop: false, chat: false, render_fix: false });
      expect(caps.playTarget).toBe("the simulator");
      expect(caps.source("grid")).toEqual({ jobLog: false, launcherLabel: null, step: "iteration" });
    }
  });

  test("the step word and the job system's name of several sources", () => {
    const caps = capabilitiesOf(serverInfo());
    expect(stepWord(caps, ["grid", "local"])).toBe("iteration");
    expect(stepWord(caps, [])).toBe("iteration");
    const mixed = capabilitiesOf({ ...serverInfo(), sources: [{ ...serverInfo().sources[0], step: "epoch" }, serverInfo().sources[1]] });
    expect(stepWord(mixed, ["grid", "local"])).toBe("step");
    expect(launcherLabelOf(caps, ["grid", "grid"])).toBe("Slurm");
    expect(launcherLabelOf(caps, ["grid", "local"])).toBeNull();
    expect(launcherLabelOf(caps, [])).toBeNull();
  });
});

describe("useCapabilities", () => {
  test("pending until the server answers", async () => {
    fakeApi({ "/server/info": () => serverInfo() });
    const { result } = renderHook(useCapabilities, { wrapper: withClient(testQueryClient()) });
    expect(result.current.pending).toBe(true);
    expect(result.current.features.desktop).toBe(false);
    await waitFor(() => expect(result.current.features.desktop).toBe(true));
    expect(result.current.pending).toBe(false);
  });

  const infoRequests = (api: ReturnType<typeof fakeApi>) => api.requests.filter((r) => r.path === "/server/info").length;

  test("asked again when the window gets focus, so a desktop login shows soon", async () => {
    const api = fakeApi({ "/server/info": () => bareServerInfo() });
    const { result } = renderHook(useCapabilities, { wrapper: withClient(testQueryClient()) });
    await waitFor(() => expect(result.current.pending).toBe(false));
    expect(result.current.features.desktop).toBe(false);

    api.routes["/server/info"] = () => ({ ...bareServerInfo(), features: { ...bareServerInfo().features, desktop: true } });
    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });
    await waitFor(() => expect(result.current.features.desktop).toBe(true));
    expect(infoRequests(api)).toBe(2);
    focusManager.setFocused(undefined);
  });

  test("asked again every 60 s while the page is visible", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = fakeApi({ "/server/info": () => serverInfo() });
    const { result } = renderHook(useCapabilities, { wrapper: withClient(testQueryClient()) });
    await waitFor(() => expect(result.current.pending).toBe(false));
    expect(infoRequests(api)).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    await waitFor(() => expect(infoRequests(api)).toBe(2));
  });

  test("after a failure: the safe defaults, and asked again until the server answers", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const api = fakeApi({ "/server/info": offline });
    const { result } = renderHook(useCapabilities, { wrapper: withClient(testQueryClient()) });
    await waitFor(() => expect(result.current.pending).toBe(false));
    expect(result.current.features.desktop).toBe(false);
    expect(result.current.source("grid").jobLog).toBe(false);

    api.routes["/server/info"] = () => serverInfo();
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    await waitFor(() => expect(result.current.source("grid").jobLog).toBe(true));
  });
});
